"""Maruziyet yönetimi (A1.6, F2-12, ADR-0062): zafiyet × CI kritikliği × etkilediği iş hizmeti. Saf mantık, G/Ç yok.

Kısıtlı veri kuralı (ADR-0023) tasarımı belirler: uç nokta güvenliği kaynağının duruşu (maruziyet düzeyi, risk
puanı, kritik ve yüksek zafiyet sayısı) yalnızca ``cmdb.ci_security_posture``'da durur. Bu modülden çıkan her şey o
tablodan türetilir ve **saklanmaz**:

* **Kademe** (``band``): duruştan tek bir maruziyet kademesi (kritik, yüksek, orta, düşük, yok; veri yoksa bilinmiyor).
  Veritabanında aynı hesap ``cmdb.ci_exposure_band`` görünümündedir (göç 0061); görev çalışanı tabloyu değil yalnızca
  bu görünümü okur (sayı ve düzey görmez). İki hesabın aynı olduğu testle denetlenir.
* **Öncelik**: kademe kuralın önemi gibi P1.4 matrisine girer (taşıdığı hizmetin iş kritikliği × önem); yeni bir
  matris yoktur.
* **Görev**: ``task_band`` ve üstündeki CI'ın sahibine genel metinli görev ("Güvenlik bakımı gerekiyor"). Görevde,
  bildirimde, ServiceNow kanalında ve öncelik gerekçesinde düzey, puan, sayı veya CVE geçmez; ayrıntı güvenlik ekibinde
  ve uç nokta güvenliği konsolundadır. Kademe düşünce görev kendiliğinden kapanır.
* **Karar yalnız sağlıklı veriyle**: duruş kaynağı rolünün son çalışması sağlıklı değilse (devre kesici ``OK`` değil
  veya tamamlanmadı) ya da gözlem ``max_age_days``'ten eskiyse görev açılmaz ve kapanmaz (kural 4'ün eşi).

Politika ``metadata/exposure.yaml``'dadır; ürün adı içermez (kural 8).
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["BANDS", "BAND_TR", "SEVERITY_OF_BAND", "ExposurePolicy", "at_least", "band", "redact_priority",
           "validate_exposure"]

BANDS = ("critical", "high", "medium", "low", "none")          # yüksekten düşüğe
BAND_TR = {"critical": "Kritik", "high": "Yüksek", "medium": "Orta", "low": "Düşük", "none": "Yok", None: "Bilinmiyor"}
SEVERITY_OF_BAND = {"critical": "critical", "high": "high", "medium": "medium", "low": "low"}  # P1.4 aciliyeti
_TASK_BANDS = ("critical", "high", "medium")
_KEYS = {"version", "posture_role", "task_band", "max_age_days", "due_days", "task_title", "task_instructions",
         "max_tasks_per_cycle", "channel"}


def band(exposure_level: str | None, risk_score: str | None, critical: int | None, high: int | None) -> str | None:
    """Duruştan maruziyet kademesi. Hiç veri yoksa ``None`` (bilinmiyor; "yok" değildir).

    * kritik: kritik zafiyet var **ve** maruziyet ya da risk yüksek
    * yüksek: maruziyet ya da risk yüksek, ya da kritik zafiyet var
    * orta: maruziyet ya da risk orta, ya da yüksek zafiyet var
    * düşük: maruziyet düşük ya da risk düşük/bilgi
    * yok: geri kalan (bilinen ve temiz)

    Veritabanındaki ``cmdb.ci_exposure_band`` görünümü aynı sırayla hesaplar (göç 0061)."""
    if exposure_level is None and risk_score is None and critical is None and high is None:
        return None
    c, h = critical or 0, high or 0
    elevated = exposure_level == "High" or risk_score == "High"
    if c > 0 and elevated:
        return "critical"
    if elevated or c > 0:
        return "high"
    if exposure_level == "Medium" or risk_score == "Medium" or h > 0:
        return "medium"
    if exposure_level == "Low" or risk_score in ("Low", "Informational"):
        return "low"
    return "none"


def at_least(value: str | None, threshold: str) -> bool:
    """``value`` kademesi ``threshold`` ve üstü mü? Bilinmeyen kademe hiçbir eşiği geçmez."""
    return value in BANDS and BANDS.index(value) <= BANDS.index(threshold)


def redact_priority(prio: dict[str, Any]) -> dict[str, Any]:
    """Öncelik gerekçesinden kademeyi ele veren aciliyet ve önem metnini çıkarır: görev metni kısıtlı bilgi taşımaz.
    Kalan: öncelik, etki (hizmet kritikliği), belirleyen hizmet, süre."""
    out = {k: v for k, v in prio.items() if k not in ("urgency", "urgency_tr")}
    text = str(prio.get("text") or "")
    out["text"] = (text.split("; kuralın önemi")[0].rstrip(".") + "; güvenlik ekibinin bildirimi.") if text else text
    return out


@dataclass(frozen=True)
class ExposurePolicy:
    posture_role: str = "EndpointSecurity"
    task_band: str = "high"
    max_age_days: int = 7
    due_days: Mapping[str, int] = field(default_factory=lambda: {"critical": 7, "high": 14, "medium": 30})
    task_title: str = "Güvenlik bakımı gerekiyor"
    task_instructions: str = ""
    max_tasks_per_cycle: int = 200
    channel: str | None = None   # boşsa varsayılan görev kanalı; ör. yalnız Evren içinde tutmak için "evren"
    enabled: bool = True

    @classmethod
    def from_document(cls, doc: Mapping[str, Any] | None) -> ExposurePolicy:
        """Doğrulanmış belgeden; belge yoksa maruziyet görevleri kapalıdır (kademe ve liste yine hesaplanır)."""
        if not doc:
            return cls(enabled=False)
        return cls(posture_role=str(doc["posture_role"]), task_band=str(doc["task_band"]),
                   max_age_days=int(doc["max_age_days"]), due_days={str(k): int(v) for k, v in doc["due_days"].items()},
                   task_title=str(doc["task_title"]), task_instructions=str(doc.get("task_instructions") or ""),
                   max_tasks_per_cycle=int(doc.get("max_tasks_per_cycle", 200)),
                   channel=str(doc["channel"]) if doc.get("channel") else None)

    def due_for(self, value: str) -> int:
        return int(self.due_days.get(value, max(self.due_days.values(), default=30)))


def validate_exposure(doc: Mapping[str, Any] | None, *, roles: Mapping[str, Any], products: Iterable[str],
                      posture_roles: Callable[[str], bool]) -> list[str]:
    """``metadata/exposure.yaml`` doğrulaması. Dosya isteğe bağlıdır (yoksa görevler kapalı)."""
    if not doc:
        return []
    errs: list[str] = []
    unknown = set(doc) - _KEYS
    if unknown:
        errs.append(f"exposure.yaml: bilinmeyen anahtar {sorted(unknown)}")
    if doc.get("version") != 1:
        errs.append("exposure.yaml: version 1 olmalı")
    role = doc.get("posture_role")
    if role not in roles:
        errs.append(f"exposure.yaml: posture_role bir kaynak rolü olmalı ({role!r})")
    elif not posture_roles(role):
        errs.append(f"exposure.yaml: {role} duruş kaynağı rolü değil (posture_source)")
    if doc.get("task_band") not in _TASK_BANDS:
        errs.append(f"exposure.yaml: task_band {list(_TASK_BANDS)} olmalı")
    age = doc.get("max_age_days")
    if not isinstance(age, int) or not 1 <= age <= 90:
        errs.append("exposure.yaml: max_age_days 1–90 gün olmalı")
    due = doc.get("due_days")
    if not isinstance(due, Mapping) or not due:
        errs.append("exposure.yaml: due_days kademe → gün eşlemesi olmalı")
    else:
        for k, v in due.items():
            if k not in _TASK_BANDS or not isinstance(v, int) or not 1 <= v <= 180:
                errs.append(f"exposure.yaml: due_days.{k} geçersiz (kademe {list(_TASK_BANDS)}, 1–180 gün)")
        tb = doc.get("task_band")
        if tb in _TASK_BANDS and any(b not in due for b in _TASK_BANDS[:_TASK_BANDS.index(tb) + 1]):
            errs.append("exposure.yaml: due_days görev açılan her kademe için süre vermeli")
    title = doc.get("task_title")
    if not isinstance(title, str) or not 3 <= len(title) <= 120:
        errs.append("exposure.yaml: task_title 3–120 karakter olmalı")
    instr = doc.get("task_instructions", "")
    if not isinstance(instr, str) or len(instr) > 4000:
        errs.append("exposure.yaml: task_instructions en çok 4000 karakter")
    limit = doc.get("max_tasks_per_cycle", 200)
    if not isinstance(limit, int) or not 1 <= limit <= 5000:
        errs.append("exposure.yaml: max_tasks_per_cycle 1–5000 olmalı")
    channel = doc.get("channel")
    if channel is not None and (not isinstance(channel, str) or not channel.replace("_", "").replace("-", "").isalnum()
                                or len(channel) > 60):
        errs.append("exposure.yaml: channel bir görev kanalı adı olmalı (harf, rakam, - ve _)")
    text = f"{title} {instr}".casefold()
    for word in products:
        if word and word.casefold() in text:
            errs.append(f"exposure.yaml: görev metni ürün adı içeremez ({word}; kural 8)")
    # Görev metni kısıtlı bilgi taşımaz: düzey, puan, sayı veya CVE ipucu yazılmaz
    for leak in ("cve-", "zafiyet sayısı", "risk puanı", "maruziyet düzeyi"):
        if leak in text:
            errs.append(f"exposure.yaml: görev metni kısıtlı bilgi ipucu içeremez ({leak!r}; ADR-0023)")
    return errs
