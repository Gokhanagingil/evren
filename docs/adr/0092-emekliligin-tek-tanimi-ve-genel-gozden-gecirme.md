# ADR-0092: Emekliliğin tek tanımı ve genel mantık gözden geçirmesi

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.10; plan F1-39). Proje sahibinin isteği: "Uygulamayı genel olarak kontrol edip herhangi bir
  yerde mantık hatası ya da eksiklik tespit edersen düzeltmeleri yap."

## Bağlam

C1'in son adımı uygulamanın bütününü üç yoldan gözden geçirdi:

1. **Ekran taraması.** Gerçek API ve önizleme veritabanıyla bütün roller altında her ekran ve ekranlardaki iç
   bağlantılar dolaşıldı (konsol ve sayfa hatası, 4xx/5xx yanıt, bilinmeyen rota, 390 piksel genişlikte yatay taşma).
2. **Emekli CI'ın hesaplardaki yeri.** Emekli CI'ın hangi sayıya, zincire ve listeye girdiği tek tek incelendi.
3. **Yetki tutarlılığı.** Ekranın "yapabilirsiniz" dediği ile API'nin izin verdiği, belgedeki rol tablosu ile koddaki
   izinler karşılaştırıldı.

En büyük bulgu emekliliğin **tanımıydı**. Evren'de CI iki yoldan emekli olur: ServiceNow'un kurulum durumu
`install_status = 7` (Retired) ya da CSDM yaşam döngüsü `life_cycle_stage = 'End of Life'`. Kodun bir kısmı yalnız
birincisine, bir kısmı yalnız ikincisine bakıyordu; bazı hesaplar hiç bakmıyordu. Sonuçlar:

- Lisans kullanımı emekli sunucudaki kurulumu ve emekli host'un çekirdeğini sayıyordu; emekli cihaza yapılmış atama
  hakkı tüketiyordu.
- Hizmet önceliği, maliyet dağılımı ve etki analizi emekli ara düğümün üzerinden yürüyordu (emekli bir sunucu iki
  hizmeti hâlâ "bağlıyordu").
- CMDB karşılama sayfası, gölge rapor ve kapsam sayıları emekli CI'ı "izlenmeyen" ya da "sahipsiz" sayıyordu; aynı
  sayının bağlantısından açılan liste emekliyi göstermiyordu (sayı ile liste uyuşmuyordu).
- Sertifika kuralı ve CI ayrıntısı emekli kullananı sayıyordu; ağ ayrıntısı emekli ağ ve adaptörü gösteriyordu; ad/IP
  çakışma denetimi emekli adaptörü "kullanımda" diyordu.
- GRC'ye giden hazır kontroller emekliyi yalnız kurulum durumundan dışlıyordu (yaşam döngüsü End of Life olan CI
  kontrol örnekleminde kalıyordu).
- Kampanya görevi CI emekliye ayrılınca açık kalıyordu: sorumlunun listesinde duruyor, süresi geçince hatırlatma alıyor
  ve kampanyanın GRC sonucunda istisna sayılıyordu.

## Karar

### 1. Emekliliğin tek tanımı

- `evren_core.governance.not_retired_sql(alias)` ve `retired_sql(alias)` Evren'deki **tek** tanımdır:
  `coalesce(life_cycle_stage, '') <> 'End of Life' AND coalesce(install_status, 0) <> 7`. Takma ad yalnız küçük harf,
  rakam ve alt çizgi olabilir (SQL'e girdi olarak değil, sabit olarak girer). ServiceNow encoded query karşılığı
  `NOT_RETIRED_QUERY` (`install_status!=7^life_cycle_stage!=End of Life`); arayüzdeki bağlantılar bunu kullanır.
- Emeklilik ölçüsü okuma anında uygulanır; CI'ın kaydı değişmez, geçmişi ve ilişkileri durur (silme yok, değişmez kural 3).
- Kural: **emekli CI hesaba katılmaz, zinciri taşımaz.** Lisans kullanımında emekli kurulum ve emekli host sayılmaz,
  emekli cihazdaki atama hakkı tüketmez (ayrıntıda "Emekli CI: hak tüketmez, kaldırın" uyarısıyla görünür). Hizmet
  önceliği, maliyet ve etki zincirinde emekli düğüm yürünmez. Kapsam, sahipsiz, izlenmeyen, kopuk başvuru, yaşam sonu
  ve lisans kapsamları emekliyi dışlar; sayının bağlantısı aynı koşulla açılır. Ağ, sertifika ve ad/IP denetimi emekli
  ağ, adaptör ve kullananı saymaz. Hazır GRC kontrolleri iki yolu da dışlar.
- Emekli CI'ın kendisi listede ve ayrıntıda görünmeye devam eder (Yaşam döngüsü süzgeci, zaman çizelgesi, denetim).

### 2. Emekliye ayrılan CI'ın kampanya görevi iptal edilir (göç 0093)

- Görev çalışanı her turun başında `gov.cancel_retired_campaign_tasks(parti)` işleviyle emekli CI'ın açık kampanya
  görevini iptal eder: durum ve sonuç `cancelled`, kapatan `evren:kampanya`, not "CI emekliye ayrıldı; kampanya görevi
  iptal edildi.", olayda `via: retired`. ServiceNow'a teslim edilmiş görevin dış kaydı da her iptal gibi kapatılır.
- Kapama yetkisi sütunda verilmez, yalnız bu işlevde (maruziyet ve lisans görevlerindeki desen, göç 0061 ve 0070);
  API rolü işlevi çağıramaz.
- Kampanyanın GRC sonucu bu görevleri **örneklemden düşer**: istisna da doğrulanmış da sayılmaz; gerekçede "görev
  süresinde emekliye ayrılan N CI" yazar.
- Kalite kuralı görevleri zaten kapanıyordu: kural kapsamı emekliyi dışlar, bulgu kapsamdan çıkınca kanıtla kapanır.

### 3. Yetki tutarlılığı

- Yapay zekâ önerisine karar (kabul ve ret) **uygulanacak işlemin** yetkisini ister; CI değişikliğinde koşullu yazma
  iznin hedef CI'a göre değerlendirilir. Reddetme de karardır: okuma yetkisiyle reddedilemez (önceden okuyabilen
  herkes reddedebiliyordu); ret denemesi denetim izine `deny` olarak yazılır. Yönetim panelindeki "kararınızı bekleyen
  öneriler" sayısı aynı hesaptan gelir (koşullu yazma ve anomali incelemesi dahil).
- ABAC koşul önizlemesi örnek CI'ları yalnız çağıran o sınıfı okuyabiliyorsa gösterir.
- Yönetim paneli kartlarının izni uçların izniyle eşitlendi: bildirim yönlendirmesi Operasyon yöneticisi
  (`ops_admin`), denetim bütünlüğü ve haftalık inceleme Denetçinin inceleme izni (`audit_review`).
- `docs/07-yetkilendirme.md` rol tablosu koddaki izinle eşitlendi: Veri sorumlusu kural değişikliği yayınlamaz, kural
  istisnası kaydeder; break-glass rolü düzenler ama CI oluşturmaz ve ilişki ekleyip kaldırmaz.

### 4. Ekran taramasında bulunanlar

- 390 piksel genişlikte yatay taşma (ızgara sütunları `minmax(0, 1fr)`, mükerrer listesinde rozetler satır kırar).
- Gözden geçirme sayfası görev seçilmeden açılınca API'ye boş kimlik gidiyordu; artık Görevlerim'e yönlendiren not.
- Kural istisnası bağlantısı eski rotaya gidiyordu; MCP `coverage_gaps` aracı sayıyı yanlış alandan okuduğu için hep
  boş dönüyordu; iki ekranda Türkçe küçük harf dönüşümü (`toLocaleLowerCase('tr')`).
- "Test ağında üretim sunucusu" şablonunun açıklaması ve görev metni ağın ağ adaptörü adresinden de bulunduğunu söyler
  (C1.9e ile davranış değişmişti, metin değişmemişti).

## Sonuçlar

- Emekliyi dışlayan her yeni sorgu `not_retired_sql` ile yazılır; tanım değişirse tek yerde değişir. Sabit SQL'dir,
  kullanıcı girdisi taşımaz.
- Sayı ile listesi aynı koşulla üretilir; karşılama sayfası, gölge rapor, kapsam ve lisans ekranlarında sayının
  bağlantısı aynı CI'ları açar.
- Emekli CI'ın kampanya görevi kendiliğinden kapanır; GRC'ye giden kampanya sonucu emekliyi istisna saymaz.
- Bilerek bırakılanlar (düşük önem, tasarım gereği): webhook aboneliklerinin listesini platform okuma izni olan görür
  (yönetim Operasyon yöneticisinde; sır görünmez); kuyrukta birleştirme kararı sınıfın birleştirme iznini aramadan
  eşleştirme kuyruğu iznine bağlıdır (kuyruk kararı analistin işidir), CI ayrıntısından ayırma ise sınıf iznini ister;
  izinsiz ilişki kuralı emekli CI'ın ilişkisini de bulgu sayar (emekli CI'ın ilişkisi zaten temizlik konusudur);
  tohumda tanımlı `data_source/rules_admin` izni hiçbir uçta kullanılmıyor (kural değişikliği değişiklik setiyle).
- Liste araçları (koşul kurucu, sütunlar, kayıtlı görünümler) CI listesinde kalır; süreç kayıtları listesine
  bağlanması ESM'nin kalan adımlarıyla (E1, şirket sunucularına aktarımdan sonra).
