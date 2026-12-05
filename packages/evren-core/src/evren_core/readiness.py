"""Teslim denetimi (C1.8, F1-38, ADR-0089): Evren konfigürasyon yöneticisine teslim edilirken gereken tanımların yapılıp
yapılmadığı. Her denetim bir soru, bir sayı ve bir durumdur; sayıyı API toplar (yalnız sayı, içerik yok), karar burada
verilir. Durumlar: ``ok`` (hazır), ``warn`` (eksik ya da dikkat), ``todo`` (hiç yapılmamış), ``info`` (bilgi).

Saf işlevler; veritabanına dokunmaz. Yeni denetim eklenirken API'deki sayım da eklenir; sınama ikisinin eşleştiğini
denetler (bilinmeyen sayı ya da sayısız denetim hatadır).
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["CHECKS", "Check", "assess", "summary"]


@dataclass(frozen=True)
class Check:
    id: str
    group: str
    title: str
    role: str          # düzeltecek rol (Türkçe adıyla)
    href: str          # düzeltmenin yapıldığı ekran


#: Sıra ekranda gösterilen sıradır: önce veri akışı ve kimlik, sonra yetki, görev, kalite, katalog, entegrasyon, işletim.
CHECKS: tuple[Check, ...] = (
    Check("sources", "Veri akışı", "Etkin veri kaynağı", "Veri sorumlusu", "#/kaynaklar"),
    Check("source_health", "Veri akışı", "Kaynakların son çalışması sağlıklı", "Veri sorumlusu", "#/kaynaklar"),
    Check("credentials", "Veri akışı", "Bağlayıcı kimliklerinin süresi", "Veri sorumlusu", "#/kaynaklar"),
    Check("identification", "Kurallar", "CI'ı olan her sınıfın tanımlama kuralı", "Şema tasarımcısı",
          "#/kurallar/tanimlama"),
    # Grup ve kişi ana veridir: yetkili kaynağından alımla gelir, Evren'de girilmez (kural 13, ADR-0098)
    Check("reference", "Referans verisi", "Destek grupları ve kişiler", "Veri sorumlusu", "#/kaynaklar"),
    Check("roles", "Yetki", "Kritik roller atanmış", "Yetki yöneticisi", "#/kullanicilar/roller"),
    Check("four_eyes", "Yetki", "Değişiklik setleri için dört göz", "Yetki yöneticisi", "#/kullanicilar"),
    Check("task_channel", "Görevler", "Varsayılan görev kanalı", "Konfigürasyon yöneticisi", "#/gorevler/kanallar"),
    Check("notifications", "Görevler", "Bildirimlerin e-posta ya da Teams'e yönlendirilmesi", "Platform operatörü",
          "#/sistem-durumu/bildirimler"),
    Check("quality", "Veri kalitesi", "Etkin kalite ve uyum kuralı", "Konfigürasyon yöneticisi", "#/saglik/kurallar"),
    Check("campaign", "Veri kalitesi", "Etkin dönemsel kampanya", "Konfigürasyon yöneticisi", "#/gorevler/kampanyalar"),
    Check("lifecycle", "Kataloglar", "Yaşam sonu kataloğu", "Politika yöneticisi", "#/politikalar/lifecycle"),
    Check("freeze", "Politikalar", "Değişiklik dondurma takvimi", "Politika yöneticisi", "#/politikalar/change_risk"),
    Check("pending_sets", "Politikalar", "Bekleyen değişiklik setleri", "Şema onaylayıcı", "#/sema"),
    Check("grc", "Entegrasyon", "GRC kontrol bağları", "Platform operatörü", "#/kontroller"),
    Check("backup", "İşletim", "Son yedek ve kurtarma tatbikatı", "Platform operatörü", "#/sistem-durumu"),
)

#: Kritik roller: teslimden sonra bu işleri yapacak biri olmalı
CRITICAL_ROLES = {"evren_config_manager": "Konfigürasyon yöneticisi", "evren_schema_designer": "Şema tasarımcısı",
                  "evren_schema_approver": "Şema onaylayıcı", "evren_policy_manager": "Politika yöneticisi",
                  "evren_iam_admin": "Yetki yöneticisi", "evren_auditor": "Denetçi"}


def _n(values: Mapping[str, Any], key: str) -> int:
    v = values.get(key)
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else 0


def _result(check: Check, status: str, detail: str) -> dict[str, Any]:
    return {"id": check.id, "group": check.group, "title": check.title, "status": status, "detail": detail,
            "role": check.role, "href": check.href}


def assess(values: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Sayımlardan denetim sonuçları. ``values`` anahtarları API'deki sayımlardır."""
    out = []
    for c in CHECKS:
        v = values
        if c.id == "sources":
            n = _n(v, "sources_active")
            out.append(_result(c, "ok" if n else "todo", f"{n} etkin kaynak (gölgede {_n(v, 'sources_shadow')})"
                               if n else "Etkin kaynak yok: Evren'e veri gelmiyor. Bir entegrasyon kurun."))
        elif c.id == "source_health":
            bad, never = _n(v, "sources_unhealthy"), _n(v, "sources_never_ran")
            if not _n(v, "sources_active"):
                out.append(_result(c, "info", "Etkin kaynak yok."))
            elif bad or never:
                out.append(_result(c, "warn", ", ".join(p for p in (
                    f"{bad} kaynağın son çalışması sağlıksız (devre kesici)" if bad else "",
                    f"{never} kaynak hiç çalışmadı" if never else "") if p) + "."))
            else:
                out.append(_result(c, "ok", "Bütün etkin kaynakların son çalışması sağlıklı."))
        elif c.id == "credentials":
            soon, expired = _n(v, "credentials_expiring"), _n(v, "credentials_expired_in_use")
            if soon or expired:
                out.append(_result(c, "warn", ", ".join(p for p in (
                    f"{soon} kimliğin süresi 30 gün içinde doluyor" if soon else "",
                    f"{expired} etkin kaynağın geçerli kimliği yok" if expired else "") if p) + "."))
            else:
                out.append(_result(c, "ok", f"{_n(v, 'credentials_active')} geçerli bağlayıcı kimliği."))
        elif c.id == "identification":
            missing = v.get("classes_without_rule") or []
            out.append(_result(c, "warn" if missing else "ok",
                               f"Kuralı olmayan sınıflar: {', '.join(missing[:5])}"
                               + (f" ve {len(missing) - 5} sınıf daha" if len(missing) > 5 else "")
                               + ". Bu sınıflarda yeni kayıt hep yeni CI açar ya da kuyruğa düşer."
                               if missing else "CI'ı olan bütün sınıfların tanımlama kuralı var."))
        elif c.id == "reference":
            groups, users = _n(v, "groups"), _n(v, "users")
            cycles = _n(v, "company_cycles")
            if groups and users and cycles:
                # Şirket ServiceNow'dan gelir (kural 13): Evren döngüyü düzeltmez, gösterir; zinciri yürüyen hesap yok
                out.append(_result(c, "warn", f"{groups} destek grubu, {users} kişi. {cycles} şirket üst şirket "
                                              "zincirinde döngü içinde (A → B → A): ServiceNow'da düzeltilmeli; "
                                              "Evren şirket kaydını değiştirmez."))
            elif groups and users:
                out.append(_result(c, "ok", f"{groups} destek grubu, {users} kişi."))
            else:
                out.append(_result(c, "todo", "Destek grubu ya da kişi kaydı yok: sahiplik ve görev atama çalışmaz. "
                                              "Referans verisi kaynağını (bugün ServiceNow, ileride kurum dizini "
                                              "Entra ID) çalıştırın. Grup ve kişi Evren'de girilmez; yetkili "
                                              "kaynağından gelir."))
        elif c.id == "roles":
            held = v.get("roles_held") or {}
            missing = [label for name, label in CRITICAL_ROLES.items() if not held.get(name)]
            out.append(_result(c, "warn" if missing else "ok",
                               f"Kimseye verilmemiş: {', '.join(missing)} (Evren'deki atamalar ve son 90 günde oturum "
                               "açanların Entra rolleri)." if missing else "Bütün kritik rollerin sahibi var."))
        elif c.id == "four_eyes":
            n = _n(v, "schema_people")
            out.append(_result(c, "ok" if n >= 2 else "warn",
                               f"Şema hazırlayan ya da onaylayan {n} kişi." if n >= 2 else
                               f"Şema hazırlayan ya da onaylayan {n} kişi var; hazırlayan kendi setini onaylayamaz, en az "
                               "iki kişi gerekir."))
        elif c.id == "task_channel":
            ch = v.get("default_channel")
            out.append(_result(c, "ok" if ch else "todo", f"Varsayılan kanal: {ch}." if ch else
                               "Varsayılan görev kanalı yok: kampanya ve kural görevleri açılamaz."))
        elif c.id == "notifications":
            n = _n(v, "routes_active")
            out.append(_result(c, "ok" if n else "warn", f"{n} etkin yönlendirme." if n else
                               "Yönlendirme yok: bildirimler yalnız Evren'deki zilde görünür, e-posta ve Teams gitmez."))
        elif c.id == "quality":
            n = _n(v, "rules_active")
            out.append(_result(c, "ok" if n else "todo", f"{n} etkin kural (taslakta {_n(v, 'rules_draft')})." if n
                               else "Etkin kalite kuralı yok: eksik ve tutarsız kayıtlar için görev açılmaz. Şablondan "
                                    "kural ekleyin."))
        elif c.id == "campaign":
            n = _n(v, "campaigns_active")
            out.append(_result(c, "ok" if n else "warn", f"{n} etkin kampanya." if n else
                               "Etkin kampanya yok: sahiplik onayı ve uygulama gözden geçirmesi dönemsel istenmiyor."))
        elif c.id == "lifecycle":
            n = _n(v, "lifecycle_products")
            out.append(_result(c, "ok" if n else "todo", f"Katalogda {n} ürün; işletim sistemi kataloğunda "
                               f"{_n(v, 'os_entries')} satır." if n else "Yaşam sonu kataloğu boş."))
        elif c.id == "freeze":
            n = _n(v, "freeze_periods")
            out.append(_result(c, "ok" if n else "info", f"{n} dondurma dönemi tanımlı." if n else
                               "Dondurma dönemi tanımlı değil (kurum kullanmıyorsa sorun değil)."))
        elif c.id == "pending_sets":
            draft, review, approved = _n(v, "sets_draft"), _n(v, "sets_in_review"), _n(v, "sets_approved")
            if review or approved:
                out.append(_result(c, "warn", f"{review} set onay bekliyor, {approved} set onaylandı ama "
                                              f"yayımlanmadı ({draft} taslak)."))
            else:
                out.append(_result(c, "ok" if not draft else "info",
                                   f"{draft} taslak set." if draft else "Bekleyen set yok."))
        elif c.id == "grc":
            links, controls = _n(v, "grc_links"), _n(v, "grc_controls")
            if links:
                out.append(_result(c, "ok", f"{links} Evren kontrolü GRC'ye bağlı."))
            elif controls:
                out.append(_result(c, "warn", f"GRC'de {controls} otomatik kontrol görülüyor ama hiçbiri bağlı değil."))
            else:
                out.append(_result(c, "info", "GRC Platformu bağlantısı kurulmamış ya da kontrol listesi okunmadı "
                                              "(docs/16)."))
        elif c.id == "backup":
            base, drill = v.get("backup_age_days"), v.get("drill_age_days")
            if base is None:
                out.append(_result(c, "todo", "Hiç başarılı yedek alınmadı."))
            elif base > 1 or drill is None or drill > 90:
                out.append(_result(c, "warn", f"Son yedek {base} gün önce; "
                                   + ("hiç tatbikat yapılmadı." if drill is None else f"son tatbikat {drill} gün önce.")))
            else:
                out.append(_result(c, "ok", f"Son yedek {base} gün, son tatbikat {drill} gün önce."))
    return out


def summary(results: list[dict[str, Any]]) -> dict[str, int]:
    """Durum başına sayı ve hazır oranı için toplam (bilgi satırları orana girmez)."""
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("ok", "warn", "todo", "info")}
    counts["total"] = counts["ok"] + counts["warn"] + counts["todo"]
    return counts
