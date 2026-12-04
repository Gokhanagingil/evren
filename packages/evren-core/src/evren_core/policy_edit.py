"""Kurum politikalarının panelden değiştirilmesi (Z1.3, F3-10, ADR-0067): değişiklik setinde ``set_policy`` işlemi.

Politika belgeleri (``metadata/<politika>.yaml``) bölüm bölüm değişir: işlem bir bölümün yeni değerini (``value``) ya
da kaldırılmasını (``remove: true``, varsayılana dönüş) taşır. Değer politikanın kendi doğrulayıcısından geçer; set yine
taslak → onay → yayın akışındadır, hazırlayan onaylayamaz. Tersi (geri alma) bölümün önceki değeridir.

Panelden düzenlenebilen politikalar ``POLICIES`` kataloğundadır: değişiklik riski (Z1.3) ve öncelik, maruziyet, güven,
yedeklilik, sahiplik onayı, saklama, uyarı (Z1.3b). Her politika için ``form`` panelin düzenleyebildiği alanları tanımlar
(tür, sınır, seçenek, Türkçe ad); arayüz bu tanımdan tek tip pencere üretir. Kurumun karar verdiği değerler açılır
(süreler, eşikler); yapısal alanlar (sınıf eşlemesi, hukuki gerekçe metni) dosyada kalır. Değer yine politikanın kendi
doğrulayıcısından geçer (metadata bağlamıyla: sınıf ağacı, alanlar, roller, ürün adları).
"""
from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .ai_governance import DEPLOYMENTS as AI_DEPLOYMENTS
from .ai_governance import SENSITIVITY_TR as AI_SENSITIVITY
from .ai_governance import USES as AI_USES
from .change_risk import LEVEL_TR, validate_change_risk
from .cost import CURRENCIES, EXPECTED_CANDIDATES
from .licensing import METRICS as LIC_METRICS
from .retention import CATALOG as RETENTION_CATALOG
from .sla import DAY_PRESETS as SLA_DAYS
from .sla import KIND_TR as SLA_KINDS

__all__ = ["MAX_VALUE_BYTES", "POLICIES", "PolicySpec", "apply_policy", "policy_inverse", "policy_summary",
           "section_diff", "section_items", "section_text", "validate_policy_payload"]

#: Bir bölüm değerinin en büyük JSON boyutu (dondurma takvimi 50 dönem ≈ 8 KB)
MAX_VALUE_BYTES = 32_000
_TYPE_TR = {"standard": "standart", "normal": "normal", "emergency": "acil"}


@dataclass(frozen=True)
class PolicySpec:
    attribute: str                       # Metadata alanı (ve dosya adı: metadata/<attribute>.yaml)
    label: str
    effect: str                          # nerede etkili olur (panelde ve etki provasında)
    sections: Mapping[str, str]          # bölüm → Türkçe ad
    validate: Callable[[Mapping[str, Any], Any], list[str]]   # (belge, metadata) → hatalar
    form: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)   # bölüm → panel alan tanımı


def _products(md: Any) -> list[str]:
    from .metadata import _product_words  # döngüsel içe aktarmayı önler
    return sorted(_product_words(md))


def _v_priority(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .priority import validate_priority
    return validate_priority(doc, hierarchy=md.hierarchy, fields_of=md.fields_of, products=_products(md))


def _v_exposure(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .exposure import validate_exposure
    reg = md.sources
    return validate_exposure(doc, roles=reg.roles, products=_products(md),
                             posture_roles=lambda name: reg.roles[name].posture_source)


def _v_trust(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .trust import validate_trust
    return validate_trust(doc, fields={f["name"] for c in md.classes for f in c.get("fields") or []})


def _v_redundancy(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .scenario import validate_redundancy
    return validate_redundancy(doc, hierarchy=md.hierarchy)


def _v_attestation(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .attestation import validate_attestation
    from .metadata import _choice_values_of
    return validate_attestation(doc, hierarchy=md.hierarchy, fields_of=md.fields_of,
                                choice_values=_choice_values_of(md), products=_products(md))


def _v_retention(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .retention import validate_retention
    return validate_retention(doc)


def _v_normalization(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .metadata import _lifecycle_os_ids
    from .normalization import validate_normalization
    return validate_normalization(doc, lifecycle_ids=_lifecycle_os_ids(md))


def _v_lifecycle(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .lifecycle import validate_lifecycle
    return validate_lifecycle(doc, hierarchy=md.hierarchy, fields_of=md.fields_of)


def _v_cost(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .cost import validate_cost
    return validate_cost(doc, hierarchy=md.hierarchy)


def _v_ai(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .ai_governance import validate_ai_governance
    return validate_ai_governance(doc)


def _v_licensing(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .licensing import validate_licensing
    return validate_licensing(doc, hierarchy=md.hierarchy)


def _v_trend(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .trend import validate_trend
    return validate_trend(doc)


def _v_sla(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .sla import validate_sla
    return validate_sla(doc, md.tasks)


def _v_alerts(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .ops import validate_alerts
    return validate_alerts(doc, products=_products(md))


def _v_observation(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .observation import validate_observation
    return validate_observation(doc, roles=[x["name"] for x in md.source_roles])


_OBS_KIND = [("field", "Alan adında geçen"), ("type", "Nesne türü"), ("role", "Kaynak rolü")]


def _v_admission(doc: Mapping[str, Any], md: Any) -> list[str]:
    from .admission import validate_admission
    return validate_admission(doc, hierarchy=md.hierarchy, fields_of=md.fields_of,
                              roles=[x["name"] for x in md.source_roles], products=_products(md))


def _int(label: str, lo: int, hi: int, unit: str = "", *path: str) -> dict[str, Any]:
    return {"path": list(path), "label": label, "type": "int", "min": lo, "max": hi, "unit": unit}


def _choice(label: str, options: list[tuple[Any, str]], *path: str) -> dict[str, Any]:
    return {"path": list(path), "label": label, "type": "choice", "options": [[v, t] for v, t in options]}


def _text(label: str, lo: int, hi: int, *path: str, multiline: bool = False) -> dict[str, Any]:
    return {"path": list(path), "label": label, "type": "text", "min": lo, "max": hi, "multiline": multiline}


def _date(label: str, *path: str) -> dict[str, Any]:
    return {"path": list(path), "label": label, "type": "date"}


_IMPACT = [(1, "1 · Yüksek"), (2, "2 · Orta"), (3, "3 · Düşük")]
_PRIO = [(n, f"Öncelik {n}") for n in range(1, 6)]
_BANDS = [("critical", "Kritik"), ("high", "Yüksek"), ("medium", "Orta")]
_SEV = [("critical", "Kritik"), ("warning", "Uyarı"), ("info", "Bilgi")]
_KIND = [("os", "İşletim sistemi"), ("software", "Yazılım"), ("hardware", "Donanım modeli")]

_AI_STATE = [("enabled", "Açık"), ("pilot", "Pilot"), ("disabled", "Kapalı")]
_AI_SENS = list(AI_SENSITIVITY.items())
_AI_REQ = [(True, "Zorunlu"), (False, "İsteğe bağlı")]
_AI_LEVEL = [("low", "Düşük"), ("medium", "Orta"), ("high", "Yüksek")]
_AI_13 = [(1, "1 · Düşük"), (2, "2 · Orta"), (3, "3 · Yüksek")]
_AI_ASSESS = [_date("Değerlendirme tarihi", "assessed_on"), _date("Gözden geçirme tarihi", "next_review"),
              _text("Etkilenenler", 5, 1000, "affected", multiline=True),
              _text("Olası zararlar", 10, 1000, "harms", multiline=True),
              _choice("Olasılık (önlemlerden önce)", _AI_13, "likelihood"),
              _choice("Şiddet (önlemlerden önce)", _AI_13, "severity"),
              _text("Alınan önlemler", 0, 1000, "mitigations", multiline=True),
              _choice("Kalan olasılık", _AI_13, "residual_likelihood"),
              _choice("Kalan şiddet", _AI_13, "residual_severity"),
              _text("Not", 0, 200, "source") | {"optional": True, "always": True}]
_AI_MODEL = [_text("Bildirilen model adının başı", 3, 60, "match"),
             _choice("Dağıtım yeri", list(AI_DEPLOYMENTS.items()), "deployment"),
             _choice("İşleyebileceği en hassas veri", _AI_SENS, "max_sensitivity"),
             _text("GRC tedarikçi kodu", 0, 40, "supplier") | {"optional": True, "always": True},
             _text("Not", 0, 200, "source") | {"optional": True, "always": True}]

# Normalleştirme (C1.4): işletim sistemi satırının yaşam sonu bağı, yürürlükteki katalogdan (API ``_resolve_form``)
_OS_TYPE = [("server", "Sunucu"), ("client", "İstemci"), ("hypervisor", "Sanallaştırma")]
_LIFE_OS = {"path": ["lifecycle"], "label": "Destek bitişi (yaşam sonu kataloğundaki ürün)", "type": "lifecycle_os",
            "optional": True, "always": True}

# İş süresi tanımı: takvim ve kayıt türü seçenekleri yürürlükteki belgeden çözülür (API ``_resolve_form``)
_SLA_SCHEDULE = {"path": ["schedule"], "label": "Takvim", "type": "sla_schedule"}
_SLA_DEF = [_int("Süre (takvimde geçen)", 5, 129_600, "dk", "duration_minutes"), _SLA_SCHEDULE,
            _choice("Öncelik (boş: her öncelik)", _PRIO, "priority") | {"optional": True, "always": True}]

# CMDB'ye alma (V1, ADR-0103): kaynak rolü seçimi yürürlükteki rollerden (API ``_resolve_form``)
_ADM_ACTION = [("exclude", "Alınmaz"), ("wait", "Görülmeye devam ederse alınır")]
_ADM_OPS = [("equals", "eşittir"), ("starts_with", "ile başlar"), ("contains", "içerir"), ("empty", "boştur"),
            ("not_empty", "doludur")]
_ADM_ON = [(True, "Açık"), (False, "Kapalı")]
_ADM_EDIT = [_choice("Durum", _ADM_ON, "enabled"), _choice("Eylem", _ADM_ACTION, "action"),
             _int("Bekleme (yalnız 'görülmeye devam ederse')", 1, 720, "saat", "wait_hours")
             | {"optional": True, "always": True},
             _text("Neden (alınmayanlar listesinde görünür)", 5, 300, "reason", multiline=True)]

POLICIES: dict[str, PolicySpec] = {
    "change_risk": PolicySpec(
        "change_risk", "Değişiklik politikası",
        "Değişikliklerin risk düzeyi, dondurma takvimi ve risk düzeyine göre gereken onay (Değişiklikler sekmesi).",
        {"freeze": "Dondurma takvimi", "approval": "Onay kuralları", "base": "Temel düzey (etki → düzey)",
         "unknown": "Etki bilinmiyorsa düzey", "no_window": "Planlı pencere yoksa en az düzey",
         "type_shift": "Değişiklik türünün etkisi", "collision": "Çakışan değişiklik", "history": "Yakın geçmiş",
         "stale_days": "Bayat CI verisi (gün)"},
        lambda doc, md: validate_change_risk(doc)),
    "priority": PolicySpec(
        "priority", "Görev önceliği",
        "Kalite, kapsam ve maruziyet görevlerinin önceliği ve en uzun süresi; açık görevlerin önceliği bir sonraki "
        "değerlendirmede güncellenir.",
        {"due_days": "Önceliğe göre en uzun süre", "impact": "İş kritikliği → etki", "urgency": "Kural önemi → aciliyet",
         "unknown_impact": "Kritiklik bilinmiyorsa etki", "matrix": "Etki × aciliyet → öncelik",
         "max_depth": "Hizmet aramasında en çok adım"},
        _v_priority,
        {"due_days": {"kind": "fields", "fields": [_int(f"Öncelik {n}", 1, 365, "gün", str(n)) for n in range(1, 6)]},
         "urgency": {"kind": "fields", "fields": [_choice(t, _IMPACT, k) for k, t in
                                                   (("critical", "Kritik kural"), ("high", "Yüksek önemli kural"),
                                                    ("medium", "Orta önemli kural"), ("low", "Düşük önemli kural"))]},
         "unknown_impact": {"kind": "scalar", "field": _choice("Kritiklik bilinmiyorsa etki", _IMPACT)},
         "matrix": {"kind": "fields", "fields": [_choice(f"Etki {i} × aciliyet {u}", _PRIO, str(i), str(u))
                                                 for i in (1, 2, 3) for u in (1, 2, 3)]},
         "max_depth": {"kind": "scalar", "field": _int("Hizmet aramasında en çok adım", 1, 10, "adım")}}),
    "exposure": PolicySpec(
        "exposure", "Maruziyet",
        "Uç nokta güvenliği verisinden açılan \"Güvenlik bakımı gerekiyor\" görevleri: hangi kademede açılır, süresi, "
        "metni.",
        {"task_band": "Görev açılan kademe", "max_age_days": "Gözlemin en çok yaşı", "due_days": "Kademeye göre süre",
         "task_title": "Görev başlığı", "task_instructions": "Görev açıklaması",
         "max_tasks_per_cycle": "Bir turda en çok görev"},
        _v_exposure,
        {"task_band": {"kind": "scalar", "field": _choice("Bu kademe ve üstünde görev açılır", _BANDS)},
         "max_age_days": {"kind": "scalar", "field": _int("Gözlem bundan eskiyse karar verilmez", 1, 90, "gün")},
         "due_days": {"kind": "fields", "fields": [_int(t, 1, 365, "gün", k) for k, t in _BANDS]},
         "task_title": {"kind": "scalar", "field": _text("Görev başlığı", 5, 80)},
         "task_instructions": {"kind": "scalar", "field": _text("Görev açıklaması", 20, 600, multiline=True)},
         "max_tasks_per_cycle": {"kind": "scalar", "field": _int("Bir turda en çok görev", 1, 5000, "görev")}}),
    "trust": PolicySpec(
        "trust", "Öznitelik güveni",
        "CI ayrıntısında her değerin güven düzeyi ve Table API'nin \"yalnız doğrulanmış veri\" süzgeci (okuma anında).",
        {"default_fresh_days": "Değer tazeliği", "manual_fresh_days": "Elle girilen değerin geçerliliği",
         "corroboration": "Doğrulanmış için gereken başka kaynak"},
        _v_trust,
        {"default_fresh_days": {"kind": "scalar", "field": _int("Tazeleme kuralı olmayan rollerde tazelik", 1, 730, "gün")},
         "manual_fresh_days": {"kind": "scalar", "field": _int("Elle girilen değer şu süreden sonra yeniden doğrulanır",
                                                               30, 1825, "gün")},
         "corroboration": {"kind": "scalar", "field": _int("Aynı değeri bildiren başka bağımsız kaynak", 1, 5, "kaynak")}}),
    "redundancy": PolicySpec(
        "redundancy", "Yedeklilik",
        "\"Ya şöyle olursa?\" senaryosu ve tek hata noktaları: hangi grup kaç üyeyle çalışır, hesap sınırları.",
        {"groups": "Yedekli gruplar", "max_scenario_cis": "Senaryoda en çok CI", "max_depth": "En çok ilişki adımı",
         "stale_days": "Bayat veri eşiği"},
        _v_redundancy,
        {"groups": {"kind": "rows", "key": "class", "fields": [_int("En az çalışan üye", 1, 100, "üye", "min_up")]},
         "max_scenario_cis": {"kind": "scalar", "field": _int("Senaryoda en çok CI", 1, 20000, "CI")},
         "max_depth": {"kind": "scalar", "field": _int("En çok ilişki adımı", 1, 20, "adım")},
         "stale_days": {"kind": "scalar", "field": _int("Bu süredir görülmeyen CI güvenilirliği düşürür", 1, 730, "gün")}}),
    "attestation": PolicySpec(
        "attestation", "Sahiplik onayı",
        "CI sahiplerinden dönemsel onay: hangi CI'lar ne sıklıkla onaylanır, ne zaman hatırlatılır (görev ve kampanya).",
        {"reminder_days": "Hatırlatma", "policies": "Onay dönemleri"},
        _v_attestation,
        {"reminder_days": {"kind": "scalar", "field": _int("Süre dolmadan şu kadar gün önce hatırlat", 1, 180, "gün")},
         "policies": {"kind": "rows", "key": "name", "label": "label_tr",
                      "fields": [_int("Onay dönemi", 30, 1095, "gün", "period_days")]}}),
    "retention": PolicySpec(
        "retention", "Saklama",
        "Değişim geçmişinin çevrimiçi tutulma ve arşiv süreleri; kısaltmak eski dönemlerin daha erken arşivlenip "
        "kaldırılması demektir (geri alınamaz).",
        {"tables": "Tablo başına süreler", "partitions": "Bölüm hazırlığı"},
        _v_retention,
        {"tables": {"kind": "rows", "key": "table", "row_labels": {k: v.label for k, v in RETENTION_CATALOG.items()},
                    "fields": [_int("Çevrimiçi", 13, 120, "ay", "online_months") | {"optional": True},
                               _int("Çevrimiçi", 7, 365, "gün", "online_days") | {"optional": True},
                               _int("Arşiv", 1, 30, "yıl", "archive_years") | {"optional": True}]},
         "partitions": {"kind": "fields", "fields": [_int("Bölümler şu kadar ay önceden açılır", 1, 24, "ay",
                                                         "months_ahead")]}}),
    "lifecycle": PolicySpec(
        "lifecycle", "Yaşam sonu kataloğu",
        "Desteği biten veya bitmek üzere olan işletim sistemi, yazılım ve donanım modelleri: Yaşam sonu sekmesi, kalite "
        "kuralı ve sahibine görev. Kurum ek destek sözleşmesi aldıysa geçerli bitiş buraya girilir.",
        {"warn_months": "Uyarı süresi", "products": "Ürünler"},
        _v_lifecycle,
        {"warn_months": {"kind": "scalar", "field": _int("Destek bitişine bu kadar ay kala uyar", 1, 60, "ay")},
         # Ürün başına düzenleme (per_row); yeni ürün eklenebilir, ürün kaldırılabilir. Eşleme metni ve sürüm öneki
         # yalnız eklerken girilir; değiştirmek için ürün kaldırılıp yeniden eklenir (kimlik değişmez kalır).
         "products": {"kind": "rows", "key": "id", "label": "label", "per_row": True, "removable": True,
                      "fields": [_date("Destek bitişi (üretici)", "support_end"),
                                 _date("Ana destek bitişi", "mainstream_end") | {"optional": True, "always": True},
                                 _date("Kurumun ek sözleşmesiyle bitiş", "extended_until")
                                 | {"optional": True, "always": True},
                                 _text("Bilginin kaynağı", 0, 200, "source") | {"optional": True, "always": True}],
                      "add": {"key_from": "label", "fields": [
                          _text("Ürün adı", 2, 80, "label"),
                          _choice("Tür", _KIND, "kind"),
                          {"path": ["classes", "0"], "label": "Sınıf (yazılımda gerekli)", "type": "class",
                           "root": "cmdb_ci_appl", "optional": True},
                          _text("Aranan metin (işletim sistemi veya model adında)", 2, 80, "match", "0", "contains")
                          | {"optional": True},
                          _text("Sürüm öneki (ör. 13 ya da 8.5)", 1, 20, "match", "0", "version_prefix")
                          | {"optional": True},
                          _date("Destek bitişi (üretici)", "support_end"),
                          _date("Ana destek bitişi", "mainstream_end") | {"optional": True},
                          _text("Bilginin kaynağı", 0, 200, "source") | {"optional": True}]}}}),
    "normalization": PolicySpec(
        "normalization", "Normalleştirme",
        "Kaynakların serbest metinle yazdığı değerlerin kataloğa eşlenmesi: işletim sistemi (İşletim sistemleri sekmesi, "
        "CI ayrıntısı; destek bitişi yaşam sonu kataloğundan) ve üretici adının şirket kaydına çözülmesi (uzlaştırıcı). "
        "Yayınlanınca hemen geçerlidir; yeni takma ad daha önce çözülemeyen üreticilere de uygulanır.",
        {"operating_systems": "İşletim sistemleri", "manufacturers": "Üretici takma adları", "editions": "Sürüm türleri"},
        _v_normalization,
        {"operating_systems": {
            "kind": "rows", "key": "id", "label": "label", "per_row": True, "removable": True,
            "fields": [_text("Yayıncı", 2, 80, "publisher"), _choice("Tür", _OS_TYPE, "type"), _LIFE_OS],
            # Eşleme metni yalnız eklerken girilir (yaşam sonu kataloğundaki gibi); değiştirmek için satır kaldırılıp
            # yeniden eklenir. Adda sürüm yazıyorsa ("Rocky Linux 9.3") aranan metin "rocky linux 9"; ad yalnız aileyse
            # ("Rocky Linux") aranan metin "rocky linux", sürüm öneki "9".
            "add": {"key_from": "label", "fields": [
                _text("Ad (ör. Rocky Linux 9)", 2, 80, "label"),
                _text("Yayıncı (ör. Rocky Enterprise Software Foundation)", 2, 80, "publisher"),
                _text("Aile (ör. Rocky Linux)", 2, 60, "family"),
                _text("Sürüm (boş bırakılırsa satır yalnız aileyi tanır)", 1, 30, "version") | {"optional": True},
                _choice("Tür", _OS_TYPE, "type"),
                _text("Aranan metin (ör. rocky linux 9)", 2, 80, "match", "0", "contains"),
                _text("Sürüm öneki (yalnız adda sürüm yazmıyorsa; ör. 9)", 1, 20, "match", "0", "version_prefix")
                | {"optional": True},
                _LIFE_OS]}},
         "manufacturers": {
             "kind": "rows", "key": "alias", "label": "alias", "per_row": True, "removable": True,
             "fields": [_text("Şirket kaydının adı", 2, 100, "name")],
             "add": {"fields": [_text("Kaynağın yazdığı ad (ör. HPE)", 1, 100, "alias"),
                                _text("Şirket kaydının adı (ör. Hewlett Packard Enterprise)", 2, 100, "name")]}}}),
    "admission": PolicySpec(
        "admission", "CMDB'ye alma",
        "Kaynak kaydının CI olup olmayacağı (uzlaştırıcı, yeni CI açmadan önce): kısa ömürlü kayıtlar bekletilir, kurumun "
        "varlığı olmayanlar alınmaz; nedenleri Kural merkezi → CMDB'ye alınmayanlar'da. Var olan CI'a dokunulmaz; kimlikle "
        "var olan CI'a bağlanan kayıt yine bağlanır. Yayınlanınca bekleyen kayıtlar yeniden değerlendirilir.",
        {"rules": "Kurallar"},
        _v_admission,
        {"rules": {"kind": "rows", "key": "id", "label": "label", "per_row": True, "removable": True,
                   "fields": _ADM_EDIT,
                   # Sınıf, rol ve koşul yalnız eklerken girilir; değiştirmek için kural kaldırılıp yeniden eklenir
                   "add": {"key_from": "label", "fields": [
                       _text("Ad (ör. Kısa ömürlü konteyner)", 3, 80, "label"),
                       {"path": ["class"], "label": "Sınıf (alt sınıfları dahil)", "type": "class", "root": "cmdb_ci"},
                       {"path": ["role"], "label": "Kaynak rolü (boş: her rol)", "type": "source_role",
                        "optional": True},
                       _text("Koşul alanı (ör. name; boş: sınıftaki her kayıt)", 2, 60, "attribute")
                       | {"optional": True},
                       _choice("Koşul", _ADM_OPS, "op") | {"optional": True},
                       _text("Değer (boştur/doludur koşulunda boş)", 1, 120, "value") | {"optional": True},
                       _choice("Eylem", _ADM_ACTION, "action"),
                       _int("Bekleme (yalnız 'görülmeye devam ederse')", 1, 720, "saat", "wait_hours")
                       | {"optional": True},
                       _text("Neden (alınmayanlar listesinde görünür)", 5, 300, "reason", multiline=True),
                       _choice("Durum", _ADM_ON, "enabled")]}}}),
    "observation": PolicySpec(
        "observation", "Kaynak gözlemi",
        "Kaynağın gönderdiği her şeyin (eşlemenin almadığı alanlar dahil) Kaynaklar → Kaynak verisi'nde gösterilmesi: "
        "değerlerin saklama süresi, ek dışlamalar ve alan sapması eşikleri. Sır, kısıtlı güvenlik verisi ve kişisel veri "
        "dışlaması koda gömülüdür; burada yalnız eklenebilir. Saklama süresi bir sonraki temizlikte, sapma eşiği bir "
        "sonraki tam çalışmada geçerli olur.",
        {"enabled": "Durum", "retention_days": "Saklama süresi", "drift": "Alan sapması", "extra_exclude": "Ek dışlamalar"},
        _v_observation,
        {"enabled": {"kind": "scalar", "field": _choice("Kaynak değerleri gözleme yazılsın",
                                                         [(True, "Açık"), (False, "Kapalı (yalnız profil)")])},
         "retention_days": {"kind": "scalar", "field": _int("Son görülmeden sonra saklama", 7, 365, "gün")},
         "drift": {"kind": "fields", "fields": [
             _int("Alan doluluğu bu kadar düşerse bulgu", 5, 100, "yüzde puanı", "drop_points"),
             _int("En az nesne (azı değerlendirilmez)", 1, 100000, "nesne", "min_objects")]},
         "extra_exclude": {"kind": "rows", "key": "value", "label": "value", "per_row": True, "removable": True,
                           "fields": [_text("Neden", 5, 300, "reason", multiline=True)],
                           "add": {"fields": [_choice("Ne dışlansın", _OBS_KIND, "kind"),
                                              _text("Değer (ör. serialkey, Process, monitoring)", 3, 80, "value"),
                                              _text("Neden", 5, 300, "reason", multiline=True)]}}}),
    "cost": PolicySpec(
        "cost", "Maliyet",
        "CI maliyetinin anlamı ve hizmetlere dağıtımı (Maliyet sekmesi): para birimi, dönem ve kapsama oranında "
        "maliyeti beklenen sınıflar.",
        {"currency": "Para birimi", "period": "Maliyetin anlamı", "expected": "Maliyeti beklenen sınıflar"},
        _v_cost,
        {"currency": {"kind": "scalar", "field": _choice("Kurumun para birimi", [(c, c) for c in CURRENCIES])},
         "period": {"kind": "scalar", "field": _choice("Maliyet alanındaki değer", [("monthly", "Aylık işletim maliyeti"),
                                                                                  ("yearly", "Yıllık maliyet")])},
         "expected": {"kind": "fields", "fields": [_choice(label, [(True, "Beklenir"), (False, "Beklenmez")], cls)
                                                   for cls, label in EXPECTED_CANDIDATES.items()]}}),
    "ai_governance": PolicySpec(
        "ai_governance", "Yapay zekâ yönetişimi",
        "Hangi yapay zekâ kullanımının açık olduğu, onaylı modeller ve her kullanımın etki değerlendirmesi. Kapı her "
        "istekte denetlenir: değerlendirmesi olmayan, süresi geçen ya da onaylı olmayan modelden gelen öneri reddedilir "
        "(ISO/IEC 42001).",
        {"uses": "Kullanımlar", "assessments": "Etki değerlendirmeleri", "models": "Onaylı modeller",
         "max_residual": "Kabul edilen en yüksek kalan risk", "decision_days": "Önerinin karara bağlanma süresi"},
        _v_ai,
        {"uses": {"kind": "fields", "fields": [
            f for u, meta in AI_USES.items() if meta["plan"] is None for f in (
                _choice(f"{meta['label']}: durum", _AI_STATE, u, "state"),
                _choice(f"{meta['label']}: modele giden en hassas veri", _AI_SENS, u, "data_sensitivity"),
                _choice(f"{meta['label']}: model bildirilmesi", _AI_REQ, u, "require_model"),
                _text(f"{meta['label']}: GRC'deki yapay zekâ sistemi kodu (ör. YZS-0003; boşsa yerel değerlendirme)",
                      0, 40, u, "grc_system") | {"optional": True})]},
         "assessments": {"kind": "rows", "key": "use", "per_row": True, "removable": True,
                         "row_labels": {u: m["label"] for u, m in AI_USES.items()},
                         "fields": _AI_ASSESS,
                         "add": {"key_from": "use", "fields": [
                             _choice("Kullanım", [(u, m["label"]) for u, m in AI_USES.items() if m["plan"] is None],
                                     "use"), *_AI_ASSESS]}},
         "models": {"kind": "rows", "key": "id", "label": "label", "per_row": True, "removable": True,
                    "fields": _AI_MODEL,
                    "add": {"key_from": "label", "fields": [_text("Model adı", 2, 80, "label"), *_AI_MODEL]}},
         "max_residual": {"kind": "scalar", "field": _choice("Kabul edilen en yüksek kalan risk", _AI_LEVEL)},
         "decision_days": {"kind": "scalar", "field": _int("Öneri bu sürede karara bağlanmalı", 1, 90, "gün")}}),
    "licensing": PolicySpec(
        "licensing", "Lisans kataloğu",
        "Lisanslanan ürünlerin CMDB'de nasıl tanındığı ve kullanımın hangi ölçütle sayıldığı (Lisanslar sekmesi): "
        "kurulum, çekirdek, host ya da host çekirdeği. Ölçüt kurumun sözleşmesine göredir; değişince uyum hemen yeniden "
        "hesaplanır.",
        {"products": "Ürünler", "expiry_warn_days": "Süre uyarısı", "tasks": "Görevler"},
        _v_licensing,
        {"expiry_warn_days": {"kind": "scalar", "field": _int("Hakkın bitişine bu kadar gün kala uyar", 7, 365, "gün")},
         "tasks": {"kind": "fields", "fields": [
             _choice("Aşım ve süresi yaklaşan hak için görev açılsın", [(True, "Açık"), (False, "Kapalı")], "enabled"),
             _text("Görevin atandığı grup (destek grubu adı)", 2, 100, "group") | {"optional": True},
             _int("Görev süresi", 1, 180, "gün", "due_days")]},
         "products": {"kind": "rows", "key": "id", "label": "label", "per_row": True, "removable": True,
                      "fields": [_choice("Ölçüt", list(LIC_METRICS.items()), "metric"),
                                 _text("Yayıncı", 0, 80, "publisher") | {"optional": True, "always": True},
                                 _text("Not", 0, 200, "source") | {"optional": True, "always": True}],
                      "add": {"key_from": "label", "fields": [
                          _text("Ürün adı", 2, 80, "label"),
                          _text("Yayıncı", 0, 80, "publisher") | {"optional": True},
                          _choice("Tür", [("os", "İşletim sistemi"), ("software", "Yazılım")], "kind"),
                          {"path": ["classes", "0"], "label": "Sınıf (yazılımda; ör. MSSQL örneği)", "type": "class",
                           "root": "cmdb_ci_appl", "optional": True},
                          _text("Aranan metin (ör. windows server)", 2, 80, "contains", "0") | {"optional": True},
                          _text("İkinci aranan metin (ör. datacenter)", 2, 80, "contains", "1") | {"optional": True},
                          _choice("Ölçüt", list(LIC_METRICS.items()), "metric")]}}}),
    "trend": PolicySpec(
        "trend", "Eğilim anomalileri",
        "CMDB sağlığında ve kaynak hacminde ani düşüş ya da süregelen kötüleşme: Anomaliler ekranında hangi düşüşte anomali "
        "açılır (görev çalışanı saatlik sağlık ölçümünden sonra sınar).",
        {"health": "Sağlık puanı", "source": "Kaynak hacmi"},
        _v_trend,
        {"health": {"kind": "fields", "fields": [
            _int("Ani düşüş: karşılaştırılan süre", 1, 168, "saat", "window_hours"),
            _int("Ani düşüş eşiği", 1, 50, "puan", "drop_points"),
            _int("Süregelen kötüleşme: gün sayısı", 3, 30, "gün", "sustained_days"),
            _int("Süregelen kötüleşme: toplam düşüş", 1, 50, "puan", "sustained_points")]},
         "source": {"kind": "fields", "fields": [
             _int("Bakılan süre", 7, 180, "gün", "window_days"),
             _int("En az çalışma", 4, 100, "çalışma", "min_runs"),
             _int("Karşılaştırılan ilk ve son çalışma sayısı", 1, 10, "çalışma", "edge_runs"),
             _int("Azalma eşiği", 5, 90, "%", "decline_pct")]}}),
    "sla": PolicySpec(
        "sla", "İş süresi hedefleri",
        "Süreç kayıtlarının yanıt ve çözüm süreleri (SLA): hangi kayıt türünde ve öncelikte, hangi takvimle; uyarı eşiği "
        "ve karar bekleyen onayın hatırlatılması. Yeni tanım yeni bağlanan sürelere uygulanır; işleyen süre bağlandığı "
        "süreyi korur, takvim ve tatil değişikliği hemen hesaba girer.",
        {"definitions": "Tanımlar", "schedules": "Takvimler", "holidays": "Resmî tatiller", "warn_pct": "Uyarı eşiği",
         "approval_reminder_hours": "Onay hatırlatması", "utc_offset": "Saat farkı"},
        _v_sla,
        {"definitions": {"kind": "rows", "key": "id", "label": "label", "per_row": True, "removable": True,
                         "fields": [_text("Ad", 2, 80, "label"), *_SLA_DEF],
                         "add": {"key_from": "label", "fields": [
                             _text("Ad (ör. Olay P2 çözüm)", 2, 80, "label"),
                             {"path": ["table"], "label": "Kayıt türü", "type": "sla_table"},
                             _choice("Tür", list(SLA_KINDS.items()), "kind"), *_SLA_DEF]}},
         "schedules": {"kind": "rows", "key": "id", "label": "label", "per_row": True,
                       "fields": [_choice("Günler", [(v, k) for k, v in SLA_DAYS.items()], "days"),
                                  _text("Başlangıç (SS:DD)", 5, 5, "start"), _text("Bitiş (SS:DD)", 5, 5, "end"),
                                  _choice("Resmî tatillerde", [(True, "Çalışılmaz"), (False, "Çalışılır")],
                                          "holidays")]},
         "holidays": {"kind": "rows", "key": "date", "label": "label", "per_row": True, "removable": True,
                      "fields": [_date("Gün", "date"), _text("Ad", 2, 60, "label")],
                      "add": {"fields": [_date("Gün", "date"), _text("Ad (ör. Ramazan Bayramı 1. gün)", 2, 60, "label")]}},
         "warn_pct": {"kind": "scalar", "field": _int("Sürenin bu kadarı dolunca uyar", 50, 95, "%")},
         "approval_reminder_hours": {"kind": "scalar", "field": _int("Karar bekleyen onayı şu süreden sonra hatırlat",
                                                                     1, 168, "saat")}}),
    "alerts": PolicySpec(
        "alerts", "Platform uyarıları",
        "Platform sağlığı uyarıları: önem, eşik ve koşulun ne kadar sürmesi gerektiği (görev çalışanı her turda "
        "değerlendirir).",
        {"rules": "Uyarı kuralları"},
        _v_alerts,
        {"rules": {"kind": "rows", "key": "id", "label": "title",
                   "fields": [_choice("Önem", _SEV, "severity"),
                              _int("Eşik", 0, 1_000_000, "", "threshold") | {"optional": True},
                              _int("Süre", 0, 1440, "dk", "for_minutes")]}}),
}


def validate_payload_shape(payload: Mapping[str, Any]) -> str | None:
    keys = set(payload)
    if keys - {"value", "remove"} or ("value" in keys) == bool(payload.get("remove")):
        return "içerik ya yeni değer (value) ya da kaldırma (remove: true) olmalı"
    if "value" in keys:
        try:
            size = len(json.dumps(payload["value"], ensure_ascii=False, default=str).encode())
        except (TypeError, ValueError):
            return "değer JSON olarak yazılamıyor"
        if size > MAX_VALUE_BYTES:
            return f"değer en çok {MAX_VALUE_BYTES // 1000} KB olabilir"
    return None


def validate_policy_payload(table: str, element: str | None, payload: Mapping[str, Any]) -> list[str]:
    """Biçim denetimi (politika ve bölüm katalogda mı, içerik biçimi doğru mu). Değerin anlamı ``apply_policy``'de."""
    spec = POLICIES.get(table)
    if spec is None:
        return ["panelden düzenlenebilen bir politika değil"]
    if element not in spec.sections:
        return [f"{spec.label}: böyle bir bölüm yok"]
    shape = validate_payload_shape(payload)
    return [shape] if shape else []


def apply_policy(md: Any, table: str, element: str | None, payload: Mapping[str, Any]) -> None:
    """Bölümü ``md``'de değiştirir (yerinde; ``md`` çağıranın kopyasıdır). Politika belgesi derin kopyalanır:
    girdi metadata'sı paylaşılan sözlüğü değiştirmez. Hata varsa ``ValueError`` (Türkçe iletiler)."""
    errors = validate_policy_payload(table, element, payload)
    if errors:
        raise ValueError(errors)
    spec = POLICIES[table]
    doc = copy.deepcopy(getattr(md, spec.attribute) or {}) or {"version": 1}
    if payload.get("remove"):
        doc.pop(element, None)
    else:
        doc[element] = copy.deepcopy(payload["value"])
    errs = spec.validate(doc, md)
    if errs:
        raise ValueError(errs)
    setattr(md, spec.attribute, doc)


def policy_inverse(md: Any, table: str, element: str | None) -> dict[str, Any]:
    """İşlemden hemen önceki ``md``'ye göre ters içerik: bölümün önceki değeri ya da (yoksa) kaldırma."""
    doc = getattr(md, POLICIES[table].attribute) or {}
    if element in doc:
        return {"value": copy.deepcopy(doc[element])}
    return {"remove": True}


# ------------------------------------------------------------------ bölüm özeti (panel ve etki provası)
def _get(value: Any, path: list[str]) -> Any:
    """Alan yolu; politika belgelerinde anahtar tamsayı olabilir (öncelik 1–5), JSON'da metindir."""
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = next((v for k, v in value.items() if str(k) == key), None)
    return value


def _fmt(f: Mapping[str, Any], v: Any) -> str:
    if v is None:
        return "—"
    if f["type"] == "choice":
        return next((t for val, t in f["options"] if str(val) == str(v)), str(v))
    if f["type"] == "int":
        return f"{v} {f['unit']}".strip()
    if str(f["type"]).startswith("sla_") or f["type"] == "lifecycle_os":
        return str(v)
    if f["type"] == "date":
        text = str(v)
        return f"{text[8:10]}.{text[5:7]}.{text[0:4]}" if len(text) >= 10 and text[4] == "-" else text
    text = " ".join(str(v).split())
    return f"\u201c{text[:57]}…\u201d" if len(text) > 60 else f"\u201c{text}\u201d"


def _row_label(form: Mapping[str, Any], row: Mapping[str, Any], label_of: Callable[[str], str] | None) -> str:
    key = str(row.get(form["key"]))
    if form.get("label") and row.get(form["label"]):
        text = str(row[form["label"]])
        # Uyarı başlıklarındaki yer tutucular ({subject}, {value}) listede anlamsız: değer parantezi atılır
        text = re.sub(r"\s*\([^)]*\{value\}[^)]*\)", "", text).replace("{subject}", "…").replace("{value}", "n")
        return text
    if key in (form.get("row_labels") or {}):
        return str(form["row_labels"][key])
    return label_of(key) if label_of else key


def section_items(policy: str, section: str, value: Any, *,
                  label_of: Callable[[str], str] | None = None) -> list[dict[str, str]]:
    """Bölümün düzenlenebilen değerleri, okunur biçimde: ``[{"key", "label", "text"}]``. Formu olmayan bölüm: boş."""
    spec = POLICIES.get(policy)
    form = spec.form.get(section) if spec else None
    if not form or value is None:
        return []
    if form["kind"] == "scalar":
        return [{"key": section, "label": form["field"]["label"], "text": _fmt(form["field"], value)}]
    if form["kind"] == "fields":
        return [{"key": "/".join(f["path"]), "label": f["label"], "text": _fmt(f, _get(value, f["path"]))}
                for f in form["fields"]]
    out = []
    for row in value if isinstance(value, list) else []:
        if not isinstance(row, Mapping):
            continue
        parts = [f"{f['label']} {_fmt(f, _get(row, f['path']))}" for f in form["fields"]
                 if not f.get("optional") or _get(row, f["path"]) is not None]
        out.append({"key": str(row.get(form["key"])), "label": _row_label(form, row, label_of), "text": " · ".join(parts)})
    return out


def section_text(policy: str, section: str, value: Any, *, label_of: Callable[[str], str] | None = None,
                 limit: int = 4) -> str:
    """Bölüm değerinin tek satırlık özeti (panel ve değişiklik açıklaması)."""
    items = section_items(policy, section, value, label_of=label_of)
    if not items:
        if value is None:
            return "varsayılan"
        text = json.dumps(value, ensure_ascii=False, default=str)
        return text if len(text) <= 120 else text[:117] + "…"
    spec = POLICIES[policy]
    if spec.form[section]["kind"] == "scalar":
        return items[0]["text"]
    shown = "; ".join(f"{i['label']}: {i['text']}" for i in items[:limit])
    return shown + (f" (+{len(items) - limit})" if len(items) > limit else "")


def section_diff(policy: str, section: str, before: Any, after: Any, *,
                 label_of: Callable[[str], str] | None = None) -> list[dict[str, str]]:
    """Değişen değerler: ``[{"label", "before", "after"}]`` (eklenen/kaldırılan satır dahil)."""
    old = {i["key"]: i for i in section_items(policy, section, before, label_of=label_of)}
    new = {i["key"]: i for i in section_items(policy, section, after, label_of=label_of)}
    if not old and not new:
        return [] if before == after else [{"label": POLICIES[policy].sections.get(section, section),
                                            "before": section_text(policy, section, before),
                                            "after": section_text(policy, section, after)}]
    out = []
    for key in [*old, *[k for k in new if k not in old]]:
        a, b = old.get(key), new.get(key)
        if a and b and a["text"] == b["text"]:
            continue
        out.append({"label": (b or a)["label"], "before": a["text"] if a else "yok",  # type: ignore[index]
                    "after": b["text"] if b else "kaldırılır"})
    return out


def _level(v: Any) -> str:
    return LEVEL_TR.get(str(v), str(v))


def policy_summary(table: str, element: str | None, payload: Mapping[str, Any]) -> str:
    """İşlemin Türkçe tek cümlesi (değişiklik seti, dosya yorumu, denetim)."""
    spec = POLICIES.get(table)
    label = spec.label if spec else table
    section = spec.sections.get(element or "", element) if spec else element
    if payload.get("remove"):
        return f"{label}: {section} varsayılana döner"
    v = payload.get("value")
    text: str
    if element == "freeze" and isinstance(v, list):
        names = [str(f.get("name")) for f in v if isinstance(f, Mapping)]
        text = f"{len(names)} dönem" + (f" ({', '.join(names[:4])}{'…' if len(names) > 4 else ''})" if names else "")
    elif element == "approval" and isinstance(v, Mapping):
        parts = []
        for lv in ("high", "medium", "low"):
            r = v.get(lv)
            if isinstance(r, Mapping):
                g = len(r.get("groups") or [])
                parts.append(f"{_level(lv)} {'onay gerekir' if r.get('required') else 'onay gerekmez'}"
                             + (f" ({g} grup)" if g else ""))
        pre = v.get("preapproved_types")
        if isinstance(pre, list):
            parts.append("önceden onaylı: " + (", ".join(_TYPE_TR.get(t, t) for t in pre) or "yok"))
        text = "; ".join(parts)
    elif element in ("unknown", "no_window"):
        text = _level(v)
    elif element == "base" and isinstance(v, Mapping):
        text = ", ".join(f"etki {k} → {_level(x)}" for k, x in sorted(v.items(), key=lambda kv: str(kv[0])))
    elif element == "type_shift" and isinstance(v, Mapping):
        text = ", ".join(f"{_TYPE_TR.get(k, k)} {x:+d}" if isinstance(x, int) else f"{k} {x}" for k, x in v.items())
    elif element == "history" and isinstance(v, Mapping):
        text = f"{v.get('days')} günde {v.get('unauthorized')} yetkisiz değişiklik → {v.get('shift', 1)} düzey yukarı"
    elif element == "collision" and isinstance(v, Mapping):
        text = f"pay {v.get('tolerance_minutes')} dk, {v.get('shift', 1)} düzey yukarı"
    elif table != "change_risk" and spec is not None:
        text = section_text(table, element or "", v)
    else:
        text = str(v)
    return f"{label}: {section} → {text}"
