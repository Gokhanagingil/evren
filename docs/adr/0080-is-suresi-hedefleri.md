# ADR-0080: Süreç uygulaması 3 — iş süresi hedefleri (ServiceNow SLA deseni) ve onay hatırlatması

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (E1.4; plan F4-06)

## Bağlam

E1.2 (ADR-0078) süreç kayıtlarının durum geçişlerini, E1.3 (ADR-0079) onay akışını getirdi. Kayıtların ne kadar sürede
yanıtlandığı ve çözüldüğü ölçülmüyordu. Ayrıca E1.3, karar bekleyen onaya hatırlatmayı bu adıma ertelemişti.

Herkese açık ServiceNow belgelerinden doğrulananlar:

- SLA tanımı `contract_sla` tablosundadır. Kayda bağlanan süre `task_sla` satırıdır.
- Tanım bir takvim (`schedule`) kullanır. Başlama, duraklatma, sürdürme, durdurma, iptal ve sıfırlama koşulları kayıt
  açılınca ve her güncellemede değerlendirilir.
- `task_sla` aşamaları: İşliyor, Duraklatıldı, Tamamlandı, İptal edildi. `has_breached` alanı vardır.
- İhlalden sonra süre durdurulana kadar işlemeye devam eder.
- Geriye dönük başlangıç vardır: süre kaydın bir zaman alanından başlatılabilir.

Bu ADR'de iki soru yanıtlanır:

1. SLA tanımı metadata mı (kural 6), kurum politikası mı?
2. Hesabı kim yapar?

## Karar

### 1. Tanım kurum politikasıdır: `metadata/sla.yaml`, panelden 14. politika

Hedef süreleri, takvimler, resmî tatiller, uyarı eşiği ve hatırlatma süresi kurumun **kararıdır**. Sınıf ya da alan
eklemek gibi bir şema değişikliği değildir. Bu yüzden Z1.3'ün deseniyle yönetilir:

- Dosya `metadata/sla.yaml`'dır.
- Panelde `set_policy` ile değişir: değişiklik setinde taslak → onay → yayın; hazırlayan onaylayamaz (dört göz).
- Yayınlanan değer hemen yürürlüğe girer (`PolicyLayer`). API ve görev çalışanı aynı katmanı okur.

Panelden düzenlenen bölümler:

- **Tanımlar** (satır başına; eklenir, kaldırılır): ad, kayıt türü, tür (yanıt ya da çözüm), öncelik (boşsa her
  öncelik), süre (takvimde geçen dakika), takvim. Takvim seçenekleri yürürlükteki takvimlerden gelir.
- **Takvimler**: günler (Pazartesi–Cuma, Pazartesi–Cumartesi, her gün), başlangıç ve bitiş saati, resmî tatillerde
  çalışılıp çalışılmadığı.
- **Resmî tatiller** (eklenir, kaldırılır).
- **Uyarı eşiği** (%50–95; varsayılan %75).
- **Onay hatırlatması** (1–168 saat; varsayılan 8).

Sınıf başına hangi durumun duraklattığı, tamamladığı ve iptal ettiği (`tables`) **süreç kuralıdır**. Süreç tanımıyla
birlikte değişir (E1.4b) ve dosyada kalır.

> **Güncelleme (E1.4b, ADR-0081):** durum kuralı `sla.yaml`'daki `tables` bölümünden çıkarıldı. Artık
> `task_model.yaml`'da durumun `sla` rolüdür (`pause`, `stop`, `cancel`). Süreç tanımı ekranından `set_process`
> işlemiyle değişir; iki yerde yönetilmez.

### 2. Koşullar bildirimseldir, betik yoktur

- **Başlama:** kaydın sınıfı ve önceliği. Aynı sınıf ve türde bir kayda iki tanım uyamaz; doğrulayıcı reddeder.
- **Yanıt** (`response`): kayıt ilk durumundayken işler, ilk durumdan çıkınca tamamlanır. Kayıt ilk durumu atlayarak
  açılırsa yanıt hedefi uygulanmaz: yanıt açılışta verilmiştir.
- **Çözüm** (`resolution`): `pause` durumunda duraklar, `stop` durumunda tamamlanır, `cancel` durumunda iptal olur.
  - Olayda Beklemede ve Çözüldü saati durdurur, Kapandı tamamlar, İptal iptal eder.
  - Böylece yeniden açılan olayın saati kaldığı yerden sürer. ServiceNow'da da yaygın yapılandırma budur.
  - Talep kaleminde Kapandı (tamam) tamamlar; tamamlanmadan kapanma ve atlama iptal eder.
- **Öncelik değişirse:** eski tanım iptal edilir. Yeni önceliğin tanımı kaydın açılış anından başlar (geriye dönük).
  Aradaki duraklamalar sayılmaz; bu ServiceNow'un varsayılanıdır. Geriye dönük başlangıçta hedef çoktan geçmişse süre
  ihlal edilmiş olarak bağlanır.
- **Tekrar:** tamamlanan tanım aynı kayıtta yeniden başlamaz.
- **Dışarıda kalanlar:** değişiklik ve problem kayıtlarına bu sürümde tanım yok. Kurum isterse tanım ve süreç kuralı
  ekler.

Doğrulayıcı şunları da reddeder:

- bilinmeyen durum;
- ilk durumu tamamlayan ya da iptal eden kural;
- iki işe bakan durum;
- tamamlayan durumu olmayan sınıf;
- geçersiz saat ya da gün;
- aynı tatilin iki kez yazılması;
- tanımda bilinmeyen alan (betik ya da koşul ifadesi sokulamaz).

### 3. Hesap: olaylar API'de, işaretler görev çalışanında, ilerleme okuma anında

Üç yer arasındaki iş bölümü, gerekçeleriyle:

- **Olaylar (API, kaydın işleminde):** bağlama, duraklatma, sürdürme, tamamlama, iptal.
  - Kayıt açılınca, her güncellemede ve onay kararından sonra `evren_core.sla.evaluate` değerlendirir.
  - Gerekçe: durum ve öncelik değişikliğiyle aynı işlemde yazılır. Arada kalan an, iki yazar ve yarış yoktur.
- **İşaretler (görev çalışanı, her tur):**
  - Uyarı eşiğini geçen süreye `warned_at`, hedefi geçen süreye `has_breached` ve hedefin dolduğu an (`breached_at`)
    yazılır. Her biri için bir kez bildirim gider.
  - Gerekçe: zaman geçmesi bir kayıt olayı değildir. Kimse kayda dokunmasa da ihlalin yakalanması ve bildirilmesi
    gerekir. Tek etkin örnek kilidi ve `dedup_key` bildirimi tekler.
- **İlerleme (okuma anında):** yüzde, geçen ve kalan iş süresi.
  - Gerekçe: saklanan yüzde her an bayattır.
  - Kayıt paneli ve görev çalışanı aynı işlevi kullanır (`evren_core.sla.progress`).

Takvim hesabı:

- Saf ve veritabanısızdır: takvimde geçen saniye ve iş saniyesi eklenmiş an.
- Saat dilimi sabit farktır (+03:00). Türkiye 2016'dan beri yaz saati uygulamıyor, bu yüzden `tzdata` bağımlılığı
  eklenmedi.
- Mesaideki süre saatle ya da "iş günü"yle yazılır. 9,5 saatlik mesaide "1 gün" 24 saat değildir.

Liste süzgeci:

- Kayıtlar listesindeki **Aşılan** ve **Dolmak üzere** süzgeci saklanan hedef ve uyarı anıyla SQL'de çalışır.
- Görev çalışanı bu anları her turda yürürlükteki takvim, tatil ve eşikle yeniler. Politika değişince liste bir tur
  içinde güncellenir.

### 4. Saklama (göç 0077)

`itsm.task_sla` (ServiceNow adıyla) şu alanları taşır:

- tanımın kimliği, adı, türü, takvimi ve süresi (bağlandığı anki değer);
- aşama, başlangıç ve bitiş;
- `business_elapsed`: son duraklatmaya kadar biriken iş saniyesi;
- `resumed_at`: işleyen bölümün başı;
- duraklatma anı ve toplam duraklama;
- hedef ve uyarı anı;
- ihlal işareti ve anı, uyarı anı.

Satırın korunması:

- Satır silinmez.
- Tamamlanan ya da iptal edilen satır değişmez.
- Kayıt, tanım, tür, başlangıç, süre, takvim ve ad hiç değişmez.
- İhlal işareti kaldırılamaz.
- Tetikleyici bunları tablonun sahibine karşı da durdurur.
- Kısıtlar aşamayla zaman alanlarının tutarlılığını zorlar.

Yetkiler:

- API satırı ekler ve olay alanlarını yazar.
- Görev çalışanı satırları okur; yalnız işaret alanlarını ve hedef anlarını yazar. Satır ekleyemez, aşamayı ve süreyi
  değiştiremez, kaydı ve onayı değiştiremez.
- Denetçi salt okunur kullanıcı okur.
- Uzlaştırıcı ve CMDB salt okuyucusu iş sürelerini görmez.

### 5. Bildirim ve onay hatırlatması

Yeni bildirim türleri: `sla_warning`, `sla_breached` ve `approval_reminder`.

- **Uyarı:** atanana gider; atanan yoksa gruba, grup da yoksa Süreç uzmanı rolüne.
- **İhlal:** hem atanana hem gruba gider. Önemi kritiktir.
- **Onay hatırlatması:** politikadaki süreyi geçen her onay satırı için bir kez gider. Grup satırında gruba, grupsuz
  satırda Onaylayıcı rolüne gider. Bağlantı İşlerim → Onaylar'dır.
- Bildirimler e-posta ve Teams'e U8.9'un teslim yoluyla gider. Uygulama içinde her zaman görünür.

### 6. Ekran

- **Kayıt paneli → İş süreleri:** süre başına çubuk (`<progress>`, satır içi stil yok). Panelde ayrıca şunlar görünür:
  aşama, geçen ve kalan iş süresi, hedef anı, takvim, Aşıldı ya da Dolmak üzere işareti. Tamamlanan süre "hedef
  tuttu" ya da "hedef aşıldı" der.
- **Kayıtlar listesi:** İş süresi sütunu ve Aşılan / Dolmak üzere süzgeci; klavyeyle kullanılır.
- **Bildirim:** kayıt açma ve güncellemeden sonraki bildirim, iş süresi olaylarını da söyler. Olaylar iş notuna
  yazılmaz: insanların notlarını gölgelemesin. Süreç olaylarının denetim izi E1.5'te gelir. (Güncelleme 02.12.2026, E1.5: iş süresi olayları — bağlama, aşama, uyarı, ihlal — `itsm.sys_audit`'e tetikleyiciyle yazılır ve kayıt panelindeki Değişiklik geçmişinde görünür; ADR-0082.)

## İtirazlar ve yapılmayanlar

- **SLA tanımı şema metadata'sı (kural 6) yapılmadı.** Süreler ve takvimler kurumun sözleşme ve hizmet kararıdır.
  Değişiklik setiyle (dört göz) panelden değişmeleri gerekir. Sınıf eklemek gibi bir şema değişikliği değildir. Durum
  kuralı (`tables`) ise sürecin parçasıdır ve dosyada kalır.
- **ServiceNow'daki koşul oluşturucu ve betik kopyalanmadı.** Koşul yalnız sınıf, öncelik ve durumdur. Daha ince
  koşul (ör. kategori ya da hizmete göre farklı süre) gerçek bir ihtiyaç doğarsa bildirimsel olarak eklenir.
- **Sözleşme (OLA/UC) ve hizmet katalogu kalemine göre süre bu adımda yok.** Talep kaleminde bütün kalemlere tek süre
  uygulanıyor. Kalem başına süre F4-11 (talep karşılama) ile gelir.
- **Süre aşımında tırmanma** (grubun yöneticisine, üst gruba) bu adımda yok. İhlal bildirimi hem atanana hem gruba
  gider. Tırmanma zinciri görev altyapısındaki tırmanmayla (U8.9) birleştirilecek.
- **Arife yarım günü ve vardiya takvimi ilk sürümde yok.** Dini bayramlar her yıl kaydığı için kurum resmî takvimden
  panelden ekler. Dosyada yalnız 2027'nin sabit tarihli resmî tatilleri var.
- **Süreç tanımının panelden düzenlenmesi bu adıma sığmadı; E1.4b olarak ayrıldı.** Bu iş form bölümlerini, geçişleri ve
  iş süresinin durum kuralını kapsar. Formun ve geçişlerin değişmesi açık kayıtları etkiler. Etki provası, geri alma
  ve doğrulayıcıyla birlikte ayrı bir adım ister.

## Sonuçlar

- Olay ve talep kayıtlarında yanıt ve çözüm süreleri ölçülür. Kimse kayda dokunmasa da ihlal yakalanır ve bildirilir.
- Kurum süreleri, takvimi ve tatilleri panelden, dört gözle değiştirir.
- Karar bekleyen onay unutulmaz: süre dolunca onaylayan gruba hatırlatma gider.
- **Sınırlar:**
  - Geriye dönük başlangıçta aradaki duraklamalar sayılmaz (ServiceNow varsayılanı).
  - Bağlanmış sürenin süresi ve takvim kimliği bağlandığı anki değerdedir. Politikadaki süre değişikliği yeni
    bağlanan sürelere uygulanır; takvim saatleri ve tatiller hemen hesaba girer.
  - Görev çalışanı her turda en çok 2.000 işleyen süreyi sınar (hedefi en yakın olanlar önce).
  - Süreler sentetik veriyle sınandı; kurumun hizmet düzeyi sözleşmeleriyle kabul U10'dadır.
