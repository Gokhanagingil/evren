# ADR-0086: Ağ (VLAN, IP ağı), sertifika ve lisansın CI'lara atanması

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.5; plan F1-36)

## Bağlam

Proje sahibinin isteği: "CMDB'de lisansları, SSL sertifikalarını, network VLAN'larını kayıt altına alabilmeli ve bunu ilgili
CI'larla ilişkilendirebilmeliyim. Böylece test VLAN'ından olup üretim için kullanılan sunucu olup olmadığını kontrol
edebilirim."

Herkese açık ServiceNow belgelerinde durum şöyle:

- **VLAN:** temel modelde `cmdb_ci_vlan` sınıfı bulunamadı. Store uygulamasındaki `cmdb_vlan_configuration` tablosu VLAN
  numarası, CI, etiket, tür ve isteğe bağlı alt ağı tutar; bir CI sınıfı değildir. Yük dengeleyiciye özgü `cmdb_ci_lb_vlan`
  ayrıca vardır. Evren'de `cmdb_ci_vlan` U4.1'den beri Evren tanımıdır (kanıt defterinde "bulunamadı", `verify: true`).
- **Sertifika:** `cmdb_ci_certificate` vardır (Certificate Inventory and Management). Alanlar: `subject_common_name`,
  `issuer_common_name`, `fingerprint` (sertifika başına tekil, kimlik için zorunlu), `valid_from`, `valid_to`,
  `signature_algorithm`, `key_size`. Keşif sertifikayı kullanan CI'a `cmdb_rel_ci` ile bağlar; topluluk yazısında tip
  "Used by::Uses" olarak geçer, yönü resmi belgede görülmedi.
- **Lisans ataması:** ServiceNow SAM'de hak (`alm_license`) cihaza "Device Allocation" (`alm_entitlement_asset`:
  `licensed_by`, `allocated_to`, `quantity`) ile atanır; atamaların toplamı hakkı aşmaz.

## Karar

1. **Sertifika sınıfı** `cmdb_ci_certificate` metadata ile eklenir (kural 6). Alanlar ServiceNow adlarıyla; tarihler
   `glide_date_time`. Kimlik `fingerprint`; sınıf anahtarı olarak normalleştirilir (iki nokta, boşluk ve büyük harf farkı
   aynı sertifika; 32 onaltılık rakamdan kısa değer anahtar olmaz).
2. **VLAN** `cmdb_ci_vlan` kalır (ServiceNow'a yansıtılmaz). Evren uzantısı `subnet` alanı eklenir: ayrı IP ağı CI'ı açmadan
   "bu sunucu hangi VLAN'da?" sorusu IP adresinden yanıtlanır. Birden çok alt ağ için VLAN → IP ağı (Contains) ilişkisi
   kullanılır; amacı boş IP ağı onu içeren VLAN'ın kullanım amacını alır. VLAN numarası yerleşke başına tekrar ettiği için
   kimlik değildir: önce korelasyon kimliği, sonra ad.
3. **CI'ın ağı** iki yoldan bulunur:
   - açık bildirim: VLAN → CI "Members::Member of" ilişkisi;
   - IP adresini içeren **en dar** alt ağ (eşit genişlikte VLAN önce).

   Geniş bir üretim bloğunun içindeki test alt ağındaki sunucu test ağındadır; blok ayrıca sayılmaz.
4. **İki kalite kuralı türü** (göç 0083):
   - `network_mismatch`: CI'ın kullanım amacı (`used_for`) ile ağının amacı seçilen ikiliye uyuyorsa bulgu. Şablonlar:
     "Test ağındaki üretim sunucusu" ve tersi "Üretim ağındaki test sunucusu". Eşleşme sorgusu CI başına alt sorgu
     çalıştırmaz: adayların IP'si ve ağlar bir kez çevrilir (`meta.try_inet`).
   - `certificate_expiry`: geçerlilik bitişi geçmiş ya da seçilen gün (0–365) içinde. Bulgu kalan günü ve kullananları
     yazar. Kullanan, ilişkinin iki yönünden de sayılır; keşif tipi ters yazabilir.
   - Sertifikanın sahibi boşsa görev, sahibi olan ilk kullanan CI'ın sorumlusuna açılır (`steward`). Görev metni bunu söyler.
5. **CI ayrıntısı:** "Ağ" satırı (ağ, VLAN numarası, alt ağ, kullanım amacı, nasıl bulunduğu; amaç CI'ınkinden farklıysa
   söylenir), sertifika satırı (sertifika CI'ında geçerlilik; başka CI'da kullandığı sertifikalar, önce süresi dolanlar)
   ve lisans atamaları (yalnız lisans okuma yetkisi olana). "Bitiyor" eşiği etkin sertifika kuralının gün sayısıdır.
6. **Lisans ataması** `sam.alm_entitlement_asset` tablosunda tutulur (göç 0084; ServiceNow adları `licensed_by`,
   `allocated_to`, `quantity`).
   - **Cihaz:** kurulum ve çekirdek ölçütünde bilgisayar (yazılım CI'ına değil); host ölçütlerinde sanallaştırma sunucusu.
     Çekirdek ölçütünde adet verilmezse cihazın çekirdek sayısı alınır.
   - **Sınır:** toplam atama hakkı aşamaz. Hak satırı kilitlenir, eşzamanlı iki atama birlikte aşamaz. Hakkın adedi
     atanandan aşağı indirilemez.
   - **Kayıt:** atama silinmez, gerekçeyle kaldırılır. Hakkın geçmişine `allocate` ve `deallocate` olarak yazılır.
     Tetikleyici, kaldırılmış atamanın ve atamanın hakkıyla CI'ının değişmesini engeller.
   - **Uyum** okuma anında hesaplanır, saklanmaz. Atama yapılmamış ürün izlenmez (kurum o ürünü cihaza atamıyor olabilir).
     Yapılmışsa şunlar sayılır ve CI listesine iner (`lisans.<ürün>.atamasiz|kullanmayan|atanmis`):
     - ürünü kullanıp ataması olmayan cihaz;
     - hakkı atanmış ama ürünü kullanmayan cihaz (geri alınabilir hak);
     - süresi dolan ya da emekli hakta ya da emekli CI'daki atama;
     - hakkı aşan atama.

## Sonuçlar

- Konfigürasyon yöneticisi VLAN'ı, IP ağını ve sertifikayı elle (CI oluştur) ya da CSV ile kaydeder. İlişkiler CI
  sayfasından eklenir; ağ üyeliği çoğu zaman IP adresinden kendiliğinden çıkar.
- Kural sonuç üretebilmek için VLAN ve IP ağının kullanım amacının girilmesini bekler. Amacı boş ağ kuralda sayılmaz
  (yanlış bulgu yerine sessiz); CI ayrıntısı bunu "kullanım amacı girilmemiş" diye söyler.
- Sertifika için bugün otomatik kaynak yok. ServiceNow Certificate Inventory ya da bir tarayıcı kaynağı bağlandığında
  eşleme dosyası eklenir. Replika kapsamında sertifika kapalıdır (ServiceNow'da Certificate Inventory doluyorsa iki
  yazan olur).
- Bilinen sınırlar:
  - Atama yalnız tek tek yapılır (toplu atama CSV'si sonraki adım).
  - Kullanıcı ataması (`alm_entitlement_user`) yok.
  - VLAN–IP üyeliği yalnız `ip_address` alanındaki tek adrese bakar; çok adresli CI'larda ağ adaptörleri sonraki iş.
- Sınama: çekirdek (kural doğrulama, parametre sayısı, Türkçe cümle, parmak izi anahtarı, atama durumu), PostgreSQL
  (VLAN alt ağı ve üyelik, en dar ağ, ters kural, taşınınca kapanış; sertifika kullananlar ve sahibe yönlendirme), API
  (CI ayrıntısı, kural önizlemesi, atama sınırları, kapsamlar, yetki), tarayıcı (klavyeyle atama ve kaldırma, CI ağ
  satırı), yetki sınamaları (göç 0084).
