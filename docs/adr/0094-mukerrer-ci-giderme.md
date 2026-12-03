# ADR-0094: Mükerrer CI giderme — iki CI'ın geri alınabilir birleştirilmesi

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (D1.2b; plan F1-43). ServiceNow adları herkese açık belgelerden doğrulandı (Kaynaklar).

## Bağlam

Evren mükerrer adayını buluyordu ama gideremiyordu:

- Mükerrer adayı görünümü (`ingest.duplicate_candidate`, ADR-0055) iki ölçüt kullanır. Ya aynı güçlü anahtarı (seri,
  UUID, FQDN, MAC, dış kimlik) taşıyan birden fazla etkin CI vardır, ya da açık eşleştirme kaydında aynı kayda birden
  fazla aday çıkmıştır. Sağlık panosu ve gölge mod raporu bu adayları sayıyordu.
- Ayırma (ADR-0011) yanlış bağlanmış kaynak kaydını CI'dan ayırıyordu. Ama iki ayrı CI'ın aynı nesne olduğu durumda
  yapılacak bir şey yoktu. Örnek: vCenter eski adla ikinci bir kayıt açmış, ServiceNow'dan iki kayıt gelmiş.
- Kılavuz (09-raporlar) bunu açıkça yazıyordu: "Bugün Evren iki CI'ı birleştiremez."

ServiceNow'un deseni (CMDB Workspace → Duplicate CIs, de-duplication task `reconcile_duplicate_task`, Duplicate CI
Remediator):

- Analist ana CI'ı seçer. Sistem en çok ilişkisi olan, en son keşfedilen, en son güncellenen ya da en eski oluşturulan
  CI'ı önerir.
- İlişkiler ve ilgili kayıtlar ana CI'a taşınır.
- Mükerrerin `duplicate_of` alanı ana CI'ı gösterir. Mükerrer silinir ya da özel değerlerle (ör. emekli) tutulur.

## Karar

### 1. Akış: istek → uzlaştırıcı (kural 1 ve 3)

- API golden record'a yazmaz. İstek `ingest.merge_request`'e yazılır (göç 0094): eylem, ana CI, mükerrer, gerekçe
  (en az 10 karakter) ve isteyen.
- Uzlaştırıcı isteği uygular. Engelleri uygulama anında yeniden denetler; geçmezse isteği gerekçesiyle reddeder.
- API isteğin yalnız sütunlarını yazabilir; durumu ve ayrıntıyı yazamaz. Uzlaştırıcı yalnız durum, sonuç notu,
  ayrıntı ve uygulama zamanını yazar; isteğin içeriğini değiştiremez. Silme ikisine de kapalıdır.
- Aynı mükerrer için aynı anda tek bekleyen istek olabilir. Bir birleştirme en çok bir kez geri alınır (benzersiz
  dizinler).
- Yetki: iki CI'ın sınıfında da `cmdb_ci/merge` izni gerekir (Eşleştirme analisti). Koşullu izin (ABAC) kayda göre
  değerlendirilir.
- Her istek denetim izine yazılır (`ci_merge`, `ci_unmerge`). Ayrıca olay yayımlanır: istek için
  `evren.ci.merge.requested.v1`; uygulanınca `evren.ci.merged.v1` ve `evren.ci.unmerged.v1` (webhook aboneliğine açık).

### 2. Ana CI'ı insan seçer; Evren gerekçesiyle önerir

Öneri sırası (`evren_core.dedup.recommend_main`):

1. ServiceNow'da kaydı olan CI. Olay, değişiklik ve talepler bu sys_id'yi gösterir; Evren'e özgü ilk ölçüttür.
2. En çok ilişkisi olan CI.
3. En eski oluşturulan CI.
4. Ölçütler eşitse ilk CI.

Önizleme her iki yön için çalışır. İnsan öneriyi değiştirebilir.

### 3. Alan alan seçim yok: kaynak kayıtları taşınır

Evren'de öznitelikler kaynaklardan uzlaştırılır. ServiceNow'daki "her alan için hangi CI'ın değeri kalsın" seçimi
burada anlamsızdır: bir sonraki keşif turu elle seçilen değeri ezerdi. Bunun yerine:

- Mükerrerin kaynak kayıtları ana CI'a `merge` yöntemiyle, isteyenin adıyla bağlanır. Eski bağ geçmişte kalır
  (`end_reason`: "mükerrer birleştirildi").
- Ana CI kaynak önceliğiyle yeniden uzlaştırılır. Mükerrerin kimlik profili boşalır, yeni kayıt artık ona eşleşmez.
- İlişkiler bildirenleriyle birlikte ana CI'a taşınır. İki CI arasındaki ilişki kalkar (CI kendisiyle ilişkili olamaz).
- Bağımlı CI'lar (yazılım, disk, ağ adaptörü) ana CI'a geçer.
- **Açık süreç kayıtları** (olay, problem, değişiklik, talep; `itsm.task.cmdb_ci` ve etkilenen CI'lar `itsm.task_ci`)
  ana CI'ı gösterir. ServiceNow'un "related items" adımının karşılığıdır. Kapanmış kayıtlar kanıttır, değişmez.
  Uzlaştırıcının süreç tablolarında yazma yetkisi yoktur. Taşımayı dar kapsamlı `itsm.merge_move_records` işlevi
  yapar: kaynağı, hedefi ve kişiyi bekleyen istekten okur, keyfi taşıma yapamaz. Alan geçmişi (`itsm.sys_audit`)
  isteyenin adıyla yazılır. Kayıt aynı CI'ı iki kez etkilenen olarak göstermez. Açık yönetişim görevleri
  taşınmaz: mükerrer emekliye ayrıldığı için kampanya görevi iptal olur (göç 0093), kural bulgusu kapanır; kural
  ana CI'da gerekiyorsa görevi yeniden açar.
- **Yalnız mükerrerde elle girilmiş ve ana CI'da boş olan değerler** ana CI'ın Manual kaydına aktarılır. Ana CI'ın
  dolu değeri kalır; önizleme bunu gösterir. Yaşam döngüsü, sahiplik onayı ve sistem alanları aktarılmaz.
- Elle ilişkiler ana CI'a geçer. Başka CI'ların mükerrere elle ilişkisi ana CI'ı gösterir.
- Mükerrer **silinmez**: emekliye ayrılır (Manual kaydında yaşam döngüsü) ve `duplicate_of` ana CI'ı gösterir.

Uzlaştırıcı ne taşıdıysa isteğin `details` alanına yazar. Geri alma buna göre yapılır.

### 4. Engeller (önizleme, istek ve uygulama aynı kural)

- Aynı CI.
- Mükerrer zaten birleştirilmiş.
- Ana CI başka bir CI'ın mükerreri.
- Ana CI emekli. Emekli mükerrer ise birleştirilebilir.
- Farklı tür: kimlik ailesi farklı, ör. fiziksel sunucu ile sanal makine.
- Seri ya da UUID çelişkisi (kural 7: ad tek başına kimlik değildir). İki taraf da seri taşıyor ve ortak değer
  yoksa bunlar iki ayrı nesnedir. İleti, yanlış bağlanmış kaydı önce Ayır… ile ayırmayı önerir.
- Bekleyen istek.
- Birleştirme yasağı istisnası (ADR-0047): mükerrerin bir kaynak kaydı bu ana CI'a bağlanamaz.

### 5. Geri alma

- Uygulanmış birleştirme "Geri al…" ile geri alınır (`unmerge`). Gerekçe zorunludur.
- Taşınan kaynak kayıtları mükerrere döner, ama yalnız bağ hâlâ birleştirmenin kurduğu bağsa. Birleştirmeden sonra
  başka bir karar verilmiş kayda dokunulmaz; sonuç notu sayısını yazar.
- İlişkiler özgün satırlarına döner. Bağımlılar, elle değerler ve elle ilişkiler geri taşınır. Aktarılan değer
  birleştirmeden sonra değiştirildiyse kalır.
- Mükerrerin yaşam döngüsü önceki hâline döner (sonradan elle değiştirilmediyse) ve `duplicate_of` temizlenir.
- Ana CI da sonradan başka bir CI'a birleştirildiyse önce o birleştirme geri alınmalıdır.

### 6. Kaynak kaydının var olan bir CI'a taşınması

Ayırma uç noktası `target_ci` alıyordu ama arayüz yalnız "yeni CI'a" seçeneği sunuyordu. Ayırma penceresine "Var olan
bir CI'a" seçeneği eklendi. Hedefte önce olası mükerrerler listelenir, arama da yapılabilir. Hedef sınıfta birleştirme
izni gerekir (değişmedi).

### 7. ServiceNow replikası

- Mükerrer ServiceNow'da yeni kayıt olarak açılmaz.
- ServiceNow'da zaten kaydı varsa birleştirmeyle gelen emekliliği oraya da gider. Böylece ServiceNow'da iki etkin
  kayıt kalmaz.
- `duplicate_of` alanı replikaya gönderilmez; Evren'in iç izidir (`ALWAYS_EXCLUDED`).
- Mükerrerin ServiceNow'daki olay, değişiklik ve talep kayıtları taşınmaz. Kural 11 gereği Evren ServiceNow'da task
  değiştirmez. Önizleme bunu uyarı olarak söyler; ana CI önerisi bu yüzden ServiceNow'daki kaydı önceler.

### 8. Arayüz ve bağlantılar

- CI panelinde "Mükerrer giderme" bölümü:
  - olası mükerrerler (görünümle aynı ölçüt, gerekçeleriyle);
  - "Birleştir…" ve "Başka bir CI ile birleştir…";
  - birleştirme geçmişi ve "Geri al…".
- Birleştirilmiş CI'ın panelinde üst şerit: ana CI'a bağlantı, geri alma.
- Önizleme penceresi:
  - ana CI seçimi (önerilen işaretli, gerekçesiyle);
  - engeller ve "ne olacak" listesi (taşınan kayıtlar, ilişkiler, bağımlılar, açık süreç kayıtları, aktarılan elle
    alanlar);
  - uyarılar ve gerekçe alanı.
- Mükerrer adayına iniş (sağlık panosu → CI listesi `mukerrer-adayi`) ve gölge mod raporu CI panelini açar. Giderme
  oradan yapılır.

## Değerlendirilen seçenekler

- **ServiceNow gibi alan alan seçim:** Kaynaktan uzlaştırılan alanda seçim bir sonraki turda ezilir. Kalıcı olması için
  her seçimin istisna kaydına dönmesi gerekirdi; karmaşık ve kırılgan. Kaynak kayıtlarının taşınması aynı sonucu
  kalıcı verir.
- **Mükerrerin silinmesi:** Kural 3 (CI silinmez) ve geri alınabilirlik buna izin vermez. ServiceNow da mükerreri
  `duplicate_of` ile tutabilir.
- **Doğrudan API'den yazma:** Kural 1'i bozar. Engellerin uygulama anında yeniden denetlenmesi uzlaştırıcıda kalır.
- **Dört göz (ikinci kişinin onayı):** Plan maddesi bunu öneriyordu. Benimsenmedi: birleştirme tamamen geri
  alınabilir ve Evren'in öteki kimlik kararlarıyla (kuyruk kararı, ayırma) aynı düzeydedir; bunlar da tek
  analistin kararıdır. ServiceNow'da da giderme görevini tek kişi tamamlar. Engeller (seri/UUID çelişkisi, tür
  farkı) yanlış birleştirmenin en tehlikeli hâlini zaten durdurur; gerekçe, denetim izi ve geri alma izlenebilirliği
  sağlar. Dört göz geri alınamayan işlemlerde kalır (şema ve politika setleri, istisnalar). İlk yüklemede yüzlerce
  mükerrerin giderilmesini ikinci onay yavaşlatırdı. Gerekirse sonradan politika olarak eklenebilir.
- **Toplu (çoklu) birleştirme:** İkiden fazla CI ikişer ikişer birleştirilir. Her adım ayrı önizlenir ve geri alınır.

## Sonuçlar

- Mükerrer adayı artık yalnız sayılmaz, panelden giderilir. Her adım denetim izinde ve geri alınabilir.
- Kılavuz (03-eslestirme, 09-raporlar, 01-ci-bulma), API belgesi, tehdit modeli ve CLAUDE.md dosya haritası
  güncellendi.
- Testler:
  - çekirdek engel ve öneri kuralları (16);
  - uzlaştırıcıda uçtan uca birleştirme ve geri alma, uygulama anında engel, yasak istisnası, sonradan değişen bağ,
    açık ve kapanmış süreç kayıtları (5);
  - API: yetki, CSRF, idempotency, engeller (3);
  - veritabanı rolleri;
  - replika;
  - tarayıcı (klavye, ana CI değişimi, kısa gerekçe, geri alma, mobil).

## Bilinen sınırlar

- Geri almadan sonra, birleştirme süresince kaynakların ana CI'a bildirdiği yeni ilişkiler ana CI'da kalır. Kaynak
  bir sonraki tam çalışmasında bunları doğru CI'a yeniden bildirir; ara dönemde ana CI'da görünebilir.
- ServiceNow'da mükerrere bağlı task kayıtları ServiceNow'da elle taşınmalıdır (kural 11).
- Geri almada yalnız hâlâ açık ve ana CI'ı gösteren süreç kayıtları mükerrere döner; birleştirmeden sonra kapanan
  kayıt ana CI'ı göstermeye devam eder (kapanmış kayıt değiştirilmez).
- Olası mükerrer listesi CI başına en çok 20 adaydır. Ad benzerliği ölçüt değildir (kural 7); yalnız adı benzeyen CI
  "Başka bir CI ile birleştir…" ile aranarak seçilir.
- Veriler sentetiktir. Canlı ServiceNow ve keşif verisiyle kabul U10'dadır.

## Kaynaklar

- ServiceNow, [Duplicate CIs remediation](https://www.servicenow.com/docs/r/Ir~NPf1dr8MGFXQE6QlBoQ/3l0Y6ZLPqsAJss1h7oCRug)
- ServiceNow, [Remediate a de-duplication task (manual)](https://www.servicenow.com/docs/r/zS6yb8e~gR8BPjeviYdV9g/hRjMz0zJxZjYw3tWfqWaGQ)
- ServiceNow, [Remediate a de-duplication task (legacy)](https://www.servicenow.com/docs/r/Ir~NPf1dr8MGFXQE6QlBoQ/nvym0fd~qU0GqY3w1b8i6A)
- ServiceNow, [De-duplication tasks](https://www.servicenow.com/docs/r/servicenow-platform/configuration-management-database-cmdb/de-duplication-tasks.html)
