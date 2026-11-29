# ADR-0047: Kural merkezi

- Durum: Kabul edildi (K1.1, K1.2a, K1.2b); K1.3 aşağıda planlı, her parça bu kayda eklenir
- Tarih: 29.11.2026
- Karar verenler: Proje sahibi (tespit: "Kaynaklar → Kurallar'da kural tanımları görüyorum ama kural ekleyemiyor ya da düzenleyemiyorum", 28.11.2026; sıra onayı 29.11.2026), mimari

## Bağlam

Akıl katmanının davranışı kurallarla belirlenir: tanımlama (IRE), uzlaştırma önceliği, veri tazeleme, eskime, ilişki kuralları, kalite ve kapsam kuralları, yetkisiz değişiklik. Bugünkü durum şuydu:

- Kurallar Kaynaklar → Kurallar sayfasında salt okunur görünüyordu. Sayfada bunun nedeni ve kuralın nasıl değiştirileceği yazmıyordu.
- Bir kuralın gerçekte ne yaptığı görünmüyordu. Örneğin hangi tanımlama girdisinin kaç kayıt eşleştirdiği veya bir alanın değerinin bugün hangi kaynak rolünden geldiği bilinmiyordu. CI başına "bu değer nereden geldi?" vardı; toplu görünüm yoktu (F1-05).
- Kural aileleri dağınıktı: ilişki kuralları Veri Modeli'nde, kalite ve kapsam kuralları CMDB Sağlığı'nda, yetkisiz değişiklik GRC Kontrolleri'ndeydi.
- İstisnalar da dağınıktı: kuyruk kararı, elle düzenleme ve kalite bulgusu istisnası.

## Karar

### K1.1 — Tek görünüm ve etki

**Kural merkezi** sayfası (`#/kurallar`) özetle açılır. Özette yedi kural ailesi kart olarak yer alır. Her kart dört şey söyler:

- tek cümlelik görevi;
- son 7 günde ne yaptığı;
- tanımının nerede durduğu;
- bugün panelden düzenlenip düzenlenemeyeceği. K1.2'ye kadar panelden yalnızca kalite ve kapsam kuralları düzenlenir.

Sekmeler şunlardır:

- **Tanımlama:** Her girdi sade dille yazılır ("Seri numarası ve seri tipi aynıysa aynı CI sayılır"). Girdi başına son 7 günde kaç eşleşme olduğu gösterilir. Kural başına eşleşme, yeni CI ve kuyruğa giden kayıt sayısı da verilir.
- **Uzlaştırma:** Rol öncelik ızgarası yerinde kalır. Altına **"Bu değer nereden geldi?"** tablosu eklenir (F1-05). Tablo her kural için bugünkü kayıtlardaki değer sayısını gösterir. Kazanan rolün dağılımı çubukla verilir. Ayrışma, kaynakların farklı değer verdiği ve kuralın karar verdiği değerlerdir. Engellenen, yetkisiz bir rolün yazma denemesidir; örneğin izleme aracı destek grubu yazmaya çalışmıştır.
- **Tazeleme ve eskime:** Her kural için bugün kaç değerde devrede olduğu gösterilir. Son 7 günde açılan, karar bekleyen ve emekliye ayrılan vaka sayıları da verilir.
- İlişki, kalite ve kapsam ile yetkisiz değişiklik ailelerinin kartları, kuralların bugün yönetildiği sayfaya bağlanır. Böylece aynı bilgi iki yerde tutulmaz.

**Kural boşluğu uyarısı:** Hiçbir uzlaştırma kuralına bağlı olmayan değerler sayılır; bu değerlerde en güncel gözlem kazanır. Sınıf ve alan bazında en çok görülenler listelenir. Demo verisinde örnek: VMware sanal makine örneğinin `vm_instance_uuid` alanı ile iş uygulaması ve servis adları. Bu, kural setindeki boşluğu görünür kılar.

**Teknik:**

- Görünümün tek kaynağı `evren_core.rule_center.rules_view` modülüdür. API ve demo üreticisi aynı modülü kullanır; önceden iki kopya vardı.
- Sayılar `GET /api/v1/rules/impact?days=7` ile alınır (1–90 gün). Yanıt yalnızca sayı içerir; kayıt içeriği yoktur. Yetki: `cmdb_ci` okuma.
- Hangi sayının hangi kurala düştüğünü çekirdek belirler ve bu birim testlerle doğrulanır. Eşleme kuralları:
  - Tanımlama bağının `rule_ref` değeri, girdinin etiketidir.
  - Kural, CI sınıfının en yakın atasındaki tanımlama kuralıdır.
  - Uzlaştırma değeri, sınıfın en yakın atasında o alanı kapsayan kural grubuna düşer.
  - Tazeleme için uzlaştırıcının gerekçesindeki eskiyen kaynak kullanılır.
  - Bu seçimler uzlaştırıcının kendi seçimiyle aynıdır.
- Yeni tablo, göç veya veritabanı yetkisi yoktur. API rolü bu tabloları zaten okuyordu. Sorgular bağlantının 5 saniyelik deyim zaman aşımı altında çalışır.

### K1.2a — Panelden kural değişikliği (uzlaştırma, tazeleme, eskime) ve etki provası

**Akış:**

1. Kural merkezi'nde kuralın yanındaki **Değiştir…** düğmesine basılır. Kural boşluğu uyarısındaki alanlar için **Kural ekle…** düğmesi vardır.
2. **Etkiyi gör** ile etki provası çalışır.
3. **Taslak oluştur** ile değişiklik seti oluşur.
4. Veri modeli → Değişiklik setleri'nde set onaya gönderilir. Hazırlayan dışında biri onaylar ve yayınlar (kural 6, ADR-0015).
5. Yayın, `metadata/changes/` altına bir değişiklik dosyası üretir; dosya PR ile repoya girer ve dağıtımda uygulanır.

Kurallar Git'te durduğu için yayın anında etkili değildir; arayüz bunu söyler.

**Yeni değişiklik seti işlemleri** (göç 0040):

- `set_reconciliation_rule`: Aynı sınıf ve aynı alan kümesi varsa öncelikler değişir, yoksa yeni kural eklenir. Yeni kural için açıklama zorunludur. Aynı alan, aynı sınıfta iki kurala konamaz.
- `set_refresh_rule`: Süre 1–90 gün; `remove: true` kuralı kaldırır.
- `set_staleness_rule`: Eskime eşiği 1–365 gün, aday eşiği ondan büyük ve en çok 730 gün.

Bu işlemler gelişmiş değişiklik seti formunda yer almaz; yalnızca Kural merkezi'nden ve provayla hazırlanır.

**Değişmezler doğrulayıcıda:**

- **Kural 5:** `reconciliation_rules.yaml` → `governance_attributes` listesindeki alanları kapsayan hiçbir kuralda, hiçbir sınıfta keşif, izleme veya güvenlik türünde rol yer alamaz. Bugüne kadar bu yalnızca dosyanın içeriğiyle korunuyordu; artık `load_metadata --check` ve değişiklik seti doğrulaması reddeder. Liste değişiklik setiyle değişmez, yalnızca kod incelemesiyle değişir. Arayüz bu rollerin kutularını kilitler.
- **Kural 8:** Rol yerine ürün veya veri kaynağı adı yazılamaz; yeni kural açıklamasında da ürün adı geçemez.
- CI özniteliği yazmayan rol (ör. değişiklik kayıtları) uzlaştırma kuralına giremez.

**Etki provası:**

- Önerilen kural, bugünkü kaynak kayıtları üzerinde uzlaştırıcının kendi motoruyla kuru çalıştırılır. Aynı girdiler eski ve yeni metadata ile ayrı ayrı uzlaştırılır; eskime kararı eski ve yeni eşiklerle verilir.
- Sonuç şunları sayar:
  - kaç CI'da kaç değerin kaynağı değişir;
  - bunların kaçında golden record değeri gerçekten değişir;
  - alan başına eski rol → yeni rol;
  - eskimede durum geçişleri.
- Yanıtta değer yoktur, yalnızca alan, kaynak, sayı ve örnek CI bağlantısı.
- En çok 5000 CI denenir (en son güncellenenler önce); üstü "örneklem" diye işaretlenir.
- Prova iki yerde çalışır:
  - Kural merkezi'nde `POST /api/v1/schema/rule-preview` ile; yazmaz ve Şema tasarımcısı yetkisi ister;
  - set onaya gönderilirken. Sonuç setin etki analizine yazılır ve onaylayan görür.
- **Taslak oluştur** düğmesi yalnızca güncel girdilerle yapılmış bir provadan sonra açılır; girdi değişince prova yeniden istenir.

**Toplu değişiklik freni:** Prova en az 50 değerin kaynağını değiştiriyorsa veya en az 20 CI'ın eskime durumunu değiştiriyorsa set "yüksek etki" olur. Onaylayan en az 10 karakterlik gerekçe yazmadan onaylayamaz (`gerekce_gerekli`). Replikadaki frenle aynı ilkedir (ADR-0042).

### K1.2b — Tanımlama (IRE) kuralı değişikliği ve yeniden çözme provası

**Kapsam:**

- Bağımsız tanımlama kurallarının girdileri değişir: öncelik ve öznitelikler (`set_identification_rule`, göç 0041). Girdi eklenip çıkarılabilir. Kuralı olmayan sınıfa yeni kural eklenebilir; açıklama zorunludur ve ürün adı içeremez.
- Bağımlı kurallar (uygulama, ağ adaptörü vb.) bu sürümde panelden değişmez. Üst CI bağlamıyla çözülürler (ADR-0029); arayüzde düzenleme düğmesi yoktur.
- Girdi kuralları:
  - Öznitelikler yalnızca desteklenen kimlik anahtarlarındandır.
  - Her girdide en az bir anahtar olmalıdır; seri tipi tek başına anahtar değildir.
  - Öncelikler tekrarsızdır; aynı öznitelik kümesi iki girdide olamaz.
  - Sınıf anahtarı sınıfta tanımlı olmalıdır.
- Var olan girdinin kökeni korunur (ServiceNow IRE / Evren uzantısı); panelden eklenen girdi Evren uzantısıdır.

**Önemli gerçek: var olan bağlar değişmez.**

- Çözümleyici, daha önce bağlanmış bir kaynak kaydını kuralla yeniden çözmez (`LINKED`). Kural 3 de bunu ister: birleştirme geri alınabilir, bağ kalıcıdır.
- Bu nedenle tanımlama kuralı değişikliği yalnızca yeni gelen, henüz bağlanmamış kayıtları etkiler.
- Prova bu yüzden şu soruyu yanıtlar: "Bu sınıflardaki son 500 kaynak kaydı bugün ilk kez gelseydi, eski ve yeni kuralla nasıl çözülürdü?"

**Prova nasıl çalışır:**

- Uzlaştırıcının PostgreSQL aday dizini salt okunur bir sarmalayıcıyla kullanılır. Dizine yazma çağrısı hata verir; API rolünün o tablolarda yazma yetkisi de yoktur.
- Bağ deposu boştur; kayıtlar hiç bağlanmamış gibi çözülür.
- Çözümleme, uzlaştırıcıdaki `IdentityResolver` ile yapılır; `IdentityEngine` kullanılmaz, yani hiçbir şey yazılmaz. Testte bağ, anahtar ve kuyruk sayıları provadan önce ve sonra aynıdır.

**Prova şu riskleri ayrı sayar:**

- *başka CI'a giderdi:* Kayıt bugün bağlı olduğu CI'dan başka bir CI'a eşlenirdi (yanlış birleşme).
- *bağı yokken otomatik bağlanırdı:* Bugün kuyrukta veya kimliği yetersiz bir kayıt otomatik bağlanırdı. Örnek: kaynak içi kimlik ve IP ile gelen bir kayıt, IP girdisi eklenince bağlanır.
- *mükerrer CI açardı.*
- *kuyruğa düşerdi.*

**Fren:** Tanımlamada daha sıkıdır. İlk üç riskin toplamı 5 veya daha fazlaysa set yüksek etki sayılır ve onaylayan gerekçe yazmalıdır. Kimlik hatası, değer hatasından pahalıdır: yanlış birleşme yanlış göreve ve yanlış replikaya yol açar.

**Demo verisinde ölçülenler (donanım kuralı, 184 kayıt):**

| Değişiklik | Sonuç |
| --- | --- |
| Adı en öne almak | 5 kayıt kuyruğa düşer (aynı adlı birden çok CI var) |
| Seri girdilerini çıkarmak | 1 kayıt kuyruğa düşer |
| IP'yi en öne almak | Bugün kimliği yetersiz olan 1 kayıt otomatik bağlanır |

Yalnızca IP'si olan kayıt her iki kuralda da "kimlik yetersiz" kalır; çözümleyici IP'yi tek başına kimlik saymaz.

### Sonraki parçalar (planlandı)

- **K1.3 İstisna kayıtları:**
  - Türler: birleştirme yasağı, öznitelik kilidi veya rol engeli, kaynak kaydını yok sayma, kural muafiyeti.
  - Her istisna gerekçeli, süreli ve onaylıdır; denetim izine yazılır ve uzlaştırıcı tarafından uygulanır.
  - Süresi dolanın sahibine bildirim gider. Aynı kalıpta istisna birikirse kural değişikliği önerilir.

### Değişmeyenler

- Golden record'a tek yazan uzlaştırıcıdır (kural 1). Kural merkezi kayıt değiştirmez.
- Tanımlama kuralı doğrudan düzenlenmez. Tek hatalı kural yüzlerce CI'ı birleştirebilir; etki provası ve geri dönüş zorunludur (K1.2).

## Sonuçlar

- Proje sahibinin "akıl katmanı arkada mı çalışıyor?" sorusu ekranda yanıtlanır: her kuralın ne yaptığı sayıyla görünür.
- **Ölçek sınırı:** "Bu değer nereden geldi?" sayımı bütün uzlaştırma durumlarını tarar (`jsonb_each`). Sentetik veride milisaniyeler sürer. Milyonlarca CI'da bu sayım görev çalışanının periyodik özetine taşınmalıdır (sağlık ölçümüyle aynı yol). O zamana kadar 5 saniyelik zaman aşımı API'yi korur.
- **Sınırlar:**
  - Sayılar ve etki provası sentetik veriyle doğrulandı.
  - Prova, bugünkü kaynak kayıtlarını kullanır. Kaynakların yarın göndereceği veri farklıysa etki de farklı olur. Prova bir tahmindir, garanti değildir.
  - Yayınlanan kural dağıtıma kadar etkili değildir (ADR-0015). Dağıtımdan sonra etkilenen CI'lar uzlaştırıcıda yeniden uzlaştırılmalıdır; bunun panelden tetiklenmesi yoktur.
  - Tanımlama provası yalnızca bağımsız kuralları ve kayıtların bugünkü hâlini kapsar. Bağımlı kural değişikliği, var olan bağları yeni kurala göre yeniden değerlendirme ve "bu iki CI aslında aynı" taraması yoktur (eşleştirme kuyruğu ve K1.3 birleştirme yasağı bu boşluğu kısmen kapatır).
  - Değişiklik seti uygulanırken değişiklik denetimi, sahiplik onayı, uyarı ve replika politikaları düşüyordu (önceki bir hata). Yalnızca doğrulamayı etkiliyordu, çalışan servisleri etkilemiyordu; K1.2a ile düzeltildi.
  - Tanımlama girdisi etiketi (`rule_ref`) geçmişte boş yazılmış bağlar "eşlenemeyen" sayılır.
  - Uzlaştırma ve tazeleme sayıları dönemlik değil, bugünkü kayıtlara göredir; ekranda böyle yazar.

## Değerlendirilen seçenekler

- **Kuralları doğrudan panelden düzenlenebilir yapmak:** En hızlı yol bu olurdu. Ama kural 6'yı (değişiklik seti) ve kural 1'i (tek yazar) aşındırır, tanımlama kuralında da yüksek risk taşır. Reddedildi; K1.2 değişiklik seti ve etki provasıyla gelir.
- **Etkiyi ayrı bir özet tablosunda tutmak:** Bugünkü hacimde gereksiz bir göç ve yazar olurdu. Ölçek sınırına gelince görev çalışanına taşınır.
