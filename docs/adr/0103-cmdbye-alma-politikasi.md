# ADR-0103: CMDB'ye alma politikası

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (V1, F1-50). Proje sahibinin isteği (03.12.2026): kaynak verisinin tamamı CMDB'ye girmesin.

## Kapsam süzgeci (ADR-0095)

1. **Tekil ve güvenilir CMDB'ye hizmet ediyor mu?** Evet, doğrudan. CMDB'nin değeri ne kadar çok CI tuttuğundan değil,
   tuttuğu CI'ların yönetilen varlık olmasından gelir. Bir saat yaşayan konteyner, deneme sunucusu ya da kimsenin
   sahiplenmediği uç cihaz CI olursa:
   - sahiplik görevleri boşa açılır;
   - eskime ve emekliye ayırma iş yükü büyür;
   - sağlık puanı düşer;
   - ServiceNow replikası şişer.
2. **Hangi uygulamanın işi?** CMDB'nin. Neyin konfigürasyon öğesi olduğuna karar vermek CMDB'nin kapsam tanımıdır.
   Keşif aracının işi gördüğünü bildirmektir; seçmek değil.
3. **Eleştiri.** İki risk var:
   - **Fazla süzme.** Kapsam dışı sanılan bir varlık (ör. "test" adlı ama üretimde çalışan sunucu) hiç görünmez. Bu
     yüzden alınmayan kayıt silinmez ve nedeniyle listelenir. Kural değişikliğinden önce etki provası zorunludur.
   - **Politikanın kirli veriyi geriye dönük temizleyeceği beklentisi.** Bu beklenti yanlıştır ve karar bunu açıkça
     reddeder: politika yalnız yeni CI açılmasını durdurur.

## Bağlam

- Bugüne kadar tek süzgeç bağlayıcının eşleme dosyasındaki `include_when` koşuluydu. Bu koşul:
  - YAML'dadır, panelden görünmez;
  - gerekçesi kayıtlı değildir;
  - düşürülen kayıt hiç saklanmaz, yani "neden yok?" sorusunun yanıtı yoktur.
- ServiceNow'da iki yakın karşılık var:
  - **IRE veri kaynağı kuralı** (IRE Data Source Rule, `cmdb_ire_data_source_rule`): bir veri kaynağının bir sınıfta
    (alt sınıflarıyla) yeni CI açmasını engeller, var olan CI'ı güncellemesine izin verir. Engellenen ekleme
    `INSERT_NOT_ALLOWED_FOR_SOURCE` iletisiyle günlüğe düşer
    ([ServiceNow: IRE veri kaynağı kuralı oluşturma](https://docs.servicenow.com/bundle/utah-servicenow-platform/page/product/configuration-management/task/create-ire-data-source-rule.html)).
  - **Tanımlama dahil etme kuralı** (identification inclusion rule): sınıf düzeyinde kayıt koşuluyla tanımlamayı
    daraltır
    ([ServiceNow: tanımlama kuralları](https://www.servicenow.com/docs/r/xanadu/servicenow-platform/configuration-management-database-cmdb/c_IdentificationRules-d66650e18218.html)).
- ServiceNow belgelerinde kısa ömürlü varlık için "görülmeye devam ederse al" (bekleme süreli alma) kararı
  bulunamadı. Olağan yol, varlığı önce CI olarak açmak, sonra eskime kuralıyla emekliye ayırmaktır.

## Karar

### 1. Eşleme anlamlandırır, politika almaya karar verir

- **Bağlayıcının eşleme dosyası** kaynak alanının anlamını ve sınıfını belirler. `include_when` yalnız teknik gürültü
  için kalır: anlamı olmayan, kimliği hiç çıkarılamayan satırlar.
- **"Bu varlık CMDB'nin kapsamında mı?" kararı** kurum politikasıdır: `metadata/admission.yaml`.
- Politika panelden, öteki 15 politika gibi düzenlenir: değişiklik seti, dört göz ve etki provasıyla (ADR-0067). Böylece
  politika 16 olur.

### 2. Kural

| Alan | Anlamı |
| --- | --- |
| `class` | Sınıf (alt sınıflarıyla). Kök `cmdb_ci` reddedilir: bütün CMDB'yi kapatır. |
| `role` | İsteğe bağlı kaynak rolü (kural 8: ürün değil rol). |
| `attribute`, `op`, `value` | İsteğe bağlı tek öznitelik koşulu: `equals`, `starts_with`, `contains`, `empty`, `not_empty`. Alan sınıfın sözlüğünden doğrulanır. Karşılaştırma büyük/küçük harften ve Türkçe karakterden bağımsızdır (`ascii_fold`). |
| `action` | `exclude`: alınmaz. `wait`: `wait_hours` saat (1–720) görülmeye devam ederse alınır. |
| `reason` | Listede görünen neden (zorunlu). Etiket ve nedende ürün adı reddedilir. |
| `enabled` | Kapalı kural uygulanmaz. Örnek kurallar kapalı gelir. |

- Kurallar sırayla denenir; ilk uyan karar verir. En çok 50 kural.

### 3. Uygulandığı yer: yalnız yeni CI açılmadan önce

- Uzlaştırıcı politikayı, kimlik çözümlemesi "yeni CI aç" dediği her yolda uygular:
  - yeni kayıt;
  - kimliği yetersiz kayıt (kuyruğa düşmeden önce);
  - ServiceNow sys_id'li ilk yükleme;
  - bağımlı CI.
- **Var olan CI'a kimlikle bağlanan kayıt yine bağlanır.** Kural, CMDB'de zaten olan bir CI'ı emekliye ayırmaz,
  silmez, bağını koparmaz (kural 3 ve 4). Etki provası bu CI'ları yalnız sayar ("bugün CI'ı olan X kayıt").
  Temizlik ayrı karardır: eskime kuralı ya da elle emekliye ayırma.
- Alınmayan kayıt `ingest.source_record`'da kalır. Nedeni `ingest.admission_hold`'da tutulur (göç 0103):
  - kural, etiket, eylem, neden;
  - bekleme bitişi, ilk ve son bakılma.
  Tablo yalnız bugünkü durumu tutar. Kayıt alınınca satır silinir; geçmişi kaydın ve CI'ın değişim kayıtlarındadır.
- Kimliği yetersiz ve alınmayan kayıt eşleştirme kuyruğuna düşmez; açık kuyruk kaydı varsa kapanır. Alınmayan kayıt
  analisti meşgul etmez. Adayı olan (inceleme) kayıt her zaman kuyruğa gider, çünkü var olan bir CI'a bağlanabilir.
- Bekletilen kayıt aynı içerikle yeniden gelse de "değişmedi" diye geçilmez; her gelişte yeniden değerlendirilir.

### 4. Yeniden değerlendirme

- Uzlaştırıcı çalışanı iki tür yeniden değerlendirme yapar:
  - Bekleme süresi dolan kayıtlara her turda bakar.
  - Bütün bekletilen kayıtlara 10 dakikada bir bakar; kural kapandıysa ya da kaldırıldıysa kayıt alınır.
- Kaynak kaydı yeniden göndermese de değerlendirme yapılır, çünkü yalnız değişeni gönderen kaynakta kayıt bir daha
  gelmeyebilir.
- Kayıt her zamanki yoldan (kimlik çözümlemesi, politika) geçer.
- Alınan kaydın ilişkileri hemen yazılır: hem kendi bildirdikleri hem de aynı kaynakta ona işaret edenler. İlişkiler
  normalde çalışma kapanışında yazılır; yeniden değerlendirilen kayıt ise bir çalışmada değildir.
- Politika yürürlükteki hâliyle okunur (yayınlanmış, dağıtılmamış set dahil; ADR-0067). Uzlaştırıcı 30 saniyelik
  önbellek kullanır.

### 5. Görünürlük

- `GET /api/v1/admission` şunları verir:
  - kural başına bekletilen kayıt sayısı ve kuralın Türkçe cümlesi;
  - kaldırılmış ama henüz yeniden değerlendirilmemiş kuralların kalıntısı;
  - kayıt listesi: kaynak, anahtar, ad, sınıf, neden, bekleme bitişi, kaynakta kaybolmuş mu.
- Sayılar CMDB okuyan herkese açıktır. Kayıt listesi kaynak verisidir; yalnız bağlayıcıları gören rollere açılır
  (`data_source.connector_read`).
- Müşteri görüntüleyici bu uca giremez (izin listesinde yok; ADR-0102).
- Arayüz: Kural merkezi → **CMDB'ye alma** sekmesi. Kural düzenleme Politikalar → CMDB'ye alma'dadır.
- Etki provası (politika taslağında) şunları söyler:
  - bekletilenden kaç kaydın alınacağı;
  - yeni kurallara uyup bugün CI'ı olan kayıt sayısı (son 30 günde CI açanlar ayrıca);
  - bu CI'ların emekliye ayrılmayacağı.
  Prova en çok 50 000 kayda bakar; sınır aşılırsa söyler.

## Sonuçlar

- İlk canlı yükleme ve sonraki her çalışma, kurumun kapsam tanımından geçer. Kapsam tanımı panelden okunur, gerekçesi
  yazılıdır ve değişikliği onaylıdır.
- "Neden CMDB'de yok?" sorusunun yanıtı var: kayıt, kural ve neden.
- Yeni kaynak eklemek kapsam kararını yeniden açmaz: kural role ve sınıfa yazılıdır.

## Bilinen sınırlar

- **Tek koşul.** Kural başına bir öznitelik koşulu var. "A ve B" gerekiyorsa daha dar bir sınıf ya da rol seçilir.
  VE/VEYA birleşimi gerçek veride ihtiyaç görülürse eklenir (V2 gözlem katmanıyla birlikte değerlendirilecek).
- **Başka kaynağın ilişkileri.** Başka bir kaynağın, alınan kayda işaret eden ilişkileri o kaynağın bir sonraki
  çalışmasında yazılır.
- **Sayılar küreseldir.** Kural başına sayı müşteri kapsamına göre süzülmez. Kayıt CI değildir. Müşteri görüntüleyici
  uca giremez; koşullu CMDB okuma yetkisi olan personel küresel sayıyı görür.
- **Gerçek veri yok.** Sınamalar sentetik veriyle yapıldı. Hangi kuralların açılacağı ve bekleme süreleri gölge modda
  gerçek veriyle belirlenmeli (U10). Örnek kurallar bu yüzden kapalı gelir.

## Gözden geçirilen seçenekler

- **Yalnız eşleme dosyası (`include_when`).** Reddedildi: panelde değil, gerekçesiz, düşürülen kayıt görünmez ve
  değişikliği onaysız.
- **Önce CI aç, sonra eskime ile emekliye ayır (ServiceNow'un fiili yolu).** Kısa ömürlü varlık için reddedildi:
  - CI açılınca sahiplik görevi, replika kaydı ve değişim geçmişi doğar;
  - emeklilik yıkıcı bir işlemdir ve devre kesiciye bağlıdır.
  `wait` eylemi bu yükü baştan önler.
- **Kural eşleşince var olan CI'ı da emekliye ayır.** Reddedildi: politika değişikliği toplu yıkıcı işleme dönüşür
  (kural 4). Prova sayıyı gösterir; temizlik ayrı karardır.
