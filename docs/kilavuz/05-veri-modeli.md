# Sınıf ve alan eklemek

Veri modeli (sınıflar, alanlar, seçim listeleri) ServiceNow ile uyumludur. Değişiklik doğrudan yapılmaz; **değişiklik seti** ile hazırlanır, başka bir kişi onaylar, sonra yayımlanır.

## Hızlıca

1. [Yönetim Paneli](#/yonetim)'nde **Yeni sınıf ekle** veya **Sınıfa alan ekle**'yi seçin. Veri Modeli sayfasında bir sınıfın içinden **Bu sınıfa alan ekle** de kullanılabilir.
2. Sihirbaz adım adım ilerler: üst sınıf veya sınıf, ad (teknik ad Türkçe addan önerilir), alanlar ve seçim değerleri. Gözden geçirme adımında Evren değişikliği kaydetmeden doğrular; **Oluştur** taslağı kaydeder ve isterseniz onaya gönderir.
3. **Onaya gönder**. Evren değişikliği doğrular ve etkisini (kaç CI'ı etkilediğini) gösterir. Şema onaylayıcı **Onayla** veya **Reddet** der. Hazırlayan kişi kendi setini onaylayamaz.
4. Onaylanan set **Yayınla** ile yayımlanır. Yayın, sürüm kontrolüne eklenecek bir değişiklik dosyası üretir; dağıtımda uygulanır.

## Ne değiştirilebilir?

Yeni sınıf, alan ve seçim değeri; alanın değiştirilmesi veya kullanımdan kaldırılması; yeni veri kaynağı ve veri kaynağının yaşam döngüsü (gölge, etkin, devir, emekli).

İlişkiler için [Veri Modeli → İlişki kuralları](#/veri-modeli/iliskiler)'nda **Kural ekle…**, kuralın yanında **Kaldır…** ve ilişki tipinin yanında **Değiştir…** (etki yönü, Türkçe ad) kullanılır. **Etkiyi gör** kaç ilişkinin izinli veya izinsiz olacağını gösterir.

Seçim listelerinin değerleri **CMDB → Ana veriler → Seçim listeleri**'nden yönetilir: [Referans verileri ve seçim listeleri](kilavuz:referans-verileri). Bir sınıfın kayıtlarının nasıl tanındığı ve hangi kaynağın hangi alanı yazdığı: [Kural merkezi](kilavuz:kurallar).

> **Neden bu kadar adım?** Veri modeli bütün kayıtları etkiler. Dört göz ilkesi ve dosya ile yayın, hatalı bir değişikliğin üretime sessizce girmesini önler.

## Teknik ayrıntı

- [Veri modeli](belge:02-veri-modeli)
- [Değişiklik setleri (karar kaydı)](belge:adr/0015-degisiklik-setleri-git-ile-yayin)
- [İlişki modelinin yönetimi (karar kaydı)](belge:adr/0049-toplu-kuyruk-karari-ve-iliski-modeli)
