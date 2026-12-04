"""Olaydan CI'a bağlama (C2.3, F4-01). Saf mantık; aday dizini dışında G/Ç yok.

ADR-0095'te Evren'de kalan "CI tanıma hizmeti": izleme ve olay yönetimi araçları (ITSM'in olay modülü, alarm
korelasyonu) olaydaki ad, FQDN, IP, seri, UUID ya da MAC'ten hangi CI'ın söz konusu olduğunu sorar. Karar uzlaştırıcının
kimlik motoruyla verilir — aynı tanımlama kuralları, aday dizini, çelişki denetimi ve müşteri kapsamı (ADR-0102) —; olay
bir kaynak kaydı gibi çözülür ama hiçbir şey yazılmaz (bağ, kuyruk kaydı ya da CI açılmaz). Olayın işlenmesi ve
korelasyonu ITSM'in işidir.

Olayda sınıf çoğu zaman bilinmez. Kimlik anahtarları aile içinde tekildir (``cmdb_ci_hardware``,
``cmdb_ci_vm_object``…), bu yüzden çözümleyici olayın anahtarlarının bulunduğu her ailede ayrı çalışır; sınıf
verilirse yalnız onun ailesinde. Müşteri verilmezse anahtarların bulunduğu her müşteri kapsamında çalışır: ad ve IP
müşteri içinde tekildir, iki müşteride aynı ad "hangisi?" sorusudur, tahmin edilmez.

Karar (``status``):

* ``matched`` — bir CI kimlik motorunun kuralıyla ya da skoruyla bulundu. Güven ``high`` (seri, UUID, MAC, FQDN gibi
  güçlü bir anahtar ortak) ya da ``medium`` (yalnız ad; ServiceNow'un donanım kuralı da adla tanır). Aynı nesnenin
  başka ailedeki CI'ı (ör. sunucunun sanal makine nesnesi) ``related`` içinde döner.
* ``probable`` — kimlik motoru karar vermedi, yalnız IP tek bir CI'a uyuyor (güven ``low``): IP değişir ve yeniden
  kullanılır, çağıran doğrulamalıdır.
* ``ambiguous`` — birden çok CI uyuyor ya da kimlikte çelişki var (ör. ad bir CI'ın, seri başka birinin): CI seçilmez,
  adaylar döner. Emekli CI'lar, canlı tek aday kalıyorsa elenir (eski makinenin adını alan yeni makine).
* ``not_found`` — Evren'in bildiği CI'larda olaya uyan kayıt yok.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .classes import ClassHierarchy
from .identity.keys import extract_keys
from .identity.model import IdentityKeys, Outcome, Resolution, SourceRecord
from .identity.resolver import IdentityResolver
from .identity.rules import ATTRIBUTE_KEY_TYPES

__all__ = [
    "CONFIDENCE_TR",
    "FIELDS",
    "MAX_MULTI",
    "STATUS_TR",
    "Attempt",
    "Event",
    "EventError",
    "Hit",
    "NoLinks",
    "decide",
    "parse",
    "plan",
    "run",
]

#: Olay alanı → kaynak kaydındaki ServiceNow özniteliği; ``ip`` ve ``mac`` birden çok değer alabilir (arayüzler)
FIELDS = {"name": "name", "fqdn": "fqdn", "ip": "ip_address", "serial": "serial_number", "uuid": "uuid",
          "mac": "mac_address"}
MULTI = {"ip": "ip_addresses", "mac": "mac_addresses"}
MAX_MULTI = 5
MAX_LENGTH = 255
MAX_CANDIDATES = 5
#: Güçlü anahtar türleri: ortaklarsa eşleşme "yüksek güven"dir (ad ve IP tek başına değil; kural 7)
STRONG = frozenset({"serial", "uuid", "mac", "fqdn", "ext", "correlation", "vmobj"})
KEY_TR = {"name": "ad", "compact": "ad", "fqdn": "tam ad (FQDN)", "serial": "seri", "uuid": "UUID", "mac": "MAC",
          "ip": "IP", "ext": "dış kimlik", "correlation": "korelasyon kimliği", "vmobj": "sanal makine nesnesi"}
SOURCE = "Olay"
STATUS_TR = {"matched": "Bulundu", "probable": "Olası (yalnız IP)", "ambiguous": "Belirsiz", "not_found": "Bulunamadı"}
CONFIDENCE_TR = {"high": "Yüksek", "medium": "Orta", "low": "Düşük"}


class EventError(ValueError):
    """Girdi geçersiz (ileti Türkçe; değer yansıtılmaz)."""


@dataclass(frozen=True)
class Event:
    attributes: Mapping[str, Any]
    lookup: Mapping[str, Sequence[str]]
    keys: IdentityKeys

    def record(self, class_hint: str, scope: str | None) -> SourceRecord:
        return SourceRecord(SOURCE, "-", class_hint, attributes=dict(self.attributes),
                            lookup={k: list(v) for k, v in self.lookup.items()}, customer_scope=scope)

    def pairs(self) -> tuple[list[str], list[str]]:
        """Kimlik dizini sorgusu için (anahtar türleri, değerler); ``unnest`` ile eşlenir."""
        items = sorted((t, v) for t, vals in self.keys.by_type().items() for v in vals)
        return [t for t, _ in items], [v for _, v in items]


@dataclass(frozen=True)
class Hit:
    """Olayın bir anahtarının kimlik dizininde bulduğu CI (aile ve müşterisiyle)."""

    family: str
    ci_sys_id: str
    class_name: str
    customer: str | None
    #: Olayın bu CI'da bulunan anahtar türleri (ör. ``name``, ``ip``)
    key_types: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Attempt:
    family: str
    class_hint: str
    scope: str | None
    resolution: Resolution
    #: Eşleşen CI ile olayın ortak anahtar türleri (yalnız eşleşmede)
    shared: frozenset[str] = field(default_factory=frozenset)


class NoLinks:
    """Bağ deposu: olay hiçbir kaynak kaydına bağlı değildir ve bağ yazılmaz."""

    def get(self, data_source: str, source_key: str) -> str | None:
        return None

    def set(self, data_source: str, source_key: str, ci_sys_id: str) -> None:  # pragma: no cover - çağrılmaz
        raise RuntimeError("Olay çözümlemesi bağ yazmaz")


def parse(values: Mapping[str, Sequence[str]]) -> Event:
    """Olay alanlarını doğrular. Ad, FQDN, seri ve UUID tek değer; IP ve MAC en çok ``MAX_MULTI`` değer."""
    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise EventError("Bilinmeyen alan: " + ", ".join(unknown[:3]))
    attrs: dict[str, Any] = {}
    lookup: dict[str, list[str]] = {}
    for name, attr in FIELDS.items():
        raw = [str(v).strip() for v in values.get(name, ()) if str(v or "").strip()]
        if not raw:
            continue
        if any(len(v) > MAX_LENGTH for v in raw):
            raise EventError(f"{name} alanı en çok {MAX_LENGTH} karakter olabilir.")
        if name in MULTI:
            if len(raw) > MAX_MULTI:
                raise EventError(f"{name} alanına en çok {MAX_MULTI} değer verilir.")
            attrs[attr] = raw[0]
            if len(raw) > 1:
                lookup[MULTI[name]] = raw[1:]
        elif len(raw) > 1:
            raise EventError(f"{name} alanına tek değer verilir.")
        else:
            attrs[attr] = raw[0]
    if not attrs:
        raise EventError("Olaydan en az bir kimlik bilgisi verin: ad, FQDN, IP, seri, UUID ya da MAC.")
    keys = extract_keys(SourceRecord(SOURCE, "-", "", attributes=attrs, lookup=lookup))
    if keys.is_empty and not keys.ips:
        raise EventError("Verilen değerlerden kimlik anahtarı çıkmadı (anlamsız ad, geçersiz seri, UUID, MAC ya da "
                         "kimlik için kullanılmayan IP).")
    return Event(attrs, lookup, keys)


def plan(hits: Iterable[Hit], hierarchy: ClassHierarchy, class_hint: str | None = None,
         customer: str | None = None, customer_given: bool = False) -> list[tuple[str, str, str | None]]:
    """Çözümleyicinin çalışacağı (aile, sınıf ipucu, müşteri kapsamı) üçlüleri.

    Aile: sınıf verildiyse onun ailesi, yoksa olayın anahtarlarının bulunduğu aileler (sözlükteki aile sırasıyla).
    Sınıf ipucu: verilen sınıf; yoksa ailedeki adayların ortak sınıfı (tanımlama kuralı onun), farklıysa aile kökü
    (kardeş sınıflar arasında sahte "sınıf çelişkisi" doğmasın). Kapsam: verilen müşteri (``None`` sağlayıcı), yoksa
    adayların müşterileri."""
    hits = list(hits)
    if class_hint:
        fam = hierarchy.family(class_hint) or class_hint
        families = {fam: class_hint}
    else:
        order = {f: i for i, f in enumerate(hierarchy.families)}
        families = {}
        for fam in sorted({h.family for h in hits}, key=lambda f: (order.get(f, len(order)), f)):
            classes = {h.class_name for h in hits if h.family == fam}
            families[fam] = next(iter(classes)) if len(classes) == 1 else fam
    if customer_given:
        scopes: list[str | None] = [customer]
    else:
        found = {h.customer for h in hits}
        scopes = sorted(found, key=lambda c: (c is not None, c or "")) or [None]
    return [(fam, cls, scope) for fam, cls in families.items() for scope in scopes]


def run(resolver: IdentityResolver, event: Event, attempts: Iterable[tuple[str, str, str | None]]) -> list[Attempt]:
    """Çözümleyiciyi her (aile, sınıf, kapsam) için çalıştırır. Yazma yok: bağ deposu boş, dizine eklenmez."""
    out: list[Attempt] = []
    for fam, cls, scope in attempts:
        res = resolver.resolve(event.record(cls, scope), event.keys)
        shared: frozenset[str] = frozenset()
        if res.outcome in (Outcome.RULE_MATCH, Outcome.SCORE_MATCH) and res.ci_sys_id:
            theirs = resolver.index.profile(res.ci_sys_id).keys.by_type()
            shared = frozenset(t for t, vals in event.keys.by_type().items() if vals & theirs.get(t, frozenset()))
        out.append(Attempt(fam, cls, scope, res, shared))
    return out


def _confidence(shared: frozenset[str]) -> str:
    return "high" if shared & STRONG or any(t.startswith("attr:") for t in shared) else "medium"


def _on(shared: Iterable[str]) -> list[str]:
    return sorted({KEY_TR.get(t, t.removeprefix("attr:")) for t in shared})


def decide(attempts: Sequence[Attempt], states: Mapping[str, str], ip_hits: Iterable[str] = (),
           hits: Iterable[Hit] = ()) -> dict[str, Any]:
    """Denemelerden tek karar. ``states``: CI → ``in_use`` | ``reserved`` | ``retired``; ``ip_hits``: olayın IP'sini
    (doğrudan ya da ağ adaptöründe) taşıyan canlı CI'lar (kapsam içinde); ``hits``: kimlik dizini bulguları (olaydaki
    adın başka bir CI'a ait olduğunu söylemek için)."""
    hits = list(hits)
    matches = [a for a in attempts if a.resolution.outcome in (Outcome.RULE_MATCH, Outcome.SCORE_MATCH)]
    if matches:
        primary_family = matches[0].family
        in_family = {a.resolution.ci_sys_id for a in matches if a.family == primary_family}
        if len(in_family) > 1:
            # Aynı ailede farklı müşterilerin CI'ları: hangisi olduğu müşteri kapsamı olmadan bilinemez
            ids = sorted(str(c) for c in in_family)
            return _result("ambiguous", candidates=ids,
                           reasons=["Aynı kimlik farklı müşterilerin CI'larında var; müşteri kapsamını (customer) "
                                    "verin."])
        best = matches[0]
        ci = str(best.resolution.ci_sys_id)
        related = sorted({str(a.resolution.ci_sys_id) for a in matches if a.family != primary_family} - {ci})
        reasons = [_how(best)]
        others = sorted({h.ci_sys_id for h in hits if h.family == primary_family and h.ci_sys_id != ci
                         and h.key_types & {"name", "fqdn"} and states.get(h.ci_sys_id) != "retired"})
        if others and not best.shared & {"name", "fqdn"}:
            reasons.append("Dikkat: olaydaki ad başka bir CI'a ait; seri, UUID ve MAC addan önce gelir (tanımlama "
                           "kuralı). İzleme kaydındaki ad yanlış olabilir.")
        if states.get(ci) == "retired":
            reasons.append("CI emekli: olay emekliye ayrılmış bir CI'dan geliyor; CI'ın durumu ya da izleme kaydı "
                           "yanlış olabilir.")
        return _result("matched", ci=ci, confidence=_confidence(best.shared), on=_on(best.shared), related=related,
                       reasons=reasons, name_elsewhere=others[:MAX_CANDIDATES] if others else None)
    reviews = [a for a in attempts if a.resolution.outcome == Outcome.REVIEW]
    if reviews:
        ranked: dict[str, float] = {}
        notes: list[str] = []
        for a in reviews:
            res = a.resolution
            for ci, p in res.candidates or ((res.ci_sys_id, 0.0),):
                if ci:
                    ranked[ci] = max(ranked.get(ci, 0.0), p)
            notes.extend(r for r in res.reasons if r not in notes)
        live = [c for c in ranked if states.get(c) != "retired"]
        # Kural birden çok CI'a uydu (çelişki ya da skor belirsizliği değil) ve yalnız biri canlı: eski makinenin adını
        # ya da IP'sini taşıyan yeni makine. Emekli CI'lar elenir; çelişki ve skor belirsizliği seçilmez.
        multi_rule = all(a.resolution.ci_sys_id is None and a.resolution.rule for a in reviews)
        if multi_rule and len(live) == 1 and len(ranked) > 1:
            shared = frozenset(t for a in reviews for t in _rule_types(a.resolution.rule))
            return _result("matched", ci=live[0], confidence=_confidence(shared), on=_on(shared),
                           reasons=["Kimlik birden çok CI'da var; emekli CI'lar dışında tek CI kaldı (eski makinenin "
                                    "kimliği yeni makinede)."])
        ordered = sorted(ranked, key=lambda c: (states.get(c) == "retired", -ranked[c], c))[:MAX_CANDIDATES]
        return _result("ambiguous", candidates=ordered,
                       reasons=notes[:3] or ["Olay birden çok CI'a uyuyor; CI seçilmedi."])
    ips = sorted(set(ip_hits))
    if len(ips) == 1:
        return _result("probable", ci=ips[0], confidence="low", on=["IP"],
                       reasons=["Yalnız IP ile bulundu: IP değişebilir ve yeniden kullanılabilir; doğrulayın."])
    if ips:
        return _result("ambiguous", candidates=ips[:MAX_CANDIDATES],
                       reasons=[f"IP {len(ips)} canlı CI'da var; CI seçilmedi."])
    return _result("not_found", reasons=["Evren'in bildiği CI'larda bu olaya uyan kayıt yok."])


def _rule_types(label: str | None) -> list[str]:
    """Kural etiketinden (``öncelik 300: name``, ``öncelik 400: tablo.mac_address+name``) anahtar türleri."""
    attrs = str(label or "").split(": ", 1)[-1].rsplit(".", 1)[-1].split("+")
    return [t for a in attrs if (t := ATTRIBUTE_KEY_TYPES.get(a))]


def _how(a: Attempt) -> str:
    res = a.resolution
    on = ", ".join(_on(a.shared)) or "kimlik"
    if res.outcome == Outcome.RULE_MATCH:
        return f"Tanımlama kuralıyla bulundu ({on})."
    prob = f" (olasılık {res.probability:.2f})" if res.probability is not None else ""
    return f"Kimlik skoruyla bulundu{prob}; ortak: {on}."


def _result(status: str, *, ci: str | None = None, confidence: str | None = None, on: list[str] | None = None,
            related: list[str] | None = None, candidates: list[str] | None = None,
            reasons: list[str] | None = None, name_elsewhere: list[str] | None = None) -> dict[str, Any]:
    return {"status": status, "ci": ci, "confidence": confidence, "matched_on": on or [], "related": related or [],
            "candidates": candidates or [], "name_elsewhere": name_elsewhere or [], "reasons": reasons or []}
