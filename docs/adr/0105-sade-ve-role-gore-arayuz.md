# ADR-0105: Sade ve role göre arayüz

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (X1, F1-53). Değerlendirmede bulunan bilgi mimarisi sorunu üzerine: seçim listeleri ile
  referans verileri ayrı bölümlerde ve farklı adlarla; CMDB bölümünde on üç sekme. Proje sahibinin beklentisi: az
  tıklama, aşamalı açıklama, yönetim tek panelden.

## Kapsam süzgeci (ADR-0095)

1. **Tekil ve güvenilir CMDB'ye hizmet ediyor mu?** Evet. CMDB'nin değeri doğru kişinin doğru kaydı bulup düzeltmesine
   bağlıdır. CI sahibi kaydını bulamıyor ya da onaylayamıyorsa veri bayatlar. Ana verinin nereden geldiğini göremeyen
   yönetici kaynakta düzeltilmesi gereken kaydı Evren'de arar.
2. **Hangi uygulamanın işi?**
   - Evren'in kendi ekranlarının düzeni Evren'in işi.
   - **Tek arayüz kabuğu** (bütün uygulamaları saran menü, ortak başlangıç sayfası) platformun işidir (ADR-0095).
     Evren burada platform kabuğu yazmaz. Kendi gezinmesini sadeleştirir ve sekme kataloğunu düz bir listede tutar
     (`HUBS`, `ROUTES`), kabuk geldiğinde aynı liste oraya taşınabilsin.
3. **Eleştiri.**
   - **Role göre sekme sırası istenmedi, sabit sıra seçildi.** Sekmeleri role göre yeniden dizmek kılavuzu ve ekran
     görüntülerini kişiye özgü yapardı ("CMDB → Taban" herkes için aynı yerde değil). Rol farkı başlangıç sayfasında
     karşılanır; sekmeler herkes için aynıdır.
   - **Uzman terimleri toptan yeniden adlandırılmadı.** "Eskime", "Gölge mod", "Taban" kılavuzda, ADR'lerde,
     ServiceNow karşılığında ve testlerde aynı adla geçiyor. Ad değişikliği bu tutarlılığı bozar, kazancı sınırlıdır.
     Bunun yerine sekmeye ipucu, menüye bir satır açıklama ve başlangıç kısayollarında sade başlık eklendi ("Uzun
     süredir görülmeyen CI'lar" → Eskime). Gerçek kullanıcı denemesi (U10) bir terimi anlaşılmaz bulursa o terim
     tek tek değişir.
   - **"Daha fazla" menüsü sekme saklar.** Sık kullanılan bir sekme menüye düşerse tıklama artar. Bu yüzden açık sayfa
     menüdeyse sekme olarak görünür. Yetkisi az olan kişide menü kendiliğinden kalkar (sekmeler sığarsa). Hangi
     sekmenin menüde olacağı U10 denemesiyle yeniden bakılacak bir varsayımdır.

## Karar

1. **Bölüm başına en çok altı sekme.** Her bölümün sabit sırası vardır; az kullanılanlar `more` listesindedir ve
   "Daha fazla" menüsünde görünür.
   - Menü yalnız sekmeler altıyı aşıyorsa ve menüde en az iki sayfa kalıyorsa açılır.
   - Açık sayfa menüdeyse sekme olarak görünür; kişi nerede olduğunu her zaman görür.
   - Menü açılır bölüm desenidir (`aria-expanded`, `aria-controls`; menü rolü değil). Enter ya da aşağı ok açar ve ilk
     öğeye odaklanır; oklar, Home ve End gezer; Esc kapatıp odağı düğmeye döndürür; dışarı tıklamak kapatır.
   - Konumu CSSOM ile verilir (satır içi stil yok, CSP). Telefonda ekrandan taşmaz.
   - CMDB: Başlangıç, Öğeler, İlişki haritası, Sağlık, Ana veriler, Veri modeli; menüde Senaryo, Taban, Eskime, Yaşam
     sonu, Lisanslar.
   - Kaynaklar: altı sekme, menü yok.
   - Yönetim: Panel, Kullanıcılar, Politikalar, Denetim izi, Sistem durumu; menüde Şema ve Yapay zekâ.
2. **Sekme ipucu.** Her sekmenin `title`'ı ve menü satırı, sayfanın yardım metninin ilk cümlesidir. "ör." gibi
   kısaltmada bölünmez, 160 karakterde kesilir. Tek kaynak `ROUTES[*].help`.
3. **Tek "Ana veriler" alanı** (`#/ana-veriler`, CMDB bölümünde). Önceden üç yerdeydi: Yönetim → Referans verileri,
   Veri modeli → Değer listeleri, CMDB → İşletim sistemleri.
   - Sekmeler: Özet, Konumlar, Destek grupları, Departmanlar, Maliyet merkezleri, Şirketler, Seçim listeleri, İşletim
     sistemleri.
   - Özet her türün yetkili kaynağını (kural 13) ve bakımının nasıl yapıldığını tek tabloda söyler. Kişiler ve grup
     üyelikleri satırı Kullanıcılar ve Roller'e götürür. Öteki kurum katalogları (yaşam sonu, lisans, maliyet)
     Politikalar'da kalır; bunlar ana veri değil, politikadır.
   - Ekranlar kendi modüllerinde kalır: `refdata.js`, `os-catalog.js`, `model.js` → `valueListsView`. Ana veriler
     sayfası (`master-data.js`) bunları sekmeyle toplar ve başlığı koyar. API değişmedi.
   - Eski adresler yeni yere yönlenir (yer imleri, kılavuz, bildirim bağlantıları): `#/referans-verileri[/<tablo>]`
     → `#/ana-veriler/<tablo>` (öntanımlı konumlar), `#/isletim-sistemleri` → `#/ana-veriler/isletim-sistemleri`,
     `#/veri-modeli/degerler` → `#/ana-veriler/secim-listeleri`.
   - Kılavuzda bir konu alt sekmeye bağlanabilir (`routes: [ana-veriler/isletim-sistemleri]`). **?** yardımı önce alt
     sekmenin konusunu açar.
4. **Role göre başlangıç.** Ana sayfanın başında "Sizin için" bölümü var.
   - Sol: **Size düşen işler**. Yönetim Paneli'yle aynı liste (`GET /api/v1/admin/attention`, yetkiye göre süzülür).
   - Sağ: **rolün kısayolları**. Rol → kısayol tablosu `pages/start.js`'tedir. Birden çok rolde birleşir, tekrar
     edenler bir kez gösterilir, en çok sekiz. Yetkinin yetmediği (`/me` `can`) ya da devredilen sayfa görünmez.
     Kısayol yetki vermez; sayfa ve uç yetkiyi ayrıca denetler. Kurumun eklediği bir rol kısayol getirmez.
   - CI sahibi için kısayollar: sorumlu olduğu CI'lar, kayıtlarını onaylama, görevler ve "bir CI düşerse ne olur?".
   - Eşleştirme analisti için: kuyruk, kimliği yetersiz kayıtlar, mükerrer adayları ve anomaliler.
   - Konfigürasyon yöneticisi için: sağlık, taban çizgileri, ana veriler, kural merkezi ve panel.
   - Öteki roller tabloda.
   - **Platformun durumu** (kuyruk kartları, kaynak sağlığı, GRC kontrolleri) platform rollerinde açık gelir:
     Platform yöneticisi, Konfigürasyon yöneticisi, Veri sorumlusu, Eşleştirme analisti, Platform operatörü, Denetçi.
     Öteki rollerde kapalı gelir ve tek tıkla açılır (aşamalı açıklama, ADR-0041). Rolü tablo dışında olan kişide açık
     gelir. Demoda oturum yoktur; Konfigürasyon yöneticisinin başlangıcı gösterilir.
5. **"Sorumlu olduğum CI'lar" kapsamı.** CI listesinde yeni kapsam `scope=benim`; liste, dışa aktarma ve kayıtlı
   görünüm aynı süzgeci kullanır.
   - Sorumlu alanları sahiplik onayıyla aynıdır (`attestation.owner_fields`; varsayılan sahibi ya da yöneteni).
     Destek grubu üyeliği sayılmaz.
   - Okuma yetkisinin üstüne eklenir: koşullu okuma daraltır, kapsam genişletmez.
   - Kurum dizininde eşlenmemiş oturum boş liste alır.
6. **Ctrl+K ile eylemler.** Arama penceresi Yönetim Paneli'nin görev kataloğunu da arar (`actionItems`).
   - Eylemler yalnız yazınca görünür, sayfaların ardından gelir.
   - Gerekli yetenek (`cap`) yoksa ya da sayfası görünmüyorsa (devredilen, yetkisiz) eylem gösterilmez. Panelde aynı
     görev gri görünür ve gereken rolü söyler.
   - Pencere açan görev (yeni CI, sınıfa alan ekle) sayfa değiştirmeden çalışır, ötekiler ilgili ekrana gider.
7. **Gezinme yarışı.** Açılışta kimlik ve devir listesi beklenirken adres yeniden değişirse yalnız son gezinme sayfayı
   kurar (`navSeq`). Önceden aynı sayfa iki kez çizilebiliyordu; yeni modüllerin yüklenme süresiyle sınamada görünür
   oldu.

## Sonuçlar

- CMDB bölümü 10 sekmeden 6 sekme + menüye indi (devredilenler açıkken 13'ten). Yönetim 8'den 5 + menüye indi.
- Ana veri tek yerde ve her türün yetkili kaynağı ilk ekranda görünür. Kural 13'ün istisnası (konum) ve "kaynakta
  düzelt" kuralı ekranın kendisinde okunur.
- CI sahibinin ilk ekranı platform kartları değil, kendi işleridir.
- Arayüz kabuğu platforma geçtiğinde taşınacak olan: `HUBS` (bölüm, sekme, menü), `ROUTES` (başlık, ipucu) ve rol
  kısayolları (`start.js`). Evren'e özgü sayfalar aynı kalır.

## Bilinen sınırlar

- **Sekme ve kısayol seçimi varsayımdır.** Beş gerçek kullanıcıyla görev bazlı deneme U10'dadır: CI sahibi kaydını
  bulup onaylar, analist eşleştirme kararı verir, yönetici konum girer ve taban alır. Deneme sırası ve ölçüt
  (tamamlanma, tıklama sayısı, takılma noktası) U10 planındadır. Sonuca göre `more` listesi ve kısayollar değişir.
- **Kısayol tablosu koddadır**, panelden değişmez. Kurum yeni rol eklerse kısayolu kod değişikliğiyle gelir. Bu bilinçli
  bir seçimdir: ayar ekranı, kabuk platforma geçecekken kalıcı bir yönetim yükü olurdu.
- "Sorumlu olduğum CI'lar" yalnız sahibi ve yöneteni sayar. Destek grubunun CI'ları kapsamda değildir; onlar için
  koşullu okuma ya da kayıtlı görünüm (destek grubu koşulu) kullanılır.
- Terim sadeleşmesi ipucu, açıklama ve kısayol başlığıyla sınırlı. Sekme adları değişmedi.

## Gözden geçirilen seçenekler

- **Role göre sekme sırası ya da kişinin kendi sekme düzeni:** reddedildi (öngörülebilirlik, kılavuz tutarlılığı;
  kabuk platformun işi).
- **Ana veriler ayrı bir bölüm (yedinci uygulama çubuğu öğesi):** reddedildi. Bölüm sayısı mobil alt çubuğa sığmalı;
  ana veri CMDB'nin parçasıdır.
- **Seçim listelerini Veri modeli'nde bırakıp Ana veriler'den bağlantı vermek:** reddedildi. Aynı içerik iki yerde
  olurdu. ServiceNow'da da seçim listeleri (`sys_choice`) tablo tanımından ayrı yönetilir.
- **Ana sayfayı tamamen role göre ayırmak (CI sahibine ayrı sayfa):** reddedildi. Tek sayfa, iki bölüm; platform kısmı
  kapalı gelir. Böylece kişi isterse durumu görür ve iki sayfanın bakımı gerekmez.

## Ek: her sayı tek yerde (Q3, 05.12.2026)

Q1 gözden geçirmesinde aynı sayının birkaç yerde yinelendiği görüldü. Kural şu oldu:

- **Size düşen işler** yalnız Ana sayfadadır. Yönetim Paneli görev kataloğudur ve listeyi yinelemez.
- Kuyruğa karar verebilen kişi kuyruk sayısını yalnız Size düşen işler'de görür. Genel Bakış'ın özet bandı ve "Karar
  bekleyenler" kartları bu sayıyı yinelemez. Karar veremeyen platform rolü, örneğin Denetçi, sayıyı "Karar
  bekleyenler"de görür.
- Bir durumun ayrıntılı ekranı varsa (karantina için Kaynak sağlığı, servisler için Sistem durumu), Genel Bakış ona ayrı
  bir kart açmaz. Uzlaştırıcı şeridi yalnız insan kararları uygulanmıyorsa ya da uygulanamadıysa görünür.
- Kurulmamış bileşenler kart değildir. Tek satırda listelenir, ayrıntısı istenince açılır.

Reddedilen seçenek: Size düşen işler'i Yönetim Paneli'nde de tutmak. Aynı liste iki sayfada olunca hangisinin esas
olduğu belirsizleşiyordu. Ana sayfa her rolün başlangıcıdır.
