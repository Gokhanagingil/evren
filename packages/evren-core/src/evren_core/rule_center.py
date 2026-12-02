"""Kural merkezi (K1.1, ADR-0047): akıl katmanının kuralları tek görünümde, sade dille ve etkileriyle.

Bu modül saf mantıktır:

* ``FAMILIES``: kural aileleri kataloğu (ad, tek cümlelik görev, tanımın durduğu yer, arayüzde nerede açıldığı).
* ``rules_view``: kuralların ekran görünümü (API ve demo üreticisi aynı kaynaktan; her kurala sade dilde bir cümle).
* ``*_impact``: veritabanından toplanmış ham sayıları kurallara eşler. Sayıları API toplar (``routers/platform.py``);
  hangi sayının hangi kurala düştüğü burada, test edilebilir biçimde belirlenir.

Eşleme ilkeleri:

* Tanımlama: kimlik bağının ``rule_ref`` değeri kuralın girdi etiketidir (``IdentifierEntry.label``); kural, CI'ın
  sınıfına en yakın atadaki tanımlama kuralıdır (uzlaştırıcıyla aynı seçim).
* Uzlaştırma: bir (sınıf, öznitelik) değeri, sınıfın en yakın atasında o özniteliği kapsayan kural grubuna düşer
  (``Reconciler.authorized`` ile aynı seçim). Kural yoksa "kuralsız" sayılır: en güncel gözlem kazanır.
* Tazeleme: kazananın gerekçesi "Veri tazeleme kuralı: <kaynak> verisi …" ise, eskiyen kaynağın rolü için sınıfın en
  yakın atasındaki tazeleme kuralı devreye girmiştir.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from .identity.index import CandidateIndex
from .identity.model import Outcome, SourceRecord
from .identity.resolver import IdentityResolver
from .identity.rules import ATTRIBUTE_KEY_TYPES, IdentifierEntry, RuleSet
from .metadata import Metadata
from .reconcile import Reconciler, SourceValues
from .staleness import OUTCOME_TR, Observation, StalenessPolicy

__all__ = [
    "DEFAULT_DAYS",
    "DRY_RUN_LIMIT",
    "EXCEPTION_KINDS",
    "FAMILIES",
    "HIGH_IMPACT_IDENTITY",
    "HIGH_IMPACT_STALENESS",
    "HIGH_IMPACT_VALUES",
    "IDENTITY_DRY_RUN_LIMIT",
    "MAX_DAYS",
    "OUTCOME_LABELS",
    "REFRESH_REASON",
    "affected_classes",
    "alias_scope",
    "dependent_dry_run",
    "dependent_rule_classes",
    "dry_run_notes",
    "identification_dry_run",
    "identification_impact",
    "reconcile_fingerprints",
    "reconciliation_dry_run",
    "reconciliation_impact",
    "rekey_scope",
    "rollout_scope",
    "rules_view",
    "staleness_dry_run",
    "staleness_impact",
]

DEFAULT_DAYS = 7
MAX_DAYS = 90
#: Etki provasında en çok kaç CI denenir (en yeni değişenler önce); üstü "örneklem" olarak raporlanır.
DRY_RUN_LIMIT = 5000
#: Yüksek etki eşikleri (K1.2): bu kadar değerin kaynağı/değeri ya da bu kadar CI'ın eskime durumu değişirse onaylayan
#: gerekçe yazmak zorundadır (toplu değişiklik freni; replikadaki frenle aynı ilke, ADR-0042).
HIGH_IMPACT_VALUES = 50
HIGH_IMPACT_STALENESS = 20
#: Tanımlama kuralında fren daha sıkı: bu kadar kayıt bugünkü bağından başka bir CI'a gider (birleşme) veya mükerrer
#: CI açarsa yüksek etki. Kimlik hatası değer hatasından pahalıdır (yanlış birleşme, yanlış görev, yanlış replika).
HIGH_IMPACT_IDENTITY = 5
#: Tanımlama provasında en çok kaç kaynak kaydı yeniden çözülür (kayıt başına birkaç dizin sorgusu, iki kural).
IDENTITY_DRY_RUN_LIMIT = 500
OUTCOME_LABELS = {"linked": "Bağlı", "rule_match": "Kuralla eşleşir", "score_match": "Skorla eşleşir",
                  "new": "Yeni CI açar", "review": "Kuyruğa düşer", "insufficient": "Kimlik yetersiz"}

#: Kural aileleri. ``tab``: Kural merkezi'nde açılan sekme; ``href``: kuralın bugün yönetildiği başka sayfa.
#: ``editable``: kural bugün panelden değiştirilebilir mi (K1.2 öncesi yalnızca kalite ve kapsam kuralları).
FAMILIES: tuple[dict[str, Any], ...] = (
    {"id": "identification", "title": "Tanımlama (IRE)", "tab": "tanimlama", "editable": False,
     "source": "metadata/identification_rules.yaml",
     "sentence": "Gelen kaydın hangi CI olduğunu bulur; emin olamazsa kaydı eşleştirme kuyruğuna gönderir."},
    {"id": "reconciliation", "title": "Uzlaştırma", "tab": "uzlastirma", "editable": False,
     "source": "metadata/reconciliation_rules.yaml",
     "sentence": "Kaynaklar aynı alana farklı değer verirse hangisinin geçerli olacağını belirler; keşif araçları "
                 "sahiplik ve destek grubu gibi yönetişim alanlarını yazamaz."},
    {"id": "refresh", "title": "Veri tazeleme", "tab": "tazeleme", "editable": False,
     "source": "metadata/reconciliation_rules.yaml",
     "sentence": "Öncelikli kaynağın verisi eskidiyse sıradaki yetkili kaynağın taze verisini kabul eder."},
    {"id": "staleness", "title": "Eskime", "tab": "tazeleme", "editable": False,
     "source": "metadata/reconciliation_rules.yaml",
     "sentence": "Kaynakların bir süredir görmediği CI'ı eskimiş, daha uzun süre görmediğini emekliye ayırma adayı "
                 "sayar; kararı insan verir."},
    {"id": "relations", "title": "İlişki kuralları", "href": "#/veri-modeli/iliskiler", "editable": False,
     "source": "metadata/relationship_rules.yaml",
     "sentence": "Hangi sınıfın hangisine hangi ilişki tipiyle bağlanabileceğini belirler."},
    {"id": "quality", "title": "Kalite ve kapsam", "href": "#/saglik/kurallar", "editable": True,
     "source": "Panel (CMDB Sağlığı → Kurallar)",
     "sentence": "Eksik alan, ilişkisiz kayıt, kapsam boşluğu gibi denetimler; bulgu ve sorumluya görev açar."},
    {"id": "change_control", "title": "Yetkisiz değişiklik", "href": "#/kontroller", "editable": False,
     "source": "metadata/change_control.yaml",
     "sentence": "Keşfin gördüğü yapılandırma değişikliğini onaylı değişiklik penceresiyle karşılaştırır."},
    {"id": "exceptions", "title": "Kural istisnaları", "tab": "istisnalar", "editable": True,
     "source": "Panel (dört göz onayı)",
     "sentence": "Kuralı değiştirmeden tek bir CI'ın tek bir alanına ya da tek bir kaynak kaydına uygulanır: kaynağın "
                 "değerini yok say, kaydı yok say, bu CI ile birleştirme. Gerekçeli, süreli ve iki kişiyle onaylı."},
)

#: Kural istisnası türleri (K1.3, göç 0042) — API, arayüz ve bildirimler aynı adları kullanır
EXCEPTION_KINDS = {"attribute_block": "Öznitelik engeli", "ignore_record": "Kaynak kaydını yok say",
                   "no_merge": "Birleştirme yasağı"}

#: Uzlaştırıcının tazeleme gerekçesi (``Reconciler.reconcile_report``): eskiyen kaynağın adı ayıklanır.
REFRESH_REASON = re.compile(r"^Veri tazeleme kuralı: (?P<source>.+?) verisi ")

_ATTR_FALLBACK = {
    "serial_number": "seri numarası", "serial_number_type": "seri tipi", "bios_uuid": "BIOS UUID", "fqdn": "FQDN",
    "name": "ad", "mac_address": "MAC adresi", "ip_address": "IP adresi", "correlation_id": "korelasyon kimliği",
    "vcenter_uuid": "vCenter UUID", "object_id": "nesne kimliği", "external_id": "dış kimlik",
}


def _attr_label(md: Metadata, class_name: str, attribute: str) -> str:
    label = md.fields_of(class_name).get(attribute, {}).get("label_tr")
    return str(label) if label else _ATTR_FALLBACK.get(attribute, attribute)


def _join_tr(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " ve " + items[-1]


def _order_sentence(priorities: Mapping[str, int], role_labels: Mapping[str, str]) -> str:
    ordered = [role_labels.get(r, r) for r, _ in sorted(priorities.items(), key=lambda kv: kv[1])]
    if len(ordered) == 1:
        return f"Yalnızca {ordered[0]} yazar."
    return f"Önce {ordered[0]}, sonra {', '.join(ordered[1:])}."


def rules_view(md: Metadata) -> dict[str, Any]:
    """Kuralların ekran görünümü (salt okunur). Sıra metadata dosyasındaki sıradır; etki sayıları bu sırayı kullanır."""
    labels = {c["name"]: c["label_tr"] for c in md.classes}
    reg = md.sources
    role_labels = {r["name"]: r["label_tr"] for r in md.source_roles}
    grid = []
    for rule in md.reconciliation.get("rules", []):
        attrs = rule.get("attributes", "*")
        fields = md.fields_of(rule["applies_to"])
        grid.append({
            "applies_to": rule["applies_to"], "class_label": labels.get(rule["applies_to"], rule["applies_to"]),
            "description": rule.get("description", ""),
            "attributes": [{"name": a, "label": fields.get(a, {}).get("label_tr", a)}
                           for a in (attrs if attrs != "*" else [])],
            "priorities": dict(sorted(rule["priorities"].items(), key=lambda kv: kv[1])),
            "sources": {role: [s.name for s in reg.sources_in_role(role)] for role in rule["priorities"]},
            "sentence": _order_sentence(rule["priorities"], role_labels),
        })
    ident = []
    for r in md.identification:
        entries = []
        for e in r["entries"]:
            attrs = [_attr_label(md, r["applies_to"], a) for a in e["attributes"]]
            entries.append({"priority": e["priority"], "attributes": e["attributes"],
                            "label": IdentifierEntry(int(e["priority"]), tuple(e["attributes"]),
                                                     e.get("search_table")).label,
                            "evren_extension": bool(e.get("evren_extension")),
                            "sentence": f"{_join_tr(attrs)} aynıysa aynı CI sayılır."})
        independent = r.get("independent", True)
        ident.append({"applies_to": r["applies_to"], "class_label": labels.get(r["applies_to"], r["applies_to"]),
                      "description": r.get("description", ""), "independent": independent,
                      "entries": entries,
                      # Bağımlı kuralın üst bağlamı (düzenleyicide sabit gösterilir; C1.8)
                      "context": None if independent else _dependent_context(md, r, labels),
                      # Düzenleyicinin seçenekleri (K1.2b); bağımlı kuralda yalnız sınıfın alanları (C1.8)
                      "attribute_options": identification_attributes(md, r["applies_to"], dependent=not independent)})
    refresh = [{"applies_to": d["applies_to"], "class_label": labels.get(d["applies_to"], d["applies_to"]),
                "role": d["role"], "effective_days": d["effective_days"],
                "sentence": f"{role_labels.get(d['role'], d['role'])} verisi {d['effective_days']} günden eskiyse "
                            "sıradaki yetkili kaynağın taze verisi kabul edilir."}
               for d in md.reconciliation.get("data_refresh", [])]
    staleness = [{**s, "class_label": labels.get(s["applies_to"], s["applies_to"]),
                  "sentence": f"{s['stale_after_days']} gün görülmezse eskimiş, {s['absent_candidate_after_days']} gün "
                              "görülmezse emekliye ayırma adayı"
                              + (" (hiçbir kaynak görmemeli)." if s.get("require_all_sources_absent") else ".")}
                 for s in md.reconciliation.get("staleness", [])]
    rel = md.relationship_rules or {}
    watched = (md.change_control or {}).get("watched") or {}
    return {
        "families": [dict(f) for f in FAMILIES],
        "reconciliation": grid,
        "refresh": refresh,
        "staleness": staleness,
        "identification": ident,
        "relations": {"rules": len(rel.get("rules", [])), "enforcement": rel.get("enforcement", "warn")},
        # Kural 5: bu alanları yalnızca elle giriş, ITSM ve platform türündeki roller yazabilir (düzenleyici kilitler)
        "governance_attributes": list(md.reconciliation.get("governance_attributes") or []),
        "change_control": {"watched_classes": len(watched),
                           "watched_attributes": sum(len(v) for v in watched.values()),
                           "observer_roles": list((md.change_control or {}).get("observer_roles") or [])},
    }


def identification_impact(md: Metadata, links: Iterable[tuple[str, str, str, int]],
                          queued: Iterable[tuple[str, int]]) -> dict[str, Any]:
    """Kimlik bağları ``(ci_sınıfı, yöntem, rule_ref, sayı)`` ve kuyruk kayıtları ``(sınıf_ipucu, sayı)`` → kural başına.

    Dönüş: ``{"by_rule": {applies_to: {"entries": {etiket: n}, "matched", "new", "queued"}}, "totals": {...}}``.
    ``manual`` insan kararı, içe aktarma ve ayırma bağlarıdır (kuralın değil insanın etkisi).
    """
    ruleset = RuleSet.from_metadata(md.identification, md.hierarchy)
    by_rule: dict[str, dict[str, Any]] = {
        r["applies_to"]: {"entries": {}, "matched": 0, "new": 0, "queued": 0} for r in md.identification}
    totals = {"matched": 0, "new": 0, "queued": 0, "manual": 0, "other": 0}

    def slot(cls: str) -> dict[str, Any] | None:
        rule = ruleset.for_class(cls) if cls in md.hierarchy else None
        return by_rule.get(rule.applies_to) if rule else None

    for cls, method, ref, n in links:
        n = int(n)
        if method != "rule":
            totals["manual"] += n
            continue
        target = slot(cls)
        if ref.startswith("yeni"):
            totals["new"] += n
            if target is not None:
                target["new"] += n
            continue
        if target is not None and ref:
            target["entries"][ref] = target["entries"].get(ref, 0) + n
            target["matched"] += n
            totals["matched"] += n
        else:
            totals["other"] += n
    for cls, n in queued:
        totals["queued"] += int(n)
        target = slot(cls)
        if target is not None:
            target["queued"] += int(n)
    return {"by_rule": by_rule, "totals": totals}


def _group_index(md: Metadata) -> dict[tuple[str, str], int]:
    """(kural sınıfı, öznitelik) → uzlaştırma kural grubunun sırası."""
    out: dict[tuple[str, str], int] = {}
    for i, rule in enumerate(md.reconciliation.get("rules", [])):
        attrs = rule.get("attributes", "*")
        for a in (attrs if attrs != "*" else ["*"]):
            out.setdefault((rule["applies_to"], a), i)
    return out


def _group_for(md: Metadata, index: Mapping[tuple[str, str], int], cls: str, attribute: str) -> int | None:
    if cls not in md.hierarchy:
        return None
    for ancestor in md.hierarchy.ancestors(cls):
        if (ancestor, attribute) in index:
            return index[(ancestor, attribute)]
        if (ancestor, "*") in index:
            return index[(ancestor, "*")]
    return None


def _refresh_for(md: Metadata, cls: str, role: str) -> int | None:
    if cls not in md.hierarchy:
        return None
    rules = md.reconciliation.get("data_refresh", [])
    for ancestor in md.hierarchy.ancestors(cls):
        for i, r in enumerate(rules):
            if r["applies_to"] == ancestor and r["role"] == role:
                return i
    return None


def reconciliation_impact(md: Metadata, winners: Iterable[tuple[str, str, str, str, str | None, bool, bool, int]],
                          rejected: Iterable[tuple[str, str, int]]) -> dict[str, Any]:
    """Bugünkü golden record'da "bu değer nereden geldi?" (F1-05) ve tazeleme kuralının etkisi.

    ``winners``: ``(sınıf, öznitelik, kazanan rol, tür, eskiyen kaynak, ayrışma var mı, yetkisiz yazan var mı, sayı)``;
    tür ``rule`` | ``refresh`` | ``none``. ``rejected``: yetkili hiçbir kaynak değer vermediği için reddedilen
    yazmalar ``(sınıf, öznitelik, sayı)`` — ör. izleme aracının destek grubu yazmaya çalışması.
    """
    index = _group_index(md)
    reg = md.sources
    groups = [{"values": 0, "by_role": {}, "conflicts": 0, "blocked": 0}
              for _ in md.reconciliation.get("rules", [])]
    refresh = [{"applied": 0, "by_source": {}} for _ in md.reconciliation.get("data_refresh", [])]
    no_rule: dict[str, Any] = {"values": 0, "attributes": {}}
    labels = {c["name"]: c["label_tr"] for c in md.classes}
    totals = {"values": 0, "conflicts": 0, "blocked": 0, "refresh": 0, "no_rule": 0}
    for cls, attribute, role, kind, stale_source, conflict, blocked, n in winners:
        n = int(n)
        totals["values"] += n
        if kind == "none":
            no_rule["values"] += n
            no_rule["attributes"][(cls, attribute)] = no_rule["attributes"].get((cls, attribute), 0) + n
            totals["no_rule"] += n
            continue
        gi = _group_for(md, index, cls, attribute)
        if gi is not None:
            g = groups[gi]
            g["values"] += n
            g["by_role"][role] = g["by_role"].get(role, 0) + n
            if conflict:
                g["conflicts"] += n
            if blocked:
                g["blocked"] += n
        if conflict:
            totals["conflicts"] += n
        if blocked:
            totals["blocked"] += n
        if kind == "refresh" and stale_source:
            totals["refresh"] += n
            ri = _refresh_for(md, cls, reg.role_of(stale_source)) if stale_source in reg.sources else None
            if ri is not None:
                refresh[ri]["applied"] += n
                refresh[ri]["by_source"][stale_source] = refresh[ri]["by_source"].get(stale_source, 0) + n
    for cls, attribute, n in rejected:
        totals["blocked"] += int(n)
        gi = _group_for(md, index, cls, attribute)
        if gi is not None:
            groups[gi]["blocked"] += int(n)
    for g in groups:
        g["by_role"] = dict(sorted(g["by_role"].items(), key=lambda kv: -kv[1]))
    top = sorted(no_rule["attributes"].items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    no_rule["attributes"] = [
        {"class": c, "class_label": labels.get(c, c), "attribute": a,
         "label": _attr_label(md, c, a) if c in md.hierarchy else a, "values": v} for (c, a), v in top]
    return {"groups": groups, "refresh": refresh, "no_rule": no_rule, "totals": totals}


def staleness_impact(md: Metadata, rows: Iterable[tuple[str, int, int, int, int, int]]) -> dict[str, Any]:
    """Eskime vakaları ``(kural sınıfı, dönemde açılan, şu an açık, emekliye ayrılan, korunan, geri gelen)``."""
    keys = ("opened", "open_now", "retired", "dismissed", "recovered")
    by_rule = {s["applies_to"]: dict.fromkeys(keys, 0) for s in md.reconciliation.get("staleness", [])}
    totals = dict.fromkeys(keys, 0)
    for rule_class, *counts in rows:
        slot = by_rule.setdefault(rule_class, dict.fromkeys(keys, 0))
        for k, v in zip(keys, counts, strict=True):
            slot[k] += int(v)
            totals[k] += int(v)
    return {"by_rule": by_rule, "totals": totals}


# ---------------------------------------------------------------------------------------------------------------------
# Etki provası (K1.2, ADR-0047): kural değişikliği yayımlanmadan önce bugünkü kaynak kayıtları üzerinde kuru çalıştırma.
# Uzlaştırıcının kendi motoru (``Reconciler``, ``StalenessPolicy``) eski ve yeni metadata ile ayrı ayrı çalışır; golden
# record'a hiçbir şey yazılmaz. Yanıtta değer yoktur, yalnızca alan, kaynak ve sayı (alan okuma yetkisinden bağımsız).
# ---------------------------------------------------------------------------------------------------------------------

def affected_classes(md: Metadata, changes: Iterable[Any]) -> dict[str, list[str]]:
    """Kural işlemlerinin dokunduğu sınıflar (kuralın sınıfı ve alt sınıfları): ``reconcile`` ve ``staleness``."""
    out: dict[str, set[str]] = {"reconcile": set(), "staleness": set(), "identify": set()}
    for c in changes:
        kind = {"set_reconciliation_rule": "reconcile", "set_refresh_rule": "reconcile",
                "set_staleness_rule": "staleness", "set_identification_rule": "identify"}.get(getattr(c, "op", ""))
        if kind is None or c.table not in md.hierarchy:
            continue
        out[kind] |= {n for n in md.class_map if c.table in md.hierarchy.ancestors(n)}
    return {k: sorted(v) for k, v in out.items()}


def _reconciler(md: Metadata) -> Reconciler:
    return Reconciler.from_metadata(md.hierarchy, md.reconciliation, md.sources)


def reconciliation_dry_run(old_md: Metadata, new_md: Metadata,
                           cases: Iterable[tuple[str, str, str, Sequence[SourceValues]]], *, now: datetime,
                           sample_limit: int = 10) -> dict[str, Any]:
    """CI başına ``(sys_id, ad, sınıf, kaynak girdileri)`` → eski/yeni kuralla uzlaştırma farkı.

    ``changed``: kazanan kaynağı veya değeri değişen öznitelik; ``value_changes``: golden record değeri gerçekten
    değişen; ``source_only``: değer aynı, yalnız kaynak değişir. ``shifts``: (alan, eski rol → yeni rol) sayıları.
    """
    old_r, new_r = _reconciler(old_md), _reconciler(new_md)
    cis = changed_cis = values = changed = value_changes = 0
    by_attr: Counter[str] = Counter()
    shifts: Counter[tuple[str, str, str]] = Counter()
    blocked_delta = 0
    samples: list[dict[str, Any]] = []
    for sys_id, name, cls, inputs in cases:
        cis += 1
        o = old_r.reconcile_report(cls, inputs, now)
        n = new_r.reconcile_report(cls, inputs, now)
        blocked_delta += len(n.rejected) - len(o.rejected)
        touched = False
        for attr in sorted(set(o.decisions) | set(n.decisions)):
            values += 1
            od, nd = o.decisions.get(attr), n.decisions.get(attr)
            same_source = (od.data_source if od else None) == (nd.data_source if nd else None)
            same_value = (od.value if od else None) == (nd.value if nd else None)
            if same_source and same_value:
                continue
            changed += 1
            touched = True
            by_attr[attr] += 1
            if not same_value:
                value_changes += 1
            shifts[(attr, od.role if od else "", nd.role if nd else "")] += 1
            if len(samples) < sample_limit:
                samples.append({"sys_id": sys_id, "name": name, "attribute": attr,
                                "from_source": od.data_source if od else None, "to_source": nd.data_source if nd else None,
                                "value_changes": not same_value})
        changed_cis += touched
    return {"cis": cis, "changed_cis": changed_cis, "values": values, "changed": changed,
            "value_changes": value_changes, "source_only": changed - value_changes, "blocked_delta": blocked_delta,
            "by_attribute": dict(by_attr.most_common(10)),
            "shifts": [{"attribute": a, "from_role": f or None, "to_role": t or None, "count": k}
                       for (a, f, t), k in shifts.most_common(10)],
            "samples": samples, "high": changed >= HIGH_IMPACT_VALUES}


def staleness_dry_run(old_md: Metadata, new_md: Metadata,
                      cases: Iterable[tuple[str, str, str, Sequence[Observation]]], *, now: datetime,
                      sample_limit: int = 10) -> dict[str, Any]:
    """CI başına gözlemler → eski/yeni eskime kuralıyla karar farkı (ör. "Görülmüyor; süre dolmadı" → "Eskimiş")."""
    old_p = StalenessPolicy.from_rules(old_md.reconciliation.get("staleness", []))
    new_p = StalenessPolicy.from_rules(new_md.reconciliation.get("staleness", []))
    cis = changed = 0
    moves: Counter[tuple[str, str]] = Counter()
    samples: list[dict[str, Any]] = []
    for sys_id, name, cls, obs in cases:
        cis += 1
        a = old_p.evaluate(cls, obs, old_md.hierarchy, now).outcome
        b = new_p.evaluate(cls, obs, new_md.hierarchy, now).outcome
        if a == b:
            continue
        changed += 1
        moves[(a, b)] += 1
        if len(samples) < sample_limit:
            samples.append({"sys_id": sys_id, "name": name, "from": OUTCOME_TR[a], "to": OUTCOME_TR[b]})
    return {"cis": cis, "changed": changed,
            "moves": [{"from": OUTCOME_TR[a], "to": OUTCOME_TR[b], "count": k} for (a, b), k in moves.most_common()],
            "samples": samples, "high": changed >= HIGH_IMPACT_STALENESS}


def dry_run_notes(result: Mapping[str, Any], role_labels: Mapping[str, str]) -> list[str]:
    """Etki provasının onaylayan için Türkçe özeti (değişiklik seti ekranı)."""
    notes: list[str] = []
    rec, st, ide = result.get("reconcile"), result.get("staleness"), result.get("identify")
    if rec:
        scope = f"{rec['cis']} CI denendi" + (" (örneklem)" if result.get("sampled") else "")
        if not rec["changed"]:
            notes.append(f"Etki provası: {scope}; hiçbir değerin kaynağı veya değeri değişmiyor.")
        else:
            notes.append(f"Etki provası: {scope}; {rec['changed_cis']} CI'da {rec['changed']} değerin kaynağı değişir, "
                         f"bunların {rec['value_changes']} tanesinde golden record değeri de değişir.")
            for sh in rec["shifts"][:3]:
                f = role_labels.get(sh["from_role"] or "", sh["from_role"] or "değer yok")
                t = role_labels.get(sh["to_role"] or "", sh["to_role"] or "değer yok")
                notes.append(f"{sh['attribute']}: {f} → {t} ({sh['count']})")
    if st:
        scope = f"{st['cis']} CI denendi" + (" (örneklem)" if result.get("sampled") else "")
        if not st["changed"]:
            notes.append(f"Eskime provası: {scope}; hiçbir CI'ın eskime durumu değişmiyor.")
        else:
            moves = "; ".join(f"{m['from']} → {m['to']} ({m['count']})" for m in st["moves"][:3])
            notes.append(f"Eskime provası: {scope}; {st['changed']} CI'ın durumu değişir: {moves}.")
    if ide:
        scope = f"{ide['records']} kaynak kaydı yeniden çözüldü" + (" (örneklem)" if result.get("sampled") else "")
        if not ide["changed"]:
            notes.append(f"Tanımlama provası: {scope}; hiçbir kaydın sonucu değişmiyor.")
        else:
            notes.append(f"Tanımlama provası: {scope}; {ide['changed']} kaydın sonucu değişir. Bugünkü bağından başka "
                         f"CI'a giderdi: {ide['would_merge']}; bağı yokken otomatik bağlanırdı: {ide['would_attach']}; "
                         f"mükerrer CI açardı: {ide['would_duplicate']}; kuyruğa düşerdi: {ide['to_review']}.")
        notes.append("Var olan bağlar değişmez (kural 3); kural yalnızca yeni gelen, henüz bağlanmamış kayıtlara uygulanır.")
    dep = result.get("dependent")
    if dep:
        scope = f"{dep['cis']} bağımlı CI denendi" + (" (örneklem)" if result.get("sampled") else "")
        notes.append(f"Bağımlı kimlik provası: {scope}; {dep['rekeyed']} CI'ın yerel anahtarı yeni girdilerle kurulur"
                     + (f", {dep['missing']} CI'ın kaynak kayıtlarında yeni girdinin alanları yok (başka kaynaktan gelen "
                        "kaydı kuyruğa düşer)" if dep["missing"] else "")
                     + (f", {dep['collided_cis']} CI aynı ana CI içinde aynı anahtarı alır (ayırt edilemez; yanlış "
                        "birleşme riski)" if dep["collisions"] else "") + ".")
        notes.append("Dağıtımdan sonra uzlaştırıcı var olan bağımlı CI'ların anahtarlarını yeni girdilerle yeniden yazar; "
                     "eski anahtarlar silinmez, bağlar değişmez.")
    if result.get("high"):
        notes.append("Yüksek etki: onaylayan gerekçe yazmalıdır (toplu değişiklik freni).")
    return notes


class _NoLinks:
    """Prova için bağ deposu: kayıt hiç bağlanmamış gibi çözülür ("bugün ilk kez gelseydi"); yazma yok."""

    def get(self, data_source: str, source_key: str) -> str | None:
        return None

    def set(self, data_source: str, source_key: str, ci_sys_id: str) -> None:  # pragma: no cover - çağrılmaz
        raise RuntimeError("Prova bağ yazmaz")


def identification_dry_run(old_md: Metadata, new_md: Metadata, records: Iterable[tuple[SourceRecord, str | None]],
                           index: CandidateIndex, *, sample_limit: int = 10) -> dict[str, Any]:
    """Kaynak kayıtları ``(kayıt, bugünkü bağlı CI)`` eski ve yeni tanımlama kuralıyla, bağ yok sayılarak çözülür.

    ``would_merge``: yeni kural kaydı bugün bağlı olduğundan başka bir CI'a eşlerdi (yanlış birleşme riski);
    ``would_attach``: bugün bağı olmayan (kuyrukta veya kimliği yetersiz) kayıt otomatik bir CI'a bağlanırdı (ör. yalnız
    IP ile; yanlış birleşme riski); ``would_duplicate``: bugün bağlı kayıt için yeni CI açardı (mükerrer riski);
    ``to_review``: eskiden eşleşen kayıt kuyruğa düşerdi. Çözümleyici yazmaz (``IdentityEngine`` değil
    ``IdentityResolver``); dizin yalnızca okunur.
    """
    old_r = IdentityResolver(RuleSet.from_metadata(old_md.identification, old_md.hierarchy), index, _NoLinks())
    new_r = IdentityResolver(RuleSet.from_metadata(new_md.identification, new_md.hierarchy), index, _NoLinks())
    matched = (Outcome.RULE_MATCH, Outcome.SCORE_MATCH)
    n = changed = would_merge = would_attach = would_duplicate = to_review = 0
    moves: Counter[tuple[str, str]] = Counter()
    by_entry: Counter[str] = Counter()
    samples: list[dict[str, Any]] = []
    for rec, current in records:
        n += 1
        a, b = old_r.resolve(rec), new_r.resolve(rec)
        if b.outcome in matched and b.rule:
            by_entry[b.rule] += 1
        if (a.outcome, a.ci_sys_id) == (b.outcome, b.ci_sys_id):
            continue
        changed += 1
        moves[(a.outcome.value, b.outcome.value)] += 1
        merge = current is not None and b.outcome in matched and b.ci_sys_id != current
        attach = current is None and a.outcome not in matched and b.outcome in matched
        dup = current is not None and b.outcome is Outcome.NEW
        review = a.outcome in matched and b.outcome is Outcome.REVIEW
        would_merge += merge
        would_attach += attach
        would_duplicate += dup
        to_review += review
        if len(samples) < sample_limit:
            samples.append({"data_source": rec.data_source, "source_key": rec.source_key, "class": rec.class_hint,
                            "current_ci": current, "from": OUTCOME_LABELS[a.outcome.value],
                            "to": OUTCOME_LABELS[b.outcome.value], "to_ci": b.ci_sys_id, "rule": b.rule,
                            "risk": "merge" if merge else "attach" if attach else "duplicate" if dup
                            else "review" if review else None})
    return {"records": n, "changed": changed, "would_merge": would_merge, "would_attach": would_attach,
            "would_duplicate": would_duplicate, "to_review": to_review,
            "moves": [{"from": OUTCOME_LABELS[f], "to": OUTCOME_LABELS[t], "count": k} for (f, t), k in moves.most_common()],
            "by_entry": dict(by_entry.most_common(10)), "samples": samples,
            "high": would_merge + would_attach + would_duplicate >= HIGH_IMPACT_IDENTITY}


def identification_attributes(md: Metadata, class_name: str, *, dependent: bool = False) -> list[dict[str, str]]:
    """Bir sınıfın tanımlama girdisinde kullanılabilecek öznitelikler (desteklenen anahtar türleri; sınıf anahtarları
    yalnızca sınıfta tanımlıysa), Türkçe etiketiyle — düzenleyicinin seçenekleri. Bağımlı kuralda yerel anahtar kaydın
    alanlarından kurulduğu için yalnız sınıfın (ya da atalarının) alanı olan öznitelikler (C1.8)."""
    fields = md.fields_of(class_name) if class_name in md.hierarchy else {}
    out = []
    for a, kt in ATTRIBUTE_KEY_TYPES.items():
        if (dependent or str(kt or "").startswith("attr:")) and a not in fields:
            continue
        out.append({"name": a, "label": _attr_label(md, class_name, a), "key": bool(kt)})
    return out


def _dependent_context(md: Metadata, rule: Mapping[str, Any], labels: Mapping[str, str]) -> dict[str, Any]:
    """Bağımlı kuralın üst bağlamı, sade dille (ilişki ya da başvuru alanı; kapsam)."""
    rel = rule.get("parent_relation") or {}
    scoped = bool(rule.get("class_scoped"))
    if rel:
        types = {t["name"]: t.get("label_tr", t["name"]) for t in md.relationship_types}
        parent = labels.get(rel.get("parent_class", ""), rel.get("parent_class", ""))
        text = f"Üst CI: {parent} ({types.get(rel.get('type', ''), rel.get('type', ''))} ilişkisiyle)"
    else:
        ref = str(rule.get("parent_reference") or "")
        text = f"Üst CI: {_attr_label(md, rule['applies_to'], ref)} alanındaki CI"
    return {"kind": "relation" if rel else "reference", "text": text, "class_scoped": scoped,
            "scope_text": "Anahtar kaydın kendi sınıfında aranır." if scoped
            else "Anahtar sınıf ailesinde aranır (aynı ailenin alt sınıfları aynı CI olabilir)."}


def dependent_rule_classes(md: Metadata, rule_classes: Iterable[str]) -> list[str]:
    """Bağımlı kuralı ``rule_classes`` içinde olan bütün sınıflar (kuralın sınıfı ve kuralı kalıtan alt sınıfları;
    uzlaştırıcının kural seçimiyle aynı: en yakın atadaki kural)."""
    wanted = set(rule_classes)
    if not wanted:
        return []
    rs = RuleSet.from_metadata(md.identification, md.hierarchy)
    out = []
    for cls in md.class_map:
        rule = rs.for_class(cls)
        if rule is not None and not rule.independent and rule.applies_to in wanted:
            out.append(cls)
    return sorted(out)


def dependent_dry_run(old_md: Metadata, new_md: Metadata, cases: Iterable[tuple[str, str, str, str, list[Mapping[str, Any]]]],
                      *, sample_limit: int = 10) -> dict[str, Any]:
    """Bağımlı tanımlama kuralının yeni girdileriyle var olan bağımlı CI'ların yerel anahtarları (C1.8, ADR-0089).

    ``cases``: ``(ci, ad, sınıf, ana CI, [bağlı kaynak kayıtlarının öznitelikleri])``. Hiçbir şey yazılmaz.

    * ``rekeyed``: yeni girdilerle en az bir anahtarı kurulan CI (dağıtımdan sonra anahtarı yeniden yazılır);
    * ``missing``: hiçbir kaynak kaydında yeni girdinin alanları yok; bu CI'ı başka kaynaktan gelen kayıt bulamaz
      (o kayıt "kimlik yetersiz" olarak kuyruğa düşer);
    * ``collisions``: aynı ana CI'da iki ayrı bağımlı CI yeni anahtarla aynı değeri alır; yeni kural bunları ayırt
      edemez (ilk yazılan anahtarı alır, sonra gelen kayıt yanlış CI'a bağlanabilir) — yanlış birleşme riski.

    Eski anahtarlar silinmez (kural 3); kural geri alınırsa yeniden kullanılır.
    """
    from .identity.dependent import dependent_keys  # döngüsel içe aktarmayı önler

    new_rs = RuleSet.from_metadata(new_md.identification, new_md.hierarchy)
    old_rs = RuleSet.from_metadata(old_md.identification, old_md.hierarchy)
    n = rekeyed = missing = unchanged = 0
    owners: dict[tuple[str, str, str, str], set[str]] = {}
    names: dict[str, str] = {}
    samples: list[dict[str, Any]] = []
    for ci, name, cls, parent, records in cases:
        n += 1
        names[ci] = name
        rule, old_rule = new_rs.for_class(cls), old_rs.for_class(cls)
        if rule is None or rule.independent:
            continue
        family = rule.scope(cls, new_md.hierarchy.family(cls))
        keys = {k for attrs in records for k in dependent_keys(rule, attrs)}
        old_keys = ({k for attrs in records for k in dependent_keys(old_rule, attrs)}
                    if old_rule is not None and not old_rule.independent else set())
        if not keys:
            missing += 1
            if len(samples) < sample_limit:
                samples.append({"ci": ci, "name": name, "class": cls, "risk": "missing"})
            continue
        rekeyed += 1
        unchanged += keys <= old_keys
        for sig, val in keys:
            owners.setdefault((parent, family, sig, val), set()).add(ci)
    collisions = [(k, sorted(v)) for k, v in owners.items() if len(v) > 1]
    for (_parent, _family, sig, _val), cis in collisions[: max(0, sample_limit - len(samples))]:
        samples.append({"ci": cis[0], "name": names.get(cis[0], cis[0]), "others": [names.get(c, c) for c in cis[1:]],
                        "signature": sig, "risk": "collision"})
    collided = len({c for _, cis in collisions for c in cis})
    return {"cis": n, "rekeyed": rekeyed, "unchanged": unchanged, "missing": missing,
            "collisions": len(collisions), "collided_cis": collided, "samples": samples,
            "high": collided >= HIGH_IMPACT_IDENTITY}


# ------------------------------------------------------------------ dağıtım sonrası uygulama (K1.5)
def reconcile_fingerprints(md: Metadata) -> dict[str, str]:
    """Uzlaştırma sonucunu belirleyen kuralların izi (K1.5). Anahtar ``class:<sınıf>`` (sınıfa ve atalarına yazılmış
    uzlaştırma ve tazeleme kuralları, yönetişim alanları) ve ``source:<kaynak>`` (rol, rol sırası, yaşam döngüsü).

    Dağıtımdan sonra izi değişen sınıfların ve kaynakların CI'ları yeniden uzlaştırılır; böylece yayımlanan kural
    (değişiklik dosyası veya doğrudan YAML düzenlemesi) var olan CI'lara kaynak verisi değişmeden de yansır."""
    rec = md.reconciliation
    gov = sorted(rec.get("governance_attributes") or [])

    def norm(item: Mapping[str, Any]) -> str:
        d = dict(item)
        if isinstance(d.get("attributes"), list):
            d["attributes"] = sorted(d["attributes"])
        d.pop("description", None)  # açıklama sonucu değiştirmez
        return json.dumps(d, sort_keys=True, ensure_ascii=False, default=str)

    out: dict[str, str] = {}
    for cls in md.class_map:
        anc = set(md.hierarchy.ancestors(cls))
        rules = sorted(norm(r) for r in rec.get("rules", []) if r.get("applies_to") in anc)
        refresh = sorted(norm(d) for d in rec.get("data_refresh", []) if d.get("applies_to") in anc)
        doc = json.dumps([rules, refresh, gov], ensure_ascii=False)
        out[f"class:{cls}"] = hashlib.sha256(doc.encode()).hexdigest()[:32]
    for ds in md.data_sources:
        doc = json.dumps([ds.get("role"), ds.get("role_rank", 1), ds.get("lifecycle", "active")], default=str)
        out[f"source:{ds['name']}"] = hashlib.sha256(doc.encode()).hexdigest()[:32]
    # Seçim listesinin eşlenen eski değerleri (C1.8b, ADR-0090): eşleme değişince o eski değeri taşıyan CI'lar yeniden
    # uzlaştırılır (alias_scope). Her liste izlenir; eşlemesi olmayan listeye ilk eşleme de değişiklik sayılır.
    for ch in md.choices:
        aliases = sorted((str(v["value"]), sorted(v.get("aliases") or [])) for v in ch["values"] if v.get("aliases"))
        doc = json.dumps(aliases, ensure_ascii=False)
        out[f"norm:choice.{ch['table']}.{ch['element']}"] = hashlib.sha256(doc.encode()).hexdigest()[:32]
    # Bağımlı tanımlama kuralları (C1.8, ADR-0089): yerel anahtarı belirleyen girdiler, kapsam ve üst bağlam. İz
    # değişince uzlaştırıcı var olan bağımlı CI'ların anahtarlarını yeni girdilerle yeniden yazar (rekey_scope).
    for r in md.identification:
        if r.get("independent", True):
            continue
        entries = [list(e["attributes"]) for e in sorted(r["entries"], key=lambda e: e["priority"])]
        doc = json.dumps([entries, bool(r.get("class_scoped")), r.get("parent_relation"), r.get("parent_reference")],
                         sort_keys=True, default=str)
        out[f"ident:{r['applies_to']}"] = hashlib.sha256(doc.encode()).hexdigest()[:32]
    return out


def rekey_scope(md: Metadata, old: Mapping[str, str], new: Mapping[str, str]) -> list[str]:
    """İzi değişen bağımlı tanımlama kurallarının kapsadığı sınıflar (kuralı kalıtan alt sınıflar dahil). Yeni eklenen
    bağımlı kuralın henüz anahtarı yoktur (iz yalnız kaydedilir)."""
    changed = [k.split(":", 1)[1] for k, v in new.items() if k.startswith("ident:") and k in old and old[k] != v]
    return dependent_rule_classes(md, changed)


def alias_scope(md: Metadata, old: Mapping[str, str], new: Mapping[str, str]) -> list[dict[str, Any]]:
    """İzi değişen seçim listelerinin eşlenen eski değerleri: ``[{"table", "field", "storage", "values"}]``. Yeniden
    uzlaştırılacak CI'lar o alanda bu eski değerlerden birini taşıyanlardır (golden record'daki ham değer)."""
    out = []
    for key, fp in new.items():
        if not key.startswith("norm:choice.") or key not in old or old[key] == fp:
            continue
        table, field = key.removeprefix("norm:choice.").rsplit(".", 1)
        ch = md.choice_list(table, field)
        values = sorted({a for v in (ch or {}).get("values", []) for a in v.get("aliases") or []})
        if not values:
            continue  # eşleme kaldırıldı: liste değerine çevrilmiş CI geri çevrilmez (kaynak yeniden gönderince düzelir)
        fdef = md.fields_of(table).get(field) or {}
        out.append({"table": table, "field": field, "storage": fdef.get("storage", "jsonb"), "values": values})
    return out


def rollout_scope(old: Mapping[str, str], new: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """Kayıtlı izle yeni izi karşılaştırır: ``(sınıflar, kaynaklar)`` — izi değişenler. Yeni eklenen sınıf veya kaynağın
    henüz CI'ı yoktur (iz yalnız kaydedilir); kalkan anahtar yok sayılır."""
    changed = sorted(k for k, v in new.items() if k in old and old[k] != v)
    return ([k.split(":", 1)[1] for k in changed if k.startswith("class:")],
            [k.split(":", 1)[1] for k in changed if k.startswith("source:")])
