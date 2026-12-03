# 03 · Kimlik çözümleme ve uzlaştırma

Kod: `evren_core.normalize`, `evren_core.identity`, `evren_core.reconcile`, `evren_core.circuit_breaker`.
Kurallar: `metadata/identification_rules.yaml`, `metadata/reconciliation_rules.yaml`.

## 1. Normalizasyon (eşleştirme anahtarları)

| Tanımlayıcı | Kural | Örnek |
| --- | --- | --- |
| Hostname | NetBIOS öneki ve `@realm` atılır; ayraçlar `-`; Türkçe karakterler katlanır; sondaki `(…)` atılır | `abc_1`, `abc-1`, `abc_1@local`, `CORP\ABC_1` → `abc-1` |
| Ayraçsız ad | Yalnızca aday bulmak için; tek başına otomatik birleştirme nedeni değildir | `abc1` |
| Seri numarası | Büyük harf, boşluksuz; çöp değerler reddedilir | `To be filled by O.E.M.` → yok |
| VMware seri | `VMware-42 1a…` → BIOS UUID türetilir | VM ↔ misafir sunucu bağı |
| UUID | Biçim; sıfır ve bilinen fabrika UUID'leri reddedilir; **bayt sırası çevrilmiş** biçim de denenir | SMBIOS 2.6 öncesi farkı |
| MAC | Tek biçim; multicast reddedilir; HSRP/VRRP, VPN ve yerel yönetimli MAC **zayıf** | Paylaşılan sanal MAC iki yönlendiriciyi birleştirmez |
| IP | Loopback, link-local, multicast reddedilir; IP zayıf kanıttır | DHCP, NAT |
| Sınıf anahtarı (`attr:<alan>`) | Kurum genelinde tekil sınıf özniteliği: bulut hesap kimliği, küme kimliği, alt ağ, vCenter örnek UUID'si. Küçük harf; alt ağ CIDR'ye çevrilir | `10.1.2.5/24` → `subnet=10.1.2.0/24` |

**Türkçe tuzağı:** Python'da `"İ".lower()` iki karakter döndürür, JavaScript'te `toLowerCase('tr')` ise `I`'yı `ı` yapar. Kimlik anahtarlarında yerel ayardan bağımsız `ascii_fold` kullanılır.

## 2. Karar sırası

1. **Yapışkan bağlantı.** Kaynak kaydı daha önce bir CI'ya bağlandıysa bağ korunur. Güçlü çelişki varsa (UUID/seri/OS değişti, ör. aynı adla yeniden kurulan VM) kayıt incelemeye alınır.
2. **Tanımlama kuralları (IRE semantiği).** Öncelik sırasıyla denenir:

   | Öncelik | Öznitelik | Not |
   | --- | --- | --- |
   | 100 | seri + tip | `cmdb_serial_number` |
   | 150 | BIOS UUID | Evren uzantısı |
   | 200 | seri | |
   | 280 | FQDN | Evren uzantısı |
   | 300 | ad | |
   | 400 | MAC + ad | |

   - Bu tablo donanım kuralıdır. Sınıfa göre kurallar (ADR-0019):

     | Sınıf | Kural |
     | --- | --- |
     | VM örneği | vCenter UUID + nesne kimliği (ServiceNow); korelasyon kimliği Evren uzantısı |
     | vCenter | örnek UUID'si (Evren tanımı) |
     | Bulut hizmet hesabı | hesap kimliği (`account_id`); korelasyon kimliği |
     | Küme | küme kimliği (`cluster_id`); korelasyon kimliği. Ad tek başına yetmez |
     | Kubernetes kümesi | ad (ServiceNow Kubernetes Visibility kuralı); küme kimliği Evren uzantısı olarak önce |
     | IP ağı | alt ağ (CIDR) |
     | Konteyner | korelasyon kimliği (çalışma zamanı kimliği) |
     | Servis, iş uygulaması, iş yeteneği, iş süreci, bilgi nesnesi | korelasyon kimliği, sonra ad (sınıf ailesi içinde) |
     | **Bağımlı:** uygulama, ağ adaptörü, Kubernetes bileşeni, dosya sistemi, küme düğümü, bulut bölgesi, vCenter veri merkezi, veritabanı kataloğu | üst CI bağlamında (ör. küme + ad alanı + ad; bilgisayar + bağlama noktası; hesap + nesne kimliği) |

   - Öznitelik kayıtta yoksa girdi atlanır.
   - Tek eşleşme varsa çelişki denetimine geçilir.
   - Birden fazla eşleşme "CMDB'de olası mükerrer" olarak incelemeye düşer.
3. **Çelişki denetimi.** Seri, UUID, işletim sistemi ailesi, sınıf anahtarı (aynı alanda farklı değer: iki ayrı küme kimliği), sınıf (kardeş sınıflar) veya iki gerçek alan adındaki FQDN çelişiyorsa kural eşleşse bile otomatik birleştirme yapılmaz. ServiceNow IRE'den temel farkımız budur.
4. **Olasılıksal skor.** Kurallar sonuç vermezse aday dizininden gelen CI'lar skorlanır (log-odds toplamı → lojistik):

   | Kanıt | Ağırlık |
   | --- | --- |
   | UUID / harici kimlik / korelasyon | +9 |
   | Sınıf anahtarı (hesap, küme kimliği, alt ağ) | +8 |
   | VMware seri | +8 |
   | Seri | +7 |
   | FQDN | +5 |
   | Kanonik ad | +4,5 |
   | Ayraçsız ad | +2,6 |
   | Benzer ad (Jaro-Winkler ≥ 0,93) | +1 |
   | Ortak güçlü MAC | +3, her ek MAC +1 (en fazla +5) |
   | IP | +1 |
   | Seri çelişkisi | −4 |
   | UUID çelişkisi | −5 |
   | Sınıf anahtarı çelişkisi | −5 |
   | OS çelişkisi | −3 |
   | Sınıf çelişkisi | −3 |
   | FQDN çelişkisi | −2,5 |
   | **Yalnızca numarada farklı ad (`srv-01`/`srv-02`)** | −3,5 |
   | Belirgin ad farkı | −1,5 |

   Başlangıç (prior) −3.
5. **Eşikler.**
   - Otomatik birleştirme: ≥ 0,97 **ve** ikinci adaydan en az 0,10 fark.
   - İnceleme: ≥ 0,35.
   - Altı: yeni CI.
6. **Bağımlı sınıflar** (uygulama, ağ adaptörü, Kubernetes bileşeni, dosya sistemi, küme düğümü, bulut bölgesi, veritabanı kataloğu) yalnızca ana CI bağlamında tanımlanır (ADR-0029):
   - Kayıt ana kaydını alım zarfındaki `parent` alanıyla bildirir. Uzlaştırıcı ana CI'ı ana kaydın kimlik bağından bulur.
   - Yerel anahtar (MAC, ad, bağlama noktası…) ana CI bağlamında `ingest.dependent_key` tablosunda aranır ve küresel dizine hiç girmez. Aynı MAC iki cihazda iki ayrı adaptördür; iki kaynak aynı sunucunun aynı adaptörünü bildirirse tek CI olur.
   - Ana kayıt henüz bağlı değilse kayıt bekletilir ve çalışma sonunda yeniden denenir. Ana kaydı veya anahtar öznitelikleri eksik kayıt "yetersiz" kuyruğuna gider; tahminle CI açılmaz.
   - Ana CI ile bağ kurala göre kurulur: başvuru alanına (ör. adaptörün `cmdb_ci` alanı) yazılır ya da ilişki olarak eklenir. İlişkinin yönü izinli ilişki kurallarından belirlenir (uygulama `Runs on` sunucu).
   - Bağımlı kuralın girdileri Kural merkezi'nden değişiklik setiyle değişir (C1.8, ADR-0089). Üst bağlam ve kapsam sabittir; öznitelik sınıfın alanı olmalıdır.
     - Prova var olan bağımlı CI'ların yeni anahtarını kurar. Alanı eksik olanları ve aynı ana CI içinde ayırt edilemeyenleri sayar.
     - Dağıtımdan sonra uzlaştırıcı, kuralın izi (`ident:<sınıf>`) değişen sınıflarda anahtarları bağlı kaynak kayıtlarından yeni girdilerle yazar (`meta.rule_rollout.rekey_classes`).
     - Eski anahtar silinmez. Başka CI'da olan anahtar yazılmaz, çakışma olarak sayılır.
7. **Aile.** Adaylar sınıf ailesi içinde aranır. Aile listesinde olmayan dal, `cmdb_ci`'ın ilk alt sınıfıyla kendi ailesini kurar (ADR-0019).

Ağırlıklar başlangıç değeridir. Eşleştirme kuyruğundaki insan kararlarıyla kalibre edilir; hedef ölçüt yanlış birleştirme oranı < %0,5.

## 3. Eşleştirme kuyruğu

- Kaynak kaydı ve aday CI'lar yan yana gösterilir.
- Her kanıt Türkçe açıklanır (`Feature.detail`).
- Kararlar:
  - **Kabul:** bağ kurulur.
  - **Ret + yeni CI:** yeni CI oluşturulur.
  - **Ret + başka aday:** seçilen adayla bağ kurulur.
- Birleştirme geri alınabilir (split, ADR-0011). CI 360° panelinde her kaynak kaydı için **Ayır** eylemi:
  1. API isteği `ingest.split_request`'e yazar (yetki `cmdb_ci/split`, `idempotency_key`).
  2. Uzlaştırıcı bağı sonlandırır (geçmiş kalır), kaydı yeni CI'a (veya seçilen CI'a) `split` yöntemiyle, isteyen kişinin adıyla bağlar.
  3. Asıl CI'ın kimlik profili kalan kaynak kayıtlarından **yeniden kurulur**: ayrılan kaydın seri, UUID, MAC… anahtarları artık bu CI'a aday üretmez.
  4. İki CI yeniden uzlaştırılır. Asıl CI'da önceki kazananı ayrılan kaynak olan ve başka kaynağın bildirmediği değerler temizlenir (denetimde neden `split`); başka kaynak bildiriyorsa onun değeri geçer.
  - Bağ kalıcıdır: kayıt sonraki çalışmalarda asıl CI ile otomatik yeniden birleşmez.
  - Ayrılamayanlar: CI'ın tek kaynak kaydı; ServiceNow ilk yükleme kaydı (CI'ın sys_id'si ondan gelir — diğer kayıtlar ayrılır); gölge/devir kaynağının kaydı (hedef CI seçilmeden, çünkü yeni CI açamaz).
  - Asıl CI'da ayrılan kayıttan türemiş ilişki satırları silinmez; yıkıcı işlem olduğu için eskime kuralına bırakılır (kural 4).
- **Mükerrer CI giderme** (merge, ADR-0094): iki ayrı CI aynı nesneyse insan birini **ana CI** seçer (Evren önerir:
  ServiceNow'daki kayıt, en çok ilişki, en eski). API isteği `ingest.merge_request`'e yazar (yetki iki sınıfta
  `cmdb_ci/merge`); uzlaştırıcı uygular:
  1. Engelleri yeniden denetler (`evren_core.dedup.blockers`: tür ailesi, seri/UUID çelişkisi, ana CI emekli ya da
     mükerrer, zaten birleştirilmiş) ve birleştirme yasağı istisnasını.
  2. İlişkileri bildirenleriyle ana CI'a taşır; iki CI arasındaki ilişki kalkar.
  3. Mükerrerin kaynak kayıtlarını ana CI'a `merge` yöntemiyle, isteyenin adıyla bağlar; mükerrerin kimlik profili
     boşalır; bağımlı CI'lar ana CI'a geçer; ana CI kaynak önceliğiyle yeniden uzlaştırılır (alan alan seçim yoktur).
  4. Yalnız mükerrerde elle girilmiş ve ana CI'da boş değerleri ana CI'ın Manual kaydına aktarır; elle ilişkiler ana
     CI'a geçer.
  5. Mükerreri emekliye ayırır (Manual kaydında yaşam döngüsü) ve `duplicate_of`'u yazar. CI silinmez.
  6. Açık süreç kayıtlarının CI alanını ve etkilenen CI satırlarını ana CI'a taşır (`itsm.merge_move_records`;
     uzlaştırıcının süreç tablolarına yazma yetkisi yoktur, işlev bekleyen istekle çalışır). Kapanmış kayıtlar kalır.
  - Ne taşındığı isteğin `details` alanındadır. **Geri alma** (`unmerge`) buna göre tersini yapar; birleştirmeden
    sonra başka karar verilmiş bağa dokunmaz.
  - Mükerrere sonradan gelen kaynak kaydı ve kuyruk kararı ana CI'a yönlenir (`_merged_into`).

## 4. Uzlaştırma

- Kurallar **kaynak rolüne** yazılır (`Discovery`, `Virtualization`, `Network`…); ürün adı kurala girmez (ADR-0009). Veri kaynağı → rol eşlemesi `metadata/data_sources.yaml`, kod `evren_core.sources.SourceRegistry`.
- (sınıf, öznitelik) için kural varsa yalnızca yetkili rollerdeki kaynaklar yazar. Öncelik numarası küçük olan kazanır; aynı roldeki kaynaklar `role_rank` ile sıralanır.
- Kurallar alt sınıflara kalıtılır. Alt sınıfta aynı öznitelik için kural varsa en özel seviye kazanır; örneğin ağ cihazlarında ağ keşfi rolü (NNMi).
- **Veri tazeleme:** yüksek öncelikli rolün verisi süreyi aştıysa (ör. sanallaştırma 3 gün) sıradaki taze kaynak kabul edilir.
- **Gölge kaynak** (`lifecycle: shadow`) karar vermez; değeri karşılaştırma için `AttributeDecision.shadow` içinde döner. Emekli kaynak yok sayılır.
- **Yetkisiz deneme:** yetkili hiçbir kaynak değer vermediğinde reddedilen değer kaybolmaz; `Reconciler.reconcile_report().rejected` ile raporlanır (CI 360° ekranında görünür).
- Kural yoksa en güncel gözlem kazanır. `null` hiçbir zaman değer silmez.
- **Seçim listesinin eşlenen eski yazımları (ADR-0090):** seçim listeli alanda kaynağın yazımı (ör. "Sunucu", "SERVER ")
  listedeki bir değerin eşlenen eski yazımıysa liste değerine çevrilir; kaynağın yazımı kazananın yanında
  `normalized_from` olarak saklanır. Eşlemesi olmayan liste dışı yazım olduğu gibi yazılır (reddedilmez). Kullanımdan
  kaldırılan değeri kaynak gönderirse yazılır; yalnız elle yeni seçim engellenir. Eşleme değişince iz anahtarı
  `norm:choice.<tablo>.<alan>` değişir ve o yazımları taşıyan CI'lar yeniden uzlaştırılır (`meta.rule_rollout.value_match`).
- **Referans verisi isteği (ADR-0090):** `ingest.reference_edit` istekleri uzlaştırıcı turunda uygulanır: yeni satır
  `source = 'evren'` ile yazılır; ServiceNow satırı, aynı ad, olmayan satır ve etkinlik sütunu olmayan tabloda
  pasifleştirme gerekçesiyle reddedilir. İstekler yazıldıkları sırayla (`clock_timestamp()`) uygulanır.
- **Yönetişim alanları** (destek grubu, sahip, yaşam döngüsü) yalnızca Manual ve geçiş döneminde ITSM rolü (ServiceNow) tarafından yazılır.
- **Keşif sahipli alanlarda Manual en düşük önceliktedir (900):** elle girilen değer yalnızca keşif kaynağı yoksa geçerlidir.
- **Elle düzenleme (ADR-0012):** CI başına tek `Manual` kaynak kaydı (`source_key` = CI sys_id). Arayüzdeki Düzenle penceresi yalnızca değişen alanları gönderir; uzlaştırıcı kayda ekler ve uzlaştırır. Sonuç alan başına: uygulandı, yedek (daha öncelikli kaynak var) veya kaldırıldı. Manual kayıt kimlik anahtarı eklemez.
- **Elle oluşturma ve CSV (ADR-0026):** istek kimlik çözümlemesinden geçer. Kesin eşleşmede CI açılmaz ve zorlanamaz; belirsiz eşleşmede veya kimlik anahtarı olmadan aynı ailede aynı adda gerekçeli karar istenir; yeni CI'ın kimlik anahtarları bu tek seferde dizine girer (keşif sonradan aynı CI'a bağlanır). CSV satırları aynı yoldan, dosyadaki sırayla geçer; güncelleme yapmaz.
- **Öznitelik güveni (ADR-0063):** her değer, kaynak bilgisinden okuma anında türetilen bir düzey alır: Doğrulanmış, Tek kaynak, Zayıf, Çelişkili, Bilinmiyor. Düzey Türkçe gerekçeyle gelir ve saklanmaz.
  - Doğrulanmış: yetkili ve taze kaynak; başka bağımsız kaynak aynı değeri bildiriyor ya da yönetişim alanında sahiplik onayı geçerli.
  - Çelişkili: yetkili başka kaynak taze gözlemde farklı değer bildiriyor.
  - Zayıf: eski, kuralsız, tazeleme yedeği veya görülmeyen kayıt.
  - Değerler normalleştirilerek karşılaştırılır: ad, FQDN, IP, MAC, seri, işletim sistemi ailesi ve sürümü, sayı.
  - Kaynağın son çalışması sağlıksızsa o kaynak doğrulamaz. Uzlaştırıcı kararın türünü (`basis`: rule, refresh, latest) kaynak bilgisine yazar. Politika `metadata/trust.yaml`.

## 5. Devre kesici ve eskime

- Taban çizgisi son başarılı çalışmaların medyanı ve MAD'ıdır.
- **OPEN** durumuna geçiren koşullar:
  - Tamamlanmamış çalışma.
  - Sıfır kayıt.
  - Hata oranı ≥ %2.
  - Değişim oranı ≥ %35 (eşleme hatası belirtisi).
  - Taban çizgisine göre ≥ %15 düşüş.
- Yeterli geçmiş yoksa **WARN** verilir ve eskime bekletilir.
- Eskime yalnızca `OK` çalışmalarda ve **tüm** gözlemci kaynaklar CI'ı görmüyorsa öneri üretir. CI silinmez (ADR-0028):
  - Gözlemci roller keşif, sanallaştırma, ağ, izleme ve uç nokta güvenliğidir. ITSM, elle giriş ve platform CI'ı "canlı" tutmaz. Gözlemci kaydı olmayan CI eskimeye girmez.
  - Kural sınıf hiyerarşisinde en yakın atadan alınır (`staleness`). Süre `stale_after_days` değerini geçerse öneri **eskimiş**, `absent_candidate_after_days` değerini geçerse **emekliye ayırma adayı** olur (`insight.staleness_case`; CI başına tek açık öneri).
  - Bağlı gözlemci kaynaklardan birinin son çalışması tamamlanmamışsa veya `OK` değilse karar bastırılır; öneri ne ilerler ne kapanır.
  - Golden record kendiliğinden değişmez. Veri sorumlusu gerekçeyle **emekliye ayırır** ya da **korur**. Emekliye ayırmada yaşam döngüsü (End of Life / Retired, `install_status` 7, `operational_status` 6) Manual kaydına yazılır; değişim nedeni `staleness`. Uzlaştırıcı uygulama anında aday durumunu ve devre kesiciyi yeniden denetler.
  - CI yeniden görülünce açık öneri kapanır. Emekli CI yeniden görülürse `retired_ci_seen` anomalisi açılır; CI kendiliğinden canlanmaz.

## 6. Yetkisiz değişiklik (ADR-0025)

Şu durumda anomali kaydı açılır:

- Golden record'da izlenen bir öznitelik değişti (RAM, CPU, OS, seri, firmware; `metadata/change_control.yaml`), **ve** değişikliği gözlemci rolündeki bir kaynak **kendi kaydında** gördü. Kazanan kaynağın değişmesi, ilk doldurma, elle düzenleme ve ayırma sapma sayılmaz.
- CI için değişiklik aralığında (kaynağın eski değeri son gördüğü an → yeni değeri ilk gördüğü an) yetkili ve penceresi örtüşen bir değişiklik kaydı (`ref.sn_change_request` + `ref.sn_task_ci`) yok.

Karar gecikmeli verilir (bekleme süresi; acil değişiklik kaydı geç gelebilir). Açık anomali bir süre yeniden denenir; sonradan gelen onaylı kayıt kapsarsa anomali kapanır, kanıt kalır. Devre kesici çalışmayı açtıysa karar verilmez (eşleme hatası toplu sahte kanıt üretmez).

Bu kayıt GRC Platformu'nda "yetkisiz değişiklik" kontrolüne (CMDB-05) kanıt olur. Yanlış alarmı Veri sorumlusu gerekçesiyle işaretler; karar denetim izindedir.

## 7. Sahiplik onayı (ADR-0027)

Kapsamdaki CI'ın sorumlusu (`owned_by` veya `managed_by` alanındaki kişi) kaydı dönemsel olarak onaylar ya da neden ve gerekçeyle reddeder. Kapsam ve süre `metadata/attestation.yaml` dosyasındadır: üretimdeki altyapı, uygulama ve hizmetler 180 gün, diğerleri 365 gün. Emekli CI kapsam dışıdır.

- Onay istek olarak kaydedilir. Uzlaştırıcı kişinin hâlâ sorumlu olduğunu ve CI'ın kapsamda olduğunu yeniden denetler. Sonra dört alanı yazar: `attestation_status`, `attested`, `attested_by`, `attested_date`. Bu alanlar CI'ın Manual kaynak kaydına yazılır ve uzlaştırmadan geçer; değişim nedeni `attestation`'dır. Hiçbir keşif veya ITSM kaynağı bu alanları yazamaz.
- Süre dolunca ya da onaylayan artık sorumlu değilse dönemsel tarama CI'ı "Henüz incelenmedi" yapar. Son onayın kişi ve tarih bilgisi kanıt olarak kalır.
- Ret, Veri sorumlusu için bir anomali açar. CI sonradan onaylanırsa anomali kapanır, kanıt kalır. Ret CI'ı silmez ve emekliye ayırmaz.
- Sahipsiz CI'ın onay verecek kimsesi yoktur; bu CI'lar ayrı görünümde listelenir. Geçersiz onaylar GRC kontrolü CMDB-06'ya kanıt olur.

## 8. Etki analizi (ADR-0030)

Her ilişki tipinin hangi ucunun diğerine bağımlı olduğu `metadata/relationship_types.yaml` dosyasındaki `impact` alanında yazılıdır:

- `parent`: ebeveyn çocuğa bağımlıdır. Örnek: uygulama hizmeti "Depends on" sunucu.
- `child`: çocuk ebeveyne bağımlıdır. Örnek: örnek "Contains" veritabanı.
- `none`: bağımlılık yoktur. Örnek: fiziksel bağlantı.

Etki analizi bu yönle iki tarafa yürür. **Yukarı** yürüyüş, CI düşerse etkilenenleri bulur: uygulama hizmeti, iş uygulaması, iş hizmeti. **Aşağı** yürüyüş, CI'ın bağımlılıklarını bulur.

Yürüyüş döngüye girmez ve derinlikle sınırlıdır. Okuma izni olmayan CI'ın adı gösterilmez, ama yürüyüş onun üzerinden devam eder. Hizmet katmanı ServiceNow'dan gelir; sunucu ve ağ cihazı keşiften gelir; ikisi golden record'da birleşir.

## 9. İlişki yaşam döngüsü ve zaman içinde sorgu (ADR-0031)

**Bildiren tutulur.** `cmdb.cmdb_rel_ci_source` her ilişkiyi bildiren kaynak kaydını saklar. Aynı ilişkiyi iki kaynak ya da iki uç bildirebilir; elle giriş de `Manual` kaynağının bildirimidir. CI panelinde ve ilişki haritasında "Bildiren: BMC, vCenter" olarak görünür.

**Bildirilmeyen ilişki kalkar.** Bu yıkıcı bir işlemdir ve şu koşulların hepsini ister:

- Çalışma tam (`snapshot`), tamamlanmış ve devre kesicisi `OK` olmalı.
- Kaynak kaydı bu çalışmada gelmiş ama ilişkiyi artık listelemiyor olmalı. Ancak o zaman o kaydın bildirimi düşer.
- Delta çalışması hiçbir bildirimi düşürmez; ilişki listesi eksik olabilir.
- Görülmeyen kaydın ilişkileri korunur; kararı CI'ın eskimesi verir.

Bildireni kalmayan ilişki `cmdb_rel_ci`'dan silinir; CI'lar silinmez. Çalışma notunda "biten ilişki: N" görünür.

**Geçmiş.** İlişkinin açılması ve kalkması iki ucun değişim geçmişine `relation` kaydı olarak yazılır. Satırı değiştirmeyen elle işlem `effect: none` ile işaretlenir.

**Bir andaki hâl** ikinci bir kopya tutulmadan, bugünkü hâlden geri sarılarak bulunur (`evren_core/timeline.py`):

- Öznitelik: o andan sonraki ilk değişikliğin eski değeri; sonra değişmediyse bugünkü değer.
- İlişki: o andan önce açılmış bugünkü ilişkiler; o andan sonraki ilişki olayları geri sarılır.
- CI o anda yoksa bu açıkça söylenir.
- Türetilen zaman damgaları (`first_discovered`, `last_discovered`) değişim geçmişine yazılmadığı için geçmiş anda gösterilmez.

