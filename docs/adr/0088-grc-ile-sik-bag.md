# ADR-0088: GRC Platformu ile sıkı bağ — kritiklik, yaşam sonu sütunları, istisnanın GRC'deki karşılığı

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.7; plan F2-16). GRC deposundaki değişiklikler kurumun onayıyla (G1–G5).

## Bağlam

Proje sahibinin isteği: "GRC uygulaması ile sıkı bir ilişki içerisinde olması gereken yerleri belirle ve burada bir
eksiğimiz olup olmadığını kontrol et."

GRC Platformu deposu okundu, temas noktaları Evren'in mevcut kararlarıyla (ADR-0061, 0062, 0071, 0087) karşılaştırıldı.
Ayrıntılı tablo: `docs/16-grc-ile-sik-bag.md`. Evren tarafında dört eksik bulundu:

1. **İş uygulamasının kritikliği yoktu.**
   - GRC riskin etkisini CI'ın kritikliğinden alır. Evren'de kritiklik yalnız hizmet sınıflarındaydı (`busines_criticality`).
   - C1.6'nın kontrol listesi "uygulamanın kritikliği doğru mu?" diye sorduğu hâlde alan yoktu.
   - ServiceNow'da iş uygulamasının sütunu doğru yazımla `business_criticality`'dir; seçim listesi ayrıdır. Kaynaklar resmi
     form belgesi (etiket), topluluk ve sözlük dökümü (sütun adı). servicenow.com bu ortamdan açılamadı; doğrulama
     arama özetleri üzerinden yapıldı.
2. **Yaşam sonu tarihi GRC'ye gitmiyordu.**
   - GRC'nin yaşam sonu kuralları kurumun ServiceNow'undaki özel alanları (`u_os_end_of_support`, `u_end_of_support`) okur.
   - ADR-0061 bunun Evren'de "alan olarak geleceğini" yazmıştı. Z1.4 radarı kurdu ama Table API'ye sütun koymadı.
3. **Bulgu istisnası GRC'nin bilmediği bir istisnaydı.**
   - Kalite kuralının kontrol sonucunda istisnadaki bulgu sapma sayılmaz; kontrol "geçti" olur.
   - GRC'ye yalnız istisna sayısı gidiyordu: kim, ne zamana kadar, neden yoktu.
   - Daha önemlisi: sorumlunun "geçerli değil" kararı tetikleyiciyle kendiliğinden 180 günlük istisnaya dönüşüyordu. Sahip
     kendi bulgusunu istisna yapıp GRC kontrolünü geçirebiliyordu.
   - GRC'de bu kavramın karşılığı onaylı politika istisnasıdır (`policy_exceptions`: kod, kontrol, bitiş, onay).
4. **GRC'deki istisnanın süresi dolunca Evren'deki istisna sürüyordu.** İki sistem arasında bağ yoktu.

## Karar

1. **`cmdb_ci_business_app.business_criticality` metadata ile eklenir** (kural 6).
   - Seçim listesi: "1 - most critical" … "4 - not critical".
   - Hizmetteki `busines_criticality` ile birlikte yönetişim alanıdır: yalnız elle giriş ve ITSM yazar, keşif yazamaz
     (sınıfa özgü uzlaştırma kuralı).
   - ServiceNow ilk yüklemesi taşır; Table API ve replika gönderir.
   - Kanıt defterinde `partial`. Seçimler kurumdan kuruma değişir; kurum örneğinde `sn_metadata_export` ile denetlenir.
2. **Table API'de hesaplanan yaşam sonu sütunları** (Evren eki):
   - `evren_os_end_of_support`: işletim sisteminin geçerli destek bitişi.
   - `evren_end_of_support`: CI'ın kendi ürününün (yazılım ya da donanım modeli) geçerli destek bitişi.

   Kurallar:
   - Değer yaşam sonu kataloğundaki geçerli bitiştir (ek sözleşme varsa o); ürün eşlemesi radar ve kalite kuralıyla aynıdır.
   - Yalnız `sysparm_fields` ile açıkça istenince hesaplanır, sayfa başına tek sorguyla.
   - Sorguda kullanılamaz (400); CI dışı tablolarda yok sayılır.
   - `u_` adları kullanılmadı: o ad alanı kurumun ServiceNow özelleştirmesidir. GRC eşlemesi ayarla değişir (G1).
3. **GRC'ye bağlı kalite kuralında istisna GRC'deki politika istisnasına dayanır.** "Bağlı" demek, emekli olmayan bir
   `gov.grc_link` bağı var demektir.
   - **İstisna talebi:** sorumlunun "geçerli değil" kararı istisna değil talep olur (`exception_requested_*`).
     - Bulgu açık kalır, kontrolde sapma sayılır. Talep varken yeni görev açılmaz.
     - Görev ekranı bunu karar öncesinde söyler.
     - Konfigürasyon yöneticisi talebi istisnaya çevirir ya da reddeder (yeniden aç).
   - **İstisna GRC koduyla verilir** (`insight.finding.grc_exception`). Kodsuz istek 422 `grc_istisna_gerekli` döner.
   - **Kod GRC yansımasına karşı denetlenir.** Kod GRC'de olmalı, onaylı olmalı, aynı GRC kontrolüne bağlı olmalı ve süresi
     dolmamış olmalı; aksi 422 döner. Evren'deki istisna süresi GRC'deki bitişi aşmaz.
   - **Bağdan önce verilmiş kodsuz istisnaya** kod sonradan eklenebilir.
   - **Bağlı olmayan kuralda** davranış değişmez: "geçerli değil" doğrudan süreli istisnadır (ADR-0037).
4. **GRC politika istisnalarının yansıması** (`gov.grc_exception`):
   - Görev çalışanı saatte bir okur (`GET /api/tdr/policy_exceptions`). Makine anahtarı yalnız ondadır.
   - Okuma başarılıysa GRC'de onayı kalkan ya da bitişi geçen istisnaya dayanan Evren istisnası kalkar; bulgu yeniden açılır
     ve kural sorumluya görev açar.
   - Boş liste dönerse önceki yansıma korunur (yanlışlıkla toplu yeniden açma olmasın).
   - GRC bugün bu kaynağı makine anahtarına açmıyor (403). Nedeni durum satırına yazılır. Kod o zaman yalnız biçimce
     denetlenir; kanıtta "doğrulanmadı" (`grc_verified: null`) diye gider.
5. **Kontrol sonucu (GRC'ye bağlı kuralda):**
   - Sapma = açık bulgular + GRC kodu olmayan istisnalar.
   - Kanıt dosyası verilen bütün istisnaları taşır (`exceptions_granted`): CI, bitiş, veren, gerekçe, GRC kodu, GRC'deki
     durumu ve doğrulandı mı.
   - Talepler `provenance.exception_requests`, kodsuzlar `excepted_without_grc` olarak sayılır; gerekçe cümlesi bunları söyler.
   - Bağlı olmayan kuralın sonucu eskisi gibidir.

## Reddedilen seçenekler

- **Evren'in istisnayı GRC'de kendisinin açması** (GRC'ye `policy_exceptions` yazmak): istisna bir risk kararıdır; GRC'de
  onay akışıyla verilir. Evren karar yerini değiştirmez, karşılığını ister. Ayrıca GRC makine anahtarına yazma açmaz.
- **Kodsuz istisnayı yine geçti saymak, yalnız kanıta yazmak:** GRC'deki kontrol sonucu yanlış kalırdı; denetçi kanıt
  dosyasını açmadan istisnayı görmezdi. Sapma sayılması dürüst olandır.
- **`u_os_end_of_support` adlarını Evren'de kullanmak:** GRC eşlemesi ayarsız çalışırdı. Ama `u_` kurumun ServiceNow
  özelleştirmesinin ad alanıdır; Evren'in hesapladığı değer o alan değildir ve kurumdaki adlar da bilinmiyor.
- **Sunucu ve veritabanı için kritiklik alanı:** ServiceNow'da bu sınıflarda alan yok. Evren CI'ın kritikliğini taşıdığı
  hizmetten türetir (P1.4). İleride Table API'ye hesaplanan sütun olarak verilebilir; bugün GRC bunu istemiyor.

## Sonuçlar

- GRC'deki kontrol sonucu Evren'deki istisnalarla tutarlı olur: her istisna ya GRC'de onaylıdır ya sapmadır.
- Sahip kendi bulgusunu GRC'ye bağlı kuralda istisna yapamaz.
- **Davranış değişikliği:** GRC'ye bağlı kuralda bağdan önce verilmiş kodsuz istisnalar bu sürümle sapma sayılır. Kontrol
  sonucu "geçti"den "başarısız"a dönebilir. Konfigürasyon yöneticisi bu istisnalara GRC kodunu ekler.
- GRC tarafında gerekenler (öneri): G1 eşleme ayarı, G2 haftalık tam senkron, G3 istisnalara makine okuması. İleride G4
  (bulgu, erişim gözden geçirmesi ve denetim evreninde CI bağı) ve G5 (makine kimliğinin kapsamı).
- Bilinen sınırlar:
  - GRC Platformu ile canlı kabul yapılmadı (U10). Sınamalar GRC'nin kurallarını taşıyan simülatörle yapıldı.
  - Yansıma yokken kodun GRC'de var olduğu bilinmez.
  - Yaşam sonu sütunları katalogdaki ürünle sınırlıdır; eşlenmeyen CI'da boş döner.
  - Test sunucusunda (yerel giriş) GRC'nin Evren'i okuması Entra'yı ya da ayrı bir kararı bekler (docs/16).
- Sınama:
  - Table API sözleşmesi: kritiklik ve yaşam sonu sütunları; sorguda ve CI dışı tabloda davranış.
  - API: talep, kod zorunluluğu, yansıma denetimi, süre sınırı, sonradan kod ekleme, bağsız kuralda eski davranış, yetki.
  - Görev çalışanı: 403'te durum satırı; okununca yansıma; süresi dolanın yeniden açılması; boş listede koruma; kontrol
    sonucu ve kanıt dosyası.
  - PostgreSQL yetkileri ve tarayıcı (klavyeyle talep ve GRC kodu).
