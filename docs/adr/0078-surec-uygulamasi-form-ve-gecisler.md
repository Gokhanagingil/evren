# ADR-0078: Süreç uygulaması 1 — form, güncelleme ve durum geçişleri metadata'dan

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (E1.2; plan F4-06)

## Bağlam

E1.1 (ADR-0077) süreç kayıtlarının veri modelini kurdu. O adımda kayıt açılabiliyor ve not eklenebiliyordu; form,
güncelleme ve durum değişikliği yoktu.

F4-06'nın hedefi şudur: kayıt türü, form, onay akışı ve iş süresi hedefi kod yazmadan, metadata'yla kurulur. Böylece İK
ve idari işler gibi birimler aynı platformu kullanır. E1.2 bunun ilk parçasıdır: form, güncelleme ve durum geçişleri.

ServiceNow'da bu davranış üç yerden gelir:

- form bölümleri (form layout);
- durum modeli ve izinli geçişler;
- zorunlu alanlar: UI policy ve veri politikası.

Bunların bir kısmı istemci tarafı betiktir (client script, UI policy script).

Herkese açık belgelerden doğrulananlar:

- **Olay:** çözülen olay yeniden açılınca "In Progress" durumuna döner ve yeniden açılma sayısı tutulur. Kapanan olay
  yeniden açılamaz ("Reopening an incident").
- **Değişiklik:** normal değişiklik bütün durumlardan geçer; acil değişiklik Assess'i atlar. Review'daki değişiklik
  iptal edilemez. Assess ve Authorize'dan New'e dönülebilir ("State model and transitions").
- **Problem:** çözümde çözüm kodu zorunludur (veri politikası). Kapanan problem yeniden analize (Root Cause Analysis)
  alınabilir ("Resolve and complete a problem").

Olayda çözüm kodu ve notunun zorunlu olduğu belgede açıkça yazmıyor; aşağıda Evren kuralı olarak işaretlendi.

## Karar

### 1. Süreç tanımı metadata'da (`metadata/task_model.yaml`, sürüm 2; kural 6)

Bütün tanımlar bildirimseldir; betik yoktur.

- **`form`:** sınıfın formu bölümlerden oluşur (başlık ve alan sırası).
  - Formu olmayan sınıf, zincirdeki ilk tanımlı formu kullanır. Hiçbiri tanımlamadıysa bütün alanlar tek bölümde
    gösterilir.
  - Doğrulayıcı: zorunlu ve yazılabilir her alan, ayrıca durumların istediği her alan formda olmalıdır. Yoksa ekrandan
    doldurulamaz.
- **Durum kuralları:**
  - `requires`: bu duruma girerken ve bu durumdayken dolu olması gereken alanlar. Bu, UI policy'nin bildirimsel
    karşılığıdır.
  - `stamp`: bu duruma girince sistemin doldurduğu salt okunur alanlar. Zaman alanına o an, metin alanına kişi yazılır
    (ör. `resolved_at`, `resolved_by`).
  - Kapalı (inactive) duruma girince `closed_at` ve `closed_by` her sınıfta yazılır.
- **`transitions`:** izinli geçişler (`from` → `to`).
  - `when`: yalnız alan belirli değerlerdeyse geçerli (ör. değişiklik türü).
  - `approval`: geçiş elle yapılamaz; onay akışı yapar (E1.3).
  - `reopen`: yeniden açma. Durum damgaları ve kapanış bilgisi temizlenir; `reopen_count` alanı varsa artar.
  - Kapalı durumdan yalnız yeniden açma geçişi çıkabilir. Bunu doğrulayıcı zorlar.
- **Tanımlanan kurallar:**
  - Olay: Beklemede durumu `hold_reason` ister. Çözüldü durumu `close_code` ve `close_notes` ister; bu Evren kuralıdır.
    Çözülen olay yeniden açılır; kapanan olay açılamaz.
  - Değişiklik: tür zorunludur. Geçişler türe göredir. Yetkilendirme → Planlandı onaylıdır. Kapanış `close_code` ve
    `close_notes` ister.
  - Problem: Çözüldü ve Kapandı `resolution_code` ister; kapanan problem yeniden analize alınır.
  - Katalog görevi, talep ve talep kalemi: açık durumlar arasında serbest; kapalıdan çıkış yok.
  - Yeni alanlar: olayda `hold_reason` ve `reopen_count`; değişiklikte `close_code`; problemde `resolution_code`,
    `resolved_at` ve `resolved_by`. Değerleri kurum örneğinden doğrulanmak üzere `verify: true` işaretli.

### 2. Kayıt açılışı

Kayıt yalnız ilk durumda ya da ilk durumdan elle geçilebilen bir durumda açılır. Örneğin ilk aramada çözülen olay
"Çözüldü" olarak açılabilir. Onaylı ya da yeniden açma geçişiyle varılan duruma doğrudan açılış yoktur. Böylece normal
değişiklik "Planlandı" olarak açılıp onayı atlayamaz.

### 3. Güncelleme (`PATCH /api/v1/records/{numara}`)

- **İyimser eşzamanlılık:** istemci okuduğu sürümü (`mod_count` = `sys_mod_count`) gönderir. Kayıt arada değiştiyse
  `409 kayit_degisti` döner ve arayüz kaydı yeniler. Böylece kimse başkasının değişikliğini fark etmeden ezmez.
  Güncelleme `WHERE sys_mod_count = …` ile ikinci kez korunur.
- **Değerler** modelden denetlenir (`coerce`). Hesap çekirdektedir (`plan_update`): geçiş, zorunlu alanlar, damgalar,
  kapanış ve yeniden açma, öncelik (etki × aciliyet). Değişmeyen değer yazılmaz.
- **Hata kodları:**
  - `409 onay_gerekli`: onaylı geçiş;
  - `409 kapali_kayit`: kapalı kayıtta yeniden açma dışı değişiklik;
  - `422 gecersiz_kayit`: izinsiz geçiş (izinli geçişler mesajda), eksik zorunlu alan, kendini gösteren üst kayıt,
    bilinmeyen başvuru;
  - `422 degisiklik_yok`: değişen alan yok.
- **Etkilenen CI:** CI değişince yeni CI etkilenen CI'lara eklenir.
- **İş notu:** güncellemeyle birlikte iş notu eklenebilir.

### 4. API ve ekran

- **API:**
  - `GET /api/v1/record-forms/{sınıf}`: bölümler, alan tanımları (seçimler, başvuru tablosu, zorunlu, salt okunur),
    durumlar ve zorunlu alanları, açılışta seçilebilen durumlar.
  - Kayıt ayrıntısında `form`, `moves` (izinli sonraki durumlar; onaylı, yeniden açma, zorunlu alanlar) ve `editable`.
- **Ekran (Kayıtlar):**
  - **Yeni kayıt** formu metadata'dan gelir. Bölümler, zorunlu alan işareti ve seçilen durumun zorunlu alanları vardır.
  - Başvuru seçiciler: kişi ve grup referans tablosundan, CI CMDB aramasından (okuma yetkisiyle), kayıt süreç
    kayıtlarından.
  - Kayıt panelinde alanlar form bölümleriyle gösterilir. **Düzenle** penceresi yalnız değişen alanları gönderir.
  - Durum düğmeleri izinli geçişlerden gelir:
    - zorunlu alanı olmayan ileri geçiş tek tıkla yapılır;
    - zorunlu alanlı, kapatan ya da yeniden açan geçiş pencere açar (zorunlu alanlar ve iş notu);
    - onaylı geçiş kilitlidir ve "onay akışıyla" yazar.

## İtirazlar ve yapılmayanlar

- **Form tasarımcısı (sürükle bırak) ve istemci betiği yok.** Form ve kurallar bildirimseldir. Betik hem güvenlik yüzeyi
  hem denetlenemez davranış olurdu (CSP `script-src 'self'`).
- **Süreç tanımının panelden değişiklik setiyle düzenlenmesi bu adımda yok.** Tanım bugün metadata dosyasında ve PR'la
  değişir (kural 6). F4-06'nın "kod yazmadan, panelden" kısmı E1.4'te iş süresi hedefleriyle birlikte gelecek: aynı
  set_policy / değişiklik seti deseni, dört göz.
- **Onaylı geçiş elle açılmadı.** E1.3'e kadar normal ve acil değişiklik Yetkilendirme'de bekler. Bu bilinçli bir
  kilittir; onaysız değişikliğin planlanmasına izin vermek denetim açığı olurdu.
- **Alan değişikliklerinin ayrı geçmişi bu adımda yok** (E1.5, ortak denetim izi). Şimdilik kim ve ne zaman bilgisi
  kayıttadır: `sys_updated_by/on`, `sys_mod_count`, çözülme ve kapanış damgaları, iş notları.
- **Kapalı kaydın değişmezliği API'de zorlanır, veritabanında değil.** Veritabanı silmeyi, sınıf, numara ve açılış
  değişikliğini zaten durdurur. Alan düzeyinde kapalı kayıt kilidi E1.5'in denetim iziyle birlikte değerlendirilecek. (Güncelleme 02.12.2026, E1.5: kilit veritabanına kondu — kapalı kayıtta yalnız yeniden açma ve not damgası geçer; alan geçmişi `itsm.sys_audit`'te; ADR-0082.)
- **Etkilenen CI listesinin düzenlenmesi (ekleme, çıkarma) yok.** Ana CI değişince listeye eklenir; ayrı düzenleme pilot
  kapsamıyla (E1.7) gelir.

## Sonuçlar

- Yeni bir süreç (ör. İK talebi) metadata'ya sınıf, form, durum ve geçiş eklenerek kurulur; kod ve DDL gerekmez.
- ServiceNow'dan gelen ekip aynı durum ve alan adlarını görür. Eksik kod ve not, onaysız planlama ve kapalı kaydı
  değiştirme gibi kural dışı geçişleri sistem durdurur.
- **Sınırlar:**
  - Bekleme nedeni, problem çözüm kodu ve değişiklik kapanış kodu değerleri kurum örneğinden doğrulanmalı (U10).
  - Olay çözümünde kod ve not zorunluluğu Evren kuralıdır; kurumun ServiceNow ayarıyla karşılaştırılmalı.
