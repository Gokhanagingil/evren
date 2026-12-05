"""Ad ve IP çakışma denetimi (A1.8, F2-14, ADR-0064). Saf mantık, G/Ç yok.

Self-service talep formu ve Evren'in CI oluşturma formu, yeni bir sunucu için önerilen adı ve IP'yi Evren'in
bildikleriyle karşılaştırır. Karşılaştırma kimlik motorunun normalleştirmesiyle yapılır (``identity.extract_keys``,
kimlik dizini ``ingest.identity_key``): ``ANK_WEB_01``, ``ank-web-01`` ve ``CORP\\ank-web-01`` aynı addır;
``ank-web-01.corp.local`` hem tam ad (FQDN) hem kısa ad olarak aranır. ServiceNow'daki ``name=`` sorgusunun
kaçırdıklarını da bulur: biçim farkı, emekli CI ve kaynağın gördüğü ama CMDB'de henüz kayıt olmayan makine.

Durumlar (öncelik sırasıyla; bir değerin durumu bulunan en yüksek durumdur):

* ``in_use`` — etkin bir CI bu adı veya IP'yi taşıyor;
* ``reserved`` — yalnız sipariş edilmiş ya da kurulum bekleyen CI (onaylı başka bir talep) taşıyor;
* ``seen`` — CMDB'de kayıt yok ama bir kaynak görüyor (eşleştirme kuyruğunda bekleyen kaynak kaydı);
* ``retired`` — yalnız emekli CI'lar taşıyor: yeniden kullanılabilir, ama yeni makine kimlik çözümlemesinde
  eşleştirme kuyruğuna düşebilir;
* ``free`` — Evren'in bildiği kayıtlarda yok.

Sezdirme yok: çağıranın okuyamadığı CI'ın adı, sınıfı ve kimliği yanıtta yer almaz; yalnız durumu belirler ve
``hidden`` sayısına girer. IP için ``free``, adresin ağda boş olduğunu göstermez: Evren IP adres yönetimi değildir.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .identity.keys import extract_keys
from .identity.model import SourceRecord
from .normalize import normalize_hostname, normalize_ip

__all__ = [
    "MAX_PER_KIND",
    "STATUS_TR",
    "Hit",
    "NameCheckError",
    "Probe",
    "Sighting",
    "ci_state",
    "evaluate",
    "lookup_keys",
    "parse",
    "sighting_matches",
    "sighting_patterns",
]

MAX_PER_KIND = 5
MAX_LENGTH = 255
STATUS_ORDER = ("in_use", "reserved", "seen", "retired", "free")
STATUS_TR = {"in_use": "Kullanımda", "reserved": "Ayrılmış", "seen": "Kaynakta görülüyor", "retired": "Emekli CI'da",
             "free": "Boş"}
MATCH_TR = {"fqdn": "tam ad", "name": "kısa ad", "ip": "IP"}
#: ServiceNow kurulum durumu (install_status): 2 sipariş edildi, 4 kurulum bekliyor → ayrılmış; 7 emekli
RESERVED_STATES = (2, 4)
RETIRED_STATE = 7


class NameCheckError(ValueError):
    """Girdi geçersiz (ileti Türkçe; değer yansıtılmaz, sırası söylenir)."""


@dataclass(frozen=True)
class Probe:
    """Denetlenecek tek değer: ``kind`` ad veya IP; ``keys`` kimlik dizinindeki anahtar türü → değer."""

    index: int
    kind: str                         # "name" | "ip"
    normalized: str
    keys: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Hit:
    """Kimlik dizininde bulunan CI. ``readable`` değilse ayrıntısı yanıta girmez."""

    probe: int
    match: str                        # "fqdn" | "name" | "ip"
    sys_id: str
    class_name: str
    name: str | None
    state: str                        # "in_use" | "reserved" | "retired"
    readable: bool


@dataclass(frozen=True)
class Sighting:
    """CMDB'de kaydı olmayan kaynak gözlemi (eşleştirme kuyruğunda): yalnız rolün adı gösterilir."""

    probe: int
    match: str
    role_label: str


def parse(names: Sequence[str], ips: Sequence[str]) -> list[Probe]:
    """Ad ve IP girdilerini doğrular, kimlik anahtarına çevirir. En az bir, tür başına en çok ``MAX_PER_KIND`` değer."""
    if not names and not ips:
        raise NameCheckError("Denetlenecek en az bir ad veya IP verin.")
    if len(names) > MAX_PER_KIND or len(ips) > MAX_PER_KIND:
        raise NameCheckError(f"Tek istekte en çok {MAX_PER_KIND} ad ve {MAX_PER_KIND} IP denetlenir.")
    probes: list[Probe] = []
    for i, raw in enumerate(names, 1):
        text = str(raw or "").strip()
        host = normalize_hostname(text) if 0 < len(text) <= MAX_LENGTH else None
        if host is None or not host.usable:
            raise NameCheckError(f"{i}. ad geçerli bir sunucu adı değil (IP, boş veya anlamsız ad olamaz).")
        keys = {"name": host.short}
        if host.fqdn:
            keys["fqdn"] = host.fqdn
        probes.append(Probe(len(probes), "name", host.fqdn or host.short, keys))  # type: ignore[arg-type]
    for i, raw in enumerate(ips, 1):
        ip = normalize_ip(str(raw or "").strip()[:64])
        if ip is None:
            raise NameCheckError(f"{i}. IP geçerli değil ya da kimlik için kullanılmayan bir adres "
                                 "(geri döngü, yerel bağlantı, çok noktaya yayın).")
        probes.append(Probe(len(probes), "ip", ip.value, {"ip": ip.value}))
    return probes


def lookup_keys(probes: Iterable[Probe]) -> tuple[list[str], list[str]]:
    """Kimlik dizini sorgusu için (anahtar türleri, değerler) — ``unnest`` ile eşlenir."""
    pairs = sorted({(t, v) for p in probes for t, v in p.keys.items()})
    return [t for t, _ in pairs], [v for _, v in pairs]


def ci_state(install_status: Any, life_cycle_stage: Any) -> str:
    try:
        status = int(install_status) if install_status not in (None, "") else None
    except (TypeError, ValueError):
        status = None
    if status == RETIRED_STATE or str(life_cycle_stage or "") == "End of Life":
        return "retired"
    if status in RESERVED_STATES:
        return "reserved"
    return "in_use"


def sighting_patterns(probes: Iterable[Probe]) -> tuple[list[str], list[str]]:
    """Kuyruktaki kaynak kayıtlarını ön süzmek için LIKE kalıpları (kısa ad; ayraç tek karakter joker) ve IP'ler.
    Kalıp bir üst kümedir: veritabanı tarafı kaynak adını ``master_key.FOLD_FROM/FOLD_TO`` ile katlar (Türkçe ve aksanlı
    harfler; ör. "ŞUBE-01" → "sube-01"). Kesin karar ``sighting_matches`` ile kimlik motorunun normalleştirmesiyle verilir."""
    patterns = sorted({"%" + p.keys["name"].replace("-", "_") + "%" for p in probes if p.kind == "name"})
    ips = sorted({p.keys["ip"] for p in probes if p.kind == "ip"})
    return patterns, ips


def sighting_matches(probe: Probe, attributes: Mapping[str, Any], lookup: Mapping[str, Any] | None = None) -> str | None:
    """Kaynak kaydının öznitelikleri bu değeri taşıyor mu? Taşıyorsa eşleşme türü (tam ad önce)."""
    keys = extract_keys(SourceRecord("_", "_", "", attributes=dict(attributes),
                                     lookup={k: v for k, v in (lookup or {}).items() if isinstance(v, list)}))
    if probe.kind == "ip":
        return "ip" if probe.keys["ip"] in keys.ips else None
    if "fqdn" in probe.keys and probe.keys["fqdn"] in keys.fqdns:
        return "fqdn"
    return "name" if probe.keys["name"] in keys.names else None


def _sentence(probe: Probe, status: str, hits: list[Hit], hidden: int, roles: list[str]) -> str:
    what = "Bu IP" if probe.kind == "ip" else "Bu ad"
    short_only = probe.kind == "name" and "fqdn" in probe.keys and hits and all(h.match == "name" for h in hits)
    tail = " Kısa ad aynı, tam ad farklı." if short_only else ""
    if hidden:
        tail += f" {hidden} kaydı görme yetkiniz yok; ayrıntısı gösterilmez."
    if status == "in_use":
        n = sum(1 for h in hits if h.state == "in_use")
        return f"{what} Evren'de kullanımda ({n} CI).{tail}"
    if status == "reserved":
        return f"{what} onaylı başka bir talep için ayrılmış: CI sipariş edildi veya kurulum bekliyor.{tail}"
    if status == "seen":
        who = ", ".join(roles) or "bir kaynak"
        return (f"{what} CMDB'de kayıtlı değil ama {who} görüyor; kayıt eşleştirme kuyruğunda bekliyor. "
                "Önce kuyruktaki kaydın karara bağlanması gerekir.")
    if status == "retired":
        return (f"{what} yalnız emekli CI'larda kullanılmış. Yeniden kullanılabilir; yeni makine kimlik "
                f"çözümlemesinde eşleştirme kuyruğuna düşebilir.{tail}")
    if probe.kind == "ip":
        return ("Bu IP Evren'in bildiği kayıtlarda kullanılmıyor. Evren IP adres yönetimi değildir: adresin ağda boş "
                "olduğunu göstermez.")
    return "Bu ad Evren'in bildiği kayıtlarda kullanılmıyor."


def evaluate(probes: Sequence[Probe], hits: Iterable[Hit], sightings: Iterable[Sighting],
             class_label: Any = None) -> list[dict[str, Any]]:
    """Değer başına sonuç: durum, Türkçe cümle, okunabilen eşleşmeler (ayrıntılı) ve görülemeyenlerin sayısı."""
    label = class_label or (lambda c: c)
    by_probe: dict[int, list[Hit]] = {p.index: [] for p in probes}
    for h in hits:
        if h.probe in by_probe and all(x.sys_id != h.sys_id for x in by_probe[h.probe]):
            by_probe[h.probe].append(h)
    seen: dict[int, list[str]] = {p.index: [] for p in probes}
    for s in sightings:
        if s.probe in seen and s.role_label not in seen[s.probe]:
            seen[s.probe].append(s.role_label)
    out = []
    for p in probes:
        found = by_probe[p.index]
        states = {h.state for h in found} | ({"seen"} if seen[p.index] else set())
        status = next((s for s in STATUS_ORDER if s in states), "free")
        visible = sorted((h for h in found if h.readable), key=lambda h: (STATUS_ORDER.index(h.state),
                                                                       (h.name or "").casefold(), h.sys_id))
        hidden = sum(1 for h in found if not h.readable)
        out.append({
            "kind": p.kind, "value": p.normalized, "status": status, "status_tr": STATUS_TR[status],
            "conflict": status in ("in_use", "reserved", "seen"),
            "text": _sentence(p, status, found, hidden, sorted(seen[p.index])),
            "matches": [{"sys_id": h.sys_id, "name": h.name or "(adsız)", "class": h.class_name,
                         "class_label": label(h.class_name), "state": h.state, "state_tr": STATUS_TR[h.state],
                         "match": h.match, "match_tr": MATCH_TR[h.match]} for h in visible],
            "hidden": hidden, "seen_by": sorted(seen[p.index]),
        })
    return out
