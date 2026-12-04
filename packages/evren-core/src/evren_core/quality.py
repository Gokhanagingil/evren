"""Kalite ve uyum kuralları (U8.6, ADR-0037; F1-18, F1-26).

Bir kural, kapsamdaki (sınıf + koşul) CI'lardan hangilerinin **bulgu** olduğunu söyler. Kural türleri sabit bir
katalogdan gelir ve parametreleri burada doğrulanır; kural yönetim panelinden tanımlanır, görev çalışanı değerlendirir.
Bulgu sürerken sorumlusuna tek görev açılır, bulgu kapanınca görev kapanır (``gov.task``, ADR-0035).

Bu modül saftır: SQL'i üretir ama çalıştırmaz. Alan adları yalnızca metadata sözlüğünden çözülür, sınıflar
hiyerarşiden, roller kaynak rolü kaydından; değerler her zaman parametredir.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .change_control import fmt_local
from .governance import campaign_scope, not_retired_sql

__all__ = [
    "CERTIFICATE_CLASS",
    "CHECK_KINDS",
    "CLOSURE_TR",
    "DIMENSION_TR",
    "INTERVALS",
    "NETWORK_CLASSES",
    "PROVISIONING_CHECKS",
    "SEVERITY_TR",
    "TEMPLATES",
    "TRIGGER_TR",
    "RulePlan",
    "closure_evidence",
    "compile_rule",
    "coverage_recovered",
    "describe_details",
    "finalize_coverage",
    "relation_violations",
]

#: Kural türleri: ne denetlenir. ``params`` her türün kendi alanlarıdır.
CHECK_KINDS: dict[str, dict[str, str]] = {
    "no_relation": {
        "label": "İlişkisi olmayan CI",
        "help": "Kapsamdaki CI, seçilen sınıflardan hiçbir CI ile ilişkili değilse bulgu olur. Ör. hiçbir uygulama "
                "veya sunucuyla ilişkisi olmayan veritabanı.",
    },
    "missing_fields": {
        "label": "Boş alan",
        "help": "Seçilen alanlardan biri boşsa bulgu olur. Ör. sahibi veya destek grubu boş üretim CI'ı.",
    },
    "not_seen_by_role": {
        "label": "Bir kaynak rolünce görülmeyen CI",
        "help": "CI bu roldeki hiçbir veri kaynağında yoksa bulgu olur. Ör. izlemede olmayan üretim sunucusu. Roldeki "
                "kaynakların son çalışması sağlıklı değilse kural sonuç vermez (bulgular değişmez).",
    },
    "matches_condition": {
        "label": "Koşula uyan CI",
        "help": "Kapsamdaki CI ek koşula da uyuyorsa bulgu olur. Ör. emekli olduğu hâlde çalışır görünen CI.",
    },
    "coverage_gap": {
        "label": "Kapsam boşluğu (zorunlu roller)",
        "help": "Kapsamdaki CI, zorunlu kaynak rollerinden biri tarafından son günlerde görülmüyorsa bulgu olur; eksik "
                "rollerin hepsi tek bulguda ve tek görevde toplanır, her rol için son görülme yazılır. Gözlemci roller "
                "seçilirse yalnızca son saatlerde çalıştığı görülen CI değerlendirilir (kapatılmış makineye görev "
                "açılmaz). Gölge ve emekli kaynak kapsam saymaz. Rollerden birinin kaynağı sağlıklı değilse kural sonuç "
                "vermez.",
    },
    "provisioning_gap": {
        "label": "Talep ile keşif karşılaştırması",
        "help": "Hazırlama rolündeki talep ile gözlemi karşılaştırır. Dört denetimden biri seçilir: hazırlandı ama "
                "görülmüyor (talep tamamlandı, gözlemci roller CI'ı görmüyor), görülüyor ama talebi yok (belirtilen "
                "tarihten sonra keşfedilen CI'ın talebi yok), istenen boyuttan sapma (gözlenen CPU veya bellek istenenden "
                "farklı) ve talebi kalmayan kurulum bekliyor CI'ı (talep artık bildirilmiyor; ör. onaydan sonra iptal). "
                "Hazırlama veya gözlemci rolün kaynağı sağlıklı değilse kural sonuç vermez.",
    },
    "lifecycle_risk": {
        "label": "Yaşam sonu (desteği biten bileşen)",
        "help": "İşletim sistemi, yazılım sürümü veya donanım modeli yaşam sonu kataloğuna göre desteği bitmiş ya da "
                "bitmek üzereyse bulgu olur; bulgu ürünü ve destek bitişini yazar. Katalog Politikalar → Yaşam sonu "
                "kataloğundadır; kurum ek destek sözleşmesi aldıysa bitiş tarihi orada güncellenir ve bulgu kendiliğinden "
                "kapanır.",
    },
    "network_mismatch": {
        "label": "Ağ ile kullanım amacı uyuşmuyor",
        "help": "CI'ın kullanım amacı (ör. Üretim) ile içinde bulunduğu ağın (VLAN veya IP ağı) kullanım amacı (ör. Test) "
                "seçilen ikiliye uyuyorsa bulgu olur. CI'ın ağı IP adresinin ya da ağ adaptörlerinden birinin adresinin "
                "ağın alt ağında olmasından veya VLAN üyeliği ilişkisinden bulunur; kullanım amacı boş IP ağı, onu "
                "içeren VLAN'ınkini alır. Ağ cihazlarının (switch, router, güvenlik duvarı) adaptörleri sayılmaz: ağlar "
                "arasında yönlendirmek işleridir. Bulgu ağı, numarasını, alt ağını ve nasıl bulunduğunu yazar.",
    },
    "certificate_expiry": {
        "label": "Süresi dolan sertifika",
        "help": "Sertifikanın geçerlilik bitişi geçtiyse ya da seçilen gün içinde geliyorsa bulgu olur. Bulgu kalan "
                "günü ve sertifikayı kullanan sunucu, uygulama ve hizmetleri yazar. Sertifikanın sahibi boşsa görev onu "
                "kullanan CI'ın sahibine açılır.",
    },
    "customer_scope_conflict": {
        "label": "Müşteri kapsamı ile şirket çelişiyor",
        "help": "CI'ı gören bağlayıcı örneği müşteri kapsamı bildiriyorsa (ör. müşteri A'nın vCenter'ı) üç durumda bulgu "
                "olur: CI'ın şirketi kapsamın müşterisinden farklı; kapsamdaki ad müşteri bayraklı tek bir şirkete "
                "çözülmüyor; iki farklı müşterinin kapsamı aynı CI'da (farklı müşterilerin kayıtları tek CI'a bağlanmış). "
                "Değer kendiliğinden değişmez; şirketi, örnek tanımını ya da eşleşmeyi insan düzeltir.",
    },
    "relation_not_allowed": {
        "label": "İzinli olmayan ilişki",
        "help": "CI'ın ebeveyn olduğu bir ilişki izinli ilişki kurallarına uymuyorsa (tip izinsiz veya yön ters) "
                "bulgu olur. Kaynaktan gelen ilişki atılmaz; burada raporlanır.",
    },
}
DIMENSION_TR = {"completeness": "Tamlık", "correctness": "Doğruluk", "compliance": "Uyum", "coverage": "Kapsam"}
SEVERITY_TR = {"low": "Düşük", "medium": "Orta", "high": "Yüksek", "critical": "Kritik"}
#: Değerlendirme sıklığı (saat)
INTERVALS = {1: "Her saat", 6: "Altı saatte bir", 24: "Her gün", 168: "Her hafta"}
MAX_LIST = 20

#: Panelde "şablondan başla" ile sunulan kurallar. Ürün adı içermez; sınıflar ve roller sözlükten.
TEMPLATES: list[dict[str, Any]] = [
    {"id": "iliskisiz-veritabani", "name": "Uygulama veya sunucuyla ilişkisi olmayan veritabanı",
     "description": "Veritabanı hiçbir uygulama, sunucu, iş uygulaması veya hizmetle ilişkili değil: kimin kullandığı "
                    "ve nerede çalıştığı bilinmiyor; etki analizi ve değişiklik değerlendirmesi eksik kalır.",
     "check_kind": "no_relation", "scope_class": "cmdb_ci_db_instance", "scope_query": "",
     "params": {"related_classes": ["cmdb_ci_appl", "cmdb_ci_computer", "cmdb_ci_business_app", "cmdb_ci_service"],
                "exclude_classes": ["cmdb_ci_db_instance"]},
     "dimension": "completeness", "severity": "medium",
     "task_title": "Veritabanının ilişkilerini tamamlayın",
     "task_instructions": "Veritabanını kullanan uygulamayı ve çalıştığı sunucuyu CI sayfasından ilişki olarak "
                          "ekleyin. Veritabanı artık kullanılmıyorsa \"Geçerli değil\" kararıyla nedenini yazın."},
    {"id": "sahipsiz-uretim", "name": "Sahibi veya destek grubu boş üretim CI'ı",
     "description": "Üretimdeki CI'ın sahibi veya destek grubu boş: olayda ve değişiklikte kime gidileceği belli değil.",
     "check_kind": "missing_fields", "scope_class": "cmdb_ci", "scope_query": "used_for=Production",
     "params": {"fields": ["owned_by", "support_group"]},
     "dimension": "compliance", "severity": "high",
     "task_title": "Sahip ve destek grubunu doldurun",
     "task_instructions": "CI'ın sahibini ve destek grubunu CI sayfasından girin."},
    {"id": "izlenmeyen-uretim-sunucusu", "name": "İzlenmeyen üretim sunucusu",
     "description": "Üretim sunucusu izleme rolündeki hiçbir kaynakta yok: arıza fark edilmeyebilir.",
     "check_kind": "not_seen_by_role", "scope_class": "cmdb_ci_server", "scope_query": "used_for=Production",
     "params": {"role": "Monitoring"}, "dimension": "coverage", "severity": "high",
     "task_title": "Sunucuyu izlemeye alın",
     "task_instructions": "Sunucuyu izleme sistemine ekleyin; izlenmesi gerekmiyorsa \"Geçerli değil\" ile nedenini "
                          "yazın."},
    {"id": "korumasiz-sunucu", "name": "Uç nokta koruması olmayan sunucu",
     "description": "Sunucu uç nokta güvenliği rolündeki hiçbir kaynakta yok.",
     "check_kind": "not_seen_by_role", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"role": "EndpointSecurity"}, "dimension": "coverage", "severity": "high",
     "task_title": "Uç nokta korumasını kurun",
     "task_instructions": "Sunucuya uç nokta koruma ajanını kurun veya kapsam dışıysa nedenini yazın."},
    {"id": "kapsam-boslugu-uretim", "name": "Üretimde çalışan ama izlenmeyen veya korumasız sunucu",
     "description": "Sanallaştırma veya keşif son 48 saatte görüyor (sunucu çalışıyor), ama izleme veya uç nokta "
                    "güvenliği rolündeki hiçbir kaynak son 7 günde görmüyor. Eksik rollerin hepsi tek bulguda ve tek "
                    "görevde; giderildiğini sonraki kaynak çalışması doğrular.",
     "check_kind": "coverage_gap", "scope_class": "cmdb_ci_server", "scope_query": "used_for=Production",
     "params": {"roles": ["Monitoring", "EndpointSecurity"], "fresh_days": 7,
                "observed_by": ["Virtualization", "Discovery"], "observed_within_hours": 48},
     "dimension": "coverage", "severity": "high",
     "task_title": "Sunucunun kapsam eksiğini giderin",
     "task_instructions": "Bulgu, hangi rollerin sunucuyu görmediğini ve en son ne zaman gördüğünü yazar. Sunucuyu "
                          "eksik sistemlere ekleyin; giderildiğini sonraki kaynak çalışması doğrular ve görev "
                          "kendiliğinden kapanır. Sunucu kapsam dışıysa \"Geçerli değil\" ile nedenini yazın."},
    {"id": "hazirlandi-gorulmuyor", "name": "Hazırlandı ama keşifte görülmüyor",
     "description": "Self-service talebi tamamlandı, ama sanallaştırma veya keşif son 7 günde makineyi görmüyor: makine "
                    "kurulmadı, başka adla kuruldu ya da keşif kapsamı dışında.",
     "check_kind": "provisioning_gap", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"check": "not_seen", "after_days": 3, "observed_by": ["Virtualization", "Discovery"], "fresh_days": 7},
     "dimension": "coverage", "severity": "medium",
     "task_title": "Hazırlanan sunucunun keşifte görünmesini sağlayın",
     "task_instructions": "Makinenin kurulduğunu ve talepteki adla (FQDN) çalıştığını doğrulayın; keşif kapsamına "
                          "alın. Makine kurulmadıysa \"Geçerli değil\" ile nedenini yazın."},
    {"id": "talebi-olmayan-sunucu", "name": "Görülüyor ama talebi yok",
     "description": "Self-service devreye alındıktan sonra keşfedilen sunucunun talebi yok: talep dışı kurulum, sahibi "
                    "ve maliyet merkezi bilinmiyor olabilir.",
     "check_kind": "provisioning_gap", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"check": "no_request", "since": "2026-12-01", "observed_by": ["Virtualization", "Discovery"],
                "fresh_days": 7},
     "dimension": "compliance", "severity": "medium",
     "task_title": "Sunucunun talebini bağlayın veya sahipliğini doğrulayın",
     "task_instructions": "Sunucu bir talep olmadan kurulmuş görünüyor. Talebi varsa talepteki adı ve FQDN'i "
                          "düzeltin; yoksa sahibini ve maliyet merkezini CI sayfasından girin."},
    {"id": "istenen-boyuttan-sapma", "name": "İstenen boyuttan sapma",
     "description": "Gözlenen CPU veya bellek, talepte istenenden yüzde 10'dan fazla farklı: onaysız kaynak değişikliği "
                    "veya eksik hazırlama.",
     "check_kind": "provisioning_gap", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"check": "size_drift", "tolerance_pct": 10, "observed_by": ["Virtualization", "Discovery"],
                "fresh_days": 7},
     "dimension": "correctness", "severity": "low",
     "task_title": "Sunucu boyutunu talep ile karşılaştırın",
     "task_instructions": "Bulgu istenen ve gözlenen değerleri yazar. Fark onaylı bir değişiklikse \"Geçerli değil\" "
                          "ile değişiklik numarasını yazın; değilse boyutu düzeltin."},
    {"id": "talebi-kalmayan-kurulum", "name": "Talebi kalmayan kurulum bekliyor CI'ı",
     "description": "CI kurulum bekliyor, ama talebi self-service'te artık görünmüyor (onaydan sonra iptal veya "
                    "silinme). CI kendiliğinden emekliye ayrılmaz; karar sizde.",
     "check_kind": "provisioning_gap", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"check": "orphan_pending", "after_days": 1},
     "dimension": "correctness", "severity": "low",
     "task_title": "Kurulmayacak CI'ı emekliye ayırın",
     "task_instructions": "Talep iptal edildiyse CI'ı emekliye ayırın (yaşam döngüsü: Ömür sonu). Talep sürüyorsa "
                          "self-service kaydını kontrol edin."},
    {"id": "yasam-sonu", "name": "Desteği biten veya bitmek üzere olan bileşen",
     "description": "İşletim sistemi, veritabanı veya ara katman sürümünün desteği bitmiş ya da 12 ay içinde bitiyor: "
                    "güvenlik güncellemesi gelmez, olayda üretici destek vermez. Bulgu ürünü ve destek bitişini yazar; "
                    "öncelik CI'ın taşıdığı hizmetin kritikliğinden gelir.",
     "check_kind": "lifecycle_risk", "scope_class": "cmdb_ci", "scope_query": "",
     "params": {"states": ["ended", "ending"]}, "dimension": "compliance", "severity": "high",
     "task_title": "Desteği biten bileşeni yükseltin veya planlayın",
     "task_instructions": "Bulgu ürünü ve destek bitişini yazar. Yükseltmeyi planlayıp değişiklik kaydı açın. Kurum "
                          "ek destek sözleşmesi aldıysa Politika yöneticisi yaşam sonu kataloğuna bitiş tarihini "
                          "girsin; bulgu kendiliğinden kapanır. Bileşen kullanılmıyorsa emekliye ayırın."},
    {"id": "test-aginda-uretim", "name": "Test ağındaki üretim sunucusu",
     "description": "Üretim için kullanılan sunucu test, geliştirme veya kalite güvence ağında (VLAN ya da IP ağı): ağ "
                    "ayrımı bozulur, üretim verisi ve erişimi test ortamına açılır. Ağ, sunucunun ya da ağ adaptörlerinin "
                    "IP adresinin ağın alt ağında olmasından ya da VLAN üyeliği ilişkisinden bulunur.",
     "check_kind": "network_mismatch", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"network_used_for": ["Test", "Development", "QA"], "ci_used_for": ["Production"]},
     "dimension": "compliance", "severity": "high",
     "task_title": "Üretim sunucusunu üretim ağına taşıyın",
     "task_instructions": "Bulgu sunucunun hangi ağda olduğunu ve bunun nasıl bulunduğunu (IP adresi, ağ adaptörü "
                          "ya da VLAN üyeliği) yazar. Sunucuyu ya da ilgili kartını üretim ağına taşıyın. Sunucunun "
                          "ya da ağın kullanım amacı yanlış girildiyse ilgili CI'da düzeltin; bulgu bir sonraki "
                          "değerlendirmede kendiliğinden kapanır."},
    {"id": "uretim-aginda-test", "name": "Üretim ağındaki test sunucusu",
     "description": "Test, geliştirme veya kalite güvence sunucusu üretim ağında: test yazılımı ve geniş erişim hakları "
                    "üretim ağına girer.",
     "check_kind": "network_mismatch", "scope_class": "cmdb_ci_server", "scope_query": "",
     "params": {"network_used_for": ["Production"], "ci_used_for": ["Test", "Development", "QA"]},
     "dimension": "compliance", "severity": "medium",
     "task_title": "Test sunucusunu üretim ağından çıkarın",
     "task_instructions": "Sunucuyu test ağına taşıyın ya da üretim için kullanılıyorsa CI'ın kullanım amacını "
                          "düzeltin."},
    {"id": "sertifika-bitiyor", "name": "Süresi dolan veya 30 gün içinde dolacak sertifika",
     "description": "Sertifikanın süresi doldu ya da 30 gün içinde doluyor: kullanan web sitesi, API veya yük "
                    "dengeleyici bağlantıyı reddeder, hizmet kesilir. Bulgu kalan günü ve sertifikayı kullananları yazar.",
     "check_kind": "certificate_expiry", "scope_class": "cmdb_ci_certificate", "scope_query": "",
     "params": {"days": 30}, "dimension": "compliance", "severity": "high",
     "task_title": "Sertifikayı yenileyin",
     "task_instructions": "Sertifikayı yenileyip bulguda yazan sistemlere kurun. Yeni sertifika keşfedilince (yeni "
                          "parmak izi) yeni bir CI olur; eskisi artık görülmeyince eskime kuralıyla emekliye ayrılır, "
                          "isterseniz hemen elle emekliye ayırın. Sertifikanın sahibi boşsa görev onu kullanan sistemin "
                          "sahibine açılır; sertifikaya sahip girin."},
    {"id": "musteri-kapsami", "name": "Müşteri kapsamı ile şirket çelişiyor",
     "description": "CI'ın şirketi, onu gören bağlayıcı örneğinin müşteri kapsamıyla uyuşmuyor ya da iki müşterinin "
                    "kapsamı aynı CI'da. Müşteri personeli bu CI'ı yanlış görür ya da hiç göremez.",
     "check_kind": "customer_scope_conflict", "scope_class": "cmdb_ci", "scope_query": "", "params": {},
     "dimension": "correctness", "severity": "high",
     "task_title": "CI'ın müşterisini doğrulayın",
     "task_instructions": "Bulguda yazan kapsamla CI'ın şirketini karşılaştırın. Şirket yanlışsa CI'da elle düzeltin. "
                          "Kapsam yanlışsa bağlayıcı örneğinin müşteri adını düzeltin. Kapsam bir şirkete çözülmüyorsa "
                          "şirket kaydında müşteri işaretini ya da adı denetleyin. İki müşterinin kapsamı tek CI'daysa "
                          "kayıtları CI'dan ayırın (Ayır…)."},
    {"id": "izinsiz-iliski", "name": "İzinli olmayan ilişki",
     "description": "CI'ın bir ilişkisi izinli ilişki kurallarına uymuyor (tip izinsiz veya yön ters).",
     "check_kind": "relation_not_allowed", "scope_class": "cmdb_ci", "scope_query": "", "params": {},
     "dimension": "correctness", "severity": "low", "open_task": False,
     "task_title": "İlişkiyi düzeltin", "task_instructions": "İlişkinin tipini veya yönünü düzeltin."},
]


@dataclass(frozen=True)
class RulePlan:
    """Bir kuralın değerlendirme planı (``c`` = cmdb.cmdb_ci).

    ``scope_*``: kapsam koşulu. ``match_*``: kapsam içinde bulgu koşulu. ``detail_sql``: bulgu başına ayrıntı
    (ör. boş alanlar dizisi; yoksa ``None``). ``relation_check``: eşleşen CI'ların ilişkileri ayrıca kurallarla
    denetlenir. ``depends_on_roles``: bu rollerin kaynakları sağlıklı değilse sonuç verilmez.
    """

    scope_sql: str
    scope_params: list[Any]
    match_sql: str
    match_params: list[Any]
    detail_sql: str | None = None
    detail_params: list[Any] = field(default_factory=list)
    relation_check: bool = False
    depends_on_roles: tuple[str, ...] = ()
    summary: str = ""

    @property
    def where(self) -> tuple[str, list[Any]]:
        """Kapsam ve bulgu koşulu birlikte."""
        return f"({self.scope_sql}) AND ({self.match_sql})", [*self.scope_params, *self.match_params]


def _str_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"{name} bir ad listesi olmalı.")
    return [v.strip() for v in value]


def _classes(md: Any, names: Iterable[str]) -> list[str]:
    out: set[str] = set()
    for n in names:
        if n not in md.hierarchy:
            raise ValueError(f"Bilinmeyen sınıf: {n}")
        out |= md.hierarchy.descendants(n) | {n}
    return sorted(out)


def _label(md: Any, name: str) -> str:
    return next((c.get("label_tr") or c.get("label") or name for c in md.classes if c["name"] == name), name)


def _tr_lower(text: str) -> str:
    """Türkçe küçük harf (``İ`` → ``i``, ``I`` → ``ı``); Python'un ``lower()``'ı ``İ``'yi ``i̇`` yapar."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def _tr_capital(text: str) -> str:
    head = {"i": "İ", "ı": "I"}.get(text[:1], text[:1].upper())
    return head + text[1:]


def _join_or(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " veya " + items[-1]


def _empty(expr: str) -> str:
    return f"({expr} IS NULL OR {expr}::text = '')"


def compile_rule(md: Any, scope_class: str, scope_query: str, check_kind: str, params: Mapping[str, Any]) -> RulePlan:
    """Kuralı doğrular ve SQL planına çevirir. Geçersiz kural ``ValueError`` (Türkçe neden)."""
    from .encoded_query import QueryError, compile_sql, parse
    from .metadata import metadata_field_resolver

    if check_kind not in CHECK_KINDS:
        raise ValueError(f"Bilinmeyen kural türü: {check_kind}")
    if not isinstance(params, Mapping):
        raise ValueError("Kural parametreleri bir nesne olmalı.")
    scope_sql, scope_params = campaign_scope(md, scope_class, scope_query)
    allowed = {"no_relation": {"related_classes", "exclude_classes", "rel_types"}, "missing_fields": {"fields"},
               "not_seen_by_role": {"role"}, "matches_condition": {"condition"}, "relation_not_allowed": set(),
               "coverage_gap": {"roles", "fresh_days", "observed_by", "observed_within_hours"},
               "provisioning_gap": {"check", "after_days", "observed_by", "fresh_days", "since", "tolerance_pct"},
               "lifecycle_risk": {"states", "kinds"}, "network_mismatch": {"network_used_for", "ci_used_for"},
               "certificate_expiry": {"days"}, "customer_scope_conflict": set()}
    unknown = set(params) - allowed[check_kind]
    if unknown:
        raise ValueError(f"Bu kural türünde olmayan parametre: {', '.join(sorted(unknown))}")

    if check_kind == "no_relation":
        related = _str_list(params.get("related_classes"), "İlişkili sınıflar")
        exclude = _str_list(params.get("exclude_classes"), "Hariç sınıflar")
        rel_types = _str_list(params.get("rel_types"), "İlişki tipleri")
        known_types = {t["name"] for t in md.relationship_types}
        for t in rel_types:
            if t not in known_types:
                raise ValueError(f"Bilinmeyen ilişki tipi: {t}")
        conds, cparams = ["o.sys_id <> c.sys_id"], []
        if related:
            conds.append("o.sys_class_name = ANY(%s)")
            cparams.append(_classes(md, related))
        if exclude:
            conds.append("NOT (o.sys_class_name = ANY(%s))")
            cparams.append(_classes(md, exclude))
        if rel_types:
            conds.append("r.type IN (SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = ANY(%s))")
            cparams.append(rel_types)
        # Emekli komşuyla ilişki "ilişkisi var" sayılmaz (C1.10): tek uygulaması emekli olan veritabanı bulgu verir
        match = ("NOT EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_ci o "  # noqa: S608 - sabit parçalar
                 "ON o.sys_id = CASE WHEN r.parent = c.sys_id THEN r.child ELSE r.parent END "
                 "WHERE (r.parent = c.sys_id OR r.child = c.sys_id) AND " + not_retired_sql("o") + " AND "
                 + " AND ".join(conds) + ")")
        what = _join_or([_tr_lower(_label(md, n)) for n in related]) if related else "başka bir CI"
        return RulePlan(scope_sql, scope_params, match, cparams,
                        summary=_tr_capital(f"{what} ile ilişkisi yok"))

    if check_kind == "missing_fields":
        names = _str_list(params.get("fields"), "Alanlar")
        if not names:
            raise ValueError("En az bir alan seçin.")
        if len(names) > MAX_LIST:
            raise ValueError(f"En çok {MAX_LIST} alan seçilebilir.")
        resolve = metadata_field_resolver(md, scope_class, "c")
        exprs = []
        for n in names:
            try:
                exprs.append(resolve(n).sql)
            except QueryError as exc:
                raise ValueError(str(exc)) from None
        match = "(" + " OR ".join(_empty(e) for e in exprs) + ")"
        detail = "array_remove(ARRAY[" + ", ".join(f"CASE WHEN {_empty(e)} THEN %s END" for e in exprs) + "], NULL)"
        fields = md.fields_of(scope_class)
        labels = [str(fields.get(n, {}).get("label_tr") or n) for n in names]
        return RulePlan(scope_sql, scope_params, match, [], detail, list(names),
                        summary=f"Boş alan: {', '.join(labels)}")

    if check_kind == "not_seen_by_role":
        role = params.get("role")
        roles = md.sources.roles
        if not isinstance(role, str) or role not in roles:
            raise ValueError(f"Bilinmeyen kaynak rolü: {role}")
        match = ("NOT EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.data_source d ON d.name = l.data_source "
                 "WHERE l.ci_sys_id = c.sys_id AND l.active AND d.role = %s)")
        return RulePlan(scope_sql, scope_params, match, [role], depends_on_roles=(role,),
                        summary=f"{roles[role].label_tr} rolündeki hiçbir kaynakta görülmüyor")

    if check_kind == "coverage_gap":
        return _coverage_plan(md, scope_sql, scope_params, params)

    if check_kind == "provisioning_gap":
        return _provisioning_plan(md, scope_sql, scope_params, params)

    if check_kind == "lifecycle_risk":
        return _lifecycle_plan(md, scope_sql, scope_params, params)

    if check_kind == "network_mismatch":
        return _network_plan(md, scope_sql, scope_params, params)

    if check_kind == "certificate_expiry":
        return _certificate_plan(md, scope_class, scope_sql, scope_params, params)

    if check_kind == "customer_scope_conflict":
        return _customer_scope_plan(scope_sql, scope_params)

    if check_kind == "matches_condition":
        cond = params.get("condition")
        if not isinstance(cond, str) or not cond.strip():
            raise ValueError("Bulgu koşulunu yazın.")
        try:
            sql, qparams, _order = compile_sql(parse(cond), metadata_field_resolver(md, scope_class, "c"),
                                               lambda name: md.hierarchy.descendants(name))
        except QueryError as exc:
            raise ValueError(f"Bulgu koşulu geçersiz: {exc}") from None
        return RulePlan(scope_sql, scope_params, f"({sql})", qparams, summary=f"Koşula uyuyor: {cond.strip()}")

    # relation_not_allowed: ebeveyni olduğu ilişkisi olan CI'lar aday; karar ilişki kurallarıyla (Python)
    match = "EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci r WHERE r.parent = c.sys_id)"
    return RulePlan(scope_sql, scope_params, match, [], relation_check=True, summary="İzinli olmayan ilişki")


def _int_param(value: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"{name} {lo} ile {hi} arasında bir tam sayı olmalı.")
    return value


#: Kapsam sayan kaynaklar: etkin veya devrediliyor (gölge ve emekli saymaz; ADR-0009)
_SEEN = ("EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key) "
         "JOIN ingest.data_source d ON d.name = l.data_source WHERE l.ci_sys_id = c.sys_id AND l.active "
         "AND d.lifecycle IN ('active', 'retiring') AND d.role = %s AND sr.last_seen >= now() - make_interval({unit} => %s))")
#: Kuyruk adayının kimlik ipucu sayılması için en düşük olasılık (kural eşleşmesi her zaman sayılır). Daha zayıf aday
#: (ör. yalnızca IP) sahibinin görevini engellemez: gerçek kapsam boşluğu kuyrukta beklerken gizlenmesin.
IDENTITY_MIN_PROBABILITY = 0.5
#: Kimlik ipuçları (P1.2): eksik rolün kaynağında bu CI'ı aday gösteren açık kuyruk kaydı ya da aynı ada/IP'ye sahip,
#: o rolün kaynağına bağlı başka bir CI (olası mükerrer). Varsa kaynak CI'ı büyük olasılıkla tanıyor, sorun eşleştirmede.
_IDENTITY = (  # nosec B608 - sabit parçalar
    "(SELECT coalesce(jsonb_agg(h), '[]'::jsonb) FROM ("  # noqa: S608
    "SELECT jsonb_build_object('role', d.role, 'kind', 'queue', 'candidate', m.sys_id, 'data_source', m.data_source) h "
    "FROM ingest.match_candidate m JOIN ingest.data_source d ON d.name = m.data_source "
    "WHERE m.status = 'open' AND d.role = ANY(%s::text[]) AND (m.candidate_ci = c.sys_id "
    "OR EXISTS (SELECT 1 FROM jsonb_array_elements(m.candidates) e WHERE e->>'sys_id' = c.sys_id::text "
    "AND coalesce((e->>'probability')::numeric, 0) >= %s::numeric)) "
    "UNION ALL "
    "SELECT DISTINCT jsonb_build_object('role', d.role, 'kind', 'duplicate', 'ci', o.sys_id, 'ci_name', o.name, "
    "'data_source', l.data_source) "
    "FROM cmdb.cmdb_ci o JOIN ingest.identity_link l ON l.ci_sys_id = o.sys_id AND l.active "
    "JOIN ingest.data_source d ON d.name = l.data_source "
    "WHERE o.sys_id <> c.sys_id AND d.role = ANY(%s::text[]) AND d.lifecycle IN ('active', 'retiring') "
    "AND " + not_retired_sql("o") + " "  # emekli kayıt mükerrer ipucu değildir (C1.10)
    "AND ((coalesce(c.name, '') <> '' AND lower(split_part(o.name, '.', 1)) = lower(split_part(c.name, '.', 1))) "
    "OR (coalesce(c.ip_address, '') <> '' AND o.ip_address = c.ip_address)) "
    "LIMIT 10) s)")
_LAST_SEEN = ("(SELECT max(sr.last_seen) FROM ingest.identity_link l JOIN ingest.source_record sr "
              "USING (data_source, source_key) JOIN ingest.data_source d ON d.name = l.data_source "
              "WHERE l.ci_sys_id = c.sys_id AND l.active AND d.lifecycle IN ('active', 'retiring') AND d.role = %s)")


def _coverage_plan(md: Any, scope_sql: str, scope_params: list[Any], params: Mapping[str, Any]) -> RulePlan:
    """Kapsam politikası (P1.1, ADR-0046): zorunlu roller tazelikle; gözlemci roller "çalışıyor" kanıtı. Ayrıntı:
    ``{"missing": [rol], "last_seen": {rol: zaman | null}}``."""
    roles = md.sources.roles
    required = _str_list(params.get("roles"), "Zorunlu roller")
    observers = _str_list(params.get("observed_by"), "Gözlemci roller")
    if not required:
        raise ValueError("En az bir zorunlu rol seçin.")
    for r in (*required, *observers):
        if r not in roles:
            raise ValueError(f"Bilinmeyen kaynak rolü: {r}")
    if len(set(required)) != len(required) or len(set(observers)) != len(observers):
        raise ValueError("Bir rol bir kez seçilir.")
    if set(required) & set(observers):
        raise ValueError("Bir rol hem zorunlu hem gözlemci olamaz.")
    fresh = _int_param(params.get("fresh_days", 7), "Görülme tazeliği (gün)", 1, 90)
    within = _int_param(params.get("observed_within_hours", 48), "Çalışıyor kanıtı penceresi (saat)", 1, 720)
    seen_day = _SEEN.format(unit="days")
    seen_hour = _SEEN.format(unit="hours")
    missing_any = "(" + " OR ".join(f"NOT {seen_day}" for _ in required) + ")"
    mparams: list[Any] = [x for r in required for x in (r, fresh)]
    if observers:
        running = "(" + " OR ".join(seen_hour for _ in observers) + ")"
        match = f"{running} AND {missing_any}"
        mparams = [x for o in observers for x in (o, within)] + mparams
    else:
        match = missing_any
    detail = ("jsonb_build_object('missing', to_jsonb(array_remove(ARRAY["
              + ", ".join(f"CASE WHEN NOT {seen_day} THEN %s::text END" for _ in required)
              + "], NULL)), 'last_seen', jsonb_build_object("
              + ", ".join(f"%s::text, {_LAST_SEEN}" for _ in required) + "), 'identity', " + _IDENTITY + ")")
    dparams: list[Any] = ([x for r in required for x in (r, fresh, r)] + [x for r in required for x in (r, r)]
                          + [list(required), IDENTITY_MIN_PROBABILITY, list(required)])
    labels = [roles[r].label_tr for r in required]
    seen_by = f"; {_join_or([roles[o].label_tr for o in observers])} son {within} saatte görüyor" if observers else ""
    return RulePlan(scope_sql, scope_params, match, mparams, detail, dparams,
                    depends_on_roles=tuple(dict.fromkeys((*required, *observers))),
                    summary=f"{_join_or(labels)} rolünde son {fresh} günde görülmüyor{seen_by}")


LIFECYCLE_STATES = ("ended", "ending", "extended")


def _lifecycle_plan(md: Any, scope_sql: str, scope_params: list[Any], params: Mapping[str, Any]) -> RulePlan:
    """Yaşam sonu (Z1.4, ADR-0068): CI'ın kataloğa göre ürünü (ilk eşleşen satır) seçilen durumlardaysa bulgu.
    Durum değerlendirme günü hesaplanır (görev çalışanı her turda derler). Ayrıntı: ürün, tür, durum, bitiş."""
    from .lifecycle import KIND_TR, KINDS, STATE_TR, classify_sql

    pol = md.lifecycle_policy
    states = _str_list(params.get("states") or ["ended", "ending"], "Durumlar")
    if not states or set(states) - set(LIFECYCLE_STATES):
        raise ValueError("Durumlar: desteği bitti (ended), bitiyor (ending) ya da yalnız güvenlik desteği (extended).")
    kinds = _str_list(params.get("kinds") or list(KINDS), "Türler")
    if set(kinds) - set(KINDS):
        raise ValueError("Türler: os, software, hardware.")
    if not pol.enabled:
        raise ValueError("Yaşam sonu kataloğu boş: önce Politikalar → Yaşam sonu kataloğuna ürün ekleyin.")
    today = datetime.now(UTC).date()
    risky = [p.id for p in pol.in_states(states, today) if p.kind in kinds]
    cls_sql, cls_params = classify_sql(md, pol.products)
    info = {p.id: {"product": p.id, "label": p.label, "kind": p.kind, "state": p.state(today, pol.warn_months),
                   "end": p.end.isoformat(), "vendor_end": p.support_end.isoformat()} for p in pol.products}
    detail, dparams = classify_sql(md, pol.products, value=lambda p: json.dumps(info[p.id], ensure_ascii=False),
                                   cast="jsonb")
    what = _join_or([_tr_lower(STATE_TR[s]) for s in states])
    scope = "" if set(kinds) == set(KINDS) else f" ({', '.join(_tr_lower(KIND_TR[k]) for k in kinds)})"
    return RulePlan(scope_sql, scope_params, f"{cls_sql} = ANY(%s)", [*cls_params, risky], detail, dparams,
                    summary=f"Yaşam sonu: {what}{scope}")


#: Ağ sınıfları (C1.5, ADR-0086). VLAN Evren uzantısıdır (ServiceNow temel modelinde yok); IP ağı ServiceNow'da var.
VLAN_CLASS = "cmdb_ci_vlan"
NETWORK_CLASSES = (VLAN_CLASS, "cmdb_ci_ip_network")
MEMBER_TYPE = "Members::Member of"
#: Ağ adaptörü (bağımlı CI; ``cmdb_ci`` alanı bağlı olduğu CI). CI'ın ağı adaptör adresleriyle de bulunur (C1.9e,
#: ADR-0091); ağ cihazının adaptörleri uyuşmazlık kuralında sayılmaz (ağlar arasında yönlendirmek işidir).
ADAPTER_CLASS = "cmdb_ci_network_adapter"
ROUTING_CLASS = "cmdb_ci_netgear"
CONTAINS_TYPE = "Contains::Contained by"
#: Kullanılabilir ağlar: emekli olmayan, kullanım amacı bilinen VLAN ve IP ağları; alt ağı (inet) ve amacı. Amacı boş
#: IP ağı onu içeren VLAN'ınkini alır. Ağ sayısı küçüktür (yüzlerce); CI başına değil, sorguda bir kez hesaplanır.
_NETS = ("(SELECT * FROM (SELECT n.sys_id, n.name, n.sys_class_name, n.class_attributes->>'vlan_id' AS vlan_id, "
         "n.class_attributes->>'subnet' AS subnet, meta.try_inet(n.class_attributes->>'subnet') AS net, "
         "coalesce(nullif(n.used_for, ''), (SELECT v.used_for FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_ci v "
         "ON v.sys_id = r.parent WHERE r.child = n.sys_id AND v.sys_class_name = ANY(%s) AND coalesce(v.used_for, '') <> '' "
         "AND r.type IN (SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %s) ORDER BY v.name LIMIT 1)) AS purpose, "
         "ref.customer_of(n.company::text) AS customer "
         "FROM cmdb.cmdb_ci n WHERE n.sys_class_name = ANY(%s) "
         "AND coalesce(n.life_cycle_stage, '') <> 'End of Life' AND coalesce(n.install_status, 0) <> 7) n0 "
         "WHERE n0.purpose IS NOT NULL)")
_IS_MEMBER = ("EXISTS (SELECT 1 FROM cmdb.cmdb_rel_ci m WHERE m.parent = n.sys_id AND m.child = c.sys_id "
              "AND m.type IN (SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %s))")
#: CI'ın ağ adaptörlerinin adresleri (ağ cihazı hariç): (CI, adres). Parametreler: adaptör sınıfları, CI'ın kullanım
#: amaçları, ağ cihazı sınıfları.
_ADAPTER_IPS = ("SELECT ci.sys_id, meta.try_inet(a.ip_address) AS ip, ref.customer_of(ci.company::text) AS customer "  # nosec B608 - sabit
                "FROM cmdb.cmdb_ci a "
                "JOIN cmdb.cmdb_ci ci ON ci.sys_id = (a.class_attributes->>'cmdb_ci')::bpchar "
                "WHERE a.class_attributes ? 'cmdb_ci' AND a.sys_class_name = ANY(%s) "
                "AND " + not_retired_sql("a") + " AND coalesce(a.ip_address, '') <> '' "
                "AND ci.used_for = ANY(%s) AND NOT ci.sys_class_name = ANY(%s)")
#: Alt ağdan ağ: IP adresini içeren en dar alt ağ (eşit genişlikte VLAN önce). Geniş üretim bloğunun içindeki test
#: alt ağı test ağıdır; blok ayrıca sayılmaz.
_NARROWEST = "ORDER BY masklen(n.net) DESC, (n.sys_class_name = ANY(%s)) DESC, n.name"
#: Müşteri kapsamında ağ (T1.3, ADR-0102): CI'ın adresi yalnız kendi müşterisinin ya da sağlayıcının (müşterisiz,
#: paylaşılan) ağında aranır; iki müşterinin aynı özel alt ağı birbirine karışmaz. ``{cust}``: CI'ın müşterisi ifadesi.
_NET_SCOPE = "(n.customer IS NULL OR n.customer = {cust})"


_CI_CUST = "ref.customer_of(c.company::text)"


def _choice_labels(md: Any, table: str, element: str) -> dict[str, str]:
    for ch in md.choices:
        if ch["table"] == table and ch["element"] == element:
            return {str(v["value"]): str(v.get("label_tr") or v.get("label") or v["value"]) for v in ch["values"]}
    return {}


def _network_plan(md: Any, scope_sql: str, scope_params: list[Any], params: Mapping[str, Any]) -> RulePlan:
    """Ağ ile kullanım amacı (C1.5, ADR-0086): CI'ın amacı ``ci_used_for``'da, içinde bulunduğu ağın amacı
    ``network_used_for``'da ise bulgu. CI'ın ağı: IP adresini içeren en dar alt ağ (amacı bilinen ağlar arasında) ya da
    VLAN → CI üyelik ilişkisi (açık bildirim; alt ağdan bağımsız sayılır). Ağ adaptörlerinin adresleri de sayılır
    (C1.9e): her adres için en dar ağ; ağ cihazının adaptörleri hariç. Eşleşme sorgusu ilişkisizdir (CI başına alt
    sorgu yok): adayların adresleri ve ağlar bir kez çevrilir."""
    labels = _choice_labels(md, "cmdb_ci", "used_for")
    nets_for = _str_list(params.get("network_used_for") or ["Test", "Development", "QA"], "Ağın kullanım amacı")
    ci_for = _str_list(params.get("ci_used_for") or ["Production"], "CI'ın kullanım amacı")
    for v in (*nets_for, *ci_for):
        if v not in labels:
            raise ValueError(f"Bilinmeyen kullanım amacı: {v}")
    if set(nets_for) & set(ci_for):
        raise ValueError("Aynı kullanım amacı iki tarafta birden seçilemez.")
    if VLAN_CLASS not in md.hierarchy:
        raise ValueError("Sözlükte VLAN sınıfı yok.")
    net_classes = _classes(md, [n for n in NETWORK_CLASSES if n in md.hierarchy])
    vlans = _classes(md, [VLAN_CLASS])
    adapters = _classes(md, [ADAPTER_CLASS] if ADAPTER_CLASS in md.hierarchy else []) or [ADAPTER_CLASS]
    routers = _classes(md, [ROUTING_CLASS] if ROUTING_CLASS in md.hierarchy else []) or [ROUTING_CLASS]
    nets = [vlans, CONTAINS_TYPE, net_classes]
    match = ("c.used_for = ANY(%s) AND c.sys_id IN ("  # noqa: S608 - sabit parçalar
             "SELECT b.sys_id FROM (SELECT DISTINCT ON (x.sys_id, x.ip) x.sys_id, n.purpose FROM (SELECT ci.sys_id, "
             "meta.try_inet(ci.ip_address) AS ip, ref.customer_of(ci.company::text) AS customer "
             "FROM cmdb.cmdb_ci ci WHERE ci.used_for = ANY(%s) "
             f"AND coalesce(ci.ip_address, '') <> '' UNION {_ADAPTER_IPS}) x JOIN {_NETS} n ON x.ip <<= n.net "
             f"AND {_NET_SCOPE.format(cust='x.customer')} "
             "ORDER BY x.sys_id, x.ip, masklen(n.net) DESC, (n.sys_class_name = ANY(%s)) DESC, n.name) b "
             "WHERE b.purpose = ANY(%s) "
             f"UNION SELECT m.child FROM cmdb.cmdb_rel_ci m JOIN {_NETS} n ON n.sys_id = m.parent "
             "WHERE n.purpose = ANY(%s) AND m.type IN (SELECT sys_id FROM cmdb.cmdb_rel_type WHERE name = %s))")
    mparams = [ci_for, ci_for, adapters, ci_for, routers, *nets, vlans, nets_for, *nets, nets_for, MEMBER_TYPE]
    lbl = json.dumps(labels, ensure_ascii=False)
    cols = "n.sys_id, n.name, n.sys_class_name, n.vlan_id, n.subnet, n.purpose"
    detail = ("(SELECT jsonb_build_object('network', d.name, 'network_sys_id', d.sys_id, 'network_class', "  # noqa: S608
              "d.sys_class_name, 'vlan_id', d.vlan_id, 'subnet', d.subnet, 'network_used_for', d.purpose, "
              "'network_used_for_tr', (%s::jsonb)->>d.purpose, 'ci_used_for', c.used_for, "
              "'ci_used_for_tr', (%s::jsonb)->>c.used_for, 'ip', coalesce(d.ip, c.ip_address), 'adapter', d.adapter, "
              "'how', CASE WHEN d.rel THEN 'relation' WHEN d.adapter IS NOT NULL THEN 'adapter' ELSE 'subnet' END) "
              f"FROM (SELECT {cols}, true AS rel, 0 AS ord, NULL::text AS ip, NULL::text AS adapter FROM {_NETS} n "
              f"WHERE n.purpose = ANY(%s) AND {_IS_MEMBER} "
              f"UNION ALL SELECT * FROM (SELECT {cols}, false AS rel, 1 AS ord, c.ip_address::text AS ip, "
              f"NULL::text AS adapter FROM {_NETS} n "
              f"WHERE meta.try_inet(c.ip_address) <<= n.net AND {_NET_SCOPE.format(cust=_CI_CUST)} "
              f"{_NARROWEST} LIMIT 1) t WHERE t.purpose = ANY(%s) "
              f"UNION ALL SELECT * FROM (SELECT DISTINCT ON (a.ip_address) {cols}, false AS rel, 2 AS ord, "
              "a.ip_address::text AS ip, coalesce(nullif(a.name, ''), a.mac_address)::text AS adapter "
              f"FROM cmdb.cmdb_ci a JOIN {_NETS} n ON meta.try_inet(a.ip_address) <<= n.net "
              f"AND {_NET_SCOPE.format(cust=_CI_CUST)} "
              "WHERE a.class_attributes ? 'cmdb_ci' AND (a.class_attributes->>'cmdb_ci') = c.sys_id::text "
              f"AND a.sys_class_name = ANY(%s) AND {not_retired_sql('a')} "
              "AND NOT c.sys_class_name = ANY(%s) "
              "ORDER BY a.ip_address, masklen(n.net) DESC, (n.sys_class_name = ANY(%s)) DESC, n.name) t2 "
              "WHERE t2.purpose = ANY(%s)) d "
              "ORDER BY d.rel DESC, d.ord, d.adapter NULLS FIRST, d.name LIMIT 1)")
    dparams = [lbl, lbl, *nets, nets_for, MEMBER_TYPE, *nets, vlans, nets_for, *nets, adapters, routers, vlans,
               nets_for]
    net_txt = _join_or([_tr_lower(labels[v]) for v in nets_for])
    ci_txt = _join_or([_tr_lower(labels[v]) for v in ci_for])
    return RulePlan(scope_sql, scope_params, match, mparams, detail, dparams,
                    summary=_tr_capital(f"{net_txt} ağında {ci_txt} CI'ı"))


CERTIFICATE_CLASS = "cmdb_ci_certificate"
MAX_CERT_USERS = 5


def _certificate_plan(md: Any, scope_class: str, scope_sql: str, scope_params: list[Any],
                      params: Mapping[str, Any]) -> RulePlan:
    """Süresi dolan sertifika (C1.5, ADR-0086): geçerlilik bitişi geçti ya da ``days`` gün içinde. Ayrıntı: ortak ad,
    bitiş, kalan gün, kullanan CI'lar (ilişkinin iki yönü; keşif tipi ters yazabilir) ve sahibi olan ilk kullanan
    (``steward``): sertifikanın sahibi boşsa görev ona açılır."""
    from .metadata import metadata_field_resolver

    if CERTIFICATE_CLASS not in md.hierarchy or scope_class not in (md.hierarchy.descendants(CERTIFICATE_CLASS)
                                                                    | {CERTIFICATE_CLASS}):
        raise ValueError(f"Bu kural türünde kapsam sınıfı {_label(md, CERTIFICATE_CLASS)} (ya da alt sınıfı) olmalı.")
    days = _int_param(params.get("days", 30), "Gün", 0, 365)
    resolve = metadata_field_resolver(md, scope_class, "c")
    vt = resolve("valid_to").sql
    cn = resolve("subject_common_name").sql
    match = f"{vt} IS NOT NULL AND {vt} < now() + make_interval(days => %s)"
    users = ("FROM cmdb.cmdb_rel_ci r JOIN cmdb.cmdb_ci u ON u.sys_id = CASE WHEN r.parent = c.sys_id THEN r.child "
             "ELSE r.parent END WHERE (r.parent = c.sys_id OR r.child = c.sys_id) AND u.sys_id <> c.sys_id "
             f"AND {not_retired_sql('u')}")
    detail = ("jsonb_build_object('cn', coalesce(" + cn + ", c.name), 'valid_to', " + vt + ", "  # noqa: S608 - sözlükten
              "'days_left', floor(extract(epoch FROM (" + vt + " - now())) / 86400)::int, 'window', %s::int, "
              "'used_by', (SELECT coalesce(jsonb_agg(jsonb_build_object('sys_id', s.sys_id, 'name', s.name, "
              "'class', s.sys_class_name)), '[]'::jsonb) FROM (SELECT DISTINCT u.sys_id, u.name, u.sys_class_name "
              + users + " ORDER BY u.name LIMIT %s) s), "
              "'used_by_total', (SELECT count(DISTINCT u.sys_id) " + users + "), "
              "'steward', (SELECT jsonb_build_object('ci', u.sys_id, 'ci_name', u.name, 'owned_by', u.owned_by, "
              "'managed_by', u.managed_by, 'support_group', u.support_group) " + users
              + " AND (u.owned_by IS NOT NULL OR u.managed_by IS NOT NULL OR u.support_group IS NOT NULL) "
              "ORDER BY u.name LIMIT 1))")
    when = "süresi dolan" if days == 0 else f"süresi dolan veya {days} gün içinde dolacak"
    return RulePlan(scope_sql, scope_params, match, [days], detail, [days, MAX_CERT_USERS],
                    summary=_tr_capital(f"{when} sertifika"))


#: CI'a bağlı, müşteri kapsamı bildiren kaynak kayıtları (T1.2, ADR-0102). Görev çalışanı dar görünümü okur (göç 0099).
_SCOPE_LINKS = ("FROM ingest.identity_link l JOIN ingest.customer_scope_record s USING (data_source, source_key) "
                "WHERE l.ci_sys_id = c.sys_id AND l.active")
#: CI'ın şirketinin kanonik kaydı (takma ad satırı kanonik kayda çözülür; ADR-0099)
_CI_COMPANY = "(SELECT coalesce(cc.canonical, cc.sys_id)::text FROM ref.core_company cc WHERE cc.sys_id = c.company)"
MAX_SCOPES = 5


def _customer_scope_plan(scope_sql: str, scope_params: list[Any]) -> RulePlan:
    """Müşteri kapsamı ile şirket çelişkisi (T1.2, ADR-0102). Üç neden (önem sırasıyla): ``multiple`` iki müşterinin
    kapsamı tek CI'da; ``unresolved`` kapsamdaki ad müşteri bayraklı tek bir şirkete çözülmüyor; ``differs`` CI'ın
    şirketi kapsamın müşterisinden farklı. Şirketi boş CI bulgu değildir: uzlaştırıcı kapsamın şirketini yazar."""
    multiple = f"(SELECT count(DISTINCT s.scope_key) {_SCOPE_LINKS}) > 1"
    unresolved = f"EXISTS (SELECT 1 {_SCOPE_LINKS} AND s.company IS NULL)"
    differs = (f"c.company IS NOT NULL AND EXISTS (SELECT 1 {_SCOPE_LINKS} AND s.company IS NOT NULL "  # noqa: S608
               f"AND s.company IS DISTINCT FROM {_CI_COMPANY})")
    match = f"({multiple} OR {unresolved} OR ({differs}))"
    detail = ("jsonb_build_object('reason', CASE WHEN " + multiple + " THEN 'multiple' WHEN " + unresolved  # noqa: S608
              + " THEN 'unresolved' ELSE 'differs' END, "
              "'scopes', (SELECT coalesce(jsonb_agg(x.customer_scope ORDER BY x.customer_scope), '[]'::jsonb) FROM "
              "(SELECT DISTINCT ON (s.scope_key) s.customer_scope " + _SCOPE_LINKS
              + " ORDER BY s.scope_key, s.customer_scope LIMIT %s) x), "
              "'unresolved', (SELECT coalesce(jsonb_agg(DISTINCT s.customer_scope), '[]'::jsonb) " + _SCOPE_LINKS
              + " AND s.company IS NULL), "
              "'sources', (SELECT coalesce(jsonb_agg(DISTINCT s.data_source), '[]'::jsonb) " + _SCOPE_LINKS + "), "
              "'expected', (SELECT e.name FROM ref.core_company e WHERE e.sys_id::text = (SELECT min(s.company) "
              + _SCOPE_LINKS + ")), "
              "'company', (SELECT co.name FROM ref.core_company co WHERE co.sys_id = c.company))")
    return RulePlan(scope_sql, scope_params, match, [], detail, [MAX_SCOPES],
                    summary="Müşteri kapsamı ile şirket çelişiyor")


#: Talep ile keşif karşılaştırması (S1.5b, ADR-0053): denetim → Türkçe ad
PROVISIONING_CHECKS = {"not_seen": "Hazırlandı ama görülmüyor", "no_request": "Görülüyor ama talebi yok",
                       "size_drift": "İstenen boyuttan sapma", "orphan_pending": "Talebi kalmayan kurulum bekliyor"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
#: CI'ın hazırlama rolündeki (etkin veya devredilen kaynak) talep kaydı; ``{cond}`` kaydın koşulu. Görev çalışanı
#: kaynak kayıtlarının değerlerini değil, dar görünümü (``ingest.provisioning_record``, göç 0052) okur.
_PROV = ("EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.provisioning_record pr USING (data_source, source_key) "
         "WHERE l.ci_sys_id = c.sys_id AND l.active AND {cond})")
#: Gözlemci rollerden biri son günlerde görüyor (gölge ve emekli kaynak saymaz)
_OBS = ("EXISTS (SELECT 1 FROM ingest.identity_link l JOIN ingest.source_record sr USING (data_source, source_key) "
        "JOIN ingest.data_source d ON d.name = l.data_source WHERE l.ci_sys_id = c.sys_id AND l.active "
        "AND d.lifecycle IN ('active', 'retiring') AND d.role = ANY(%s::text[]) "
        "AND sr.last_seen >= now() - make_interval(days => %s))")
_OBSERVED = "CASE WHEN jsonb_typeof(c.class_attributes->'{f}') = 'number' THEN (c.class_attributes->>'{f}')::numeric END"
#: Bulgu ayrıntısı: en son değişen talep kaydı (talep numarası, durumu, istenen ve gözlenen boyut)
_PROV_DETAIL = (
    "(SELECT jsonb_build_object('check', %s::text, 'tolerance', %s::int, "
    "'request', coalesce(pr.request_number, pr.source_key), 'state', pr.request_state, "
    "'reported', pr.status = 'active', 'since', pr.last_changed, 'last_seen', pr.last_seen, "
    "'requested', jsonb_build_object('cpu_count', pr.requested_cpu, 'ram', pr.requested_ram), "
    "'observed', jsonb_build_object('cpu_count', " + _OBSERVED.format(f="cpu_count")
    + ", 'ram', " + _OBSERVED.format(f="ram") + ")) "
    "FROM ingest.identity_link l JOIN ingest.provisioning_record pr USING (data_source, source_key) "
    "WHERE l.ci_sys_id = c.sys_id AND l.active ORDER BY pr.last_changed DESC LIMIT 1)")


def _drift(requested: str, field: str) -> str:
    obs = _OBSERVED.format(f=field)
    return f"({requested} > 0 AND {obs} IS NOT NULL AND abs({obs} - {requested}) * 100 > %s * {requested})"


def _provisioning_plan(md: Any, scope_sql: str, scope_params: list[Any], params: Mapping[str, Any]) -> RulePlan:
    """Talep ile keşif karşılaştırması (S1.5b, ADR-0053). Hazırlama rolleri ``provisioning`` türündeki rollerdir (ürün
    adı yok). Talebin tamamlandığı an, Evren'in kaydı tamamlandı olarak son gördüğü değişim anıdır (``last_changed``);
    kaynağın serbest metin tarih alanı SQL'de tarihe çevrilmez."""
    roles = md.sources.roles
    # CI kaydı veren hazırlama rolleri; yalnız değişiklik kanıtı veren rol (otomasyon işi) kuralın sağlığına girmez
    prov = sorted(r.name for r in roles.values() if r.kind == "provisioning" and r.ci_attribute_source)
    if not prov:
        raise ValueError("Hazırlama türünde kaynak rolü yok.")
    check = params.get("check")
    if check not in PROVISIONING_CHECKS:
        raise ValueError("Denetim seçin: " + ", ".join(PROVISIONING_CHECKS.values()) + ".")
    allowed = {"not_seen": {"after_days", "observed_by", "fresh_days"}, "no_request": {"since", "observed_by",
               "fresh_days"}, "size_drift": {"tolerance_pct", "observed_by", "fresh_days"},
               "orphan_pending": {"after_days"}}[check]
    extra = set(params) - allowed - {"check"}
    if extra:
        raise ValueError(f"Bu denetimde olmayan parametre: {', '.join(sorted(extra))}")
    observers = _str_list(params.get("observed_by", ["Virtualization", "Discovery"]), "Gözlemci roller")
    for r in observers:
        if r not in roles:
            raise ValueError(f"Bilinmeyen kaynak rolü: {r}")
        if roles[r].kind not in ("discovery", "monitoring", "security"):
            raise ValueError(f"{roles[r].label_tr} gözlemci rol değil.")
    if check != "orphan_pending" and not observers:
        raise ValueError("En az bir gözlemci rol seçin.")
    fresh = _int_param(params.get("fresh_days", 7), "Görülme tazeliği (gün)", 1, 90)
    tol = _int_param(params.get("tolerance_pct", 10), "Sapma payı (yüzde)", 0, 100) if check == "size_drift" else None
    detail_params: list[Any] = [check, tol]
    obs_labels = _join_or([roles[o].label_tr for o in observers])
    if check == "not_seen":
        after = _int_param(params.get("after_days", 3), "Tamamlandıktan sonra bekleme (gün)", 0, 90)
        cond = ("pr.status = 'active' AND pr.request_state = 'completed' "
                "AND pr.last_changed <= now() - make_interval(days => %s)")
        match = f"{_PROV.format(cond=cond)} AND NOT {_OBS}"
        return RulePlan(scope_sql, scope_params, match, [after, observers, fresh], _PROV_DETAIL, detail_params,
                        depends_on_roles=tuple(dict.fromkeys((*prov, *observers))),
                        summary=f"Talep tamamlandı ({after} günden önce), ama {obs_labels} son {fresh} günde görmüyor")
    if check == "no_request":
        since = params.get("since")
        if not isinstance(since, str) or not _DATE.match(since):
            raise ValueError("Başlangıç tarihi YYYY-AA-GG biçiminde olmalı (self-service'in devreye alındığı gün).")
        try:
            date.fromisoformat(since)
        except ValueError:
            raise ValueError("Başlangıç tarihi geçersiz.") from None
        match = (f"c.first_discovered >= %s::date AND {_OBS} "
                 f"AND NOT {_PROV.format(cond='true')}")
        return RulePlan(scope_sql, scope_params, match, [since, observers, fresh], _PROV_DETAIL, detail_params,
                        depends_on_roles=tuple(dict.fromkeys((*prov, *observers))),
                        summary=f"{since} sonrasında keşfedildi, {obs_labels} görüyor, talebi yok")
    if check == "size_drift":
        cond = (f"pr.status = 'active' AND pr.request_state = 'completed' "
                f"AND ({_drift('pr.requested_cpu', 'cpu_count')} OR {_drift('pr.requested_ram', 'ram')})")
        match = f"{_PROV.format(cond=cond)} AND {_OBS}"
        return RulePlan(scope_sql, scope_params, match, [tol, tol, observers, fresh], _PROV_DETAIL,
                        detail_params, depends_on_roles=tuple(dict.fromkeys((*prov, *observers))),
                        summary=f"Gözlenen CPU veya bellek istenenden yüzde {tol}'dan fazla farklı")
    after = _int_param(params.get("after_days", 1), "Bildirilmeyeli geçen süre (gün)", 0, 90)
    match = ("c.install_status = 4 AND " + _PROV.format(cond="pr.status = 'missing' AND pr.last_seen <= now() - "
                                                            "make_interval(days => %s)")
             + " AND NOT " + _PROV.format(cond="pr.status = 'active'"))
    return RulePlan(scope_sql, scope_params, match, [after], _PROV_DETAIL, detail_params,
                    depends_on_roles=tuple(prov),
                    summary=f"Kurulum bekliyor, ama talebi {after} gündür bildirilmiyor")


def relation_violations(md: Any, rows: Sequence[tuple[str, str, str, str]]) -> list[dict[str, str]]:
    """``rows``: (ebeveyn sınıfı, ilişki tipi, çocuk sınıfı, çocuk adı). İzinli olmayan veya yönü ters olanlar.
    Uygulama kipi kapalıysa (C2.4) kural denetlenmez: bulgu yok."""
    rules = md.relations
    if rules.enforcement == "off":
        return []
    out = []
    for parent_class, rel_type, child_class, child_name in rows:
        verdict = rules.check(parent_class, rel_type, child_class)
        if not verdict.allowed:
            out.append({"type": rel_type, "child": child_name, "child_class": child_class, "verdict": verdict.outcome})
    return out


def finalize_coverage(details: Mapping[str, Any]) -> dict[str, Any]:
    """Kapsam bulgusunun ayrıntısını tamamlar (P1.2): kimlik ipuçlarından yalnızca eksik rollere ait olanlar kalır;
    ``identity_roles`` kimlik ipucu olan eksik roller, ``identity_only`` eksik rollerin hepsinde ipucu var demektir
    (sorun eşleştirmede: sahibine görev açılmaz, eşleştirme kuyruğu çözer)."""
    out = dict(details)
    missing = list(out.get("missing") or [])
    hints, seen = [], set()
    for h in out.get("identity") or []:
        key = (h.get("role"), h.get("kind"), h.get("candidate") or h.get("ci"))
        if h.get("role") in missing and key not in seen:
            seen.add(key)
            hints.append(dict(h))
    out["identity"] = hints
    roles = [r for r in missing if any(h["role"] == r for h in hints)]
    out["identity_roles"] = roles
    out["identity_only"] = bool(missing) and len(roles) == len(missing)
    return out


#: Değerlendirmeyi ne başlattı (P1.3, ADR-0046)
TRIGGER_TR = {"schedule": "Zamanlama", "manual": "Elle", "source_run": "Kaynak çalışması"}
#: Bulgunun kapanma nedeni (P1.3). Yalnız ``fixed`` düzeltme kanıtıdır; diğerlerinde görev "iptal" diye kapanır.
CLOSURE_TR = {"fixed": "Giderildi", "out_of_scope": "Kapsamdan çıktı", "not_running": "Çalışıyor kanıtı yok",
              "rule_changed": "Kural değişti"}
_MAX_EVIDENCE = 10


def _as_time(value: Any) -> datetime | None:
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return None


def _fresh_evidence(roles: Iterable[str], seen: Mapping[str, Mapping[str, Any]], *, within: timedelta | None,
                    now: datetime) -> list[dict[str, Any]]:
    """Rol başına görülme kanıtı: CI'ı o rolde en son gören kaynak, ne zaman, hangi çalışmada. ``within`` verilirse
    yalnız o süre içindeki görülme kanıttır."""
    out = []
    for role in roles:
        ev = seen.get(role) or {}
        at = _as_time(ev.get("seen_at"))
        if at is None or (within is not None and at < now - within):
            continue
        out.append({"role": role, "data_source": str(ev.get("data_source") or ""), "seen_at": at.isoformat(),
                    "run": str(ev["run"]) if ev.get("run") else None})
    return out


def _seen_text(e: Mapping[str, Any], role_labels: Mapping[str, str]) -> str:
    at = _as_time(e.get("seen_at"))
    when = fmt_local(at) if at else "zamanı bilinmiyor"
    run = f", çalışma {str(e['run'])[:8]}" if e.get("run") else ""
    return f"{role_labels.get(e['role'], e['role'])} rolünde {e['data_source']} gördü ({when}{run})"


def _run_text(run: Mapping[str, Any] | None) -> str:
    if not run:
        return ""
    head = f"Değerlendirme #{run['id']}" if run.get("id") else "Değerlendirme"
    if run.get("trigger") == "source_run" and run.get("data_source"):
        ref = f" ({str(run['source_run'])[:8]})" if run.get("source_run") else ""
        return f"{head}: {run['data_source']} çalışması{ref} sağlıklı bitince."
    return f"{head}: {'elle istendi' if run.get('trigger') == 'manual' else 'zamanlanmış'}."


def _coverage_params(params: Mapping[str, Any]) -> tuple[list[str], list[str], int, int]:
    def names(key: str) -> list[str]:
        v = params.get(key)
        return [r for r in v if isinstance(r, str)] if isinstance(v, list) else []

    fresh, within = params.get("fresh_days", 7), params.get("observed_within_hours", 48)
    return (names("roles"), names("observed_by"), fresh if isinstance(fresh, int) else 7,
            within if isinstance(within, int) else 48)


def closure_evidence(check_kind: str, details: Mapping[str, Any], params: Mapping[str, Any], *, in_scope: bool,
                     seen: Mapping[str, Mapping[str, Any]] | None = None, run: Mapping[str, Any] | None = None,
                     role_labels: Mapping[str, str] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Kapanan bulgunun kanıtı (P1.3, ADR-0046): bulgunun ayrıntısına ``closure`` olarak yazılır, görevin kapanış notu
    ve görev olayı (denetim izi) bunu taşır.

    ``seen``: rol → ``{data_source, seen_at, run}``; CI'ı o rolde en son gören etkin kaynak kaydı. ``run``: bulguyu
    kapatan değerlendirme (``id``, ``trigger``, tetikleyen ``data_source`` ve ``source_run``).

    ``outcome`` yalnız düzeltme kanıtı varsa ``resolved``'dır: kapsam bulgusunda eksik olan her rol için CI'ı gören
    kaynak ve zaman. CI kapsamdan çıktıysa (emekli, koşul değişti), gözlemci roller artık görmüyorsa (kapatılmış
    makine) veya kural eksik rolleri artık istemiyorsa ``cancelled``: görev "giderildi" değil "iptal" diye kapanır."""
    now = now or datetime.now(UTC)
    seen = seen or {}
    labels = dict(role_labels or {})
    found: list[dict[str, Any]] = []
    unverified: list[str] = []
    body = ""
    if not in_scope:
        reason = "out_of_scope"
        body = ("Görev iptal: CI artık kuralın kapsamında değil (emekliye ayrıldı veya kapsam koşulu değişti); "
                "düzeltme kanıtı yok")
    elif check_kind == "coverage_gap":
        required, observers, fresh, within = _coverage_params(params)
        prior = [r for r in details.get("missing") or [] if r in required]
        fixed_now = _fresh_evidence(prior, seen, within=timedelta(days=fresh), now=now)
        # Bulgu açıkken giderilen rollerin kanıtı (giderildiği andaki) da kapanış notuna girer
        earlier = [{k: r.get(k) for k in ("role", "data_source", "seen_at", "run")}
                   for r in details.get("recovered") or [] if isinstance(r, Mapping)
                   and r.get("role") in required and r.get("role") not in prior]
        found = sorted(earlier + fixed_now, key=lambda e: required.index(e["role"]))
        running = not observers or bool(_fresh_evidence(observers, seen, within=timedelta(hours=within), now=now))
        if prior and len(fixed_now) == len(prior):
            reason = "fixed"
        elif not running:
            reason = "not_running"
            body = (f"Görev iptal: gözlemci roller ({', '.join(labels.get(o, o) for o in observers)}) CI'ı son {within} "
                    "saatte görmüyor (kapatılmış olabilir); eksik roller için düzeltme kanıtı yok")
        elif not prior:
            reason = "rule_changed"
            body = "Görev iptal: kural değişti, eksik roller artık zorunlu değil; düzeltme kanıtı yok"
        else:  # kural eşleşmedi ama kanıt kaydı okunamadı (aynı anda değişen veri): kuralın kararı geçerli
            reason = "fixed"
            unverified = [r for r in prior if r not in {e["role"] for e in found}]
        if reason == "fixed":
            parts = [_seen_text(e, labels) for e in found]
            parts += [f"{labels.get(r, r)} rolünde görüldü (kanıt kaydı okunamadı)" for r in unverified]
            body = "Bulgu giderildi: " + "; ".join(parts)
    else:
        reason = "fixed"
        role = params.get("role") if check_kind == "not_seen_by_role" else None
        found = _fresh_evidence([role], seen, within=None, now=now) if isinstance(role, str) else []
        if found:
            body = "Bulgu giderildi: " + _seen_text(found[0], labels)
        else:
            prev = str(details.get("text") or details.get("summary") or "").rstrip(".")
            body = ("Bulgu giderildi: kural artık bu CI için bulgu üretmiyor"
                    + (f" (önceki bulgu: {prev})" if prev else ""))
    out: dict[str, Any] = {
        "outcome": "resolved" if reason == "fixed" else "cancelled", "reason": reason, "reason_tr": CLOSURE_TR[reason],
        "text": f"{body}. {_run_text(run)}".strip()[:1000], "at": now.isoformat(), "seen": found[:_MAX_EVIDENCE]}
    if unverified:
        out["unverified"] = unverified
    if run:
        out["run"] = {k: (str(v) if k == "source_run" else v) for k, v in run.items()
                      if k in ("id", "trigger", "data_source", "source_run") and v is not None}
    return out


def coverage_recovered(previous: Mapping[str, Any], current: Mapping[str, Any], params: Mapping[str, Any],
                       seen: Mapping[str, Mapping[str, Any]], *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Açık kalan kapsam bulgusunda giderilen roller (P1.3): önceki değerlendirmede eksik olup artık görülen her rol için
    kanıt (kaynak, zaman, çalışma) ve giderildiği an. Yeniden eksilen rol listeden düşer; eski kanıtlar korunur."""
    now = now or datetime.now(UTC)
    required, _obs, fresh, _within = _coverage_params(params)
    missing = set(current.get("missing") or [])
    kept = [dict(r) for r in previous.get("recovered") or []
            if isinstance(r, Mapping) and r.get("role") in required and r.get("role") not in missing]
    have = {r["role"] for r in kept}
    roles = [r for r in previous.get("missing") or [] if r in required and r not in missing and r not in have]
    kept += [{**e, "at": now.isoformat()} for e in _fresh_evidence(roles, seen, within=timedelta(days=fresh), now=now)]
    return kept[:_MAX_EVIDENCE]


def describe_details(check_kind: str, details: Mapping[str, Any], field_labels: Mapping[str, str] | None = None, *,
                     role_labels: Mapping[str, str] | None = None, now: datetime | None = None) -> str:
    """Bulgu ayrıntısının tek cümlelik Türkçe açıklaması (görev açıklaması ve listeler için)."""
    if check_kind == "coverage_gap":
        now = now or datetime.now(UTC)
        parts = []
        for role in details.get("missing", []):
            label = (role_labels or {}).get(role, role)
            last = (details.get("last_seen") or {}).get(role)
            if not last:
                parts.append(f"{label} rolünde hiç görülmedi")
                continue
            try:
                days = max(0, (now - datetime.fromisoformat(str(last))).days)
            except ValueError:
                parts.append(f"{label} rolünde son görülme bilinmiyor")
                continue
            parts.append(f"{label} rolünde {days} gündür görülmüyor" if days else f"{label} rolünde bugün görülmedi")
        for i, role in enumerate(details.get("missing", [])):
            hints = [h for h in details.get("identity") or [] if h.get("role") == role]
            if any(h.get("kind") == "queue" for h in hints):
                src = next(h["data_source"] for h in hints if h.get("kind") == "queue")
                parts[i] += f" (olası kimlik boşluğu: {src} kaydı eşleştirme kuyruğunda)"
            elif hints:
                h = hints[0]
                other = h.get("ci_name") or h.get("ci")
                parts[i] += f" (olası mükerrer: {h['data_source']} aynı ad veya IP'li başka bir CI'a bağlı: {other})"
        for r in details.get("recovered") or []:
            at = _as_time(r.get("seen_at"))
            label = (role_labels or {}).get(r.get("role", ""), r.get("role", ""))
            parts.append(f"{label} rolü giderildi ({r.get('data_source')} gördü"
                         + (f", {fmt_local(at)})" if at else ")"))
        return _tr_capital("; ".join(parts)) if parts else str(details.get("summary") or "")
    if check_kind == "provisioning_gap":
        return _describe_provisioning(details)
    if check_kind == "lifecycle_risk" and details.get("label"):
        end = _as_time(details.get("end"))
        when = end.strftime("%d.%m.%Y") if end else str(details.get("end"))
        text = {"ended": f"desteği bitti ({when})", "ending": f"desteği bitiyor ({when})",
                "extended": f"yalnız güvenlik desteği var ({when} tarihine kadar)"}.get(str(details.get("state")),
                                                                                        f"destek bitişi {when}")
        if details.get("vendor_end") and details.get("vendor_end") != details.get("end"):
            text += " · kurumun ek sözleşmesiyle"
        return f"{details['label']}: {text}"
    if check_kind == "network_mismatch" and details.get("network"):
        return _describe_network(details)
    if check_kind == "certificate_expiry" and details.get("valid_to"):
        return _describe_certificate(details, now=now)
    if check_kind == "customer_scope_conflict" and details.get("reason"):
        return _describe_customer_scope(details)
    if check_kind == "missing_fields":
        names = [str((field_labels or {}).get(f, f)) for f in details.get("empty", [])]
        return "Boş alan: " + ", ".join(names) if names else "Alanlar boş."
    if check_kind == "relation_not_allowed":
        rels = details.get("relations", [])
        parts = [f"{r['type']} → {r['child']}" + (" (yön ters)" if r.get("verdict") == "reversed" else "")
                 for r in rels[:3]]
        more = f" ve {len(rels) - 3} ilişki daha" if len(rels) > 3 else ""
        return "İzinli olmayan ilişki: " + "; ".join(parts) + more if parts else "İzinli olmayan ilişki."
    return str(details.get("summary") or "")


def _describe_network(d: Mapping[str, Any]) -> str:
    """Ağ uyuşmazlığının Türkçe cümlesi: "Üretim CI'ı Test ağında: ANK-VLAN10-TEST (VLAN 10, 10.10.0.0/24); IP adresi
    10.10.0.15 bu alt ağda." """
    where = "VLAN'da" if d.get("network_class") == VLAN_CLASS else "IP ağında"
    facts = [f"VLAN {d['vlan_id']}" if d.get("vlan_id") else "", str(d.get("subnet") or "")]
    inner = ", ".join(f for f in facts if f)
    how = ("VLAN üyeliği ilişkisiyle bağlı" if d.get("how") == "relation"
           else f"ağ adaptörü {d.get('adapter')} ({d.get('ip')}) bu alt ağda" if d.get("how") == "adapter"
           else f"IP adresi {d['ip']} bu alt ağda" if d.get("ip") else "IP adresi bu alt ağda")
    ci_for = d.get("ci_used_for_tr") or d.get("ci_used_for") or "?"
    net_for = _tr_lower(str(d.get("network_used_for_tr") or d.get("network_used_for") or "?"))
    return f"{ci_for} CI'ı {net_for} amaçlı {where}: {d['network']}" + (f" ({inner})" if inner else "") + f"; {how}."


def _describe_customer_scope(d: Mapping[str, Any]) -> str:
    """Müşteri kapsamı bulgusunun Türkçe cümlesi (T1.2, ADR-0102)."""
    scopes = ", ".join(str(x) for x in d.get("scopes") or [])
    sources = ", ".join(str(x) for x in d.get("sources") or [])
    if d.get("reason") == "multiple":
        return (f"İki müşterinin kapsamında görülüyor: {scopes}. Farklı müşterilerin kayıtları tek CI'a bağlanmış "
                f"olabilir; kaynaklar: {sources}.")
    if d.get("reason") == "unresolved":
        names = ", ".join(str(x) for x in d.get("unresolved") or []) or scopes
        return (f"Kapsamdaki müşteri bir şirkete çözülemedi: {names}. Müşteri işaretli bu adda tek bir şirket kaydı "
                f"yok; kaynaklar: {sources}.")
    return (f"CI'ın şirketi {d.get('company') or '?'}, ama {sources} onu {d.get('expected') or scopes} "
            f"müşterisinin kapsamında görüyor.")


def _describe_certificate(d: Mapping[str, Any], *, now: datetime | None = None) -> str:
    """Sertifika bulgusunun Türkçe cümlesi: kalan gün (değerlendirme anına göre değil, okunduğu ana göre) ve kullananlar."""
    end = _as_time(d.get("valid_to"))
    if end is None:
        return str(d.get("summary") or "")
    now = now or datetime.now(UTC)
    left = (end - now).total_seconds() / 86400
    when = fmt_local(end)[:10]
    cn = d.get("cn") or "Sertifika"
    if left < 0:
        days = int(-left) or 1
        head = f"{cn}: süresi {days} gün önce doldu ({when})"
    elif left < 1:
        head = f"{cn}: süresi bugün doluyor ({when})"
    else:
        head = f"{cn}: süresi {int(left)} gün sonra doluyor ({when})"
    users = [str(u.get("name") or u.get("sys_id")) for u in d.get("used_by") or []]
    total = int(d.get("used_by_total") or len(users))
    if users:
        more = f" ve {total - len(users)} CI daha" if total > len(users) else ""
        return f"{head}; kullanan: {', '.join(users)}{more}."
    return f"{head}; kullanan CI kayıtlı değil (ilişki yok)."


def _describe_provisioning(d: Mapping[str, Any]) -> str:
    """Talep–keşif bulgusunun Türkçe cümlesi."""
    check, number = d.get("check"), d.get("request")
    if check == "not_seen":
        return f"{number} talebi tamamlandı, ama gözlemci roller makineyi görmüyor."
    if check == "no_request":
        return "Sunucu keşifte görülüyor, ama bağlı bir self-service talebi yok."
    if check == "orphan_pending":
        return f"Kurulum bekliyor, ama {number} talebi kaynakta artık görünmüyor (iptal veya silinme olabilir)."
    if check == "size_drift":
        req, obs, tol = d.get("requested") or {}, d.get("observed") or {}, d.get("tolerance") or 0

        def off(field: str) -> bool:
            r, o = req.get(field), obs.get(field)
            return r is not None and o is not None and r > 0 and abs(o - r) * 100 > tol * r

        parts = []
        if off("cpu_count"):
            parts.append(f"CPU istenen {_num(req['cpu_count'])}, gözlenen {_num(obs['cpu_count'])}")
        if off("ram"):
            parts.append(f"bellek istenen {_num(req['ram'] / 1024)} GB, gözlenen {_num(obs['ram'] / 1024)} GB")
        return f"{number}: " + ("; ".join(parts) if parts else "istenen boyuttan sapma") + "."
    return str(d.get("summary") or "")


def _num(v: Any) -> str:
    f = float(v)
    return str(int(f)) if f == int(f) else f"{f:.1f}".replace(".", ",")
