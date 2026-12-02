# Raporlar ve kontroller

## Gölge mod raporu

[Gölge Mod Raporu](#/golge-mod), mevcut CMDB (ServiceNow) ile Evren'in gözlemlerini karşılaştırır: keşfin görmediği kayıtlar, CMDB'de olmayan keşif kayıtları, olası mükerrerler. Rapor değiştirilemez kanıt olarak kaydedilebilir.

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

## Değişiklikler ve riskleri

[Değişiklikler](#/degisiklikler) sekmesi yaklaşan değişiklikleri risk düzeyiyle gösterir. Bir satırı açın: riskin nedenleri, etkilenen hizmetler ve çakışan değişiklikler görünür. Risk, değişikliğin dokunduğu en kritik hizmetten başlar. Acil değişiklik, aynı CI'da veya aynı hizmette aynı saatte başka bir değişiklik ve yakın zamandaki yetkisiz değişiklikler riski yükseltir. Dondurma döneminde risk en az Yüksek olur.

**Son 30 günde kapanan** görünümünde Evren planla gözlemi karşılaştırır: keşfin gördüğü değişiklikler planlı CI'larda mı, yoksa plana bağlı başka bir CI'da da yetkisiz bir değişiklik mi var?

Bir olayı incelerken CI panelindeki **Ne değişti?** bölümüne bakın: CI'da ve bağımlı olduğu CI'larda son 72 saatte ne değiştiği orada.

## Dondurma takvimi ve onay kuralları

[Değişiklik politikası](#/politikalar/change_risk) sayfasında dondurma dönemi ekler, değiştirir veya kaldırırsınız; risk düzeyine göre onay gerekip gerekmediğini ve hangi grubun onaylayacağını, risk eşiklerini belirlersiniz. **Etkiyi gör** yaklaşan değişikliklerin riskinin nasıl değişeceğini gösterir; **Taslak oluştur** değişiklik seti açar. Seti onaya gönderin: başka bir politika yöneticisi onaylayıp yayınlayınca hemen geçerli olur.

## Öteki politikalar

[Politikalar](#/politikalar) sayfası kurumun karar verdiği bütün değerleri gösterir:

- görev önceliği ve süreleri;
- maruziyet görevleri;
- öznitelik güveni;
- yedeklilik;
- sahiplik onayı dönemi;
- değişim geçmişinin saklanması;
- süreç kayıtlarının iş süresi hedefleri (yanıt ve çözüm süreleri, mesai takvimi, resmî tatiller);
- platform uyarıları.

Bir politikayı açın, bölümün yanındaki **Düzenle…** düğmesine basın. **Etkiyi gör** iki şey gösterir: değişen değerleri önce ve sonra yan yana, ve neyin etkileneceğini (açık görev, CI, uyarı sayısı). Sonra **Taslak oluştur** ile değişiklik seti açın. Akış değişiklik politikasındakiyle aynıdır. Yayınlanan değer bütün servislerde hemen geçerli olur.

Saklama süresini kısaltmak geri alınamaz: eski dönemler daha erken arşivlenip kaldırılır. Bu yüzden onaylayan gerekçe yazar.

Sınıf eşlemesi, onay kapsamı ve hukuki dayanak gibi yapısal alanlar panelde **Dosyada düzenlenir** diye görünür. Onlar dosyada, PR ile değişir.

Evren değişikliği onaylamaz. ServiceNow'daki onay bu kurallarla karşılaştırılır; onay gerekirken onaysız planlanan değişiklik Değişiklikler sekmesinde **Onay eksik** olarak görünür.

## Yaşam sonu

[Yaşam sonu](#/yasam-sonu) sekmesi desteği biten veya bitmek üzere olan işletim sistemi, veritabanı ve ara katman sürümlerini gösterir. **Risk taşıyan hizmetler** listesi bunlara dayanan hizmetleri en kritik olandan başlayarak sıralar. Bir ürünün CI sayısına tıklayınca o CI'ların listesi açılır.

Destek bitişleri [yaşam sonu kataloğundadır](#/politikalar/lifecycle). Kurum ek destek sözleşmesi aldıysa, Politika yöneticisi ürünün **Düzenle…** penceresinde "Kurumun ek sözleşmesiyle bitiş" tarihini girer. Katalogda olmayan bir ürünü **Ekle…** ile ekleyin: ad, tür, aranan metin (ör. "ubuntu 18.04") ya da sürüm öneki (ör. 13) ve destek bitişi.

Sahiplerine görev açmak için Sağlık → Kurallar'da "Desteği biten veya bitmek üzere olan bileşen" şablonuyla kural oluşturun. Bileşen yükseltilince bulgu kendiliğinden kapanır.

## Maliyet

[Maliyet](#/maliyet) sekmesi her hizmetin aylık maliyetini gösterir: kendi maliyeti ve dayandığı altyapının payı. Ortak bir sunucunun maliyeti ona dayanan hizmetlere eşit bölünür. Birimler ve maliyet merkezleri altta toplanır.

**Kapsama** eksikse toplam da eksiktir. **Eksik maliyet dosyasını indir** ile maliyeti olmayan CI'ları alın, `cost` sütununu doldurun ve **Toplu güncelle…** ile yükleyin. Para birimi ve maliyetin anlamı (aylık ya da yıllık) [politikadadır](#/politikalar/cost).

## Değişiklik planı taslağı

Değişikliği açmadan önce **Değişiklikler → Plan taslağı oluştur**'a ya da CI panelindeki **Değişiklik planı**'na basın. CI'ları, pencereyi ve türü seçin. Evren şunları yazar:

- kesilecek ve kapasite kaybıyla çalışacak hizmetler;
- risk, onay, dondurma ve çakışmalar; örtüşme varsa en yakın uygun pencere;
- kümede aynı anda en çok kaç üyenin bakımda olabileceği (**Uygulama sırası**);
- ön kontroller, bildirim ve doğrulama.

**ServiceNow'a aktarım** metinlerini değişiklik formuna kopyalayın; Evren ServiceNow'a yazmaz. Uygulama ve geri dönüş adımlarını ekibiniz yazar.

## Ya şöyle olursa?

[Senaryo](#/senaryo) sekmesinde bir veya birkaç CI ya da bir konum seçip **Simüle et**'e basın. Evren hangi hizmetlerin kesileceğini, hangilerinin yalnız kapasite kaybedeceğini gösterir. Bir kümenin bir düğümü düşerse küme ve ona bağlı hizmet çalışmaya devam eder; kümenin bütün düğümleri düşerse hizmet kesilir.

Her hizmetin altında **Neden** satırı ve zincir vardır: hangi CI düştü, hizmete hangi yoldan ulaştı. **Güvenilirlik** sonucun ne kadar sağlam olduğunu söyler. Senaryodaki CI'ların çoğu hiçbir hizmete bağlı değilse güvenilirlik düşüktür, çünkü onların etkisi bilinmez. **Ne yapmalı?** kime haber vereceğinizi ve hangi veri eksiğini gidereceğinizi gösterir. **Temizle** ekranı sıfırlar.

Bir hizmetin panelinde **Tek hata noktaları** bölümü, tek başına düştüğünde hizmeti kesen CI'ları gösterir. Bölüm "yedeklilik modellenmemiş olabilir" diyorsa CMDB'de küme bilgisi eksik olabilir.

## Yetkisiz değişiklikler

Onaylı bir değişiklik kaydı olmadan yapılan değişiklikler CI listesinde **Yetkisiz değişiklik** kapsamında görünür. Veri sorumlusu inceleyip kapatır veya **Yanlış alarm…** olarak işaretler.

## Teknik ayrıntı

- [Gölge mod raporu (karar kaydı)](belge:adr/0014-golge-mod-raporu-ve-kanit)
- [Yetkisiz değişiklik tespiti (karar kaydı)](belge:adr/0025-yetkisiz-degisiklik-tespiti)
- [Değişiklik zekâsı (karar kaydı)](belge:adr/0065-degisiklik-zekasi)
- [Ya şöyle olursa? (karar kaydı)](belge:adr/0066-ya-soyle-olursa)
- [Operasyon yardımcısı ve değişiklik planı taslağı (karar kaydı)](belge:adr/0075-operasyon-yardimcisi)
- [Politikaların panelden yönetimi (karar kaydı)](belge:adr/0067-politikalarin-panelden-yonetimi)
- [Yaşam sonu radarı (karar kaydı)](belge:adr/0068-yasam-sonu-radari)
- [Hizmet ve birim bazında maliyet (karar kaydı)](belge:adr/0069-hizmet-ve-birim-bazinda-maliyet)
- [GRC Platformu entegrasyonu (karar kaydı)](belge:adr/0061-grc-platformu-entegrasyonu)
