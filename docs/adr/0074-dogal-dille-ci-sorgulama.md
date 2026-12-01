# ADR-0074: Doğal dille CI sorgulama — sorgu planı, önce kurallı ayrıştırma, yapay zekâ yalnız sözlükle

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.9; plan F3-02)

## Bağlam

"İstanbul'daki desteği biten Linux sunucular" gibi bir soruyu yanıtlamak için bugün birkaç adım gerekiyor: sınıf, kapsam ve kaynak süzgeçlerini seçmek; konum ya da kullanım amacı gibi alan koşulları içinse Table API'nin encoded query'sini bilmek. Plan bu işe "doğal dille sorgu (yapay zekâ)" diyordu.

İnceleme üç şey gösterdi:

1. **Soruların çoğu sözlükle çözülür.** Sınıfların, alanların ve seçim değerlerinin Türkçe adları, konumlar, kaynaklar ve CI listesinin kapsamları zaten Evren'de. Modelsiz bir ayrıştırıcı bunlarla soruların büyük kısmını kesin çevirir; uydurmaz ve anlamadığını söyleyebilir.
2. **Asıl risk yanlış anlaşılan sorudur.** Kişi, eksik ya da fazla gelen bir listeye bakarak karar verebilir. Bu yüzden çeviri önce kişiye gösterilmeli; liste ancak kişi onaylayınca gelmeli.
3. **Modelin SQL yazmaması gerekir.** Model en çok, sözlükle doğrulanabilen bir plan önerebilir.

## Karar

### 1. Sorgu planı (`evren_core.nl_query`)

Soru, bir **plana** çevrilir. Plan şu süzgeçleri içerebilir:
- CI listesinin var olan süzgeçleri: **sınıf**, **kapsam** (izlenmeyen, korumasız, ITSM'de olmayan, yetkisiz değişiklik, desteği bitmiş/bitiyor, mükerrer adayı, kopuk başvuru, geçersiz sahiplik onayı), **kaynak**, **ad araması**;
- **alan koşulları:** konum, kullanım amacı, kurulum ve operasyonel durum, boş sahip/destek grubu/konum, bellek, işlemci/çekirdek, işletim sistemi.

Alan koşulları ServiceNow encoded query olarak taşınır.

Planla birlikte kişiye şunlar gösterilir:
- anlaşılan parçalar (etiketler);
- **anlaşılmayan sözcükler**;
- notlar (ör. yalnız bir kapsam uygulanır; "Zabbix'te olmayan" doğrudan sorulamaz, rolle sorulur);
- eşdeğer ServiceNow sorgusu (`sys_class_nameINSTANCEOF…^…`; Evren kapsamı ServiceNow'da yoktur).

### 2. Kurallı ayrıştırma (modelsiz; her zaman)

Dağarcık sözlükten kurulur:
- sınıf ve seçim değerlerinin Türkçe ve İngilizce adları;
- `ref.cmn_location` konumları (şehir adı o şehirdeki bütün konumları seçer);
- veri kaynakları;
- kapsam ifadeleri;
- birkaç eş anlamlı (prod, canlı, sahipsiz …).

Ayrıştırıcı şunları tanır:
- **Türkçe ekler:** çoğul, bulunma, iyelik ve ünsüz yumuşaması ("sunucuları", "İstanbul'daki", "desteği").
- **Sayılı koşullar:** "16 GB'tan fazla bellek", "en az 8 çekirdek".
- **İşletim sistemi sürümü:** "RHEL 7", "Windows Server 2012".

Plan sınıfın alanlarına **uydurulur**:
- Sınıf verilmemişse ama bellek ya da işletim sistemi koşulu varsa, sınıf Bilgisayar olur.
- Sanal makinede bellek `memory`, işlemci `cpus` alanına çevrilir.
- Alan sınıfta yoksa koşul uygulanmaz ve nedeni yazılır. Bu sayede plan hiçbir zaman sorgu hatasına düşmez.

Üst sınıf çakışma sayılmaz ("Linux sunucu … sunucular" → Linux sunucu).

### 3. Planın çalışması

Arayüzde kişi **Listele** der; plan CI listesinin süzgeçlerine uygulanır.
- CI listesine `query` parametresi eklendi: Table API ile aynı derleyiciden ve görünürlük planından geçer.
  - Alan adları sözlükten çözülür; kişinin göremediği alan sorgulanamaz.
  - Değerler parametredir; `javascript:` değeri reddedilir.
  - Koşullu okumada satır süzgeci uygulanır.
- Kişi sınıf, kapsam ya da kaynağı elle değiştirirse soru süzgeci düşer. Böylece gördüğü süzgeçle uygulanan ayrışmaz.

### 4. Yapay zekâ (isteğe bağlı; "dogal-dil-sorgu" kullanımı)

- **Ne zaman:** kurallı ayrıştırma bir şey anlamadığında ya da hiç süzgeç çıkaramadığında "Yapay zekâya sor" görünür.
- **Kapı:** ADR-0070. Model onaylı olmalı.
- **Modele giden:** soru ve dağarcık (iç veri). Sistem istemi bu metni veri sayar.
- **Yanıt sınırı:** yalnız plan biçiminde (sınıf, kapsam, kaynak, ad, koşullar) olabilir ve sözlükle doğrulanır.
  - Alan, işleç ve seçim değerleri listeden olmalı; konum bilinen bir kimlik olmalı; sayılar tam sayı olmalı.
  - Metinde `^` geçemez. Model SQL yazamaz.
  - Sınır dışı yanıt reddedilir ve metni saklanmaz (`ai_output_rejected`).
- **Gösterim:** plan yine önce gösterilir, kişi çalıştırır. Öneri kaydı açılmaz, çünkü golden record değişmez.
- **Denetim izi** (`ai_query_plan`): model, istem özeti, sorunun özeti ve planın süzgeçleri. Soru metninin kendisi yazılmaz (kişisel bilgi taşıyabilir).

## İtirazlar ve yapılmayanlar

- **Soruyu doğrudan modele çevirtmek yapılmadı.** Kurallı ayrıştırma soruların çoğunu kesin çevirir. Model yalnız anlaşılmayan için ikinci yol.
- **Modelin SQL ya da serbest encoded query yazması yok.** Plan biçimi ve sözlük doğrulaması dışında hiçbir şey çalışmaz.
- **Olumsuz kaynak** ("Zabbix'te olmayan") ve **birden çok kapsam** desteklenmedi, kişiye söylenir. CI listesinin kapsam süzgeci tektir. Rol düzeyindeki boşluk (izlenmeyen, korumasız) zaten sorulabilir.
- **Arama kutusu (Ctrl+K) değişmedi:** o ada göre hızlı aramadır; soru kutusu CI sayfasındadır.

## Sonuçlar

- Kişi encoded query bilmeden alan koşullu liste alır ve çevirinin nasıl yapıldığını görür.
- CI listesi encoded query kabul eder; Table API'deki güvenlik ve görünürlük kuralları geçerlidir.
- **Sınır:**
  - Dağarcık sözlükle sınırlıdır: kurumun kendi kısaltmaları, ürün adları (ör. "Oracle 19c") ve göreli tarihler ("geçen ay keşfedilen") henüz yok. Gerçek sorularla genişletilmeli (U10).
  - Model kalitesi kurum modeliyle ölçülmedi; şablon simülatörü kurallı ayrıştırmanın planını döndürür.
