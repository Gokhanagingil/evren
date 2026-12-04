# ADR-0107: GRC devri — Evren tarafı

- Durum: Kabul edildi
- Tarih: 04.12.2026
- Karar verenler: Mimari (G1, F2-18). Proje sahibi GRC'nin yapacaklarına karar vermeyi mimariye bıraktı (ADR-0095 eki);
  GRC deposunda çalışmak onun açık onayını ve depo erişimini ister.

## Kapsam süzgeci (ADR-0095)

1. **Tekil ve güvenilir CMDB'ye ya da tüketicilere veri sağlamaya hizmet ediyor mu?** Evet. Evren'in yüzeyini CMDB'nin
   işine indirir (kural 12) ve GRC'nin Evren'den aldığı veri ile Evren'in GRC'den okuduğu kararı tek belgede sabitler.
2. **Hangi uygulamanın işi?** Kontrolün tanımı, istisna, yapay zekâ sisteminin risk sınıfı ve zafiyet önceliklendirmesi
   GRC'nin işidir. Ölçüm, kanıt, CI verisi ve kendi yapay zekâ kullanımlarının teknik kapısı Evren'in işidir.
3. **Eleştiri.**
   - **Kontrollerde devredilecek bir şey yok.** ADR-0095 "eşik ve sonuç GRC'nin" diyordu. GRC'nin kontrol tanımında
     eşik alanı yok. GRC'nin kendi otomatik kontrolleri de Evren de "bir istisna = başarısız" kuralını uyguluyor ve GRC
     makine anahtarının yalnız GRC'nin otomatik saydığı kontrole sonuç yazmasına izin veriyor. Tanım ve karar zaten
     GRC'de. Sonucu yeniden hesaplamak için Evren'de bir şey değiştirmek gerekmez (ölçüm her sonuçla gidiyor).
   - **Lisans devredilmemeli.** GRC'de lisans hakkı, atama ve uyum için kaynak yok (tedarikçi ve sözleşme var).
     ADR-0095 bunu "GRC'nin tedarik ve sözleşme modülü isterse" koşuluna bağlamıştı. Bugün devretmek veriyi sahipsiz
     bırakır.
   - **Gerçek eksik yapay zekâ kapısındaydı.** GRC'de zengin bir yapay zekâ envanteri var (`ai_systems`: AB Yapay Zekâ
     Tüzüğü risk sınıfı, yaşam döngüsü, gözden geçirme, insan gözetimi). Evren'in kapısı ise kendi yerel etki
     değerlendirmesine bakıyordu; bu GRC'nin işinin Evren'de tekrarıydı.
   - **GRC tarafı tek sözcük ister ama onay gerekir.** `ai_systems` ve `policy_exceptions` kaynakları makine anahtarına
     kapalı. Evren, GRC açana kadar yerel değerlendirmeyle çalışır ve bunu açıkça söyler; açılınca kendiliğinden geçer.

## Karar

### 1. Devir sözleşmesi tek belgede

[docs/18-grc-devri.md](../18-grc-devri.md) konu başına GRC'nin ve Evren'in işini, GRC'den istenen değişiklikleri (G1–G6),
geçiş adımlarını, kaldırma planını ve kabul ölçütlerini tutar. GRC deposundaki değişiklikler öneridir; proje sahibinin
onayıyla yapılır.

### 2. Yapay zekâ kapısı GRC kaydını okur

- Kullanım politikada GRC'deki sistem koduna bağlanır: `uses.<kullanım>.grc_system` (ör. `YZS-0003`). Panelden,
  değişiklik setiyle ve dört gözle girilir; provası kapının kararını söyler.
- Bağlı kullanımda değerlendirmeyi GRC kaydı verir. Koşullar:
  - kayıt var;
  - risk sınıfı belirlenmiş ve yasaklı değil;
  - yaşam döngüsü pilot ya da üretim;
  - gözden geçirme tarihi geçmemiş;
  - yüksek riskte insan gözetimi tanımlı.
- Kullanımın Evren'deki durumu (açık, pilot, kapalı), onaylı model ve veri hassasiyeti Evren'de kalır. Bunlar hangi
  verinin hangi modele gittiğini belirleyen teknik ayardır, risk kararı değildir.
- Görev çalışanı GRC'deki envanteri saatte bir salt okunur yansıtır (göç 0106: `gov.grc_ai_system`, `gov.grc_ai_sync`).
  Yalnız kapının alanları alınır; insan gözetiminin metni değil, tanımlı olup olmadığı. Makine anahtarı yalnız görev
  çalışanında kalır (ADR-0061).
- Yansıma yoksa (GRC kaynağı açmamış: 403) ya da yedi günden eskiyse kapı yerel etki değerlendirmesine düşer. Karar
  kaynağı (`grc`, `local`, `local_fallback`) API'de ve Yapay zekâ sayfasında görünür. GRC boş liste dönerse önceki
  yansıma korunur.
- Yansıma varken kayıt GRC'de yoksa kullanım kapanır (kayıt silinmiş ya da kod yanlış).
- Öneri ucu, MCP, açıklama ve sorgu yardımcıları, YZ-01 ve politika provası aynı işlevi kullanır
  (`ai_governance.with_grc`, API'de `policy_state.ai_policy`).

### 3. Lisans Evren'de kalır

Lisans hakları, cihaza atamalar ve uyum Evren'de kalır; hak GRC'deki tedarikçi ve sözleşme koduna bağlanmaya devam eder
(ADR-0071). GRC bir lisans modülü isterse aktarılacak veri `sam.alm_license` (salt eklenir geçmişiyle) ve
`sam.alm_entitlement_asset`'tir. O gün ayrı karar gerekir.

### 4. Kaldırma

GRC canlıya geçince Evren'den kalkacaklar docs/18'deki tabloda yazılıdır:

- yerel yapay zekâ etki değerlendirmesi (geçiş adımı 6);
- ISO/IEC 42001 eşleme tablosu (GRC standart kütüphanesi bağlanınca);
- maruziyet modülü (GRC'nin zafiyet modülü canlıya geçince; kısıtlı duruş tablosu kalır);
- GRC'ye bağlı kurallarda kodsuz bulgu istisnası.

Tablolar genişlet → daralt göçüyle kalkar (ADR-0093).

## Sonuçlar

- GRC envanteri makine okumasına açıldığı gün Evren'in yapay zekâ kapısı GRC'nin risk kararına bağlanır. Kod
  değişikliği gerekmez; panelden kod girilir.
- Yerel değerlendirme geçiş dönemi için kalır. Kaldırıldıktan sonra GRC yedi günden uzun süre okunamazsa bağlı
  kullanımlar kapanır. Bu bilinçli bir tercihtir: tek doğruluk kaynağı GRC olur.
- GRC deposuna dokunulmadı; GRC'deki kaynak tanımları yalnız okundu.

## Bilinen sınırlar

- GRC tarafı simülatörle sınandı; GRC'nin `ai_systems` makine okuması açılmadan canlı kabul yapılamaz (U10).
- Simülatördeki alan adları GRC deposundaki `ai_inventory.py` tanımından alındı. GRC şemasını değiştirirse sözleşme
  sınaması bunu yakalamaz; GRC'de sözleşme sınaması önerilir (G6 ile birlikte).
- GRC'deki makine anahtarı tek ve geniştir (G5). Okuma kaynakları açıldıkça kapsamın daraltılması daha önemli hâle
  gelir.
- Evren'in beş yapay zekâ kullanımının GRC'de nasıl kaydedileceği (beş ayrı kayıt ya da tek sistem) GRC sahibinin
  kararıdır. Öneri: ayrı kayıt, çünkü risk sınıfları ayrışabilir.

## Gözden geçirilen seçenekler

- **Kapının GRC'yi her istekte canlı sorması:** GRC'ye her öneride ağ çağrısı; GRC kesildiğinde Evren'in yapay zekâ
  özellikleri anında durur. Reddedildi; saatlik yansıma ve yedi günlük güven süresi yeterli.
- **Yerel değerlendirmeyi hemen kaldırmak:** GRC kaynağı kapalıyken bütün kullanımlar kapanırdı. Reddedildi; geçiş
  adımlarıyla kaldırılır.
- **Model onayını da GRC'ye taşımak:** GRC envanterinde model ve tedarikçi var ama "onaylı model listesi" ve veri
  hassasiyeti eşiği yok. Hangi verinin hangi modele gideceği Evren'in teknik ayarıdır. Ertelendi; GRC isterse ayrı karar.
- **Lisansı devretmek:** GRC'de karşılığı yok (yukarıda). Reddedildi.
