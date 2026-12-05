# Yönetim panelini kullanmak

[Yönetim Paneli](#/yonetim) bütün yönetim işlerinin başlangıç noktasıdır. Ne yapmak istediğinizi seçersiniz, Evren ilgili ekranı açar ve adım adım yönlendirir.

## Panelde neler var?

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

Önce **Eksik** ve **Yapılmadı** satırları görünür. Her satır neyin eksik olduğunu ve kimin düzelteceğini söyler; satıra tıklayınca düzeltme ekranı açılır. Hazır satırları **Hazır ve bilgi satırlarını göster** ile açın.

Denetim yalnız tanımın var olup olmadığını söyler; içeriğin doğruluğu sizin kararınızdır.

## Yetkiniz olmayan görevler

Görev gri görünür ve hangi rolün gerektiği yazar. Rol için yetki yöneticinize başvurun ([roller](kilavuz:kullanicilar)).

## Ana sayfa ve Ctrl+K

Panel bütün işleri gösterir; günlük işler için iki kısa yol vardır:

- **Ana sayfa** rolünüze göre açılır. **Size düşen işler** yalnız buradadır: sizin karar vermeniz gereken bekleyen işler (kuyruk, onay bekleyen değişiklik, süresi dolan onay); tıklayınca ilgili yere gider. Yanında rolünüzün kısayolları: CI sahibi için sorumlu olduğu CI'lar ve sahiplik onayı, eşleştirme analisti için kuyruk ve mükerrer adayları, Veri sorumlusu için uzun süredir görülmeyen CI'lar, konfigürasyon yöneticisi için sağlık, taban çizgileri, ana veriler ve kurallar. Kuyruk, kaynak sağlığı ve GRC kontrolleri platform rollerinde açık, CI sahibi ve okuyucuda kapalı gelir. Her sayı bir kez görünür: kuyruğa karar verebiliyorsanız kuyruk sayısı size düşen işlerdedir, platformun özetinde yinelenmez.
- **Ctrl+K** paneldeki görevleri de arar: "konum", "alan", "rol ver" yazın. Yetkinizin yetmediği görev aramada görünmez; panelde gri görünür ve gereken rolü söyler.

Kısayol yetki vermez; sayfa yetkinizi ayrıca denetler.

## Yönetim bölümündeki öteki sayfalar

- [Kullanıcılar ve Roller](kilavuz:kullanicilar); ana veriler CMDB bölümündedir: [Ana veriler](kilavuz:referans-verileri)
- [Kurum politikaları](kilavuz:politikalar), [Süreç tanımı](kilavuz:surec-tanimi), [Yapay zekâ](kilavuz:yapay-zeka)
- Veri modeli değişiklikleri (Şema): [Sınıf ve alan eklemek](kilavuz:veri-modeli)
- [Denetim izi](kilavuz:denetim-izi), [Sistem durumu](kilavuz:isletim)
- Evren'i kurmak ve yükseltmek: [Kurulum ve yükseltme](kilavuz:kurulum)

## Her ekranda yardım

Sağ üstteki **?** düğmesi o ekranın kısa açıklamasını ve kılavuzdaki ilgili konuyu açar.

## Teknik ayrıntı

Panelin ve kılavuzun nasıl tasarlandığı: [yönetim paneli kararı (ADR-0033)](belge:adr/0033-yonetim-paneli-ve-katmanli-kilavuz). Teslim denetimi ve bağımlı kural: [ADR-0089](belge:adr/0089-teslim-denetimi-ve-bagimli-kural).
