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

## Yetkiniz olmayan görevler

Görev gri görünür ve hangi rolün gerektiği yazar. Rol için yetki yöneticinize başvurun ([roller](kilavuz:kullanicilar)).

## Yönetim bölümündeki öteki sayfalar

- [Kullanıcılar ve Roller](kilavuz:kullanicilar), [Referans verileri](kilavuz:referans-verileri)
- [Kurum politikaları](kilavuz:politikalar), [Süreç tanımı](kilavuz:surec-tanimi), [Yapay zekâ](kilavuz:yapay-zeka)
- Veri modeli değişiklikleri (Şema): [Sınıf ve alan eklemek](kilavuz:veri-modeli)
- [Denetim izi](kilavuz:denetim-izi), [Sistem durumu](kilavuz:isletim)
- Evren'i kurmak ve yükseltmek: [Kurulum ve yükseltme](kilavuz:kurulum)

## Her ekranda yardım

Sağ üstteki **?** düğmesi o ekranın kısa açıklamasını ve kılavuzdaki ilgili konuyu açar.

## Teknik ayrıntı

Panelin ve kılavuzun nasıl tasarlandığı: [yönetim paneli kararı (ADR-0033)](belge:adr/0033-yonetim-paneli-ve-katmanli-kilavuz). Teslim denetimi ve bağımlı kural: [ADR-0089](belge:adr/0089-teslim-denetimi-ve-bagimli-kural).
