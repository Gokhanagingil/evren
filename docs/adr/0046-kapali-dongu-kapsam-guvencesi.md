# ADR-0046: Kapalı döngü kapsam güvencesi

- Durum: Kabul edildi (P1.1–P1.5); pilot senaryosu tamamlandı (30.11.2026)
- Tarih: 28.11.2026
- Karar verenler: Proje sahibi (öneri: "akıl katmanı ters yönlü de çalışabilir mi?", 28.11.2026), mimari

## Bağlam

Akıl katmanı veriyi kaynaktan Evren'e taşır. Ters yönde de değer üretebilir: Evren uzlaştırdığı bilgiyle bir **kapsam boşluğunu** bulur. Örnek: üretimde çalışan, ama izleme sisteminde olmayan ve uç nokta koruması görmeyen sunucu. Bu boşluk tek bir kaynakta görünmez; ancak kaynakları birleştiren bir katman görür.

Akış şöyle olmalı:

1. Evren boşluğu sorumluya görev olarak gönderir.
2. Sorumlu düzeltir.
3. Evren sonucu yine kaynaklardan doğrular ve görevi kanıtla kapatır.

Proje sahibi bunu erken bir pilotta göstermek istiyor (izlek P1, plan F1-30).

Altyapının çoğu hazırdı: `not_seen_by_role` kural türü, bulgu → sorumluya görev, bulgu giderilince görevin kapanması, kaynak sağlıksızken "belirsiz" sonuç (ADR-0037). Eksikler şunlardı:

- Aynı CI için rol başına ayrı bulgu ve ayrı görev açılıyordu.
- "Çalışıyor" kanıtı yoktu; kapatılmış makine için de görev açılırdı.
- Görülme tazeliği yoktu; izlemesi duran sunucu "izleniyor" sayılırdı.
- Kapsam boşluğu ile kimlik boşluğu ayrılmıyordu.
- Doğrulama olay tetikli değildi.
- Tek ekran yoktu.

## Karar

### P1.1 — Kapsam politikası (`coverage_gap` kural türü)

Kapsam politikası yeni bir kalite kuralı türüdür. Panelden şablonla tanımlanır; ürün adı içermez, rollere yazılır (kural 8).

| Parametre | Anlam | Varsayılan |
| --- | --- | --- |
| `roles` | CI'ı görmesi zorunlu kaynak rolleri | — (en az bir) |
| `fresh_days` | Zorunlu rol için görülme tazeliği (gün, 1–90) | 7 |
| `observed_by` | "Çalışıyor" kanıtı veren roller (isteğe bağlı; zorunlu rollerle kesişemez) | — |
| `observed_within_hours` | Gözlemci rolün CI'ı son kaç saatte görmüş olması gerektiği (1–720) | 48 |

Davranış:

- **Bulgu koşulu:** Kapsamdaki CI, gözlemci rollerden biri tarafından son *N* saatte görülüyorsa (yani çalışıyorsa) ve zorunlu rollerden en az biri tarafından son *M* günde görülmüyorsa bulgu olur.
- **Tek CI, tek bulgu, tek görev.** Bulgunun ayrıntısı eksik rolleri ve her rol için son görülme zamanını taşır, örneğin "İzleme rolünde 14 gündür görülmüyor; Uç nokta güvenliği rolünde hiç görülmedi". Ayrıntı her değerlendirmede güncellenir.
- **Kapanış:** Bir rol giderilince bulgu daralır. Bütün roller giderilince bulgu kapanır ve açık görev kendiliğinden kapanır (ADR-0037).
- **Sayılan kaynaklar:** Yalnızca etkin ve devrediliyor durumdaki kaynaklar kapsam sayar. Gölge ve emekli kaynak saymaz (ADR-0009).
- **Sağlık koşulu:** Zorunlu veya gözlemci rollerden birinin kaynağı son çalışmada sağlıklı değilse kural sonuç vermez ve bulgular değişmez (kural 4).
- **Şablon:** "Üretimde çalışan ama izlenmeyen veya korumasız sunucu". İzleme + uç nokta güvenliği, 7 gün; sanallaştırma veya keşif, 48 saat.
- **En az yetki:** Görev çalışanı yalnızca `ingest.source_record` tablosunun kimlik ve `last_seen` sütunlarını okur. Kayıt içeriğini göremez, yazamaz (göç 0038).

### P1.2 — Kapsam boşluğu mu, kimlik boşluğu mu?

Bir rol sunucuyu "görmüyor" olabilir; ama o rolün kaynağı sunucuyu tanıyor, yalnızca kaydı sunucuya bağlanamamış da olabilir. O durumda sorun sunucu sahibinde değil eşleştirmededir. Yanlış kişiye giden görev güveni en hızlı bozan şeydir.

- **İpuçları:** Eksik her rol için iki iz aranır:
  - o rolün kaynağından gelen ve bu CI'ı aday gösteren **açık eşleştirme kuyruğu kaydı**. Aday ya kural eşleşmesidir (`candidate_ci`) ya da `candidates` içinde en az %50 olasılıklı adaydır. Daha zayıf aday (ör. yalnızca IP'ye dayanan %12) ipucu sayılmaz; gerçek bir kapsam boşluğu kuyrukta beklerken sahibinden gizlenmesin;
  - o rolün kaynağına bağlı, aynı kısa ada veya IP'ye sahip **başka bir CI** (olası mükerrer).
- **Ayrıntı:** `identity` (ipuçları), `identity_roles` (ipucu olan eksik roller), `identity_only` (eksik rollerin hepsinde ipucu var).
- **Yönlendirme:**
  - `identity_only` ise sahibine görev açılmaz. Bulgu eşleştirme analistinin "Size düşen işler" listesine düşer. Kuyruk kararı kaydı bağlayınca sonraki değerlendirmede bulgu kendiliğinden kapanır.
  - Karışık durumda (bir rol kimlik, bir rol gerçek eksik) sahibine görev açılır. Metin kimlik kısmını "olası kimlik boşluğu" diye ayırır.
- **Arayüz:** Bulgu ayrıntısında "Olası kimlik boşluğu" bölümü yer alır; kuyruk kaydına veya diğer CI'a bağlantı verir.
- **En az yetki:** Görev çalışanı kuyruk kaydının yalnızca kimliğini, kaynağını, durumunu ve adaylarını okur. Karar ve gerekçe sütunlarını göremez, yazamaz (göç 0039).
- **Sınır:** Ad eşleşmesi kısa ad (ilk noktaya kadar) ve büyük/küçük harf duyarsızdır; Türkçe harf katlaması SQL'de yapılmaz. Bu yalnızca bir ipucudur; görevi sahibinden alır, bağı ise kurmaz.

### P1.3 — Olay tetikli doğrulama ve kanıtlı kapanış

Sorumlu düzeltti; Evren bunu bir gün sonraki zamanlanmış değerlendirmede değil, kaynağın bir sonraki çalışmasında görmeli. Kapanış da "kural artık bulgu üretmiyor" demekle kalmamalı: kim, ne zaman, hangi çalışmada gördü?

- **Tetik:** Görev çalışanı her turda, kuralın son değerlendirmesinden sonra bağlı olduğu rollerden birinin kaynak çalışması **sağlıklı bitti mi** diye bakar. Sağlıklı bitmiş çalışma şunları taşır:
  - tamamlandı;
  - devre kesici OK (kural 4);
  - kaynak etkin veya devrediliyor (gölge ve emekli kaynak kapsam saymadığı için tetiklemez).

  Çalışmayı uzlaştırıcı, kayıtları işledikten sonra kapatır; tetik bu yüzden işlenmiş veriyi görür. Sağlıklı çalışma varsa kural için tek bir değerlendirme isteği açılır (`trigger = 'source_run'`, tetikleyen çalışma ve kaynak isteğe yazılır). Bir kural için en çok bir bekleyen istek olur (benzersiz dizin); elle istek ile olay tetiği yarışmaz. Görev çalışanı elle istekleri önce işler. Zamanlama değişmez; olay tetiği onun yerine değil, yanında çalışır.
- **Kapanış kanıtı (`details.closure`):** Bulgu kapanırken önceki eksik rollerin her biri için CI'ı o rolde en son gören kaynak, zaman ve çalışma kaydedilir (`ingest.source_record.last_seen`, `last_run`). Örnek not: "Bulgu giderildi: İzleme rolünde Zabbix gördü (30.11.2026 12:05, çalışma 9f8e7d6c). Değerlendirme #12: Zabbix çalışması (1a2b3c4d) sağlıklı bitince." Bulgu açıkken giderilen roller de giderildikleri anki kanıtıyla `details.recovered`'da birikir ve kapanış notuna girer.
- **Kanıt yoksa iptal:** Kanıt yoksa görev "giderildi" diye değil, **iptal** diye kapanır ve nedeni nota yazılır. Bu durumlar:
  - CI kapsamdan çıktı (emekliye ayrıldı, üretimden alındı);
  - gözlemci roller CI'ı artık görmüyor (makine kapatılmış olabilir);
  - kural eksik rolleri artık istemiyor.

  "Giderildi" yalnızca kanıtla söylenir; panoda ve listede kapanma nedeni görünür.
- **Taşınma:** Bulgu kapanınca açık görevi kapatan tetikleyici (göç 0045) kanıt metnini görevin kapanış notuna, kanıtın tamamını görev olayına (`gov.task_event.detail.evidence`) yazar. Görev olayı denetim izine girer (saatlik mühür, SIEM `evren.audit.v1`; ADR-0039). Görev ServiceNow kanalındaysa kapanış notu oraya da gider. GRC Platformu kanıtı bulgu ve görev API'lerinden okur; otomatik aktarım GRC entegrasyonuyla (F2-08) gelir.
- **Arayüz:**
  - Kural ayrıntısında değerlendirmeler "Kaynak çalışması · Zabbix" diye etiketlenir.
  - Kapanan bulguda "Kapanış kanıtı" bölümü rol, kaynak, zaman ve çalışmayı listeler; eski metin "Kapanmadan önceki durum" olarak gösterilir.
  - Açık bulguda "Giderilen roller" bölümü bulunur.
- **En az yetki:** Görev çalışanına çalışma kimliği ve kaydı son gören çalışmanın kimliği okuma yetkisi eklendi (sütun yetkisi). API kaynak çalışması tetiği yazamaz (testli).

### P1.4 — Kritikliğe göre öncelik

Bütün kapsam boşlukları eşit değildir: izlenmeyen bir test sunucusu ile en kritik iş hizmetini taşıyan bir sunucu aynı sırada ve aynı sürede beklememelidir.

- **Desen:** ServiceNow'daki etki × aciliyet. Ekip tanıdık bir dil görür; ServiceNow'a giden görevde de aynı alan (`priority`) dolar.
  - **Etki:** CI'ın etki zinciriyle taşıdığı hizmetlerin en yüksek iş kritikliğidir (`busines_criticality`, ServiceNow yazımıyla).
    - Zincir, ilişki tiplerinin bağımlılık yönüdür (ADR-0030): sunucu → üzerinde çalışan uygulama → uygulamayı kullanan hizmet. En çok 6 adım yürünür; emekli hizmet ve bağımlılık taşımayan ilişki (ör. "bağlanır") sayılmaz.
    - Hizmet bulunamazsa etki "düşük" sayılır ve bu açıkça yazılır: öncelik kuralın önemine göre tahmindir.
  - **Aciliyet:** kuralın önemidir.
  - **Öncelik:** 3 × 3 matristen gelir (1 Kritik … 5 Planlı). Süre, önceliğin süresi (1: 3 gün … 5: 60 gün) ile kuralın süresinden kısa olanıdır.
- **Politika metadata'da:** Etki ve aciliyet eşlemesi, matris, süreler ve derinlik `metadata/priority.yaml`'dadır. Yükleyici doğrular: 3 × 3 matris, beş süre, sınıfta kritiklik alanı, ürün adı yok (kural 8). Dosya yoksa öncelik kapalıdır.
- **Görev çalışanı:**
  - Her değerlendirmede bulgu başına öncelik hesaplanır (`details.priority`: öncelik, etki, aciliyet, belirleyen hizmet, adım sayısı, süre, açıklama).
  - Hizmet zinciri bütün bulgular için tek sorguda yürünür. Sorgu `UNION` ile tekrarları atar ve derinlikle sınırlıdır; yoğun ilişki ağında yol sayısı patlamaz.
  - Görev öncelik ve gerekçeyle açılır (`gov.task.priority`, `priority_basis`). Görev açıklaması gerekçeyi de yazar: "Öncelik 1 - Kritik: Online Satış hizmetini taşıyor (iş kritikliği 1 - most critical, 2 adım)."
- **Kritiklik değişirse:**
  - Açık görevin önceliği bulgununkine çekilir.
  - Süre yalnızca kısalır (en erken yarın), uzatılmaz: sorumluya verilmiş bir süre sessizce uzamasın.
  - Değişiklik görev olayıdır (`priority_changed`, denetim izi).
  - ServiceNow kaydına yalnızca öncelik ve son tarih yeniden yazılır; ikisi de standart alandır, kural 11 korunur.
- **Sıralama:**
  - Görev ve bulgu listeleri önce önceliğe göre sıralanır. Önceliği olmayan görev (kampanya, elle) orta sayılır.
  - "Size düşen işler" kaç görevin kritik veya yüksek öncelikli olduğunu söyler.
- **En az yetki:**
  - Önceliği yalnızca görev çalışanı yazar. API ve sorumlu yazamaz; elle yükseltme ayrı bir karar olur.
  - Kapanan görevin önceliği ve süresi değişmez (tetikleyici).

### P1.5 — Kapsam dosyası

Bir sorumlu, konfigürasyon yöneticisi veya denetçi aynı soruların yanıtını tek yerde görmelidir: bu CI'ı hangi rol görmeli, kim görüyor ve en son ne zaman, ne eksik, hangi hizmeti taşıyor, öncelik ne, görev kimde?

- **Tek cümle:** Örnek: "IST-CRM-03: Uç nokta güvenliği rolü 10 gündür görmüyor; Online Satış hizmetini taşıyor, öncelik 1 - Kritik; görev EGT0001003 · Ayşe Demir · son tarih 03.12.2026."
  - Cümlenin sırası: ne eksik (veya kapsamda olduğu), taşıdığı hizmet ve öncelik, görev kimde.
  - Kimlik boşluğunda "kaynak kaydı eşleştirme kuyruğunda" der.
  - Çalıştığına dair kanıt yoksa kapsam değerlendirilmez ve bu söylenir.
  - Politikanın kapsamadığı CI için "hiçbir kapsam politikasının kapsamında değil" der ve görenleri sayar.
  - Ton: kanıtlı kapsam yeşil; eksik turuncu; eksik ve öncelik 1–2 kırmızı; değerlendirme yoksa nötr.
- **Ayrıntı (istenince açılır):**
  - Rol × kaynak × son görülme. Zorunlu roller ve gözlemci roller, CI'ı kapsayan etkin kapsam kurallarının birleşimidir; en sıkı tazelik geçerlidir. Gölge ve emekli kaynak satırda görünür ama kapsam saymaz.
  - Politika adı.
  - Taşıdığı hizmetler ve iş kritiklikleri (P1.4 zinciri).
  - Öncelik.
  - Sorumlu (sahip, yöneten, destek grubu).
  - Açık kapsam bulgusu ve görevi.
- **Nerede:**
  - CI ayrıntısında: API modunda, eski "kaynak kapsamı" şeridinin yerinde. Şerit bağın olup olmadığına bakıyordu, tazeliğe değil; "Var" deyip 10 gündür görülmeyen CI'ı saklıyordu.
  - Kapsam bulgusunun ayrıntısında.
- **API:** `GET /api/v1/ci/{sys_id}/coverage`. Salt okumadır, CI sınıfında okuma izni ister. Mantık `evren_core.coverage_file`'dadır (saf ve testli). Kapsam koşulu sözlükten derlenir; değerler parametredir.

Pilot senaryosu böylece uçtan uca çalışır:
1. Kapsam politikası boşluğu bulur.
2. Kimlik sorunu ayrılır.
3. Sorumluya, taşıdığı hizmetin kritikliğine göre öncelikli görev açılır.
4. Kaynak çalışması sağlıklı bitince doğrulanır.
5. Kanıtla kapanır.
6. Hepsi tek ekranda görünür.

### Değişmeyenler

- Evren kaynak sisteme yazmaz (kural 2). Düzeltmeyi sorumlu yapar, Evren doğrular.
- Otomatik düzeltme istenirse ayrı bir eylem kanalı ve insan onayı gerekir; bunun için ayrı bir karar kaydı yazılır.

## Sonuçlar

- Aynı motor yedekleme, zafiyet tarama, yama ve log gönderimi kapsamı için de çalışır: o kaynak geldiğinde metadata'ya yeni bir rol eklenir ve politikada yeni bir satır olur. Kod değişmez. Maruziyet yönetimi (F2-12) bunun üzerine kurulur.
- **Sınırlar:**
  - Testler sentetik veriyle yapıldı.
  - Pilotun gerçek veriyle mi (üç kaynağın salt okuma hesabı erkene çekilir), sentetik gösterimle mi yapılacağı proje sahibinin kararına bağlıdır.
  - Olay tetiği kural düzeyindedir: sağlıklı çalışma kuralı baştan değerlendirir, yalnızca o kaynağın gördüğü CI'ları değil. Çok sayıda kural aynı rolde ise bir çalışma hepsini tetikler; görev çalışanı turda en çok 10 istek işler, kalanlar sonraki turlara kalır.
  - Kanıt metnindeki saat İstanbul saatidir. Makinenin okuyacağı zaman ISO biçiminde ayrıca saklanır.
  - Kanıt, kaynak kaydının en son görülme bilgisidir. Kaynağın ham yükü arşivdedir (ADR-0024), kanıta eklenmez.
  - Öncelik hizmet haritası kadar iyidir: sunucu → uygulama → hizmet bağı olmayan CI için öncelik tahmindir ve bu ekranda söylenir. Sentetik demo verisinde hizmet katmanı yoktur; gerçek pilotta hizmet bağları ServiceNow CSDM verisinden (F0-08) veya keşfin uygulama haritasından gelir.
  - ServiceNow'da `sc_task` önceliğini etki ve aciliyetten hesaplayan bir kural varsa, Evren'in yazdığı değeri ezebilir. Esas olan Evren'deki önceliktir; canlı kabulde (U10) denetlenir.
  - Görev açıklaması görev açıldığı andaki eksikleri yazar. Güncel durum bulgudadır.

## Değerlendirilen seçenekler

- **Her rol için ayrı `not_seen_by_role` kuralı:** Aynı sunucuya iki görev açar ve "ne eksik" sorusunu iki yere böler. Reddedildi; eski tür, tek rollük basit durumlar için kalır.
- **Kapsam politikasını ayrı bir tabloda tutmak:** Kural altyapısının önizlemesini, istisnasını, görev açmasını ve sağlık ölçümünü yeniden yazmayı gerektirirdi. Reddedildi.
