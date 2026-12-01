"""Öznitelik güveni (A1.7, F2-13, ADR-0063): golden record'daki her değerin ne kadar güvenilir olduğu. Saf mantık.

Puan değil **düzey ve gerekçe**: 0–100 bir sayı sahte bir kesinlik verir, ağırlıkları tartışmaya açar ve "neden?"
sorusuna cevap vermez. Her değer şu düzeylerden birini, Türkçe gerekçe cümleleriyle alır:

* **Doğrulanmış** (``verified``): yetkili kaynaktan, taze; en az bir başka bağımsız kaynak aynı değeri bildiriyor
  ya da (yönetişim alanında) CI'ın sahibi kaydı onaylamış ve onay geçerli.
* **Tek kaynak** (``single``): yetkili kaynaktan, taze, çelişki yok; ama başka kaynak doğrulamıyor.
* **Zayıf** (``weak``): eski (son doğrulama tazelik sınırının ötesinde), bu alan için kural yok (en son gözlem),
  öncelikli kaynak eski olduğu için sıradaki kaynağın değeri, kaynak kaydı son çalışmada görülmedi veya elle girilen
  değer uzun süredir doğrulanmadı.
* **Çelişkili** (``conflict``): bu alanda yetkili başka bir kaynak taze gözlemde **farklı** bir değer bildiriyor.
* **Bilinmiyor** (``unknown``): uzlaştırma kaydı yok (ör. ilk yüklemeden önceki değer).

Değer karşılaştırması normalleştirilerek yapılır (ad, FQDN, IP, MAC, seri, işletim sistemi ailesi ve sürümü, sayı):
``ANK_DC_02`` ile ``ank-dc-02`` aynı değerdir. Kaynağın son çalışması sağlıksızsa (devre kesici ``OK`` değil veya
tamamlanmadı) değer "doğrulanmış"a çıkmaz ve o kaynak başka değeri doğrulamaz (kural 4'ün eşi).

Düzey **saklanmaz**: kaynak bilgisinden (``ci_reconciliation_state``), kaynak kayıtlarından ve sahiplik onayından
okuma anında türetilir; golden record'a yazılmaz (kural 1). Politika ``metadata/trust.yaml``'dadır.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .normalize import normalize_hostname, normalize_ip, normalize_mac, normalize_serial, os_family

__all__ = ["LEVELS", "LEVEL_TR", "MIN_LEVELS", "RANK", "Assessment", "Observation", "TrustPolicy", "assess", "basis_of",
           "comparable", "meets", "summarize", "validate_trust"]

LEVELS = ("verified", "single", "weak", "conflict", "unknown")
LEVEL_TR = {"verified": "Doğrulanmış", "single": "Tek kaynak", "weak": "Zayıf", "conflict": "Çelişkili",
            "unknown": "Bilinmiyor"}
RANK = {"verified": 3, "single": 2, "weak": 1, "conflict": 0, "unknown": 0}  # "yalnız doğrulanmış" süzgecinin sırası
MIN_LEVELS = ("verified", "single")  # süzgeçte istenebilecek en düşük düzey
_KEYS = {"version", "default_fresh_days", "manual_fresh_days", "corroboration", "attested_fields"}
_NUM = re.compile(r"\d+")
_WORD = re.compile(r"[^0-9a-zçğıöşü]+")


@dataclass(frozen=True)
class TrustPolicy:
    default_fresh_days: int = 30      # tazeleme kuralı olmayan rollerde değerin taze sayıldığı süre
    manual_fresh_days: int = 365      # elle girilen değer bu süreden sonra yeniden doğrulanmalı
    corroboration: int = 1            # "doğrulanmış" için aynı değeri bildiren başka bağımsız kaynak sayısı
    attested_fields: tuple[str, ...] = ("owned_by", "managed_by", "support_group", "assigned_to",
                                        "assignment_group")
    enabled: bool = True

    @classmethod
    def from_document(cls, doc: Mapping[str, Any] | None) -> TrustPolicy:
        if not doc:
            return cls()
        return cls(default_fresh_days=int(doc.get("default_fresh_days", 30)),
                   manual_fresh_days=int(doc.get("manual_fresh_days", 365)),
                   corroboration=int(doc.get("corroboration", 1)),
                   attested_fields=tuple(doc.get("attested_fields") or cls.attested_fields))


@dataclass(frozen=True)
class Observation:
    """Bir kaynağın bu CI için bu öznitelikte bildirdiği değer."""

    data_source: str
    role: str
    value: Any
    last_seen: datetime | None
    status: str = "active"        # kaynak kaydı: active, missing, quarantined, deleted
    healthy: bool = True          # kaynağın son çalışması tamamlandı ve devre kesici OK
    authorized: bool = True       # bu öznitelikte yetkili rolde mi (kural yoksa herkes)


@dataclass
class Assessment:
    level: str
    reasons: list[str]
    agreed: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    age_days: int | None = None

    @property
    def label(self) -> str:
        return LEVEL_TR[self.level]

    def to_json(self) -> dict[str, Any]:
        return {"level": self.level, "label": self.label, "reasons": list(self.reasons), "agreed": list(self.agreed),
                "conflicts": list(self.conflicts), "age_days": self.age_days}


def meets(level: str, minimum: str) -> bool:
    """``level`` istenen en düşük düzeyi karşılıyor mu? Çelişkili ve bilinmeyen hiçbir eşiği karşılamaz."""
    return RANK.get(level, 0) >= RANK[minimum] and level not in ("conflict", "unknown")


def basis_of(winner: Mapping[str, Any]) -> str | None:
    """Kararın türü: ``rule`` (uzlaştırma kuralı), ``refresh`` (veri tazeleme), ``latest`` (kural yok) veya ``None``.
    Uzlaştırıcı A1.7'den beri ``basis`` yazar; eski kayıtlarda gerekçe metninden çıkarılır."""
    b = winner.get("basis")
    if b in ("rule", "refresh", "latest"):
        return str(b)
    reason = str(winner.get("reason") or "")
    if reason.startswith("Veri tazeleme"):
        return "refresh"
    if reason.startswith("Kural yok"):
        return "latest"
    if reason.startswith("Uzlaştırma kuralı"):
        return "rule"
    return None


def comparable(attribute: str, value: Any) -> Any:
    """Karşılaştırma için normalleştirilmiş değer (biçim farkı çelişki sayılmasın)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, list | tuple):
        return tuple(sorted(str(comparable(attribute, v)) for v in value))
    text = str(value).strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text)
    if attribute in ("name", "host_name"):
        h = normalize_hostname(text)
        return h.short if h and h.short else text.casefold()
    if attribute == "fqdn":
        h = normalize_hostname(text)
        return (h.fqdn or h.short) if h else text.casefold()
    if attribute == "ip_address":
        ip = normalize_ip(text)
        return ip.value if ip else text.casefold()
    if attribute == "mac_address":
        mac = normalize_mac(text)
        return mac.value if mac else text.casefold()
    if attribute == "serial_number":
        s = normalize_serial(text)
        return s.value if s else text.casefold()
    if attribute == "os":
        # aile + ilk sürüm numarası (32/64 bit işareti sayılmaz): "Windows Server 2022 (64-bit)" = "WindowsServer2022"
        version = next((n for n in _NUM.findall(text) if n not in ("32", "64")), None)
        return (os_family(text) or _WORD.sub(" ", text.casefold()).strip(), version)
    return _WORD.sub(" ", text.casefold()).strip()


def _age(now: datetime, when: datetime | None) -> int | None:
    return None if when is None else max(0, (now - when).days)


def assess(attribute: str, value: Any, winner: Mapping[str, Any] | None, observations: Sequence[Observation], *,
           now: datetime, policy: TrustPolicy, fresh_days: Callable[[str], int | None],
           attested: bool = False) -> Assessment:
    """Golden record'daki ``value`` değerinin güven düzeyi.

    ``winner``: uzlaştırma kaydı (``ci_reconciliation_state.winners[attr]``); ``observations``: CI'a bağlı, öznitelik
    yazan kaynakların bu alandaki değerleri (gölge kaynak hariç); ``fresh_days(rol)``: rolün tazelik sınırı (tazeleme
    kuralı yoksa ``None`` → politikanın varsayılanı); ``attested``: CI'ın sahiplik onayı geçerli mi."""
    if not winner or not winner.get("source"):
        return Assessment("unknown", ["Uzlaştırma kaydı yok (ilk yüklemeden önceki değer veya türetilmiş alan)."])
    src, role = str(winner["source"]), str(winner.get("role") or "")
    excepted = set(winner.get("excepted") or [])
    own = [o for o in observations if o.data_source == src]
    mine = max(own, key=lambda o: o.last_seen or datetime.min.replace(tzinfo=now.tzinfo)) if own else None
    seen = mine.last_seen if mine and mine.last_seen else _parse(winner.get("observed_at"))
    age = _age(now, seen)
    manual = role == "Manual"
    gov_attested = attested and attribute in policy.attested_fields
    limit = policy.manual_fresh_days if manual else (fresh_days(role) or policy.default_fresh_days)
    target = comparable(attribute, value)

    def fresh(o: Observation) -> bool:
        a = _age(now, o.last_seen)
        return a is not None and a <= (fresh_days(o.role) or policy.default_fresh_days) and o.status == "active"

    others = [o for o in observations if o.data_source != src and o.data_source not in excepted and o.value is not None]
    agreed = sorted({o.data_source for o in others
                     if comparable(attribute, o.value) == target and fresh(o) and o.healthy})
    conflicts = sorted({o.data_source for o in others
                        if comparable(attribute, o.value) != target and o.authorized and fresh(o)})

    weak: list[str] = []
    basis = basis_of(winner)
    if basis == "latest":
        weak.append("Bu alan için uzlaştırma kuralı yok; en son gözlem kullanılıyor.")
    elif basis == "refresh":
        weak.append("Öncelikli kaynağın verisi eski; sıradaki yetkili kaynağın değeri kullanılıyor.")
    if age is not None and age > limit and not (manual and gov_attested):  # onay elle girilen yönetişim alanını yeniler
        weak.append(f"Elle girilen değer {age} gündür doğrulanmadı (sınır {limit} gün)." if manual else
                    f"{src} bu değeri en son {age} gün önce bildirdi (sınır {limit} gün).")
    if mine is not None and mine.status != "active":
        weak.append(f"{src} kaydı son çalışmada görülmedi ({mine.status}).")
    unhealthy = mine is not None and not mine.healthy
    notes = [f"{src} kaynağının son çalışması tamamlanmadı veya sağlıksız; değer yeniden doğrulanamadı."] \
        if unhealthy else []

    if conflicts:
        return Assessment("conflict", [f"Bu alanda yetkili {', '.join(conflicts)} farklı bir değer bildiriyor; "
                                       f"kazanan {src}.", *weak, *notes], agreed, conflicts, age)
    if weak:
        return Assessment("weak", weak + notes, agreed, conflicts, age)
    if (len(agreed) >= policy.corroboration and not unhealthy) or gov_attested:
        reasons = [f"{src} değerini {', '.join(agreed)} de bildiriyor."] if agreed else []
        if gov_attested:
            reasons.append("CI'ın sahibi kaydı onayladı; onay geçerli.")
        return Assessment("verified", reasons + notes, agreed, conflicts, age)
    reasons = [f"Yalnız {src} bildiriyor; başka kaynak doğrulamıyor." if not agreed else
               f"{', '.join(agreed)} aynı değeri bildiriyor ama doğrulama için yetmiyor."]
    return Assessment("single", reasons + notes, agreed, conflicts, age)


def summarize(levels: Iterable[str]) -> dict[str, int]:
    out = {lv: 0 for lv in LEVELS}
    for lv in levels:
        out[lv] = out.get(lv, 0) + 1
    return out


def _parse(text: Any) -> datetime | None:
    if isinstance(text, datetime):
        return text
    if isinstance(text, str) and text:
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    return None


def validate_trust(doc: Mapping[str, Any] | None, *, fields: Iterable[str]) -> list[str]:
    """``metadata/trust.yaml`` doğrulaması. Dosya isteğe bağlıdır (yoksa varsayılanlar)."""
    if not doc:
        return []
    errs: list[str] = []
    unknown = set(doc) - _KEYS
    if unknown:
        errs.append(f"trust.yaml: bilinmeyen anahtar {sorted(unknown)}")
    if doc.get("version") != 1:
        errs.append("trust.yaml: version 1 olmalı")
    for key, lo, hi in (("default_fresh_days", 1, 365), ("manual_fresh_days", 30, 1095), ("corroboration", 1, 5)):
        v = doc.get(key)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi):
            errs.append(f"trust.yaml: {key} {lo}–{hi} arasında tam sayı olmalı")
    known = set(fields)
    attested = doc.get("attested_fields") or []
    if not isinstance(attested, list):
        errs.append("trust.yaml: attested_fields liste olmalı")
    else:
        for f in attested:
            if f not in known:
                errs.append(f"trust.yaml: attested_fields içinde sözlükte olmayan alan ({f})")
    return errs
