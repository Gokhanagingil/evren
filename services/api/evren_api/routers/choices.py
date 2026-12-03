"""Seçim listelerinin CMDB'deki durumu (C1.8b, F1-41, ADR-0090): liste dışı değerler ve kullanımdan kaldırılan değerler.

Kaynaklar seçim alanına listede olmayan metin gönderebilir (ServiceNow da saklar; ör. alt kategoride "Sunucu"). Bu uç
alanın CMDB'deki liste dışı değerlerini sayısıyla, önerilen liste değeriyle ve bağımlı listede en sık üst değerle verir;
Veri modeli → Değerler'deki eşleme penceresi bunu kullanır. Eşleme değişiklik setiyle yayımlanır (``modify_choice``
``aliases``); uzlaştırıcı çevirir. Sayılar kişinin okuyabildiği CI'lardan (koşullu okuma). Yazmaz.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from psycopg import sql

from evren_core.governance import NOT_RETIRED_SQL
from evren_core.metadata import CORE_COLUMNS
from evren_core.normalize import ascii_fold

from ..deps import Ctx, context, field_visible
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["seçim listeleri"])

MAX_VALUES = 200


def _fold(text: Any) -> str:
    return ascii_fold(str(text)).strip().lower()


def _expr(md: Any, table: str, element: str, alias: str = "c") -> sql.Composable:
    fdef = md.fields_of(table).get(element) or {}
    if fdef.get("storage") == "column" and element in CORE_COLUMNS:
        return sql.SQL("{}.{}").format(sql.Identifier(alias), sql.Identifier(element))
    return sql.SQL("{}.class_attributes->>{}").format(sql.Identifier(alias), sql.Literal(element))


@router.get("/choices/{table}/{element}/unlisted")
def unlisted(table: str, element: str, ctx: Ctx = Depends(context)) -> dict[str, Any]:
    """Alanın liste dışı değerleri (eşlenen eski değerler dahil değil: onlar uzlaştırmada çevrilir) ve kullanımdan
    kaldırılmış ama CI'da duran değerler. Öneri: değerin katlanmış hâli bir liste değerine, etiketine ya da eşlenen eski
    değerine eşitse o değer."""
    md = ctx.state.metadata
    if table not in md.class_map:
        raise ApiError(404, "bulunamadi", "Sınıf tanımsız.")
    fdef = md.fields_of(table).get(element)
    choice = bool(fdef and fdef.get("choice"))
    # Serbest metni seçim listesine çevirmenin provası (M1.5, F1-48): Evren'in u_ önekli metin alanında bugünkü yazımlar
    convertible = bool(fdef and not choice and fdef.get("type") == "string" and fdef.get("storage", "jsonb") == "jsonb"
                       and element.startswith("u_"))
    if not (choice or convertible):
        raise ApiError(404, "bulunamadi", "Bu alan seçim listeli değil.")
    if not field_visible(ctx, table, element):
        raise ApiError(403, "yetki_yok", "Bu alanı görme yetkiniz yok.")
    # Değeri henüz olmayan seçim listesi boş listedir: bütün yazımlar liste dışıdır
    ch = (md.choice_list(fdef.get("_table", table), element) if choice else None) or {"values": [], "depends_on": None}
    f = ctx.read_filter(table, "c")
    classes = sorted(md.hierarchy.descendants(table) | {table})
    expr = _expr(md, table, element)
    listed = {str(v["value"]) for v in ch["values"]}
    keys: dict[str, str] = {}
    for v in ch["values"]:
        for k in (v["value"], v.get("label"), v.get("label_tr"), *(v.get("aliases") or [])):
            if k:
                keys.setdefault(_fold(k), str(v["value"]))
    parent_expr = _expr(md, table, ch["depends_on"]) if ch.get("depends_on") else None
    where = sql.SQL(f"c.sys_class_name = ANY(%s) AND {NOT_RETIRED_SQL}{' AND (' + f[0] + ')' if f else ''}")
    params: list[Any] = [classes, *(f[1] if f else [])]
    with ctx.conn.cursor() as cur:
        cur.execute(sql.SQL("SELECT {v}, {p}, count(*) FROM cmdb.cmdb_ci c WHERE {w} AND {v} IS NOT NULL AND {v} <> '' "
                            "GROUP BY 1, 2").format(v=expr, p=parent_expr or sql.SQL("NULL"), w=where), params)
        rows = cur.fetchall()
    counts: dict[str, int] = {}
    parents: dict[str, dict[str, int]] = {}
    for value, parent, n in rows:
        counts[str(value)] = counts.get(str(value), 0) + n
        if parent is not None:
            parents.setdefault(str(value), {})[str(parent)] = parents.get(str(value), {}).get(str(parent), 0) + n
    labels = {str(v["value"]): v["label_tr"] for v in ch["values"]}
    inactive = {str(v["value"]) for v in ch["values"] if v.get("inactive")}
    out_values = []
    for value, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if value in listed:
            continue
        top_parent = max((parents.get(value) or {}).items(), key=lambda kv: kv[1], default=(None, 0))[0]
        suggestion = keys.get(_fold(value))
        out_values.append({"value": value, "count": n, "suggestion": suggestion,
                           "suggestion_label": labels.get(suggestion or ""), "parent": top_parent})
    return {
        "table": fdef.get("_table", table), "element": element, "label": fdef.get("label_tr", element),
        "choice": choice, "convertible": convertible,
        "depends_on": ch.get("depends_on"),
        "values": out_values[:MAX_VALUES], "total_values": len(out_values),
        "unlisted_cis": sum(v["count"] for v in out_values),
        "inactive_in_use": [{"value": v, "label": labels[v], "count": counts[v]} for v in sorted(inactive) if counts.get(v)],
        "note": "Liste dışı değer kaynağın gönderdiği gibi saklanır (ServiceNow da öyle). Bir liste değerine eşleyince "
                "dağıtımdan sonra uzlaştırıcı çevirir; ya da listeye yeni değer olarak ekleyin.",
    }
