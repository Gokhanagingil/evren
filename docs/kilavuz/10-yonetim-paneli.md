# Yönetim panelini kullanmak

[Yönetim Paneli](#/yonetim) bütün yönetim işlerinin başlangıç noktasıdır. Ne yapmak istediğinizi seçersiniz, Evren ilgili ekranı açar ve adım adım yönlendirir.

## Panelde neler var?

- **Size düşen işler:** sizin karar vermeniz gereken bekleyen işler (kuyruk, onay bekleyen değişiklik, süresi dolan onay). Tıklayınca ilgili yere gider.
- **Teslim denetimi:** Evren'i kullanıma almadan önce yapılması gereken tanımlar (aşağıda).
- **Görevler:** CMDB kayıtları, veri modeli, kurallar, kataloglar, politikalar, kullanıcılar, entegrasyonlar, veri kalitesi ve işletim başlıklarında.
- **Arama:** "alan", "kullanıcı", "kaynak" gibi bir kelime yazarak görevi bulun.

## Teslim denetimi

Kutu on altı soruyu cevaplar. Örnekler:

- veri geliyor mu, son çalışma sağlıklı mı?
- her sınıfın tanımlama kuralı var mı?
- kritik rollerin sahibi var mı?
- görev kanalı ve bildirimler kurulu mu?
- yedek alınmış mı?

Önce **Eksik** ve **Yapılmadı** satırları görünür. Her satır kimin düzelteceğini söyler; **Ekranı aç** düzeltme ekranına götürür. Hazır satırları **Hazır ve bilgi satırlarını göster** ile açın.

Denetim yalnız tanımın var olup olmadığını söyler; içeriğin doğruluğu sizin kararınızdır.

## Hazırlanan görevler

"Hazırlanıyor" etiketli görevler bir sonraki adımlarda açılacak; örneğin [yönetişim görevleri](kilavuz:gorevler).

## Yetkiniz olmayan görevler

Görev gri görünür ve hangi rolün gerektiği yazar. Rol için yetki yöneticinize başvurun ([roller](kilavuz:kullanicilar)).

## Yapay zekâ

[Yapay zekâ](#/yapay-zeka) sekmesi Evren'in yapay zekâ kullanımlarını gösterir. Bir kullanım yalnız üç koşulda çalışır:

- açıktır;
- etki değerlendirmesi geçerlidir;
- öneriyi yapan model onaylıdır.

Gözden geçirme tarihi geçince kullanım kendiliğinden durur. Değerlendirmeyi yenilemek için Politikalar → Yapay zekâ yönetişimi'nde satırı **Düzenle…** ile açın. **Etkiyi gör** kapının kararının nasıl değişeceğini söyler. Seti başka bir Politika yöneticisi onaylar.

## Her ekranda yardım

Sağ üstteki **?** düğmesi o ekranın kısa açıklamasını ve kılavuzdaki ilgili konuyu açar.

## Teknik ayrıntı

Panelin ve kılavuzun nasıl tasarlandığı: [yönetim paneli kararı (ADR-0033)](belge:adr/0033-yonetim-paneli-ve-katmanli-kilavuz). Teslim denetimi ve bağımlı kural: [ADR-0089](belge:adr/0089-teslim-denetimi-ve-bagimli-kural). Yapay zekâ kapısı ve ISO/IEC 42001 eşlemesi: [ADR-0070](belge:adr/0070-yapay-zeka-etki-degerlendirmesi).
