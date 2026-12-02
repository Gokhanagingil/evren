"""Öznitelik güveni API görünümü (A1.7, F2-13, ADR-0063).

CI ayrıntısı ve ServiceNow uyumlu Table API'nin "yalnız doğrulanmış veri" süzgeci aynı hesabı kullanır
(``evren_core.trust.assess``). Girdiler okuma anında toplanır, hiçbir şey yazılmaz (kural 1):

* uzlaştırma kaydı (``cmdb.ci_reconciliation_state.winners``): kazanan kaynak, rol, kararın türü, istisnalar;
* CI'a bağlı kaynak kayıtları (``ingest.source_record``): her kaynağın bu alandaki değeri, son görülme, durum;
* kaynakların son çalışması (devre kesici, tamamlandı mı);
* sahiplik onayı (golden record'daki onay alanları ve politika).

Gölge kaynaklar ve öznitelik yazmayan roller sayılmaz. Çağıran yalnız görebildiği alanları sorar: güven bilgisi
gizli alanın varlığını sezdirmez.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from evren_core.controls import breaker_states
from evren_core.metadata import CORE_COLUMNS
from evren_core.normalization import company_key
from evren_core.trust import Assessment, Observation, assess, meets

from .deps import Ctx

VALID_ATTESTATION = ("valid", "due_soon")
#: Evren'in kaynak bağlarından türettiği alanlar: uzlaştırma kararı yoktur, güven düzeyi sorulmaz
DERIVED = ("discovery_source", "first_discovered", "last_discovered")


def value_of(doc: Mapping[str, Any], attribute: str) -> Any:
    return doc.get(attribute) if attribute in CORE_COLUMNS else (doc.get("class_attributes") or {}).get(attribute)


def _attested(md: Any, cls: str, doc: Mapping[str, Any], now: datetime) -> bool:
    attrs = dict(doc)
    if isinstance(attrs.get("attested_date"), str):
        try:
            attrs["attested_date"] = datetime.fromisoformat(attrs["attested_date"])
        except ValueError:
            attrs["attested_date"] = None
    return md.attestation_policy.state(cls, attrs, md.hierarchy, now)["state"] in VALID_ATTESTATION


def assess_cis(ctx: Ctx, docs: Mapping[str, Mapping[str, Any]], attributes: Mapping[str, Iterable[str]], *,
               winners: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, dict[str, Assessment]]:
    """``docs``: CI sys_id → golden record (``to_jsonb(cmdb_ci)``); ``attributes``: CI → sorulan alanlar."""
    if not docs:
        return {}
    md = ctx.policy_md  # yürürlükteki güven ve sahiplik onayı politikası (ADR-0067)
    reg = md.sources
    rec = ctx.state.edit_policy.reconciler
    policy = md.trust_policy
    ids = list(docs)
    with ctx.conn.cursor() as cur:
        if winners is None:
            cur.execute("SELECT ci_sys_id, winners FROM cmdb.ci_reconciliation_state WHERE ci_sys_id = ANY(%s::bpchar[])",
                        (ids,))
            winners = {r[0]: r[1] or {} for r in cur.fetchall()}
        cur.execute("""SELECT l.ci_sys_id, sr.data_source, sr.attributes, sr.last_seen, sr.status
                         FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key)
                        WHERE l.ci_sys_id = ANY(%s::bpchar[]) AND l.active""", (ids,))
        records: dict[str, list[tuple[str, dict[str, Any], datetime, str]]] = {}
        for ci, ds, attrs, seen, status in cur.fetchall():
            if ds in reg.sources and reg.writes_attributes(ds) and not reg.is_shadow(ds):
                records.setdefault(ci, []).append((ds, attrs or {}, seen, status))
    states = breaker_states(ctx.conn)
    now = datetime.now(UTC)
    maker_key = _maker_keys(ctx, md, docs, records)
    out: dict[str, dict[str, Assessment]] = {}
    for ci, doc in docs.items():
        cls = str(doc.get("sys_class_name") or "cmdb_ci")
        attested = _attested(md, cls, doc, now)

        def fresh_days(role: str, cls: str = cls) -> int | None:
            window = rec.refresh_window(cls, role)
            return max(1, math.ceil(window.total_seconds() / 86400)) if window else None

        win = (winners or {}).get(ci) or {}
        res: dict[str, Assessment] = {}
        for attribute in attributes.get(ci, ()):
            auth = rec.authorized(cls, attribute)
            # Üretici (C1.4): golden record şirket kaydının kimliğini, kaynaklar adı taşır; ad anahtarıyla karşılaştırılır
            conv = maker_key if attribute == "manufacturer" else (lambda v: v)
            obs = [Observation(ds, reg.role_of(ds), conv(attrs.get(attribute)), seen, status,
                               healthy=states.get(ds, "ok") == "ok",
                               authorized=auth is None or reg.role_of(ds) in auth)
                   for ds, attrs, seen, status in records.get(ci, [])]
            res[attribute] = assess(attribute, conv(value_of(doc, attribute)), win.get(attribute), obs, now=now,
                                    policy=policy, fresh_days=fresh_days, attested=attested)
        out[ci] = res
    return out


def _maker_keys(ctx: Ctx, md: Any, docs: Mapping[str, Mapping[str, Any]],
                records: Mapping[str, list[tuple[str, dict[str, Any], datetime, str]]]) -> Any:
    """Üretici değerinin karşılaştırma anahtarı (C1.4, ADR-0085): şirket kaydının kimliği adına çevrilir, ad takma ad
    kataloğundan geçer ("HPE" = "Hewlett Packard Enterprise" = kaydın kimliği)."""
    ids = {str(d.get("manufacturer")) for d in docs.values() if d.get("manufacturer")}
    ids |= {str(a.get("manufacturer")) for rows in records.values() for _ds, a, _s, _st in rows
            if isinstance(a.get("manufacturer"), str) and len(a["manufacturer"]) == 32}
    names: dict[str, str] = {}
    if ids:
        names = dict(ctx.conn.execute("SELECT sys_id, name FROM ref.core_company WHERE sys_id = ANY(%s::bpchar[])",
                                      (sorted(ids),)).fetchall())
    pol = md.normalization_policy

    def key(value: Any) -> Any:
        if value is None or value == "":
            return None
        text = names.get(str(value), value)
        return company_key(pol.manufacturer_name(text)) or None
    return key


def _id(value: Any) -> str:
    return str(value.get("value") or "") if isinstance(value, dict) else str(value or "")


def mask_untrusted(ctx: Ctx, rows: list[dict[str, Any]], fields: list[str], minimum: str) -> int:
    """Table API "yalnız doğrulanmış veri" süzgeci: güven düzeyi ``minimum``'u karşılamayan alanların değeri boşaltılır
    (satır gizlenmez: envanter eksiksiz kalır, tüketici neyin doğrulanmadığını görür). Sistem alanları (``sys_*``) ve
    türetilmiş alanlar süzülmez; nokta yürüyüşlü alan (``support_group.name``) kök alanın düzeyini alır. Döner:
    boşaltılan değer sayısı."""
    if not rows:
        return 0
    checked = [f for f in fields if not f.split(".")[0].startswith("sys_") and f.split(".")[0] not in DERIVED]
    ids = [_id(r.get("sys_id")) for r in rows]
    with ctx.conn.cursor() as cur:
        cur.execute("SELECT sys_id, to_jsonb(c) FROM cmdb.cmdb_ci c WHERE c.sys_id = ANY(%s::bpchar[])", (ids,))
        docs = {r[0]: r[1] for r in cur.fetchall()}
    bases = sorted({f.split(".")[0] for f in checked})
    trust = assess_cis(ctx, docs, {ci: bases for ci in docs})
    masked = 0
    for row, ci in zip(rows, ids, strict=True):
        levels = trust.get(ci, {})
        for f in checked:
            a = levels.get(f.split(".")[0])
            if (a is None or not meets(a.level, minimum)) and row.get(f) not in ("", None):
                row[f] = ""
                masked += 1
    return masked
