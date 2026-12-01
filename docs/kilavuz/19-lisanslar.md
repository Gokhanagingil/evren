# Lisanslar

[Lisanslar](#/lisanslar) sekmesi her ürün için satın aldığınız hakkı ve CMDB'deki kullanımı yan yana gösterir. Sekmeyi Lisans yöneticisi, Denetçi ve Konfigürasyon yöneticisi görür.

## Durumlar

- **Aşım:** kullanım hakkı aşıyor.
- **Hakkı yok:** ürün kullanılıyor ama hak girilmemiş.
- **Sonuçsuz:** bazı sunucularda çekirdek sayısı yok ya da keşif son çalışmada sağlıksız. Önce veriyi tamamlayın.

Bir ürüne tıklayın: gerekçe, haklar ve **kullanan CI'lar** bağlantısı.

## Kullanım nasıl sayılır?

- **Kurulum:** ürünü taşıyan her CI.
- **Çekirdek:** ürünün çalıştığı sunucunun çekirdekleri; aynı sunucu bir kez.
- **Host çekirdeği:** sanal makinenin bağlı olduğu sanallaştırma sunucusunun çekirdekleri; fiziksel sunucu kendisi.
- **Kullanıcı** ve **abonelik** CMDB'den sayılamaz; ekranda böyle yazar.

## Hak girmek

**Hak ekle…**:

1. Ürünü seçin; ölçüt katalogdan gelir.
2. Adet, tür ve tarihleri girin. Abonelikte bitiş zorunludur.
3. GRC Platformu'ndaki tedarikçi ve sözleşme kodunu yazın.

Çok hak varsa **CSV ile yükle…**. Sütunlar Ad, Ürün, Ölçüt, Adet ve isteğe bağlı Tür, Başlangıç, Bitiş, Tedarikçi, Sözleşme. Önizleme hatalı satırları gösterir; yalnız hatasızlar yüklenir.

## Değişiklik ve emeklilik

Hak silinmez. **Düzenle…** gerekçe ister. **Emekliye ayır…** hakkı uyumdan çıkarır. Her değişiklik geçmişte kalır.

## Katalog

Ürünün CMDB'de nasıl tanınacağı ve ölçütü [lisans kataloğundadır](#/politikalar/licensing). Evren gerçek çekirdeği sayar; bazı yayıncıların sunucu başına asgari çekirdek kuralı varsa gerçek ihtiyaç daha yüksek olabilir.

## Teknik ayrıntı

- [Lisans yönetimi (karar kaydı)](belge:adr/0071-lisans-yonetimi)
- [API ve entegrasyon sözleşmesi](belge:08-api-ve-entegrasyon)
- [Politikaların panelden yönetimi (karar kaydı)](belge:adr/0067-politikalarin-panelden-yonetimi)
