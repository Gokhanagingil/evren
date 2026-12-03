# Raporlar ve kontroller

## Gölge mod raporu

[Gölge Mod Raporu](#/golge-mod), mevcut CMDB (ServiceNow) ile Evren'in gözlemlerini karşılaştırır: keşfin görmediği kayıtlar, CMDB'de olmayan keşif kayıtları, olası mükerrerler. Rapor değiştirilemez kanıt olarak kaydedilebilir.

Olası mükerrerler CI listesinde **Mükerrer adayı** kapsamında da görünür. Raporda bir kayda tıklayınca CI paneli açılır; iki CI'ı oradaki **Mükerrer giderme** bölümünden birleştirirsiniz. Yanlış birleştirilmiş kaydı ise **Ayır…** ile ayırırsınız ([Eşleştirme kararları](kilavuz:eslestirme)).

## GRC kontrolleri

[GRC Kontrolleri](#/kontroller) GRC Platformu'na giden CMDB kontrollerinin sonucudur. Bir kaynağın verisi eksik toplandıysa sonuç "kesin değil" olur; bu bilerek böyledir.

Bir kontrolü GRC Platformu'na bağlamak için satırı açın ve **GRC kontrolüne bağla…** düğmesine basın:

1. GRC'deki otomatik kontrolü seçin. Listede yalnız GRC'nin otomatik kontrolleri vardır; bir GRC kontrolüne tek Evren kontrolü bağlanır.
2. Sıklığı seçin (günlük, haftalık, aylık).
3. Gerekçeyi yazın (ör. denetim planı).

Bundan sonra sonucu ve kanıt dosyasını Evren kendisi gönderir. Kalite kuralı ve kampanyaları **Kalite kuralı veya kampanya ekle…** ile bağlarsınız. Kampanya sonucu, çalışma sonuçlanınca bir kez gider.

Satırın panelinde şunları görürsünüz:

- son gönderim ve GRC'deki kayıt ile bulgu numarası;
- kanıt özetinin iki sistemde aynı olup olmadığı;
- reddedilen gönderimin nedeni.

**Şimdi gönder…** ara sonuç gönderir. **Duraklat…** gönderimi bekletir. Bağ kurmak ve değiştirmek Platform operatörünündür.

GRC'ye bağlı bir kalite kuralında "geçerli değil" kararı istisna talebidir; istisnayı GRC'deki politika istisnasının koduyla Konfigürasyon yöneticisi verir ([CMDB sağlığı](kilavuz:saglik)).

## Yetkisiz değişiklikler

Onaylı bir değişiklik kaydı olmadan yapılan değişiklikler CI listesinde **Yetkisiz değişiklik** kapsamında ve [Anomaliler](kilavuz:anomaliler) sekmesinde görünür. Veri sorumlusu inceleyip kapatır veya **Yanlış alarm…** olarak işaretler. Onaylı kayıt sonradan gelirse kendiliğinden kapanır.

## Öteki raporlar

- Yaklaşan değişikliklerin riski, plan taslağı ve "ya şöyle olursa?": [Değişiklik ve risk](kilavuz:degisiklikler).
- Desteği biten bileşenler ve hizmet maliyeti: [Yaşam sonu ve maliyet](kilavuz:yasam-sonu-maliyet).
- CMDB'nin sağlık puanı: [CMDB sağlığı](kilavuz:saglik). Lisans uyumu: [Lisanslar](kilavuz:lisanslar). Güvenlik önceliği: [Maruziyet](kilavuz:maruziyet).

## Teknik ayrıntı

- [Gölge mod raporu (karar kaydı)](belge:adr/0014-golge-mod-raporu-ve-kanit)
- [Yetkisiz değişiklik tespiti (karar kaydı)](belge:adr/0025-yetkisiz-degisiklik-tespiti)
- [GRC Platformu entegrasyonu (karar kaydı)](belge:adr/0061-grc-platformu-entegrasyonu)
- [GRC ile sıkı bağ](belge:16-grc-ile-sik-bag)
