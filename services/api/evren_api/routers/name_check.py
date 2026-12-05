"""Ad ve IP çakışma denetimi (A1.8, F2-14, ADR-0064): önerilen sunucu adı ve IP Evren'de kullanımda mı?

Self-service talep formu ve Evren'in CI oluşturma formu çağırır. Karşılaştırma kimlik motorunun normalleştirmesiyle
kimlik dizininde (``ingest.identity_key``) yapılır; eşleştirme kuyruğunda bekleyen kaynak kayıtları da aranır (keşfin
gördüğü ama CMDB'de henüz kaydı olmayan makine). IP, CI'ın ağ adaptörlerinde de aranır (C1.9e, ADR-0091): adaptör
bağımlı CI'dır, adresi kimlik dizinine girmez; eşleşme adaptörün bağlı olduğu CI olarak döner (emekli adaptör
sayılmaz). Mantık ``evren_core.name_check``'tedir.

Sezdirme yok: çağıranın okuyamadığı (sınıf izni, koşullu okumada koşul, ad alanının hassasiyeti) CI'ın adı, sınıfı ve
kimliği yanıtta yoktur; yalnız durumu belirler ve sayısı söylenir. Uç nokta ağ haritası çıkarmak için de
kullanılabileceğinden herkese ayrıca dar bir istek sınırı uygulanır (``name_check`` kovası; denetlenen değer
başına bir jeton); her aşım denetim izine bir kez yazılır.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.governance import not_retired_sql
from evren_core.master_key import FOLD_FROM, FOLD_TO
from evren_core.name_check import Hit, NameCheckError, Sighting, ci_state, evaluate, lookup_keys, parse
from evren_core.name_check import sighting_matches as matches_record
from evren_core.name_check import sighting_patterns as patterns_for
from evren_core.quality import ADAPTER_CLASS

from ..authz import SENSITIVITY_RANK
from ..deps import Ctx, context, enforce_limit
from ..errors import ApiError

router = APIRouter(prefix="/api/v1", tags=["ad-denetimi"])

MAX_HITS = 200
MAX_SIGHTINGS = 200


def _visible_ids(ctx: Ctx, rows: list[tuple[Any, ...]]) -> set[str]:
    """Çağıranın görebildiği CI'lar: sınıf izni (koşulluysa CI'ın koşulu) ve ad alanının hassasiyeti."""
    if not rows:
        return set()
    md = ctx.state.metadata
    ids = sorted({r[2] for r in rows})
    filt = ctx.read_filter("cmdb_ci", "ci")
    if filt is None:
        readable = set(ids)
    else:
        # Süzgeçteki alanlar sözlükten, değerler parametre (deps.read_filter)
        q = "SELECT ci.sys_id FROM cmdb.cmdb_ci ci WHERE ci.sys_id = ANY(%s) AND " + filt[0]  # noqa: S608  # nosec B608
        readable = {r[0] for r in ctx.conn.execute(q, [ids, *filt[1]]).fetchall()}
    visible: set[str] = set()
    for _t, _v, sid, cls, *_ in rows:
        if sid not in readable:
            continue
        sens = str((md.fields_of(cls).get("name") or {}).get("sensitivity", "internal"))
        g = ctx.grant(cls, "read")
        top = g.max_sensitivity if g.allowed else max(
            (c.max_sensitivity for c in g.conditions), key=lambda s: SENSITIVITY_RANK[s], default="public")
        if SENSITIVITY_RANK.get(sens, 3) <= SENSITIVITY_RANK[top]:
            visible.add(sid)
    return visible


@router.get("/identity/check")
def name_check(ctx: Ctx = Depends(context),
               name: list[str] = Query([], max_length=10, description="Önerilen ad veya tam ad (FQDN); en çok 5"),
               ip: list[str] = Query([], max_length=10, description="Önerilen IP; en çok 5"),
               customer: str | None = Query(None, pattern=r"^([0-9a-f]{32}|saglayici)$",
                                            description="Müşteri kapsamı: müşteri şirketinin sys_id'si ya da "
                                                        "saglayici (T1.3, ADR-0102); verilmezse bütün kapsamlar"),
               ) -> dict[str, Any]:
    """Önerilen ad ve IP'ler için durum: kullanımda, ayrılmış (onaylı başka talep), kaynakta görülüyor (kuyrukta),
    emekli CI'da, boş. Okunabilen eşleşmeler ayrıntılı, okunamayanlar yalnız sayıyla döner.

    Ad ve IP müşteri içinde benzersizdir (ADR-0102): ``customer`` verilirse yalnız o müşterinin (``saglayici``:
    müşterisiz) CI'ları ve kaynak kayıtları sayılır; başka müşteride aynı adın olması çakışma değildir."""
    g = ctx.grant("cmdb_ci", "read")
    if not (g.allowed or g.conditional):
        ctx.require("cmdb_ci", "read")  # reddi denetim izine yazar
    try:
        probes = parse(name, ip)
    except NameCheckError as exc:
        raise ApiError(400, "gecersiz_deger", str(exc)) from None
    # Sınır istek değil denetlenen değer sayar: tek istekte beş IP sormak beş jeton harcar (tarama yavaşlar)
    enforce_limit(ctx.request, ctx.principal, "name_check", cost=len(probes))
    types, values = lookup_keys(probes)
    md = ctx.state.metadata
    adapters = sorted(md.hierarchy.descendants(ADAPTER_CLASS) | {ADAPTER_CLASS}) if ADAPTER_CLASS in md.hierarchy \
        else [ADAPTER_CLASS]
    rows = ctx.conn.execute(
        """SELECT * FROM (
             SELECT k.key_type, k.value, c.sys_id, c.sys_class_name, c.name, c.install_status, c.life_cycle_stage
               FROM unnest(%(types)s::text[], %(values)s::text[]) AS q(key_type, value)
               JOIN ingest.identity_key k ON k.key_type = q.key_type AND k.value = q.value
               JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id
             UNION
             SELECT q.key_type, q.value, c.sys_id, c.sys_class_name, c.name, c.install_status, c.life_cycle_stage
               FROM unnest(%(types)s::text[], %(values)s::text[]) AS q(key_type, value)
               JOIN cmdb.cmdb_ci a ON q.key_type = 'ip' AND a.ip_address = q.value
               JOIN cmdb.cmdb_ci c ON c.sys_id = (a.class_attributes->>'cmdb_ci')::bpchar
              WHERE a.sys_class_name = ANY(%(adapters)s) AND a.class_attributes ? 'cmdb_ci'
                AND {live_a}) u
            WHERE %(cust)s::text IS NULL
               OR (SELECT ref.customer_of(x.company::text) FROM cmdb.cmdb_ci x WHERE x.sys_id = u.sys_id)
                  IS NOT DISTINCT FROM nullif(%(cust)s::text, 'saglayici')
            ORDER BY 1, 3
            LIMIT %(limit)s""".replace("{live_a}", not_retired_sql("a")),
        {"types": types, "values": values, "adapters": adapters, "limit": MAX_HITS, "cust": customer}).fetchall()
    visible = _visible_ids(ctx, rows)
    hits: list[Hit] = []
    for probe in probes:
        # Tam ad eşleşmesi önce: aynı CI hem tam ad hem kısa adla bulunursa "tam ad" sayılır
        for key_type in ("fqdn", "name", "ip"):
            value = probe.keys.get(key_type)
            if value is None:
                continue
            for t, v, sid, cls, ci_name, status, stage in rows:
                if t == key_type and v == value:
                    hits.append(Hit(probe.index, key_type, sid, cls, ci_name if sid in visible else None,
                                    ci_state(status, stage), sid in visible))
    patterns, ips = patterns_for(probes)
    records = ctx.conn.execute(
        """SELECT r.label_tr, sr.attributes, sr.lookup
             FROM ingest.match_candidate m
             JOIN ingest.source_record sr ON sr.data_source = m.data_source AND sr.source_key = m.source_key
             JOIN ingest.data_source d ON d.name = sr.data_source
             JOIN meta.source_role r ON r.name = d.role
            WHERE m.status = 'open'
              AND (translate(concat_ws(' ', sr.attributes->>'name', sr.attributes->>'host_name', sr.attributes->>'fqdn',
                                   sr.attributes->>'dns_name'), %s, %s) LIKE ANY(%s::text[])
                   OR sr.attributes->>'ip_address' = ANY(%s::text[])
                   OR sr.lookup->'ip_addresses' ?| %s::text[])
              AND (%s::text IS NULL
                   OR (SELECT s.company FROM ingest.customer_scope_record s
                        WHERE s.data_source = sr.data_source AND s.source_key = sr.source_key)
                      IS NOT DISTINCT FROM nullif(%s::text, 'saglayici'))
            LIMIT %s""", (FOLD_FROM, FOLD_TO, patterns, ips, ips, customer, customer, MAX_SIGHTINGS)).fetchall() if patterns or ips else []
    sightings = [Sighting(p.index, m, str(label)) for label, attrs, lookup in records for p in probes
                 if (m := matches_record(p, attrs or {}, lookup or {})) is not None]
    results = evaluate(probes, hits, sightings, ctx.state.presenter.class_label)
    return {"results": results, "conflict": any(r["conflict"] for r in results), "customer": customer,
            "note": "Karşılaştırma Evren'in bildiği kayıtlarla yapılır (CMDB, emekli CI'lar, eşleştirme kuyruğu). "
                    "Görme yetkiniz olmayan kayıtlar yalnız sayıyla belirtilir."
                    + (" Yalnız seçilen müşteri kapsamı sayıldı: ad ve IP müşteri içinde benzersizdir." if customer
                       else "")}
