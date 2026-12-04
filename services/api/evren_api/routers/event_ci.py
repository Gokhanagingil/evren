"""Olaydan CI'a bağlama (C2.3, F4-01): olaydaki ad, FQDN, IP, seri, UUID ya da MAC hangi CI?

ADR-0095'te Evren'de kalan "CI tanıma hizmeti". İzleme ve olay yönetimi araçları (ITSM'in olay modülü, alarm
korelasyonu) çağırır. Karar uzlaştırıcının kimlik motoruyla verilir (tanımlama kuralları, aday dizini, çelişki denetimi,
müşteri kapsamı); olay bir kaynak kaydı gibi çözülür ama hiçbir şey yazılmaz. Mantık ``evren_core.event_ci``'dadır; aday
dizini uzlaştırıcının PostgreSQL dizinidir, salt okunur.

Sezdirme yok: çağıranın okuyamadığı CI yanıtta yer almaz; yalnız ``hidden`` sayısına girer (ad denetimiyle aynı
görünürlük: sınıf izni, koşullu okuma, ad alanının hassasiyeti). Belirteçli istemci (olay yönetimi aracı) genel istek
sınırına tabidir; olay fırtınasında çağıran sonucu kısa süre önbelleğe almalıdır.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from evren_core.event_ci import CONFIDENCE_TR, STATUS_TR, EventError, Hit, NoLinks, decide, parse, plan, run
from evren_core.governance import not_retired_sql
from evren_core.identity import IdentityResolver, RuleSet
from evren_core.name_check import STATUS_TR as STATE_TR
from evren_core.name_check import ci_state
from evren_core.quality import ADAPTER_CLASS

from ..deps import Ctx, context
from ..errors import ApiError
from ..rule_preview import ReadOnlyIndex
from .name_check import _visible_ids

router = APIRouter(prefix="/api/v1", tags=["ad-denetimi"])

MAX_HITS = 200


@router.get("/identity/resolve")
def resolve_event(ctx: Ctx = Depends(context),
                  name: str | None = Query(None, max_length=255, description="Olaydaki sunucu adı (kısa ad ya da FQDN)"),
                  fqdn: str | None = Query(None, max_length=255, description="Olaydaki tam ad"),
                  ip: list[str] = Query([], max_length=5, description="Olaydaki IP; en çok 5"),
                  serial: str | None = Query(None, max_length=255, description="Seri numarası"),
                  uuid: str | None = Query(None, max_length=255, description="BIOS ya da sanal makine UUID'si"),
                  mac: list[str] = Query([], max_length=5, description="MAC adresi; en çok 5"),
                  cls: str | None = Query(None, alias="class", max_length=80, pattern=r"^[a-z0-9_]+$",
                                          description="Biliniyorsa CI sınıfı (yalnız onun ailesinde aranır)"),
                  customer: str | None = Query(None, pattern=r"^([0-9a-f]{32}|saglayici)$",
                                               description="Müşteri kapsamı: müşteri şirketinin sys_id'si ya da "
                                                           "saglayici; verilmezse bütün kapsamlar (ADR-0102)"),
                  ) -> dict[str, Any]:
    """Olayın kimlik bilgisinden CI: bulundu (güven yüksek/orta), olası (yalnız IP), belirsiz (adaylarla) ya da
    bulunamadı. Hiçbir şey yazılmaz."""
    g = ctx.grant("cmdb_ci", "read")
    if not (g.allowed or g.conditional):
        ctx.require("cmdb_ci", "read")  # reddi denetim izine yazar
    md = ctx.state.metadata
    if cls is not None and cls not in md.hierarchy:
        raise ApiError(400, "gecersiz_deger", "Bilinmeyen CI sınıfı.")
    fields = {"name": [name] if name else [], "fqdn": [fqdn] if fqdn else [], "ip": ip,
              "serial": [serial] if serial else [], "uuid": [uuid] if uuid else [], "mac": mac}
    try:
        event = parse({k: v for k, v in fields.items() if v})
    except EventError as exc:
        raise ApiError(400, "gecersiz_deger", str(exc)) from None
    types, values = event.pairs()
    rows = ctx.conn.execute(
        """SELECT k.family, k.ci_sys_id, c.sys_class_name, ref.customer_of(c.company::text),
                  array_agg(DISTINCT k.key_type ORDER BY k.key_type)
             FROM unnest(%s::text[], %s::text[]) AS q(key_type, value)
             JOIN ingest.identity_key k ON k.key_type = q.key_type AND k.value = q.value
             JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id
            GROUP BY 1, 2, 3, 4
            ORDER BY 1, 2
            LIMIT %s""", (types, values, MAX_HITS)).fetchall()
    hits = [Hit(fam or "", str(ci), str(c), str(cust) if cust else None, frozenset(kt)) for fam, ci, c, cust, kt in rows]
    scope = None if customer in (None, "saglayici") else customer
    with ctx.conn.cursor() as cur:
        resolver = IdentityResolver(RuleSet.from_metadata(md.identification, md.hierarchy), ReadOnlyIndex(cur), NoLinks())
        attempts = run(resolver, event, plan(hits, md.hierarchy, cls, scope, customer is not None))
    # Yalnız IP: kimlik motoru karar vermezse IP'yi doğrudan ya da ağ adaptöründe taşıyan canlı CI'lar (ad denetimiyle
    # aynı arama; emekli CI ve emekli adaptör sayılmaz)
    ips = sorted(event.keys.ips)
    adapters = sorted(md.hierarchy.descendants(ADAPTER_CLASS) | {ADAPTER_CLASS}) if ADAPTER_CLASS in md.hierarchy \
        else [ADAPTER_CLASS]
    ip_rows = ctx.conn.execute(
        """SELECT DISTINCT c.sys_id FROM (
             SELECT k.ci_sys_id AS sys_id FROM ingest.identity_key k WHERE k.key_type = 'ip' AND k.value = ANY(%(ips)s)
             UNION
             SELECT (a.class_attributes->>'cmdb_ci')::bpchar FROM cmdb.cmdb_ci a
              WHERE a.ip_address = ANY(%(ips)s) AND a.sys_class_name = ANY(%(adapters)s)
                AND a.class_attributes ? 'cmdb_ci' AND {live_a}) u
             JOIN cmdb.cmdb_ci c ON c.sys_id = u.sys_id
            WHERE {live_c}
              AND (NOT %(scoped)s OR ref.customer_of(c.company::text) IS NOT DISTINCT FROM %(cust)s::text)
            LIMIT 20""".replace("{live_a}", not_retired_sql("a")).replace("{live_c}", not_retired_sql("c")),
        {"ips": ips, "adapters": adapters, "scoped": customer is not None, "cust": scope}).fetchall() if ips else []
    ids = {h.ci_sys_id for h in hits} | {str(r[0]) for r in ip_rows}
    for a in attempts:
        ids |= {str(c) for c, _ in a.resolution.candidates} | ({str(a.resolution.ci_sys_id)} if a.resolution.ci_sys_id
                                                               else set())
    cis = {str(r[0]): r for r in ctx.conn.execute(
        """SELECT sys_id, sys_class_name, name, install_status, life_cycle_stage FROM cmdb.cmdb_ci
            WHERE sys_id = ANY(%s::bpchar[])""", (sorted(ids),)).fetchall()}
    states = {sid: ci_state(r[3], r[4]) for sid, r in cis.items()}
    out = decide(attempts, states, [str(r[0]) for r in ip_rows], hits)
    visible = _visible_ids(ctx, [(None, None, sid, r[1]) for sid, r in cis.items()])
    label = ctx.state.presenter.class_label
    hidden: set[str] = set()

    def show(sid: str | None) -> dict[str, Any] | None:
        if sid is None or sid not in cis:
            return None
        if sid not in visible:
            hidden.add(sid)
            return None
        _sid, c, n, _st, _lc = cis[sid]
        return {"sys_id": sid, "name": n or "(adsız)", "class": c, "class_label": label(c), "state": states[sid],
                "state_tr": STATE_TR[states[sid]] if states[sid] != "retired" else "Emekli"}

    def show_all(items: list[str]) -> list[dict[str, Any]]:
        return [x for x in (show(s) for s in items) if x is not None]

    ci = show(out["ci"])
    result = {
        "status": out["status"], "status_tr": STATUS_TR[out["status"]],
        "confidence": out["confidence"], "confidence_tr": CONFIDENCE_TR.get(out["confidence"] or ""),
        "ci": ci, "matched_on": out["matched_on"],
        "related": show_all(out["related"]), "candidates": show_all(out["candidates"]),
        "name_elsewhere": show_all(out["name_elsewhere"]), "reasons": out["reasons"],
        "class": cls, "customer": customer,
    }
    result["hidden"] = len(hidden)
    if hidden:
        result["reasons"] = [*out["reasons"], f"{len(hidden)} CI'ı görme yetkiniz yok; ayrıntısı gösterilmez."]
    return result
