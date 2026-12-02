"""CMDB karşılama sayfası (C1.3b, F1-40): envanterin özeti ve aranan CI'a en kısa yol.

On binlerce CI'ı ilk açılışta listelemek yerine tek istekte özet gelir: toplam, son 24 saatte değişen, sahipsiz,
eşleştirme kuyruğu (yalnız bütün CI'ları okuyabilene); sınıf aileleri (``evren_core.cmdb_overview``), kullanım amacı,
kurulum durumu ve kaynak kapsamı.
Bütün sayımlar CI listesiyle aynı süzgeçten geçer (koşullu okuma, ABAC): kişi yalnız görebildiği CI'ları sayar.
Sağlık puanı burada hesaplanmaz; son ölçüm ve CMDB Sağlığı sayfasına bağlantı verilir.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from psycopg import sql

from evren_core.cmdb_overview import group_counts
from evren_core.governance import not_retired_sql

from ..deps import Ctx, context
from .ci import _list_filters

router = APIRouter(prefix="/api/v1", tags=["cmdb"])

#: Dağılımı gösterilen seçim alanları (çekirdek sütunlar)
DISTRIBUTIONS = ("used_for", "install_status")


def _choice_labels(ctx: Ctx, field: str) -> dict[str, str]:
    md = ctx.state.metadata
    fdef = md.fields_of("cmdb_ci").get(field) or {}
    ch = md.choice_list(fdef.get("_table", "cmdb_ci"), field) if fdef.get("choice") else None
    return {str(v["value"]): v.get("label_tr") or v.get("label") or str(v["value"]) for v in (ch or {}).get("values", [])}


@router.get("/cmdb/overview")
def overview(ctx: Ctx = Depends(context)) -> dict[str, Any]:
    md = ctx.state.metadata
    where, params = _list_filters(ctx, None, None, None, None, None)
    filters = sql.SQL(" AND ").join(where)
    out: dict[str, Any] = {}
    with ctx.conn.cursor() as cur:
        cur.execute(sql.SQL("""SELECT ci.sys_class_name, count(*),
                                      count(*) FILTER (WHERE ci.sys_updated_on >= now() - interval '24 hours'),
                                      count(*) FILTER (WHERE ci.owned_by IS NULL AND {live})
                                 FROM cmdb.cmdb_ci ci WHERE {} GROUP BY 1""").format(
            filters, live=sql.SQL(not_retired_sql("ci"))), params)  # emeklinin tek tanımı; bağlantının sorgusu da aynı
        rows = cur.fetchall()
        counts = {r[0]: int(r[1]) for r in rows}
        out["total"] = sum(counts.values())
        out["changed_24h"] = sum(int(r[2]) for r in rows)
        out["unowned"] = sum(int(r[3]) for r in rows)
        labels = {c["name"]: c.get("label_tr") or c.get("label") or c["name"] for c in md.classes}
        out["families"] = group_counts(counts, md.hierarchy.ancestors, labels)
        for field in DISTRIBUTIONS:
            cur.execute(sql.SQL("SELECT ci.{f}::text, count(*) FROM cmdb.cmdb_ci ci WHERE {w} GROUP BY 1 "
                                "ORDER BY 2 DESC").format(f=sql.Identifier(field), w=filters), params)
            names = _choice_labels(ctx, field)
            # Girilmemiş değer sayılır ama listenin sonunda durur (dağılımı gölgelemesin)
            rows_ = sorted(cur.fetchall(), key=lambda r: (not r[0], -r[1]))
            out[field] = [{"value": v, "label": names.get(v or "", v) if v else "Girilmemiş", "count": int(n)}
                          for v, n in rows_]
        cur.execute(sql.SQL("""SELECT l.data_source, d.label_tr, count(DISTINCT l.ci_sys_id)
                                 FROM ingest.identity_link l
                                 JOIN ingest.data_source d ON d.name = l.data_source
                                 JOIN cmdb.cmdb_ci ci ON ci.sys_id = l.ci_sys_id
                                WHERE l.active AND {} GROUP BY 1, 2 ORDER BY 3 DESC""").format(filters), params)
        out["sources"] = [{"name": n, "label": lbl or n, "count": int(c)} for n, lbl, c in cur.fetchall()]
        # Kuyruk sayısı süzülmez (kayıtlar henüz CI değildir): yalnız bütün CI'ları okuyabilene gösterilir; koşullu
        # okuyucu (ABAC) başka grupların bekleyen kayıtlarını sayıdan çıkaramasın
        if ctx.grant("cmdb_ci", "read").allowed:
            cur.execute("SELECT count(*) FROM ingest.match_candidate WHERE status = 'open'")
            out["queue_open"] = int(cur.fetchone()[0])  # type: ignore[index]
        cur.execute("SELECT taken_at, overall FROM insight.health_snapshot ORDER BY taken_at DESC LIMIT 1")
        h = cur.fetchone()
        out["health"] = {"score": float(h[1]), "taken_at": h[0].isoformat()} if h and h[1] is not None else None
    return out
