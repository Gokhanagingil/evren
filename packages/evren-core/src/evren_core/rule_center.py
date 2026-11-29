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

import re
from collections.abc import Iterable, Mapping
from typing import Any

from .identity.rules import IdentifierEntry, RuleSet
from .metadata import Metadata

__all__ = ["DEFAULT_DAYS", "FAMILIES", "MAX_DAYS", "REFRESH_REASON", "identification_impact", "reconciliation_impact",
           "rules_view", "staleness_impact"]

DEFAULT_DAYS = 7
MAX_DAYS = 90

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
)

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
        ident.append({"applies_to": r["applies_to"], "class_label": labels.get(r["applies_to"], r["applies_to"]),
                      "description": r.get("description", ""), "independent": r.get("independent", True),
                      "entries": entries})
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
