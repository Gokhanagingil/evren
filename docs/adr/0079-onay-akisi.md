# ADR-0079: Süreç uygulaması 2 — onay akışı (ServiceNow sysapproval_approver deseni)

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (E1.3; plan F4-06)

## Bağlam

E1.2 (ADR-0078) değişikliğin Yetkilendirme → Planlandı geçişini bilinçli olarak kilitledi: onaysız değişikliğin
planlanması denetim açığı olurdu. E1.3 bu kilidi bir onay akışıyla açar.

Evren'de onay kuralı zaten vardı: Z1.3'ün değişiklik politikası (ADR-0067; `metadata/change_risk.yaml` → `approval`).
Kural şunları söyler:

- risk düzeyinde onay gerekli mi;
- onaylayan gruplar hangileri;
- standart değişiklik önceden onaylıdır.

O adımda Evren yalnız ServiceNow'daki onayla karşılaştırıyordu ("onay eksik"). Evren'in kendi değişiklik kayıtlarına bu
kural ilk kez uygulanıyor.

Herkese açık belgelerden doğrulananlar:

- Reddedilen normal ya da acil değişiklik Yeni'ye döner; tür değiştirilip yeniden gönderilebilir.
- Assess ya da Authorize'dan Yeni'ye dönüş akışı yeniden başlatır ve bekleyen onayları iptal eder ("State model and
  transitions").
- `sysapproval_approver`: `approver`, `sysapproval` (onaylanan kayıt), `document_id`, `source_table`, `state`,
  `comments`.

Topluluk kaynaklarından (doğrulanmadı): bir onaycı reddedince aynı tur içindeki bekleyen onaylar "No longer required"
olur. Onay satırının durum değerleri (requested, approved, rejected, not_required, cancelled) kurum örneğinden
doğrulanmalıdır (U10).

## Karar

### 1. Onay metadata'dan (`task_model.yaml` sürüm 3; kural 6)

- Durumun `approval` tanımı: `{policy, on_reject}`.
  - `policy`: kimin onaylayacağını belirleyen kurum politikası. Bugün tek değer `change_risk`; risk düzeyine göre onay
    gerekli mi ve hangi gruplar (Z1.3 kuralı, yeniden kullanılır).
  - `on_reject`: reddedilen kaydın döneceği durum.
- Yetkilendirme (-3): `approval: {policy: change_risk, on_reject: -5}`.
- Doğrulayıcının reddettikleri:
  - onay isteyen durumdan onaylı (`approval: true`) bir geçiş yoksa;
  - `on_reject` oradan izinli, onaysız bir geçiş değilse;
  - onay kapalı bir durumda isteniyorsa;
  - politika tanınmıyorsa.

### 2. Akış

**Onay isteyen duruma giriş.** Risk, Z1.1'in hesabıyla bulunur: kaydın etkilenen CI'ları, planlı pencere, tür ve
ServiceNow'daki etkin değişikliklerle çakışma. Sonuca göre:

- **Onay gerekir:** onaylayan her grup için bir onay satırı açılır (`requested`). Satır risk düzeyini ve gerekçe
  cümlesini taşır. Kaydın `approval` alanı "istendi" olur ve iş notuna "Onay istendi" yazılır. Politikada grup yoksa
  tek satır açılır; satır Onaylayıcı rolündeki herhangi birine açıktır.
- **Onay gerekmez** (standart değişiklik ya da politikanın onay istemediği düzey): kayıt onaylı geçişle kendiliğinden
  Planlandı'ya geçer. `approval` alanı "gerekmiyor" olur ve neden iş notuna yazılır.

**Karar** (`POST /api/v1/records/{numara}/approvals/{satır}`):

- `approval/write` izni gerekir (Onaylayıcı rolü).
- Grup satırında karar veren o grubun üyesi olmalıdır: ServiceNow grup üyeliği ya da Entra grubunun eşlendiği grup.
- **Dört göz:** kaydı açan, onaya gönderen ve kayda atanan kişi karar veremez. Ret denemesi güvenlik olayı olarak
  yazılır.
- Ret gerekçesi en az 10 karakterdir; onayda not isteğe bağlıdır.
- Karar verilmiş ya da eski tura ait satır `409` döner.

**Sonuç:**

- Bütün satırlar onaylanınca kayıt onaylı geçişle Planlandı'ya geçer; `approval` "onaylandı" olur.
- Bir ret kaydı reddeder: bekleyen öbür satırlar "artık gerekmiyor" olur, kayıt `on_reject` durumuna (Yeni) döner,
  `approval` "reddedildi" olur. Gerekçe iş notuna yazılır.
- Yeniden gönderim yeni bir tur açar (`iteration`); eski turlar kayıtta kalır.

**Elle çıkış.** Onay durumundan onaysız bir geçişle çıkılırsa (Yeni'ye dönüş, iptal) bekleyen satırlar iptal edilir
(`cancelled`) ve `approval` "istenmedi" olur.

**Kilit.** Onay tamamlanmadan onaylı geçiş elle yapılamaz (`409 onay_gerekli`).

### 3. Saklama (göç 0076)

- `itsm.sysapproval_approver` (ServiceNow adıyla) şu alanları taşır:
  - `sysapproval`, `source_table`, `group`, `approver` (karar verenin `sys_user` kaydı), `state`;
  - `iteration`, `level`, `reason`, `requested_by`;
  - `comments`, `acted_by`, `acted_at`.
- Satır silinmez. Karara bağlanan satır değişmez. Kayıt, grup, tur, onaya gönderen ve istenme gerekçesi hiç değişmez.
  Tetikleyici bunları tablonun sahibine karşı da durdurur.
- Kısıtlar:
  - onaylanan ya da reddedilen satırda karar veren ve an zorunludur;
  - ret gerekçesiz olamaz.
- **Rol:** Onaylayıcı (`evren_approver`, Entra `Evren.Approver`).
  - Okuyucu rolünü kapsar: değişikliğin CI'larını ve hizmetlerini görür.
  - Süreç kayıtlarını okur ve onayda karar verir.
  - Kaydı değiştiremez.
- Uzlaştırıcı ve salt okuyucu onayları görmez; denetçi salt okunur kullanıcı okur.

### 4. API ve ekran

- **API:**
  - Ayrıntıda `approvals`: grup, durum, tur, risk, gerekçe, karar veren, not, karar anı, `can_decide`, `block` (neden
    karar veremediğiniz).
  - `GET /api/v1/approvals?view=mine|open|decided`: onay kutusu.
  - `/me` → `can.approve`.
- **Ekran:**
  - Kayıt panelinde **Onaylar** bölümü: son tur ve önceki turlar; **Onayla** ve **Reddet** pencereleri.
  - İşlerim → **Onaylar** sekmesi: bana bekleyen, bütün bekleyenler, son kararlar. Satır kaydı açar.

## İtirazlar ve yapılmayanlar

- **ServiceNow'daki onay motoru (approval rules, workflow/flow) kopyalanmadı.** Kim onaylar sorusunu Z1.3'ün kurum
  politikası yanıtlıyor. Aynı kuralı ikinci bir yerde tanımlamak iki doğruluk kaynağı yaratırdı. Kural panelden
  değişiklik setiyle (dört göz) değişir.
- **"Hepsi" ya da "herhangi biri" seçeneği eklenmedi.** Grup içinde herhangi bir üye karar verir; gruplar arasında
  hepsi gerekir. Bu ServiceNow'un yaygın değişiklik onayı (CAB grubu) davranışıdır. Kurum başka bir kural isterse
  politikaya eklenir.
- **Teams ve e-postadan etkileşimli onay bu adımda yok** (E1.10). Onay isteğinin bildirimi de o adımla birlikte gelir.
  Bugün onaycı Onaylar sekmesine bakar.
- **ServiceNow'a yazılmaz** (kural 11). Evren'in kendi değişiklik kayıtları içindir. ServiceNow kayıtlarının onayı Z1.3
  karşılaştırmasında kalır.
- **Onaydan sonra kaydın değişmesi onayı geçersiz kılmıyor.** ServiceNow da varsayılan olarak bunu yapmaz. Önemli alan
  değiştiğinde yeniden onay istemek, E1.5'in alan değişikliği geçmişiyle birlikte değerlendirilecek. (Güncelleme 02.12.2026, E1.5: değerlendirildi — yeniden onay gerekir; E1.5 onaydan sonra değişen içeriği gösterir, zorunlu yeni tur E1.5b'de, F4-12; ADR-0082.)
- **Gecikme yönetimi yok:** karar bekleyen onaya hatırlatma ve süre aşımında tırmanma yok. E1.4'ün iş süresi
  hedefleriyle gelecek.

## Sonuçlar

- Normal ve acil değişiklik artık uçtan uca yürür: Yeni → Değerlendirme → Yetkilendirme (onay) → Planlandı →
  Uygulama → Gözden geçirme → Kapandı.
- Kim, ne zaman, hangi gerekçeyle onayladı ya da reddetti silinmez biçimde kayıtta durur.
- **Sınırlar:**
  - Risk hesabı, onaya gönderenin CI görünürlüğüyle yapılır; gerekçe cümlesi gönderenin gördüğü hizmet adını
    taşıyabilir.
  - Grup üyeliği ServiceNow'dan gelen ya da Entra'dan eşlenen gruplarla sınırlıdır.
  - Onay satırı durum değerleri kurum örneğinden doğrulanmalı (U10).
