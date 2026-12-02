# ADR-0089: Teslim denetimi ve bağımlı tanımlama kuralının panelden değişmesi

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.8; plan F1-38).

## Bağlam

Proje sahibinin isteği: "Yönetim panelini incele ve bu uygulamayı konfigürasyon yöneticisine teslim ettiğimizde ihtiyaç
duyacağı tanımlamaları yapabileceğinden, kural setlerini koyabileceğinden emin ol. İhtiyaç duyulan güncellemeleri yap."

Panel ve bütün tanım ekranları gözden geçirildi. Üç eksik bulundu:

1. **Tanımların yapılıp yapılmadığı görünmüyordu.** Panel "ne yapmak istiyorsunuz?" diye soruyordu ama "teslim için ne
   eksik?" sorusunun cevabı yoktu. Örnekler:
   - etkin kaynak var mı, son çalışması sağlıklı mı?
   - kritik roller kimseye verilmemiş mi?
   - görev kanalı ve bildirim yönlendirmesi kurulmuş mu?
   - CI'ı olan her sınıfın tanımlama kuralı var mı?
   - yedek ve tatbikat yapılmış mı?

   Bu bilgiler on ayrı ekrana dağılmıştı.
2. **Tanım ekranlarının bir kısmı panelde yoktu.** Şunlar vardı ama panelden ulaşılmıyordu:
   - kural merkezi düzenlemeleri (tanımlama, uzlaştırma, tazeleme ve eskime, istisnalar);
   - ilişki kuralları ve süreç tanımı;
   - kataloglar (yaşam sonu, işletim sistemi, lisans, maliyet, iş süresi);
   - yapay zekâ kullanımları, GRC kontrol bağı, lisans hakkı;
   - uygulama gözden geçirmesinin kontrol listesi;
   - paylaşılan liste görünümü.
3. **Bağımlı tanımlama kuralı panelden değişmiyordu.** Ağ adaptörü, dosya sistemi, uygulama ve Kubernetes bileşeni gibi
   bağımlı sınıfların kuralı yalnız YAML ile değişebiliyordu (K1.2b, "bu sürümde panelden değişmez").
   - Asıl engel teknikti. Bağımlı CI'ın yerel anahtarı kural girdisinin imzasıyla saklanır (`ingest.dependent_key`,
     ADR-0029).
   - Girdi değişince yeni gelen kayıt yeni imzayla arar. Var olan bağımlı CI'ların o imzada anahtarı yoktur.
   - Sonuç: başka bir kaynaktan gelen kayıt aynı adaptör için yeni CI açar (mükerrer).
   - YAML ile yapılan değişiklikte de aynı boşluk vardı.

## Karar

1. **Teslim denetimi** (`GET /api/v1/admin/readiness`, `evren_core.readiness`): on altı soru.
   - Sorular gruplara ayrılır: veri akışı, kurallar, referans verisi, yetki, görevler, veri kalitesi, kataloglar,
     politikalar, entegrasyon, işletim.
   - Her soru bir durumla cevaplanır: `ok` hazır, `warn` eksik, `todo` yapılmadı, `info` bilgi.
   - Her satır tek cümle gerekçe taşır, düzeltecek rolü ve düzeltmenin yapıldığı ekranı söyler.
   - API yalnız sayı toplar; içerik (CI adı, kişi, değer) dönmez. Kararı saf işlev verir, sınaması kolaydır.
   - Kritik rollerin sahibi iki yerden sayılır: Evren'deki atamalar (kapsayan rollerle) ve son 90 günde başarılı oturum
     açanların rolleri (giriş olayı rolleri taşır). Entra'da rol belirteçteki uygulama rolünden geldiği için yalnız
     veritabanına bakmak "kimseye verilmemiş" diye yanıltırdı.
   - Herhangi bir yönetim izni yeter: görev, şema, politika, yetki, platform okuma ya da denetim. Okuyucu 403 alır.
   - Panelde "Size düşen işler"in altında yer alır. Önce eksikler gösterilir; hazır ve bilgi satırları istenince açılır.
2. **Panel kartları:**
   - iki yeni grup: "Kurallar" ve "Kataloglar";
   - mevcut gruplara GRC bağı, kontrol listesi, paylaşılan liste görünümü ve istisna talepleri.
   - Kart yetkisizse gereken rolü söyler. Bunun için `/api/v1/me` → `can` alanına `rules_admin`, `license_write` ve
     `list_view` eklendi.
   - Yeni ekran yazılmadı; kartlar var olan ekranlara gider.
3. **Bağımlı kuralın girdileri değişiklik setiyle değişir** (`set_identification_rule`):
   - Üst bağlam (ilişki ya da başvuru alanı) ve kapsam (`class_scoped`) sabittir.
   - Öznitelik sınıfın (ya da atalarının) alanı olmalıdır; yerel anahtar kaydın alanlarından kurulur.
   - Bağımlı kural kaldırılamaz: üst bağlamı olmadan sınıfın kaydı tanınamaz.
   - Düzenleyici üst bağlamı sabit gösterir; seçenekler yalnız sınıfın alanlarıdır.
4. **Prova** var olan bağımlı CI'ların yeni yerel anahtarını bağlı kaynak kayıtlarından kurar. Üç şey sayılır:
   - kaç CI'ın anahtarı kurulur;
   - kaçının kaynak kayıtlarında yeni girdinin alanı yok (bu CI başka kaynaktan bulunamaz, kayıt kuyruğa düşer);
   - kaç CI aynı ana CI içinde aynı anahtarı alır (yeni kural bunları ayırt edemez; yanlış birleşme riski).

   Ayırt edilemeyen CI sayısı eşiği (5) aşarsa yüksek etkidir; onaylayan gerekçe yazar. Kendi kuralı olan alt sınıf
   (ör. uygulamanın altındaki vCenter) artık provaya girmez.
5. **Dağıtımdan sonra yeniden anahtarlama** (göç 0087):
   - Uzlaştırıcı başlarken bağımlı kuralların izini (`ident:<sınıf>`) kayıtlı izle karşılaştırır.
   - İz değişmişse o kuralın sınıflarındaki (kuralı kalıtan alt sınıflar dahil) bağımlı CI'lar için iş açar:
     `meta.rule_rollout.rekey_classes`.
   - İş partiler hâlinde, kaldığı CI'dan devam ederek yürür. Her CI'ın bağlı kaynak kayıtlarından yeni anahtarlar
     yazılır; alımdaki hesapla aynıdır.
   - Eski anahtarlar silinmez (kural 3); kural geri alınırsa yeniden kullanılır.
   - Aynı ana CI içinde başka CI'da olan anahtar yazılmaz, çakışma olarak sayılır (`conflicts`). Kural merkezi
     çakışmayı uyarıyla gösterir.
   - Uzlaştırma izi değişmediği için golden record yeniden uzlaştırılmaz.

## Reddedilen seçenekler

- **Bağımlı kuralın üst bağlamını da panelden değiştirmek:** Üst bağlam değişince var olan bütün bağımlı CI'ların ana CI'ı
  değişir. Bu bir taşıma işidir (ayırmadaki taşımaya benzer, ADR-0050); kural değişikliği değildir. Bugün kurumda bir
  ihtiyaç da yok.
- **Eski imzalı anahtarları silmek:** Kural 3'e aykırıdır ve geri almayı zorlaştırır. Eski imzayla arama yapılmadığı için
  zararı yoktur.
- **Anahtarları golden record'dan kurmak:** Alım anahtarı kaynak kaydının özniteliklerinden kurar. Golden record'daki
  değer başka bir kaynaktan gelmiş olabilir; iki hesap ayrışırdı.
- **Teslim denetimini ayrı bir "kurulum sihirbazı" yapmak:** Tanımların çoğu tek seferlik değildir; sürekli doğru
  kalmalıdır (ör. kimliğin süresi, son yedek). Aynı denetim teslimden sonra da işe yarar.

## Sonuçlar

- Konfigürasyon yöneticisi neyin eksik olduğunu, kimin düzelteceğini ve nerede düzeltileceğini tek yerde görür.
- Bağımlı CI kuralı panelden değişir; mükerrer CI riski provada görünür, dağıtımdan sonra anahtarlar kendiliğinden yazılır.
- **Yan bulgu (bu adımda düzeltildi):** Maliyet sütunu (`cost`, numeric) metin olarak yerleşip veritabanından okunan
  Decimal'la karşılaştırılıyordu.
  - Maliyeti olan her CI her uzlaştırmada "değişti" sayılıyordu.
  - Denetim izine Decimal yazılamadığı için uzlaştırma düşüyordu. Yani maliyeti olan bir CI'a sonradan hiçbir kaynak
    güncelleme yazamıyordu (Z1.4b'den beri).
  - Düzeltme: maliyet sayı olarak (iki basamak) yerleşir ve sayıyla karşılaştırılır. Negatif ya da sayı olmayan değer
    gerekçesiyle düşürülür. Denetim izine sayı yazılır.
- Bilinen sınırlar:
  - Dağıtım ile yeniden anahtarlamanın bitmesi arasında başka kaynaktan gelen kayıt mükerrer CI açabilir. İş, uzlaştırıcı
    başlarken açılır ve tur başına sınırlı partiyle yürür. Mükerrer eşleştirme kuyruğunda birleştirilir.
  - Geri almada girdinin kökeni (ServiceNow IRE / Evren uzantısı) korunmaz: geri gelen girdi "Evren uzantısı" görünür.
    Yalnız etiket; davranışı etkilemez. K1.4'ten beri bağımsız kurallarda da böyledir.
  - Teslim denetimi kurumun kendi süreçlerini (ör. destek gruplarının doğru kişilerden oluşması) bilemez; yalnız tanımın
    var olup olmadığını söyler.
- Sınama:
  - Çekirdek: denetimin her durumu, sayı olmayan değer, bağımlı kural değişikliği, kaldırma ve alan reddi, tersi, iz ve
    kapsam, prova (eksik, ayırt edilemeyen).
  - Uzlaştırıcı (PostgreSQL):
    - yeniden anahtarlama sonrası ikinci kaynak var olan adaptörü bulur;
    - anahtar yazılmamışsa mükerrer açılır (boşluğun kendisi);
    - çakışma sayılır;
    - maliyet değişimi ve aynı değerde zorla yeniden uzlaştırma.
  - API: denetim, yetki, `can`; bağımlı kural provası.
  - Tarayıcı: teslim denetimi (klavye), yeni kartlar, bağımlı kural düzenleyicisi.
