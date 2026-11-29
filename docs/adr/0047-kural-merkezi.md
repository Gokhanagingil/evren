# ADR-0047: Kural merkezi

- Durum: Kabul edildi (K1.1, K1.2a, K1.2b, K1.3, K1.4, K1.5)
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

### K1.3 — İstisna kayıtları

Kural herkese uygulanır. İstisna kuralı değiştirmez; tek bir CI'ın tek bir alanına ya da tek bir kaynak kaydına
uygulanır. Üç tür vardır (göç 0042, `ingest.rule_exception`):

| Tür | Ne yapar | Nereden açılır |
|---|---|---|
| Öznitelik engeli (`attribute_block`) | Bu CI'da bu alan için bu veri kaynağının değeri yok sayılır. Sıradaki yetkili kaynak kazanır; başka kaynak yoksa alan temizlenir. | CI detayı → değerin satırı → "İstisna aç…" |
| Kaynak kaydını yok say (`ignore_record`) | Kayıt saklanır ama kimlik çözümlemesine girmez: CI açmaz, bağlanmaz, kuyruğa düşmez. Açık kuyruk kaydı kapanır. | Eşleştirme kuyruğu → "Kaydı yok say…" |
| Birleştirme yasağı (`no_merge`) | Kayıt bu CI'a otomatik bağlanmaz; kural veya skor eşleştirse de kuyruğa gider. Kuyruk kararıyla da bu CI'a bağlanamaz (API 422, uzlaştırıcı ikinci savunma hattı). | Eşleştirme kuyruğu → "Birleştirme yasağı…" |

- **Gerekçe, süre, dört göz.**
  - Gerekçe 10–2000 karakterdir. Süre en çok 365 gündür ve istek anından sayılır.
  - Açan onaylayamaz: API 403 `hazirlayan_onaylayamaz` döner; veritabanı kısıtı `decided_by <> requested_by` da zorlar.
  - Geri almak riski azaltır; bu yüzden tek kişi yeterlidir.
  - Yetki: `rules/rules_admin` (Veri sorumlusu).
- **Hedef doğrulanır.**
  - Alan CI'ın sınıfında olmalıdır. Sistem alanları istisnaya konu olmaz.
  - Engellenen kaynak CI'a bağlı olmalı ve o alanı bildirmelidir.
  - Elle girilen değer istisnayla kaldırılmaz; elle düzenlemeyle kalkar.
  - Bağlı kayıt yok sayılamaz. Kaydın bağlı olduğu CI'a yasak konamaz; önce birleştirme ayrılır (kural 3).
  - Bağımlı sınıfın kaydına istisna açılmaz; istisna ana kayda açılır.
  - Aynı hedefte yalnızca bir açık istisna olabilir.
- **Etkiyi uzlaştırıcı uygular (kural 1).**
  - Onay, ret, geri alma ve süre dolumu uzlaştırıcıyı uyandırır (bildirim tetikleyicisi). Uzlaştırıcı süresi dolanı `expired` yapar.
  - Öznitelik engeli, CI'ı yeniden uzlaştırır. İstisnanın değiştirdiği değerler denetimde `exception` nedeniyle görünür. Uzlaştırma durumunda kazanan kaynağın yanında `excepted` listesi tutulur.
  - Yok sayma kalkınca kayıt, içeriği değişmemiş olsa da hemen yeniden çözümlenir.
  - Uygulanamayan istisna bir saat sonra yeniden denenir; durum değişince hemen denenir. Hata kimliği `apply_error` alanındadır.
- **Kayıt korunur.**
  - İstisna silinmez. Hedefi, gerekçesi ve süresi değişmez; değişmesi gerekiyorsa yeni istisna açılır.
  - Durum yalnızca izinli geçişlerle ilerler: `pending → active | rejected`, `active → revoked | expired`. Bunu tetikleyici zorlar; sahip rolü bile bu kuralları aşamaz.
  - Açma, karar ve geri alma güvenlik olayıdır: `rule_exception_request`, `rule_exception_decision`, `rule_exception_revoke`.
- **Birikme uyarısı.**
  - Aynı sınıf, alan ve kaynak rolünde en az 3 açık öznitelik engeli varsa İstisnalar sekmesi kural değişikliği önerir ve Uzlaştırma kurallarına götürür.
  - İstisna kuralın yerine geçmemelidir.
- **Bildirimler.** Görev çalışanı şunları kural yöneticisi rolüne bildirir; her durum için bir kez (bildirim merkezi, ADR-0040):
  - onay bekleyen istisna,
  - süresi 7 gün içinde dolacak istisna,
  - süresi dolan istisna.
- **Kural merkezi.**
  - Sekizinci aile "Kural istisnaları" eklendi ve İstisnalar sekmesi açıldı. Sekmede liste, onay/ret, geri alma ve birikme uyarısı vardır.
  - Özet kartı etkin, onay bekleyen ve son 7 günde kalkan istisnaları sayar.
  - Kalite bulgularına verilen istisnalar CMDB Sağlığı'nda kalır; burada yalnızca sayısı ve bağlantısı görünür.

Demo verisinde sınandı:

| Senaryo | Sonuç |
|---|---|
| Sanallaştırmanın belleğini engellemek | Keşfin değeri kazanır. Geri alınınca sanallaştırmanın son değeri döner. |
| Yok sayılan kayıt | Kuyruktan düşer. Yasak kalkınca yeniden kuyruğa girer. |
| Birleştirme yasağı | Seri eşleşmesine rağmen kayıt kuyruğa gider. Kuyruk kararında yasaklı CI 422 ile reddedilir. |

### K1.4 — Önceki sürüme dönüş

ADR-0015'te geri alma, değişiklik dosyasının Git'te geri alınmasıdır. Bu, platform ekibi için yeterlidir. Ama kural sahibi panelde çalışır ve Git'te geri alma Evren'deki provayı ve dört gözü atlar. Bu yüzden kural setinin geri alınması da bir değişiklik setidir (göç 0043):

- **Ters işlem yayında saklanır.** Yalnız kural işlemlerinden oluşan set yayımlanırken tersi hesaplanır ve sette saklanır (`rollback`). Ters, setin uygulandığı metadata'ya göre alınır: yayımlanmış ama dağıtılmamış setler de hesaba katılır. İşlemler sırayla uygulanır; her birinin tersi o anki duruma göre alınır ve ters sırayla döner. Böylece aynı kurala iki kez dokunan set de doğru geri alınır.
- **Tersin biçimi:**
  - Var olan kuralın değişikliği → eski değerler.
  - Yeni kural → `remove: true`. Uzlaştırma ve tanımlama kuralı için de kaldırma eklendi; ikisi de yalnız geri almada kullanılır.
  - Kaldırılan kural → yeniden ekleme.
  - Temel dosyadaki açıklamada ürün adı varsa ("vCenter UUID"), geri gelen açıklama "Önceki sürüme dönüş" olur. Panelden gelen işlemde ürün adı kural 8 gereği reddedilir.
- **Geri alma taslağı.**
  - Setin sayfasında "Geri alma taslağı…" düğmesi var; Kural merkezinin özetindeki "Son kural değişiklikleri" bölümü bu sayfaya götürür.
  - Düğme ters işlemleri gösterir ve yeni bir taslak açar (`reverts`). Taslak her set gibi onaya gönderilir: etki provası, hazırlayan onaylayamaz, yayın.
  - Uç nokta kuralı değiştirmez; denetim olayında geri aldığı set yazılır.
- **En yeniden eskiye.**
  - Aynı kurala daha sonra yayımlanan başka bir set dokunduysa geri alma reddedilir (409 `sonraki_degisiklik`). Böylece sonraki değişiklik sessizce ezilmez.
  - Birbirini götüren sonraki setler (B ve B'nin geri alınması) sayılmaz.
  - Bir set en çok bir kez geri alınır; reddedilen geri alma taslağı yeniden açılabilir.
  - Ters işlemler yalnız yayında yazılır ve değişmez; geri alma bağı da değişmez (tetikleyici ve kısıt).
- **Kural dışı işlem içeren set** (sınıf, alan, seçim değeri, kaynak yaşam döngüsü) panelden geri alınmaz (409 `geri_alinamaz`). Alan eklemenin tersi veri kaybı riski taşır; bu setler ADR-0015'teki gibi Git'te geri alınır.

### K1.5 — Kural değişikliğinin dağıtımdan sonra uygulanması

K1.4 sırasında bir boşluk bulundu. Uzlaştırıcı, içeriği değişmeyen kaynak kaydını yeniden uzlaştırmaz (değişim süzgeci). Dağıtılan bir kural değişikliği (ileri veya geri) var olan CI'lara ancak kaynak verisi değişince yansıyordu. Etki provasının gösterdiği sayı (ör. "74 değer değişir") dağıtımdan sonra kendiliğinden gerçekleşmiyordu. Kaynak yaşam döngüsü değişikliği için de elle `--rereconcile` gerekiyordu (ADR-0015 madde 6).

Karar (göç 0044):

- **Kural izi.** `rule_center.reconcile_fingerprints` iki tür iz hesaplar:
  - Sınıf başına: sınıfa ve atalarına yazılmış uzlaştırma ve tazeleme kuralları, yönetişim alanları. Açıklama ize girmez, çünkü sonucu değiştirmez.
  - Kaynak başına: rol, rol sırası ve yaşam döngüsü.

  İz değişiklik dosyasından bağımsızdır; `reconciliation_rules.yaml`'ın doğrudan düzenlenmesini de yakalar.
- **Çalışan başlarken** iz kayıtlı izle karşılaştırılır (`register_rule_rollout`):
  - İzi değişen sınıflar ve kaynaklar için bir yeniden uzlaştırma işi açılır (`meta.rule_rollout`; sınıflar, kaynaklar, yeni uygulanan değişiklik dosyaları, toplam CI).
  - İlk çalıştırmada yalnız temel çizgi kaydedilir; yeni sınıf ve kaynağın henüz CI'ı olmadığı için iş açılmaz.
  - Aynı anda başlayan çalışanlar danışma kilidiyle tek iş açar. İz ve iş aynı işlemde yazılır.
  - Uygulanan değişiklik dosyaları `meta.applied_change_file`'a ilk görüldükleri anla yazılır; dağıtım zamanı buradan okunur.
- **İş partiler hâlinde yürür** (`apply_rule_rollouts`):
  - Her parti 200 CI'dır ve kendi işleminde, kaldığı CI'dan devam eder; çalışanlar işi `SKIP LOCKED` ile paylaşır.
  - Yalnız etkin kaynak bağı olan CI'a dokunulur. Girdi değişmediği için özet denetimi atlanır (`force`); denetimde neden `schema`.
  - Kazananı kalmayan değer silinmez (kural 4).
  - Çalışan her turda en çok 25 parti işler; böylece insan istekleri bekletilmez. İş sürerken tarama beklemesi atlanır; iş bitince normal döngüye dönülür. Nabız ayrıntısında `rule_rollout_running` görünür.
- **Görünürlük.**
  - Değişiklik setinin sayfası ve listesi şu durumlardan birini gösterir: "yayımlandı; dağıtım bekleniyor" → "dağıtıldı; yeniden uzlaştırılıyor (x/y CI)" → "N CI yeniden uzlaştırıldı, M CI'da değer değişti". Kural sonucunu değiştirmeyen sette (ör. yalnız eskime) "uzlaştırma sonucu değişmedi" yazar.
  - Kural merkezi, süren işi "Dağıtılan kural uygulanıyor" bildirimiyle gösterir; set dışı değişiklikler de buna dahildir.
  - Kaynak yaşam döngüsü setinde artık elle komut gerekmez. `--rereconcile` elle kullanım için kalır.

Tanımlama kuralı değişikliği bu işe girmez. Var olan bağlar değişmez (kural 3); yeni kural yalnız yeni gelen kayıtlara uygulanır (K1.2b). Eskime kuralı zaten her eskime turunda güncel metadata ile değerlendirilir.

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
  - **K1.3 sınırları:**
    - Planda geçen "rol engeli" (bir CI'da bir rolün bütün alanları) ve "kural muafiyeti" yoktur. İstisna alan başınadır. Kalite kuralı muafiyeti zaten bulgu istisnası olarak CMDB Sağlığı'ndadır.
    - Toplu istisna açılmaz; bu bilinçli bir seçimdir. Çok CI'ı kapsayan bir sorun kural değişikliğidir.
    - Süre istek anından sayılır: onayı geciken istisnanın süresi kısalır. Onaydan önce süresi dolarsa onaylanamaz.
    - Bildirim, istisnayı açan kişiye değil, kural yöneticisi rolüne gider. İstek sahibi oturum kimliğiyle tutulur ve kişi kaydına eşlenmez.
    - Engel varken sonraki uzlaştırmalar denetimde `reconciliation` nedeniyle görünür. `exception` nedeni yalnızca istisnanın etkisinin uygulandığı ya da kalktığı turdadır.
  - **K1.4 sınırları:**
    - Geri alma, kuralın kural değerlerini geri getirir; tanımlama girdisinin kökeni geri gelmez. Değişiklik ServiceNow kökenli bir girdiyi çıkardıysa, geri alma onu "Evren uzantısı" olarak geri ekler. Arama tablosu bilgisi de geri gelmez.
    - Eskime kuralı yeniden eklenirken "bütün kaynaklar görmesin" seçeneği varsayılana (açık) döner.
    - Temel kural kaldırılamaz: doğrulama defteri ona başvurur. Kaldırma yalnız sonradan eklenen kuralın geri alınmasıdır.
    - K1.4'ten önce yayımlanmış setlerin tersi kaydedilmedi; onlar Git'te geri alınır.
    - Geri alma da dağıtımla etkili olur; var olan CI'lara K1.5 ile yansır.
  - **K1.5 sınırları:**
    - Büyük CMDB'de iş uzun sürebilir: tur başına 25 × 200 CI, bekleme yok. Milyonlarca CI'da süre ve veritabanı yükü canlı ortamda ölçülmeli (U10).
    - Kaynak rol sırası veya yaşam döngüsü değişince o kaynağa bağlı bütün CI'lar yeniden uzlaştırılır; değişmeyenler de denenir.
    - İş tamamlanmadan çalışan durursa kaldığı yerden devam eder. Ama iş sırasında yeni bir dağıtım gelirse ikinci iş ayrıca açılır; aynı CI iki kez denenebilir (sonuç aynıdır).
    - Etki provası ile gerçekleşen arasındaki fark ayrıca raporlanmaz; set sayfası gerçekleşen sayıyı gösterir.

## Değerlendirilen seçenekler

- **Kuralları doğrudan panelden düzenlenebilir yapmak:** En hızlı yol bu olurdu. Ama kural 6'yı (değişiklik seti) ve kural 1'i (tek yazar) aşındırır, tanımlama kuralında da yüksek risk taşır. Reddedildi; K1.2 değişiklik seti ve etki provasıyla gelir.
- **İstisnayı kural dosyasına yazmak (metadata):** Her istisna bir değişiklik seti ve dağıtım gerektirirdi. Tek bir yanlış okuma için bu yol çok ağırdır; ayrıca istisnanın süresi dolunca kendiliğinden kalkması gerekir. Reddedildi: istisna veri olarak tutulur, kural metadata'da kalır.
- **Geri almayı Git'te bırakmak (yalnız ADR-0015):** Platform ekibi için yeterli. Ama kural sahibi panelde çalışır; Git'te geri alma Evren'deki etki provasını ve dört gözü atlar, denetim izi PR'da kalır. Reddedildi: geri alma da bir değişiklik setidir. Git yolu sınıf ve alan değişiklikleri için geçerli kalır.
- **Herhangi bir eski sürüme serbestçe dönmek (en yeniden eskiye sırası olmadan):** Daha esnek olurdu. Ama sonra yapılan değişikliği sessizce ezer ve kimse fark etmez. Reddedildi: aynı kurala dokunan sonraki set önce geri alınır.
- **Tek kişi onayı:** Daha hızlı olurdu. Ama istisna golden record'u değiştirir; açan kendi isteğini onaylarsa denetim izi tek kişinin sözüne dayanır. Reddedildi: açmada dört göz, geri almada tek kişi.
- **Etkiyi ayrı bir özet tablosunda tutmak:** Bugünkü hacimde gereksiz bir göç ve yazar olurdu. Ölçek sınırına gelince görev çalışanına taşınır.
