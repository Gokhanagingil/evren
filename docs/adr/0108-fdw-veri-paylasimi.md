# ADR-0108: Uygulamalar arası veri paylaşımı — share_v1 (FDW)

- Durum: Kabul edildi
- Tarih: 04.12.2026
- Karar verenler: Proje sahibi (mimari yön: uygulamalar Foreign Data Wrappers ile bağlanır, üstte ortak arayüz) ve
  mimari (Evren tarafının biçimi)

## Bağlam

Proje sahibi Evren, GRC ve ITSM uygulamalarını (ve sonrakileri) PostgreSQL Foreign Data Wrappers ile bağlamayı ve en
üste ortak bir arayüz koymayı planlıyor; konfigürasyon yönetimi ekibi Evren'in kendi arayüzünü kullanacak. Uygulama başına
ayrı sözleşme yerine bu yapıya hazır olmak istiyor. Netleştirme: Evren'in içindeki akış aynı kalır; ITSM ve GRC'ye yalnız
CI bilgisi gider (ITSM'de olay kaydında CI seçimi, GRC'de destek sonu riskinde sunucu seçimi; ikisi de salt okunur).
Bağlantıları yönetecek ara uygulama düşünülüyor; Evren yalnız kendi tarafını hazırlar.

## Kapsam süzgeci (ADR-0095)

1. **Tekil CMDB'ye ya da tüketicilere veri sağlamaya hizmet ediyor mu?** Evet; tüketicilere CI bilgisi vermenin yolu.
2. **Hangi uygulamanın işi?** FDW ağı, ara uygulama ve ortak arayüz platformun işi. Evren'in işi üretici tarafı:
   paylaşım şeması, tüketici rolleri, satır kapsamı.
3. **Eleştiri.**
   - Sözleşme ortadan kalkmaz, biçim değiştirir: REST uçlarının yerini sürümlü bir şema alır. Tablolar doğrudan açılsaydı
     Evren'in metadata ile yapılan her şema değişikliği tüketicileri kırardı.
   - Kullanıcı kimliği FDW'den geçmez; Evren'de yetki API katmanındadır, veritabanında satır düzeyi güvenlik yoktur.
     Süzgeç tüketici uygulama düzeyinde olabilir, son kullanıcı düzeyinde olamaz.
   - Kurulum için Evren'in iç tipi (`meta.sysid`) gizli bir tuzaktı: tüketicide olmadığı için içe aktarma kırılırdı.

## Karar

1. **Sözleşme `share_v1` şemasıdır** (göç 0107): yalnız görünümler (`ci`, `ci_support`, `ci_redirect`, `ci_relation`,
   `ci_class`, `choice`, `consumer`, `contract`); yalnız yerleşik tipler; her görünüm ve sütun açıklamalı; makinece
   okunur katalog (`contract`). v1'de sütun kaldırılmaz, adı ve tipi değişmez (dondurulmuş sözleşme testi); kırıcı
   değişiklik `share_v2`. Belge: [docs/19](../19-veri-paylasimi.md).
2. **Erişim:** NOLOGIN okuyucu grubu `evren_share_reader` yalnız `share_v1` görünümlerini okur. Görünümler tablolara
   şemanın sahibiyle erişir; tüketici rolünün başka şemada yetkisi yoktur, yazamaz. Kısıtlı veri ve kişisel iletişim
   bilgisi sözleşmede yoktur.
3. **Satır kapsamı tüketici rolüne göre** (`meta.share_consumer`: kök sınıflar, sağlayıcı, müşteriler, emekli CI'lar).
   Süzgeç `meta.share_ci_scope` görünümünde, `current_user` ile; görünümler `security_barrier`. Emeklilik ve müşteri
   Evren'in tek tanımlarıyla aynıdır (testli). Kayıtlı olmayan rol hiçbir satır görmez.
4. **Tüketici rolleri istenen durumdan sahip rolüyle uygulanır** (`tools/share_consumers.py`, imajda
   `evren share-consumers`): parolasız giriş rolü (kurum sertifikası ve `pg_hba`), okuyucu grubuna üyelik, kayıt; tek
   işlem, hata varsa hiçbir şey değişmez; ayrıcalıklı ya da başka role üye rol reddedilir; dosyadan çıkan tüketici
   kapatılır (giriş kapanır, gruptan çıkar). Kayıt değişikliği denetim izine düşer (`share_consumer_*`). Panel yalnız
   gösterir (Sistem durumu → Veri paylaşımı); servislerin rol açma yetkisi olmaz.
5. **Politikaya bağlı değerler materyalize edilir:** işletim sisteminin katalog adı ve destek sonu kurum politikasından
   (panelden değişir) gelir; SQL görünümü bunu hesaplayamaz. Görev çalışanı saatte bir ve yürürlükteki politika
   değişince `gov.ci_support`'a yazar (Yaşam sonu radarıyla aynı eşleme ve durum hesabı); `computed_at` tazeliği söyler.
6. **Mükerrer birleştirme tüketiciyi kırmaz:** `ci_redirect` eski CI'ın geçerli karşılığını zincir sonuna kadar verir;
   emekli CI'ları görmeyen tüketiciye de görünür.
7. **FDW yalnız okuma içindir.** Yazma (kural 1) ve olay (Kafka, webhook) FDW'den geçmez; REST, Table API, MCP ve
   ServiceNow replikası kalır. Öteki uygulamaların verisinin Evren'e gelmesi (ters yön) ayrı adımdır: o uygulamanın
   paylaşım şeması bir kaynak gibi okunur (bağlayıcı → alım → uzlaştırma).

## Sonuçlar

- ITSM ve GRC Evren'in CI'larını salt okunur seçer; ayrı REST sözleşmesi gerekmez. Daha önce planlanan "ITSM sözleşmesi"
  (I1) bu şemaya dönüştü; I1'de yalnız donmuş süreç modülünün ITSM canlıya geçince kaldırılması kaldı.
- GRC bugün Table API'yi kullanıyor; FDW'ye geçmesi GRC sahibinin kararıdır, ikisi bir süre birlikte çalışabilir.
- Gerçek postgres_fdw ile uçtan uca sınama CI'da her değişiklikte çalışır.

## Bilinen sınırlar

- Okumaların kişi bazında izi Evren'de yoktur (kişi bilinmez); tüketici kaydeder.
- Evren veritabanı kapalıyken tüketicinin FDW sorgusu düşer (çalışma anı bağımlılığı); tüketici seçimi ertelemeli.
- Ad aramasında dizin yok (`ILIKE '%…%'`); büyük CMDB'de gerekirse trigram dizini (yeni eklenti, ayrı karar).
- Sertifikayla bağlantı ve ağ kurulumu canlı ortamda sınanacak (U10).
- Sınıfa özgü öznitelikler (ör. CPU, bellek) v1'de yok; gerçek bir tüketici isterse sözleşmeye sütun ya da görünüm
  olarak eklenir.

## Gözden geçirilen seçenekler

- **Tabloları doğrudan açmak:** en az iş, ama her şema değişikliği tüketiciyi kırar ve süzgeç konamaz. Reddedildi.
- **Çekirdek tablolarda satır düzeyi güvenlik (RLS):** Evren'in kendi servislerini de etkiler, yetki iki yerde olur.
  Reddedildi; süzgeç paylaşım görünümünde.
- **Mantıksal çoğaltma (tüketiciye kopya):** çalışma anı bağımlılığını kaldırır ama yalnız tablo yayınlar (görünüm
  değil) ve kopyada süzgeç değişince yeniden eşitleme gerekir. Ağır raporlama ihtiyacı doğarsa yeniden bakılır.
- **Merkezi sorgu motoru (ör. Trino):** kullanıcı kimliğini taşıyabilir ama işletmesi ağır yeni bir bileşen; üç
  uygulama için gereksiz. Ortak arayüzde kullanıcı bazlı yetki kritik hâle gelirse yeniden bakılır.
- **Tüketici rollerini API'den yönetmek:** API'ye rol açma yetkisi (CREATEROLE) vermek en az yetki ilkesine aykırı.
  Reddedildi; istenen durum + sahip rolü.
