# ADR-0070: Yapay zekâ etki değerlendirmesi ve kapı — kullanım kataloğu, onaylı modeller, ISO/IEC 42001 eşlemesi

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.5; plan F3-05)

## Bağlam

Kural 10 şöyle der: "Yapay zekâ önerir, insan karar verir. Her öneri model, girdi ve gerekçesiyle kaydedilir (ISO/IEC
42001)." U9.2 (ADR-0043) bunun yarısını kurdu:

- Öneri Evren'e yazmaz, `ai.proposal`'a düşer.
- Öneren karar veremez; öneri silinmez, içeriği değişmez (veritabanı kısıtı).

Eksik olan, bir yapay zekâ kullanımının **açılmasının** koşuluydu. ISO/IEC 42001 bir yapay zekâ sistemi kullanılmadan
önce etkisinin değerlendirilmesini, belgelenmesini ve gözden geçirilmesini ister. Sonraki dört adım model kullanacak:
eşleşme açıklama (F3-03), anomali açıklama (F3-04), doğal dille sorgu (F3-02) ve operasyon yardımcısı (F3-09). Bu yüzden
bu adım onlardan önce geldi.

GRC Platformu'nda yapay zekâ sistemleri envanteri var: AB Yapay Zekâ Tüzüğü risk sınıflandırması, CMDB öğesi ve tedarikçi
bağı (`tedarik/modules/ai_inventory.py`). ISO/IEC 42001 eşlemesi orada lisanslı metin bekliyor; GRC metni içermiyor.

## Karar

### 1. Politika: `metadata/ai_governance.yaml` (on birinci politika)

Politikanın beş bölümü var. Panelden değişiklik setiyle düzenlenir (ADR-0067): hazırlayan onaylayamaz, değerlendirmeyi
kimin onayladığı setin kaydında kalır.

- **Kullanımlar.** Kullanımları kod tanımlar (`evren_core.ai_governance.USES`); her biri bir Evren yeteneğidir. Bugün tek
  yetenek var: kurum yapay zekâ asistanı (MCP ve öneri). Öteki dördü planlıdır ve doğrulayıcı onları açtırmaz. Panel
  kullanım başına şunları değiştirir:
  - durum: açık, pilot ya da kapalı;
  - modele giden en hassas veri;
  - model bildirilmesinin zorunlu olup olmadığı.
- **Etki değerlendirmeleri.** Kullanım başına bir değerlendirme tutulur:
  - tarih ve gözden geçirme tarihi (en çok iki yıl);
  - etkilenenler ve olası zararlar;
  - önlemlerden önce olasılık × şiddet (1–3);
  - alınan önlemler;
  - kalan olasılık × şiddet.

  Risk düzeyleri: 1–2 düşük, 3–4 orta, 6–9 yüksek. Kalan risk, önlemlerden önceki riskten büyük olamaz. Risk düşük
  değilse önlemler yazılmalıdır.
- **Onaylı modeller.** Model başına şunlar tutulur:
  - ad;
  - bildirilen model adının başı (normalleştirilmiş önek; iki model çakışamaz);
  - dağıtım yeri: şirket içi, özel bulut ya da genel bulut;
  - işleyebileceği en hassas veri;
  - GRC Platformu tedarikçi kodu.
- **Kabul edilen en yüksek kalan risk** (varsayılan: orta).
- **Önerinin karara bağlanma süresi** (varsayılan: 7 gün).

### 2. Kapı (`gate`)

Kapı her istekte yürürlükteki politikayla karar verir; karar saklanmaz. Şu koşulların hepsi gerekir:

1. Kullanım katalogda ve açık.
2. Etki değerlendirmesi var ve gözden geçirme tarihi geçmemiş.
3. Kalan risk kabul edilen düzeyi aşmıyor.
4. Öneride: model bildirilmiş (kullanım zorunlu tutuyorsa) ve onaylı bir modele eşleşiyor. O model kullanımın veri
   hassasiyetine onaylı.

Kapı iki yerde uygulanır:

- **Öneri** (`POST /api/v1/proposals` ve MCP öneri araçları): öneri türünden kullanım bulunur. Ret 403 `yz_kapisi` döner
  ve nedenleri politika cümleleridir (girdi yansıtılmaz). Kabul edilen öneriye kullanım ve onaylı model kimliği yazılır
  (`ai_use`, `model_id`; göç 0068). Bu sütunlar da değiştirilemez.
- **MCP çağrısı** (`tools/call`): kurum asistanının kullanımı açık ve değerlendirmesi geçerli olmalı. Model burada
  bilinmez; MCP okumalarında model denetlenmez.

Her ret denetim izine `ai_use_denied` olarak yazılır: kullanım, kanal, bildirilen model ve neden kodları.

### 3. Kontroller GRC Platformu'na: YZ-01, YZ-02

İki hazır kontrol eklendi. Kontroller sayfasında görünür ve GRC kontrolüne bağlanınca kanıt olarak gider (ADR-0061).

- **YZ-01:** açık ya da pilot kullanımlardan değerlendirmesi geçerli olmayanlar. Kapı bunları zaten durdurur; kontrol,
  kurumun neden durduğunu görmesi içindir (A.5.2).
- **YZ-02:** politikadaki sürede insan kararına bağlanmayan öneriler (A.6.2.6, A.9.2). Kanıtta öneri numarası, türü ve
  yaşı vardır; içeriği yoktur.

Görev çalışanı öneri tablosunu okuyamaz. Sayıları içeriksiz iki görünümden alır: `ai.proposal_stats` ve
`ai.proposal_waiting` (en az yetki; göç 0068).

### 4. ISO/IEC 42001 eşlemesi

Annex A'nın on dört maddesi Evren'deki karşılıklarıyla eşlenir: A.2.2, A.3.2, A.4.4, A.5.2–A.5.5, A.6.2.6, A.6.2.8,
A.7.4, A.8.2, A.9.2, A.9.4 ve A.10.3. Madde başına durum gösterilir:

- **Kanıt var:** Evren kanıt üretiyor.
- **Eksik:** ör. açık bir kullanımın değerlendirmesinin süresi geçmiş.
- **Evren dışında:** GRC Platformu'nda ya da kurumun sürecinde (ör. yapay zekâ politikası A.2.2, toplumsal etki A.5.5,
  tedarikçi değerlendirmesi A.10.3).

Başlıklar Evren'in kendi Türkçe özetidir; standardın metni değildir. Madde numaraları herkese açık ikincil kaynaklardan
alındı ve kurumun lisanslı kopyasıyla doğrulanmalıdır. Kurum metni GRC Platformu'nun standart kütüphanesine aktarınca
maddeler oradaki kontrollere bağlanır.

### 5. Ekran

Yönetim → **Yapay zekâ** sekmesi bilgiyi aşamalı verir:

1. Önce tek cümle özet ve dört kart: açık kullanım, kapıda duran, son 30 günün önerileri, reddedilen istek.
2. Sonra kullanımlar: kapıdan geçiyor mu, nedeni ne, değerlendirme özeti (ayrıntısı açılır), son 30 günün önerileri.
3. Onaylı modeller ve YZ kontrolleri.
4. ISO/IEC 42001 eşlemesi en altta, açılır bölümde.

Öneri ekranında önerinin yapay zekâdan geldiği, kullanım ve modelin onaylı olup olmadığı yazar (A.8.2).

## Değerlendirilen ve reddedilen seçenekler

- **Değerlendirmeyi ayrı bir tabloda, kendi onay akışıyla tutmak.** Politika değişiklik seti zaten dört göz, prova, geri
  alma ve denetim izi veriyor. İkinci bir onay akışı aynı ilkeyi iki yerde uygulardı.
- **Kullanımları panelden eklemek.** Kullanım bir yetenektir; kodu yoksa açılması anlamsızdır. Panel yalnız var olanın
  durumunu değiştirir; planlı yetenek açılamaz.
- **Modeli MCP okumalarında da denetlemek.** MCP istemcisi modeli bildirmez; `clientInfo` modeli değil uygulamayı anlatır.
  Okumalar kişinin yetkisiyle sınırlı. Model, kayda geçen her öneride denetlenir.
- **AB Yapay Zekâ Tüzüğü sınıflandırmasını Evren'de yapmak.** GRC Platformu'nun yapay zekâ envanteri bunu kurumun bütün
  sistemleri için yapıyor. Evren kendi kullanımlarının yönetişimini tutar; envanterle bağı GRC tarafında kurulur.
- **Standart metnini Evren'e koymak.** ISO/IEC 42001 lisanslıdır. Evren yalnız madde numarasını ve kendi özetini taşır.

## Sonuçlar

- Değerlendirmesi olmayan, süresi geçen ya da riski kabul edilen düzeyin üstünde kalan bir yapay zekâ kullanımı çalışamaz.
  Onaylı olmayan modelden öneri kayda geçmez. Gözden geçirme tarihi gelince kapı kendiliğinden kapanır.
- Sonraki yetenekler (Z1.7–Z1.10) katalogda yerlerini aldı. Her biri kendi değerlendirmesiyle açılır.
- ISO/IEC 42001 ve GRC Platformu için kanıt kendiliğinden üretilir: kapı kararları, öneri kayıtları ve YZ kontrolleri.

## Sınırlar

- Tohum değerlendirme Evren ekibince hazırlandı. Kurumun yapay zekâ yönetişim sorumlusunca gözden geçirilmeli (U10).
  Tohum model örnektir.
- Madde eşlemesi ikincil kaynaklardan; kurumun lisanslı metniyle doğrulanmalı.
- Yapay zekâ yönetişim sorumlusu ayrı bir rol değil: politika setlerini Politika yöneticisi hazırlar ve onaylar. Kurum
  ayrı rol isterse rol eklenir.
- Evren'in kullanımlarının GRC Platformu yapay zekâ envanterinde kayıt olarak görünmesi GRC tarafında yapılacak (F3-11
  köprüsüyle birlikte).
