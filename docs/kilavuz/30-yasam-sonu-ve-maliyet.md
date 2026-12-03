# Yaşam sonu ve maliyet

İki ekran hizmet sahibinin ve yönetimin sorduğu iki soruyu cevaplar: hangi hizmet desteği biten bir bileşene dayanıyor, ve bir hizmet ayda kaça mal oluyor.

## Yaşam sonu

[Yaşam sonu](#/yasam-sonu) sekmesi desteği biten veya bitmek üzere olan işletim sistemi, veritabanı ve ara katman sürümlerini gösterir.

- **Risk taşıyan hizmetler** listesi bunlara dayanan hizmetleri en kritik olandan başlayarak sıralar.
- Bir ürünün CI sayısına tıklayınca o CI'ların listesi açılır.
- CI panelinde de bileşenin destek durumu görünür.

Destek bitişleri [yaşam sonu kataloğundadır](#/politikalar/lifecycle). Kurum ek destek sözleşmesi aldıysa, Politika yöneticisi ürünün **Düzenle…** penceresinde "Kurumun ek sözleşmesiyle bitiş" tarihini girer. Katalogda olmayan bir ürünü **Ekle…** ile ekleyin: ad, tür, aranan metin (ör. "ubuntu 18.04") ya da sürüm öneki (ör. 13) ve destek bitişi. İşletim sistemlerinin yazım birliği için: [İşletim sistemleri](kilavuz:isletim-sistemleri).

Sahiplerine görev açmak için [CMDB Sağlığı → Kurallar](#/saglik/kurallar)'da **Yeni kural** → **Şablondan başla** → "Desteği biten veya bitmek üzere olan bileşen" seçin. Bileşen yükseltilince bulgu kendiliğinden kapanır. GRC Platformu yaşam sonu sütunlarını Evren'den okur.

**Maliyet dağıtımı dondurulmuştur (ADR-0095).** Hizmete ve birime maliyet dağıtımı CMDB'nin işi değildir; sahibi belirlenince (PPM ya da finans) oraya taşınır. Maliyet alanları CI özniteliği olarak kalır ve toplu güncellemeyle doldurulur.

## Maliyet

[Maliyet](#/maliyet) sekmesi her hizmetin aylık maliyetini gösterir: kendi maliyeti ve dayandığı altyapının payı.

- Ortak bir sunucunun maliyeti ona dayanan hizmetlere eşit bölünür.
- Birimler ve maliyet merkezleri altta toplanır.
- **Kapsama** eksikse toplam da eksiktir; ekran bunu açıkça yazar.

Eksik maliyetleri tamamlamak için:

1. **Eksik maliyet dosyasını indir** ile maliyeti olmayan CI'ları alın.
2. `cost` sütununu doldurun.
3. CI listesinde **Toplu güncelle…** ile yükleyin; önizleme değişecek değerleri gösterir.

Para birimi ve maliyetin anlamı (aylık ya da yıllık) [maliyet politikasındadır](#/politikalar/cost).

## Teknik ayrıntı

- [Yaşam sonu radarı (karar kaydı)](belge:adr/0068-yasam-sonu-radari)
- [Hizmet ve birim bazında maliyet (karar kaydı)](belge:adr/0069-hizmet-ve-birim-bazinda-maliyet)
- [GRC ile sıkı bağ](belge:16-grc-ile-sik-bag)
