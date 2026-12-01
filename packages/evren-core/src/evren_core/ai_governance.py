"""Yapay zekâ yönetişimi (Z1.5, F3-05, ADR-0070): kullanım kataloğu, onaylı modeller, etki değerlendirmesi, kapı ve
ISO/IEC 42001 eşlemesi.

Kural 10 (yapay zekâ önerir, insan karar verir) zaten veritabanıyla zorlanıyordu (ADR-0043). Bu modül, bir yapay zekâ
kullanımının **açılmasının** koşullarını tanımlar. Politika ``metadata/ai_governance.yaml``'dadır. Panelden değişiklik
setiyle, dört gözle düzenlenir (ADR-0067). Kapı ``gate`` ile denetlenir:

* **Kullanım:** katalogda olmalı ve açık (``enabled`` ya da ``pilot``) olmalı. Kullanımları kod tanımlar (her biri bir
  Evren yeteneğidir); panel yalnız durumunu, veri hassasiyetini ve model zorunluluğunu değiştirir.
* **Etki değerlendirmesi:** kullanım için olmalı ve gözden geçirme tarihi geçmemiş olmalı. Kalan risk (olasılık ×
  şiddet; önlemlerden sonra) politikanın kabul ettiği en yüksek düzeyi aşmamalı.
* **Model:** bildirilen model onaylı modellerden birine eşleşmeli (normalleştirilmiş önek). Kullanım model istiyorsa
  bildirilmesi zorunludur. Modelin kabul ettiği en yüksek veri hassasiyeti kullanımın verisini karşılamalıdır.

Kapının kararı saklanmaz; her istekte yürürlükteki politikayla verilir. Reddedilen istek denetim izine yazılır.

ISO/IEC 42001 eşlemesi (``ISO42001``): Annex A madde numaraları ve Evren'deki karşılıkları. Başlıklar Evren'in kendi
Türkçe özetidir, standardın metni değildir. Standart lisanslı metindir; kurum metni GRC Platformu'nun standart
kütüphanesine aktarınca maddeler oradaki kontrollere bağlanır. Madde numaraları herkese açık ikincil kaynaklardan
alındı ve kurumun lisanslı kopyasıyla doğrulanmalıdır.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

__all__ = [
    "ISO42001",
    "LEVEL_TR",
    "STATE_TR",
    "USES",
    "AiPolicy",
    "Decision",
    "gate",
    "load_ai_governance",
    "risk_level",
    "validate_ai_governance",
]

STATES = ("enabled", "pilot", "disabled")
STATE_TR = {"enabled": "Açık", "pilot": "Pilot", "disabled": "Kapalı"}
LEVELS = ("low", "medium", "high")
LEVEL_TR = {"low": "Düşük", "medium": "Orta", "high": "Yüksek"}
DEPLOYMENTS = {"on_prem": "Şirket içi", "private_cloud": "Özel bulut", "public_cloud": "Genel bulut"}
SENSITIVITY = ("public", "internal", "confidential", "restricted")
SENSITIVITY_TR = {"public": "Genel", "internal": "Kurum içi", "confidential": "Gizli", "restricted": "Kısıtlı"}
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")
_NORM = re.compile(r"[^a-z0-9]")
MAX_MODELS = 50

#: Evren'in yapay zekâ kullanımları (kod tanımlar; politika durumlarını yönetir). ``kinds``: bu kullanımın ürettiği
#: öneri türleri (ai.proposal.kind); ``mcp``: kurum yapay zekâ asistanının MCP araçlarını kapsar; ``plan``: henüz
#: gelmemiş yeteneğin plan maddesi.
USES: dict[str, dict[str, Any]] = {
    "kurum-asistani": {
        "label": "Kurum yapay zekâ asistanı (MCP ve öneri)",
        "purpose": "Kurumun yapay zekâ uygulaması CMDB'yi kişinin yetkisiyle okur, CI değişikliği ve eşleştirme kararı "
                   "önerir. Öneriyi yetkili bir kişi kabul eder; öneren karar veremez.",
        "kinds": ("ci_update", "match_decision"), "mcp": True, "plan": None},
    "eslesme-aciklama": {
        "label": "Eşleşme açıklama ve öneri asistanı",
        "purpose": "Eşleştirme kuyruğundaki kayıt için ikinci görüş: olgulardan karar önerir ve gerekçesini yazar. "
                   "Yanıt yalnız adaylardan birini seçebilir; öneri kaydı olur, kuyruğa bakan kişi karar verir "
                   "(ADR-0072).",
        "kinds": ("match_decision",), "mcp": False, "plan": None},
    "anomali-aciklama": {
        "label": "Anomali açıklamaları",
        "purpose": "Anomali için görüş: kurallı kök neden ipuçlarından en olasını seçer ve gerekçesini yazar. Yanıt "
                   "yalnız ipuçlarından birini seçebilir ve yanlış alarm öneremez; öneri kaydı olur, Veri sorumlusu "
                   "karar verir (ADR-0073).",
        "kinds": ("anomaly_review",), "mcp": False, "plan": None},
    "dogal-dil-sorgu": {
        "label": "Doğal dille CI sorgulama",
        "purpose": "Kurallı yorumun anlamadığı soruyu yetki süzgeçli CI sorgusu planına çevirir. Yanıt yalnız sözlükteki "
                   "sınıf, alan, değer ve kapsamları kullanabilir; plan çalışmadan kişiye gösterilir (ADR-0074).",
        "kinds": (), "mcp": False, "plan": None},
    "operasyon-yardimcisi": {
        "label": "Operasyon yardımcısı (MCP)",
        "purpose": "Kurum asistanı operasyon sorularını Evren'in kurallı araçlarıyla yanıtlar: ne değişti, değişiklik "
                   "riski, değişiklik planı taslağı, ya şöyle olursa, tek hata noktaları; iş akışı şablonlarıyla. "
                   "Evren'de model çalışmaz; taslaklar kurallıdır, kayıt değişmez. Değişiklik ve eşleştirme önerileri "
                   "kurum asistanının öneri kaydıyla insan onayına gider (ADR-0075).",
        "kinds": (), "mcp": True, "plan": None},
}
_KEYS = {"version", "max_residual", "decision_days", "models", "uses", "assessments"}
_MODEL_KEYS = {"id", "label", "match", "deployment", "max_sensitivity", "supplier", "source"}
_USE_KEYS = {"state", "data_sensitivity", "require_model"}
_ASSESS_KEYS = {"use", "assessed_on", "next_review", "affected", "harms", "likelihood", "severity", "mitigations",
                "residual_likelihood", "residual_severity", "source"}


def norm(text: Any) -> str:
    return _NORM.sub("", str(text or "").lower())


def risk_level(likelihood: int, severity: int) -> str:
    """Olasılık × şiddet (1–3): 1–2 düşük, 3–4 orta, 6–9 yüksek."""
    score = int(likelihood) * int(severity)
    return "low" if score <= 2 else "medium" if score <= 4 else "high"


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    match: str                  # normalleştirilmiş önek
    deployment: str
    max_sensitivity: str
    supplier: str | None

    def accepts(self, reported: Any) -> bool:
        return bool(self.match) and norm(reported).startswith(self.match)


@dataclass(frozen=True)
class Assessment:
    use: str
    assessed_on: date
    next_review: date
    likelihood: int
    severity: int
    residual_likelihood: int
    residual_severity: int
    affected: str
    harms: str
    mitigations: str

    @property
    def inherent(self) -> str:
        return risk_level(self.likelihood, self.severity)

    @property
    def residual(self) -> str:
        return risk_level(self.residual_likelihood, self.residual_severity)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    use: str
    reasons: tuple[str, ...] = ()
    model_id: str | None = None
    codes: tuple[str, ...] = ()

    @property
    def message(self) -> str:
        return " ".join(self.reasons) if self.reasons else "Kullanıma açık."


@dataclass(frozen=True)
class AiPolicy:
    max_residual: str
    decision_days: int
    models: tuple[Model, ...]
    uses: dict[str, dict[str, Any]]           # kullanım → {state, data_sensitivity, require_model}
    assessments: dict[str, Assessment] = field(default_factory=dict)

    def model_for(self, reported: Any) -> Model | None:
        return next((m for m in self.models if m.accepts(reported)), None) if reported else None

    def use_for_kind(self, kind: str) -> str | None:
        return next((u for u, spec in USES.items() if kind in spec["kinds"]), None)


def load_ai_governance(doc: Mapping[str, Any] | None) -> AiPolicy:
    d = dict(doc or {})
    models = tuple(Model(str(m["id"]), str(m.get("label") or m["id"]), norm(m.get("match")),
                         str(m.get("deployment") or "on_prem"), str(m.get("max_sensitivity") or "internal"),
                         m.get("supplier") or None) for m in d.get("models") or [] if isinstance(m, Mapping))
    raw = d.get("uses") or {}
    uses = {u: {"state": str((raw.get(u) or {}).get("state") or "disabled"),
                "data_sensitivity": str((raw.get(u) or {}).get("data_sensitivity") or "internal"),
                "require_model": bool((raw.get(u) or {}).get("require_model", True))} for u in USES}
    assessments: dict[str, Assessment] = {}
    for a in d.get("assessments") or []:
        if not isinstance(a, Mapping):
            continue
        on, nxt = _date(a.get("assessed_on")), _date(a.get("next_review"))
        if a.get("use") in USES and on and nxt:
            assessments[str(a["use"])] = Assessment(
                str(a["use"]), on, nxt, int(a.get("likelihood") or 3), int(a.get("severity") or 3),
                int(a.get("residual_likelihood") or 3), int(a.get("residual_severity") or 3),
                str(a.get("affected") or ""), str(a.get("harms") or ""), str(a.get("mitigations") or ""))
    return AiPolicy(str(d.get("max_residual") or "medium"), int(d.get("decision_days") or 7), models, uses,
                    assessments)


def gate(policy: AiPolicy, use: str, *, model: Any = None, today: date, with_model: bool = True) -> Decision:
    """Kullanım açılabilir mi? ``with_model``: öneri (model bildirilir); MCP okuması için False (model bilinmez)."""
    reasons: list[str] = []
    codes: list[str] = []
    spec = policy.uses.get(use)
    if use not in USES or spec is None:
        return Decision(False, use, ("Bu yapay zekâ kullanımı katalogda yok.",), codes=("kullanim_yok",))
    if spec["state"] == "disabled":
        reasons.append("Kullanım kapalı (Politikalar → Yapay zekâ yönetişimi).")
        codes.append("kullanim_kapali")
    a = policy.assessments.get(use)
    if a is None:
        reasons.append("Etki değerlendirmesi yok.")
        codes.append("degerlendirme_yok")
    else:
        if a.next_review < today:
            reasons.append(f"Etki değerlendirmesinin gözden geçirme tarihi geçti ({a.next_review:%d.%m.%Y}).")
            codes.append("degerlendirme_suresi_doldu")
        if LEVELS.index(a.residual) > LEVELS.index(policy.max_residual):
            reasons.append(f"Kalan risk {LEVEL_TR[a.residual].lower()}; kabul edilen en yüksek düzey "
                           f"{LEVEL_TR[policy.max_residual].lower()}.")
            codes.append("kalan_risk_yuksek")
    model_id = None
    if with_model:
        m = policy.model_for(model)
        if model in (None, ""):
            if spec["require_model"]:
                reasons.append("Model bildirilmedi; bu kullanım hangi modelin önerdiğini zorunlu tutar.")
                codes.append("model_yok")
        elif m is None:
            reasons.append("Bildirilen model onaylı modeller listesinde değil.")
            codes.append("model_onayli_degil")
        else:
            model_id = m.id
            if SENSITIVITY.index(m.max_sensitivity) < SENSITIVITY.index(spec["data_sensitivity"]):
                reasons.append(f"Model {SENSITIVITY_TR[spec['data_sensitivity']].lower()} veriyi işlemeye onaylı değil "
                               f"(en çok {SENSITIVITY_TR[m.max_sensitivity].lower()}).")
                codes.append("veri_hassasiyeti")
    return Decision(not reasons, use, tuple(reasons), model_id, tuple(codes))


def status_of(policy: AiPolicy, use: str, today: date) -> dict[str, Any]:
    """Ekran ve API için kullanımın durumu: açık mı, neden değil, değerlendirme özeti."""
    d = gate(policy, use, today=today, with_model=False)
    spec, a = policy.uses[use], policy.assessments.get(use)
    meta = USES[use]
    return {
        "id": use, "label": meta["label"], "purpose": meta["purpose"], "plan": meta["plan"],
        "kinds": list(meta["kinds"]), "mcp": meta["mcp"], "state": spec["state"], "state_tr": STATE_TR[spec["state"]],
        "data_sensitivity": spec["data_sensitivity"], "data_sensitivity_tr": SENSITIVITY_TR[spec["data_sensitivity"]],
        "require_model": spec["require_model"], "usable": d.allowed, "reasons": list(d.reasons),
        "built": meta["plan"] is None,
        "assessment": None if a is None else {
            "assessed_on": a.assessed_on.isoformat(), "next_review": a.next_review.isoformat(),
            "days_left": (a.next_review - today).days, "inherent": a.inherent, "inherent_tr": LEVEL_TR[a.inherent],
            "residual": a.residual, "residual_tr": LEVEL_TR[a.residual], "affected": a.affected, "harms": a.harms,
            "mitigations": a.mitigations},
    }


def _int13(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 3


def validate_ai_governance(doc: Mapping[str, Any] | None) -> list[str]:
    if not doc:
        return []
    errs: list[str] = []
    extra = set(doc) - _KEYS
    if extra:
        errs.append(f"ai_governance.yaml: bilinmeyen anahtar {sorted(extra)}")
    if doc.get("max_residual", "medium") not in LEVELS:
        errs.append(f"ai_governance.yaml: max_residual {list(LEVELS)} değerlerinden biri olmalı")
    dd = doc.get("decision_days", 7)
    if not isinstance(dd, int) or isinstance(dd, bool) or not 1 <= dd <= 90:
        errs.append("ai_governance.yaml: decision_days 1–90 gün olmalı")
    models = doc.get("models") or []
    if not isinstance(models, list) or len(models) > MAX_MODELS:
        errs.append(f"ai_governance.yaml: models en çok {MAX_MODELS} satırlık liste olmalı")
        models = []
    seen: set[str] = set()
    prefixes: list[tuple[str, str]] = []
    for i, m in enumerate(models):
        at = f"models[{i}]"
        if not isinstance(m, Mapping):
            errs.append(f"{at}: eşleme olmalı")
            continue
        if set(m) - _MODEL_KEYS:
            errs.append(f"{at}: bilinmeyen anahtar {sorted(set(m) - _MODEL_KEYS)}")
        mid = str(m.get("id") or "")
        if not _ID.match(mid):
            errs.append(f"{at}: kimlik küçük harf, rakam ve tireden oluşmalı (2–60)")
        elif mid in seen:
            errs.append(f"{at}: {mid} iki kez tanımlı")
        seen.add(mid)
        label = str(m.get("label") or "")
        if not 2 <= len(label) <= 80:
            errs.append(f"{at}: ad 2–80 karakter olmalı")
        match = norm(m.get("match"))
        if len(match) < 3:
            errs.append(f"{at}: model adının başı (match) en az 3 harf/rakam olmalı")
        else:
            for other_id, other in prefixes:
                if match.startswith(other) or other.startswith(match):
                    errs.append(f"{at}: model adının başı {other_id} ile çakışıyor (biri ötekinin başı)")
            prefixes.append((mid, match))
        if m.get("deployment", "on_prem") not in DEPLOYMENTS:
            errs.append(f"{at}: deployment {sorted(DEPLOYMENTS)} değerlerinden biri olmalı")
        if m.get("max_sensitivity", "internal") not in SENSITIVITY:
            errs.append(f"{at}: max_sensitivity {list(SENSITIVITY)} değerlerinden biri olmalı")
        sup = m.get("supplier")
        if sup not in (None, "") and not re.match(r"^[A-Za-z0-9-]{2,40}$", str(sup)):
            errs.append(f"{at}: supplier GRC Platformu tedarikçi kodu olmalı (ör. TED-0012)")
    uses = doc.get("uses") or {}
    if not isinstance(uses, Mapping):
        errs.append("ai_governance.yaml: uses kullanım → ayar eşlemesi olmalı")
        uses = {}
    for u, spec in uses.items():
        at = f"uses.{u}"
        if u not in USES:
            errs.append(f"{at}: katalogda olmayan kullanım (kullanımları kod tanımlar: {', '.join(USES)})")
            continue
        if not isinstance(spec, Mapping) or set(spec) - _USE_KEYS:
            errs.append(f"{at}: yalnız {sorted(_USE_KEYS)} anahtarları")
            continue
        state = spec.get("state", "disabled")
        if state not in STATES:
            errs.append(f"{at}: state {list(STATES)} değerlerinden biri olmalı")
        if state != "disabled" and USES[u]["plan"]:
            errs.append(f"{at}: bu yetenek henüz yok ({USES[u]['plan']}); açılamaz")
        if spec.get("data_sensitivity", "internal") not in SENSITIVITY:
            errs.append(f"{at}: data_sensitivity {list(SENSITIVITY)} değerlerinden biri olmalı")
        if not isinstance(spec.get("require_model", True), bool):
            errs.append(f"{at}: require_model evet/hayır olmalı")
    assessments = doc.get("assessments") or []
    if not isinstance(assessments, list):
        errs.append("ai_governance.yaml: assessments liste olmalı")
        assessments = []
    done: set[str] = set()
    for i, a in enumerate(assessments):
        at = f"assessments[{i}]"
        if not isinstance(a, Mapping):
            errs.append(f"{at}: eşleme olmalı")
            continue
        if set(a) - _ASSESS_KEYS:
            errs.append(f"{at}: bilinmeyen anahtar {sorted(set(a) - _ASSESS_KEYS)}")
        use = a.get("use")
        if use not in USES:
            errs.append(f"{at}: katalogda olmayan kullanım")
        elif use in done:
            errs.append(f"{at}: {use} için ikinci değerlendirme (kullanım başına bir değerlendirme)")
        done.add(str(use))
        on, nxt = _date(a.get("assessed_on")), _date(a.get("next_review"))
        if on is None or nxt is None:
            errs.append(f"{at}: assessed_on ve next_review YYYY-AA-GG tarihi olmalı")
        elif nxt <= on:
            errs.append(f"{at}: gözden geçirme tarihi değerlendirmeden sonra olmalı")
        elif (nxt - on).days > 731:
            errs.append(f"{at}: değerlendirme en çok iki yılda bir gözden geçirilmeli")
        ints = ("likelihood", "severity", "residual_likelihood", "residual_severity")
        if not all(_int13(a.get(k)) for k in ints):
            errs.append(f"{at}: olasılık ve şiddet 1–3 arası tam sayı olmalı")
        else:
            if a["residual_likelihood"] * a["residual_severity"] > a["likelihood"] * a["severity"]:
                errs.append(f"{at}: kalan risk önlemlerden önceki riskten büyük olamaz")
            if risk_level(a["likelihood"], a["severity"]) != "low" and len(str(a.get("mitigations") or "").strip()) < 20:
                errs.append(f"{at}: risk düşük değilse alınan önlemler yazılmalı (en az 20 karakter)")
        for k, lo in (("affected", 5), ("harms", 10)):
            if not lo <= len(str(a.get(k) or "").strip()) <= 1000:
                errs.append(f"{at}: {k} {lo}–1000 karakter olmalı")
    return errs


# ---------------------------------------------------------------------------------------------- ISO/IEC 42001 eşlemesi
#: Annex A madde numarası → Evren'in kendi özeti (standart metni değil), Evren'deki karşılığı ve kanıtın türü.
#: ``where``: evren (Evren kanıt üretir), grc (GRC Platformu'nda tutulur), kurum (kurumun süreci; Evren kanıt vermez).
ISO42001: tuple[dict[str, str], ...] = (
    {"control": "A.2.2", "area": "Politikalar", "topic": "Yapay zekâ politikası",
     "evren": "Kurumun yapay zekâ politikası Evren'in dışındadır; Evren'deki kullanım kuralları bu politikayı uygular.",
     "evidence": "", "where": "kurum"},
    {"control": "A.3.2", "area": "İç organizasyon", "topic": "Roller ve sorumluluklar",
     "evren": "Öneriyi yapan karar veremez (veritabanı kısıtı); politikayı hazırlayan onaylayamaz; kararı veren rol "
              "öneri türüne göre yetkiyle belirlenir.", "evidence": "roles", "where": "evren"},
    {"control": "A.4.4", "area": "Kaynaklar", "topic": "Araç kaynakları (modeller)",
     "evren": "Onaylı modeller listesi: dağıtım yeri, işleyebileceği en yüksek veri hassasiyeti, tedarikçi.",
     "evidence": "models", "where": "evren"},
    {"control": "A.5.2", "area": "Etki değerlendirmesi", "topic": "Etki değerlendirme süreci",
     "evren": "Her kullanım açılmadan önce değerlendirilir; değerlendirmesi olmayan ya da süresi geçen kullanım kapıdan "
              "geçemez.", "evidence": "assessments", "where": "evren"},
    {"control": "A.5.3", "area": "Etki değerlendirmesi", "topic": "Değerlendirmenin belgelenmesi",
     "evren": "Değerlendirme politika değişiklik setiyle yayımlanır: kim hazırladı, kim onayladı, ne değişti.",
     "evidence": "assessments", "where": "evren"},
    {"control": "A.5.4", "area": "Etki değerlendirmesi", "topic": "Kişilere etkisi",
     "evren": "Değerlendirmede etkilenenler, olası zararlar, olasılık × şiddet ve kalan risk.",
     "evidence": "assessments", "where": "evren"},
    {"control": "A.5.5", "area": "Etki değerlendirmesi", "topic": "Toplumsal etkiler",
     "evren": "Evren'in kullanımları iç operasyon içindir; toplumsal etki değerlendirmesi kurumun yapay zekâ "
              "envanterindedir (GRC Platformu).", "evidence": "", "where": "grc"},
    {"control": "A.6.2.6", "area": "Yaşam döngüsü", "topic": "İşletim ve izleme",
     "evren": "Öneri sayıları, kabul ve ret oranı, süresinde karara bağlanmayan öneriler (YZ-02).",
     "evidence": "proposals", "where": "evren"},
    {"control": "A.6.2.8", "area": "Yaşam döngüsü", "topic": "Olay kayıtları",
     "evren": "Her öneride kullanım, model, istem sürümü, girdi özeti, gerekçe ve karar; reddedilen kapı denetimi "
              "denetim izinde, mühürlü.", "evidence": "proposals", "where": "evren"},
    {"control": "A.7.4", "area": "Veri", "topic": "Veri kalitesi",
     "evren": "Model CMDB'yi kişinin yetkisiyle okur; değerlerin güven düzeyi (ADR-0063) ve kalite kuralları verinin "
              "kalitesini gösterir.", "evidence": "", "where": "evren"},
    {"control": "A.8.2", "area": "İlgili taraflara bilgi", "topic": "Kullanıcıya bilgi",
     "evren": "Öneri ekranı önerinin yapay zekâdan geldiğini, modeli ve gerekçesini gösterir.",
     "evidence": "proposals", "where": "evren"},
    {"control": "A.9.2", "area": "Kullanım", "topic": "Sorumlu kullanım süreçleri",
     "evren": "Kapı: açık kullanım, geçerli değerlendirme, onaylı model; insan kararı zorunlu.",
     "evidence": "uses", "where": "evren"},
    {"control": "A.9.4", "area": "Kullanım", "topic": "Amaçlanan kullanım",
     "evren": "Her kullanımın amacı ve ürettiği öneri türleri katalogdadır; katalog dışı öneri türü reddedilir.",
     "evidence": "uses", "where": "evren"},
    {"control": "A.10.3", "area": "Üçüncü taraflar", "topic": "Tedarikçiler",
     "evren": "Model tedarikçisi GRC Platformu'ndaki tedarikçi koduyla bağlanır; tedarikçi değerlendirmesi orada.",
     "evidence": "models", "where": "grc"},
)


def iso_status(policy: AiPolicy, today: date, items: Iterable[dict[str, str]] = ISO42001) -> list[dict[str, Any]]:
    """Maddenin Evren'deki kanıt durumu: ``ok`` (kanıt var), ``gap`` (eksik), ``external`` (Evren dışında)."""
    open_uses = [u for u, s in policy.uses.items() if s["state"] != "disabled"]
    checks = {
        "assessments": all(gate(policy, u, today=today, with_model=False).allowed for u in open_uses) and bool(open_uses),
        "models": bool(policy.models),
        "uses": bool(open_uses),
        "proposals": True,
        "roles": True,
    }
    out = []
    for it in items:
        if it["where"] != "evren" or not it["evidence"]:
            status = "external" if it["where"] != "evren" else "ok"
        else:
            status = "ok" if checks.get(it["evidence"], False) else "gap"
        out.append({**it, "status": status})
    return out
