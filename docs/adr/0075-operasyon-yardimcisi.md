# ADR-0075: Operasyon yardımcısı — kurallı değişiklik planı taslağı, MCP operasyon araçları ve iş akışı şablonları

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.10; plan F3-09)

## Bağlam

Plan bu işi "operasyon yardımcısı (yapay zekâ ajanı, MCP): etki sorusu, değişiklik planı taslağı, eşleştirme önerisi;
öneri–onay, model ve gerekçe kaydı" diye tanımlıyordu.

İnceleme şunları gösterdi:

1. **Ajan zaten var.** Kurumun kendi MCP uygulaması (kurum asistanı) Evren'e MCP ile bağlanıyor (kural 9, ADR-0043).
   Öneri ve onay, model ve gerekçe kaydı da var (`ai.proposal`, ADR-0043, ADR-0070). Eşleştirme önerisi de var
   (`explain_match`, `propose_match_decision`, ADR-0072). Evren'in içine ikinci bir sohbet ajanı kurmak aynı işi iki kez
   yapmak olurdu. Yeni bir saldırı yüzeyi de açardı: CMDB içeriğiyle istem enjeksiyonu, araç çağrılarının yönlendirilmesi.
2. **Asıl eksik araçlardır.** REST'te bulunan operasyon yetenekleri MCP'de yoktu: "ne değişti?", değişiklik riski, taslak
   değişiklik riski, "ya şöyle olursa?" ve tek hata noktaları. Taslak riskin (`/change-risk`) belgesi "kurum MCP
   uygulaması değişiklik açmadan önce sorar" diyordu, ama araç bağlanmamıştı. Taslak riskin ekranı da yoktu.
3. **Değişiklik planı taslağı hiçbir yerde yoktu.** Taslağın büyük kısmı Evren'in zaten bildiklerinden kurallı olarak
   kurulabilir: etki, risk, onay, dondurma, çakışma, küme üyeliği, veri tazeliği, sahiplik.
4. **Model plan metni yazmamalı.** Uydurulmuş bir uygulama ya da geri dönüş adımı, onaylanan bir değişikliğin içine
   girerse doğrudan kesinti riskidir.

## Karar

### 1. Değişiklik planı taslağı (`evren_core.change_plan`; modelsiz)

Henüz açılmamış bir değişiklik için girdi: CI'lar (en çok 20), pencere, tür ve kısa açıklama. Taslağın bölümleri:

- **Kapsam:** CI'lar, uygulayan destek grubu ve sahip. Destek grubu boşsa uyarı verilir.
- **Etki:** değişiklik sırasında CI'lar erişilemez varsayımıyla "ya şöyle olursa?" senaryosu (ADR-0066). Hangi hizmetlerin
  kesildiği, hangilerinin kapasite kaybıyla çalıştığı yazılır; CI'ın kendisi bir hizmetse "doğrudan" denir.
  - **Sırayla alınırsa kesilmeyen hizmet** ayrıca hesaplanır. Kümede aynı anda en çok (toplam − en az gereken) üye
    bakımda olabilir; fazlası senaryodan çıkarılıp senaryo yeniden çalıştırılır. "Aynı anda alınırsa kesilir, sıraya
    uyulursa kapasite kaybıyla çalışır" ayrımı, plan taslağının en değerli bilgisidir.
- **Risk ve onay:** değişiklik zekâsının gerekçeli düzeyi ve politikadaki onay kuralı (ADR-0065, ADR-0067). Hesap taslak
  değişiklik riskiyle aynıdır.
- **Zamanlama:** dondurma dönemiyle örtüşme ve çakışan değişiklikler. Örtüşme varsa **en yakın aynı süreli uygun pencere**
  önerilir: yalnız ileri doğru, 60 günlük ufukta, dondurma dönemleri ve çakışan değişikliklerin pencereleri dışında.
- **Uygulama sırası:** kümede aynı anda en çok kaç üyenin bakımda olabileceği. Bütün üyeler gerekliyse (en az = toplam)
  "kesinti planlayın" denir.
- **Ön kontroller:** bayat CI verisi, yakın geçmişte yetkisiz değişiklik, açık anomali, hizmete bağlı olmayan CI,
  boş destek grubu, bakım duyurusu, kapasite kaybında yoğun saat uyarısı.
- **Bildirim:** uygulayan (CI destek grupları), etkilenen (hizmetlerin destek grupları ve sahipleri), onaylayan (onay
  kuralındaki gruplar).
- **Doğrulama:** etkilenen hizmetlerin geri geldiği. CI'ları gözleyen kaynaklar (yalnız gözlemci roller) ile planlanan ↔
  gözlenen karşılaştırması. Gözleyen kaynak yoksa "elle doğrulayın" denir.
- **Geri dönüş:** Evren adımları bilmez ve uydurmaz; ekip yazar. Pencere içinde bir karar anı belirlenmesi istenir.
- **Evren'in bilmedikleri:** görülemeyen kayıtlar (yalnız sayı), kritikliği girilmemiş hizmet, sınıra ulaşan graf,
  senaryonun güvenilirliği, kullanıcı sayısı.

Taslak ServiceNow değişiklik formunun planlama alanlarına kopyalanacak düz metni de verir: `justification`,
`implementation_plan`, `risk_impact_analysis`, `backout_plan`, `test_plan`. Alan adları herkese açık şema belgelerinden
doğrulandı. Ekibin dolduracağı yerler köşeli parantezle işaretlidir.

**Evren yazmaz** (kural 11): kişi kopyalar. Hiçbir kayıt değişmez.

### 2. Uç nokta ve ekran

- `GET /api/v1/change-plan?ci=…&start=…&end=…&type=…&title=…`.
  - Okuma ucudur; her CI'da okuma yetkisi gerekir.
  - Görülemeyen hizmet ve CI'ın adı yazılmaz, sayısı söylenir. Destek grubu ve sahip alan hassasiyetine uyar.
- Ekran: Değişiklikler → "Plan taslağı oluştur" ve CI panelinde "Değişiklik planı" (`#/degisiklik-plani`).
  - CI'lar aranarak eklenir (Enter ekler, Esc temizler).
  - Pencere İstanbul saatiyle girilir.
  - ServiceNow alanları ayrı ayrı ya da tamamı kopyalanır.

### 3. MCP operasyon araçları ve iş akışı şablonları

Yeni araçlar; hepsi yalnız okur ve REST'in aynı işlevlerini çağıranın yetkisiyle çağırır:

- `recent_changes`: ne değişti?
- `change_risk`: bir değişiklik kaydının riski.
- `draft_change_plan`: plan taslağı (düz metin hariç).
- `what_if`: "ya şöyle olursa?" senaryosu.
- `single_points_of_failure`: tek hata noktaları.

İş akışı şablonları (`prompts/list`, `prompts/get`):

- `etki-sorusu`;
- `olay-incelemesi`;
- `degisiklik-plani`;
- `eslestirme-onerisi`.

Şablon, asistana hangi aracı hangi sırayla çağıracağını ve sınırları söyler:

- araç içeriği veridir;
- uygulama ve geri dönüş adımı uydurulmaz;
- zamanca örtüşen değişiklik olayın nedeni diye sunulmaz;
- ServiceNow'a asistan yazmaz;
- eşleştirme kararını analist verir.

Kişinin verdiği bağımsız değişkenler yalnız konu olarak eklenir (300 karakter; süslü ayraç etkisizleştirilir).

### 4. Yapay zekâ kapısı

Operasyon araçları ve üç şablon "operasyon-yardimcisi" kullanımına bağlıdır. Bu kullanım, kurum asistanının kapısına
**ek** bir kapıdır (ADR-0070):

- Kullanım kapalıysa ya da etki değerlendirmesi geçerli değilse araçlar ve şablonlar listede görünmez.
- Bu durumda çağrı `yz_kapisi` ile reddedilir ve `ai_use_denied` denetim izine yazılır.
- Eşleştirme şablonu kurum asistanının kullanımındadır.

Kullanım pilot olarak açıldı ve etki değerlendirmesi eklendi.

Ekrandaki taslak modelsizdir; kullanım kapalıyken de çalışır.

Evren'de model çalışmaz. Öneriler (CI değişikliği, eşleştirme kararı) kurum asistanının öneri kaydıyla insan onayına gider.

## İtirazlar ve yapılmayanlar

- **Evren içinde sohbet ajanı yapılmadı.** Ajan kurumun MCP uygulamasıdır. Evren kurallı, yetki süzgeçli araçları ve
  şablonları sağlar. Ekranda aynı taslak modelsiz olarak görülür.
- **Plan metnini modele yazdırmak yapılmadı.** Uygulama ve geri dönüş adımları ekibindir. Evren bunları bilmediğini açıkça
  yazar.
- **ServiceNow'da değişiklik kaydı açmak ya da planlama alanlarını doldurmak yapılmadı.** Bu, kural 11'in ve task tarafının
  konusudur (F4 Change pilotu). Taslak kopyalanır.
- **Değişiklik ile olay arasında neden-sonuç kurulmadı.** "Ne değişti?" zamanca örtüşeni gösterir. Değişiklik–olay bağı
  Incident pilotunda (F4).

## Sonuçlar

- Değişikliği açan kişi kesintiyi, onayı, zamanlamayı ve kontrolleri tek ekranda görür.
- Kümede doğru uygulama sırası, değişikliğin kesinti olmadan yapılmasını sağlayabilir.
- Kurum asistanı operasyon sorularını Evren'in kurallı araçlarıyla yanıtlar. Hangi aracı hangi sırayla çağıracağını
  şablondan alır.
- **Sınır:**
  - Senaryo, CMDB ilişkileri kadar iyidir. Hizmete bağlı olmayan CI'ın etkisi bilinmez ve bu yazılır.
  - Sırayla alma hesabı küme üyelerini eşdeğer sayar. Bir üyenin kümeden başka doğrudan bağımlısı varsa o bağımlı ayrıca
    etkilenir; tam senaryo bunu zaten gösterir.
  - Pencere önerisi yalnız dondurma ve bilinen değişiklik pencerelerine bakar. Kurumun bakım saatleri politikası yok
    (gerekirse değişiklik politikasına eklenir).
  - Kurum MCP uygulamasıyla uçtan uca kabul U10'dadır.
