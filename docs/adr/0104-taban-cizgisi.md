# ADR-0104: CMDB taban çizgisi

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (B1, F1-49). Proje sahibinin isteği; tasarım ilkesi 03.12.2026 kararında: taban kapsamlı
  olur ve geçmişten yeniden kurulur, ServiceNow'un bütün `cmdb_ci` fotoğrafı varsayılanı alınmaz.

## Kapsam süzgeci (ADR-0095)

1. **Tekil ve güvenilir CMDB'ye hizmet ediyor mu?** Evet. Taban çizgisi ITIL konfigürasyon yönetiminin çekirdeğidir:
   "onaylı hâl neydi, bugün ne sapmış ve sapma onaylı mı?". Değişiklik öncesi ve sonrası doğrulama, denetim kanıtı ve
   kurtarma sonrası karşılaştırma bunu ister.
2. **Hangi uygulamanın işi?**
   - Tabanı tutmak ve karşılaştırmak CMDB'nin işi.
   - Değişikliğin onayı ITSM'in işi. Evren yalnız sapmayı onaylı değişiklik kanıtıyla eşler; bu eşleme zaten değişiklik
     denetiminde vardır (`insight.config_change`, ADR-0025).
   - Kontrol değerlendirmesi GRC'nin işi. Evren karşılaştırmayı ve özeti kanıt olarak verir (CSV; GRC'ye aktarım G1'de).
3. **Eleştiri.**
   - **Amaçsız tam fotoğraf yer kaplar ve kullanılmaz.** ServiceNow'un CMDB Baseline özelliğinin KB0829681'de
     kullanımdan kaldırıldığı topluluk gönderilerinde aktarılıyor. Gerekçe olarak düşük kullanım, ölçekte başarım ve kısa
     ömürlü CI'larla uyumsuzluk geçiyor
     ([ServiceNow topluluğu: alternatif var mı?](https://www.servicenow.com/community/cmdb-forum/any-alternatives-to-cmdb-baseline/m-p/2736933),
     [Baseline CMDB belgesi](https://www.servicenow.com/docs/r/zS6yb8e~gR8BPjeviYdV9g/bGGsaKZsv9yeSLK1qk_ndQ)).
     KB makalesinin kendisi açılamadı.
   - Bu yüzden Evren'de taban **kapsamlıdır** (en çok 10.000 CI) ve kök sınıfın tamamı reddedilir.

## Karar

### 1. Ne saklanır

`gov.baseline` (göç 0104) şunları tutar:
- ad ve açıklama;
- kapsam ve Türkçe cümlesi;
- **an**;
- **üyeler** (sys_id listesi);
- ilişki sayısı;
- içeriğin **SHA-256 özeti**;
- durum (taslak → onaylı → emekli), alan, onaylayan, emekliye ayıran;
- gerektiğinde sıkıştırılmış kopya.

Üyeler saklanır, çünkü sorgu ve hizmet zinciri kapsamı geçmiş bir anda yeniden değerlendirilemez. Liste küçüktür (CI
başına 32 bayt).

### 2. İçerik değişim geçmişinden kurulur

İçerik, her üye için şunlardan oluşur:
- konfigürasyon öznitelikleri (sınıfın sözlük alanları);
- üyelere dokunan ilişkiler.

Türetilen zaman damgaları (ilk ve son keşif), keşif kaynağı ve sahiplik onayı alanları içeriğe girmez. Bunlar her
gözlemde ya da gözden geçirmede değişir; konfigürasyon değildir.

İçerik bugünkü hâlden `audit.ci_change` geri sarılarak kurulur (ADR-0031'deki zaman içinde sorgunun aynı motoru) ve
saklanan özetle karşılaştırılır:
- **Özet tutarsa** içerik kanıtlanmış olur.
- **Tutmazsa** geçmişte kaydı olmayan bir değişiklik vardır (ör. veritabanında elle). Karşılaştırma bunu
  `verified: false` ile açıkça söyler; fark yine gösterilir ama kanıt sayılmaz.

Taban alınırken üyeler ve içerik aynı anlık görüntüden okunur (tekrarlanabilir okuma).

### 3. Saklama sınırında kopya

Değişim geçmişi çevrimiçi 24 ay tutulur, sonra arşive gider (ADR-0058). Sonrasında taban anından sonraki değişiklikler
geri sarılamaz.

Görev çalışanı, sınırına 45 gün kalan etkin tabanın içeriğini geçmişten kurar. **Yalnız özet tutarsa** sıkıştırılmış
kopyasını yazar (gzip, kanonik JSON; bir kez yazılır). Kopyası olan tabanın içeriği kopyadan kurulur ve yine özetle
doğrulanır.

### 4. Karşılaştırma ve sapmanın nedeni

Taban ↔ bugün ya da taban ↔ taban karşılaştırılır. Bugün tarafında kapsam yeniden değerlendirilir; böylece kapsama yeni
giren ve çıkan CI'lar görünür. Sonuç:
- eklenen ve çıkan CI'lar;
- değişen öznitelikler (önce → sonra);
- eklenen ve kalkan ilişkiler.

Her değişen öznitelik için **neden** önce değişiklik denetiminden gelir:
- onaylı değişiklik numarası;
- yetkisiz değişiklik;
- denetim bekliyor.

Denetimde kaydı yoksa neden değişim geçmişinden gelir:
- elle düzenleme (kişiyle);
- kaynak bildirdi ("değişiklik denetiminin izlemediği alan");
- eskime, birleştirme ve benzeri.

Sonuç CSV olarak indirilebilir; hücreler elektronik tabloya karşı korunur.

### 5. Onay, yetki ve değişmezlik

| İş | Kim |
| --- | --- |
| Okuma | CMDB okuyan herkes (`baseline/read`). Karşılaştırmada okuma yetkisi CI başına uygulanır; okunamayan CI, alan ve ilişki gösterilmez, yalnız sayılır. |
| Taban alma ve emekliye ayırma | Konfigürasyon yöneticisi ve Veri sorumlusu (`baseline/create`) |
| Onay | Konfigürasyon yöneticisi (`baseline/baseline_approve`); **tabanı alan onaylayamaz** (API 409 `dort_goz` ve veritabanı kısıtı) |
| Müşteri personeli | Giremez (izin listesinde yok; ADR-0102) |

Veritabanı şunları zorlar:
- taban silinmez;
- an, kapsam, üyeler ve özet değişmez;
- onay değişmez;
- emekliden geri dönüş yok;
- kopya bir kez yazılır.

Bu kurallar sütun yetkisiyle ve tetikleyiciyle uygulanır; sahibi de değiştiremez. Alma, onay ve emeklilik denetim
izindedir.

### 6. Arayüz

CMDB → **Taban** sekmesi:
- liste;
- yeni taban penceresi (kapsam denetimiyle);
- ayrıntı paneli (onay ve emeklilik);
- karşılaştırma görünümü (özet doğrulaması, sayılar, nedenli fark tablosu, CSV).

## Sonuçlar

- "Onaylı hâl neydi, ne değişti, onaylı mıydı?" sorusu tek ekranda yanıtlanır. Yanıt geçmişin bütünlüğüyle birlikte
  gelir.
- Yer: taban başına üyeler ve özet. Kopya yalnız saklama sınırında ve yalnız etkin tabanda alınır.
- Kayıt dışı yazım (veritabanında elle değişiklik) tabanın doğrulamasında görünür olur. Bu, değişim geçmişinin
  bütünlüğü için ek bir denetimdir.

## Bilinen sınırlar

- **Taban yalnız "şimdi" alınır.** Geçmiş bir an için taban almak, sorgu ve hizmet kapsamını o anda yeniden
  değerlendirmeyi ister. Bir CI'ın geçmiş hâli için zaman içinde sorgu var (ADR-0031).
- **Yarış.** Taban alındığı sırada başlamış ama sonra tamamlanmış bir uzlaştırma işlemi, değişim anı taban anından önce
  göründüğü için özeti bozabilir. Seyrek bir durumdur ve doğrulama bunu yakalar (`verified: false`).
- **GRC'ye otomatik kanıt aktarımı yok.** Bugün CSV ile alınır; GRC devriyle (G1) değerlendirilecek.
- **Kapsam üst sınırı ve karşılaştırma süresi.** En çok 10.000 CI ve bir yeniden kurmada en çok 500.000 değişiklik
  var. Gerçek hacimde süre ölçülmedi (U10).
- **Gerçek veri yok.** Sınamalar sentetik veriyle yapıldı.

## Gözden geçirilen seçenekler

- **Bütün CMDB'nin düzenli fotoğrafı (ServiceNow varsayılanı).** Reddedildi: yer, başarım ve amaçsızlık. Kullanılmayan
  bir özelliğin kopyası olurdu.
- **Taban alınırken içeriğin tamamını saklamak.** Reddedildi (03.12.2026 kararı): değişim geçmişi zaten aynı bilgiyi
  tutuyor. Kopya yalnız geçmiş saklama sınırına yaklaşınca gerekir.
- **Sapmayı yalnız öznitelik farkı olarak göstermek.** Reddedildi: "değişti" bilgisi tek başına karar vermeye yetmez.
  Değişiklik denetiminin onaylı/yetkisiz kararı ve değişim geçmişinin nedeni zaten var; karşılaştırma bunları gösterir.
