# ADR-0065: Değişiklik zekâsı — gerekçeli risk düzeyi, çakışma, planlanan ↔ gözlenen ve "ne değişti?"

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.1; plan F3-06)

## Bağlam

F3-06 değişiklik zekâsını ister: risk (etki alanı, CI geçmişi, dondurma penceresi, bağımlı CI'larda çakışan değişiklik), kapanışta planlanan ile gözlenenin karşılaştırılması ve değişiklik–olay bağı.

Önce var olan incelendi:

- **Değişiklik kayıtları ServiceNow'dan geliyor** (U5.5, ADR-0025): `ref.sn_change_request` ve `ref.sn_task_ci` (durum, onay, tür, planlı ve gerçekleşen pencere, CI'lar).
- **Gözlenen değişiklikler hazır** (`insight.config_change`): keşfin gördüğü izlenen öznitelik değişiklikleri. Onaylı pencereye göre değerlendiriliyor, yetkisizse anomali açılıyor (`insight.anomaly`). Self-service talebi ve otomasyon işi de onay kanıtı (ADR-0053).
- **Etki ve kritiklik hazır:** etki analizi (ADR-0030), hizmet zinciri ve iş kritikliği eşlemesi (P1.4, `metadata/priority.yaml`), en kritik etkilenen hizmet (A1.8).
- **Yapay zekâ öneri altyapısı hazır** (`ai.proposal`, MCP, ADR-0043).

Eksik olan şuydu:

- **Değişiklik merkezli bakış yoktu.** Her şey CI merkezliydi: "bu değişikliğin riski ne, başka bir değişiklikle çakışıyor mu, uygulandıktan sonra planına uydu mu?" sorularının cevabı yoktu.
- **"Ne değişti?" cevapsızdı.** Bir CI ve bağımlı olduğu CI'larda son saatlerde ne değiştiği görülemiyordu. Olay incelemesinin ilk sorusu budur.

## Karar

### 1. Risk düzeyi ve gerekçesi (`evren_core.change_risk`, `metadata/change_risk.yaml`)

Risk tek sayı değil, **düzeydir** (Düşük, Orta, Yüksek) ve her etken Türkçe gerekçesiyle döner. Bu, ServiceNow'daki risk koşulları desenidir ve A1.7'deki güven düzeyiyle aynı dili kullanır.

- **Temel:** değişikliğin CI'larının etki zinciriyle taşıdığı hizmetlerin en yüksek iş kritikliği. Eşleme P1.4 ile aynıdır: etki yüksek → Yüksek, orta → Orta, düşük → Düşük. Hizmetin kendisi değişikliğin CI'ıysa o da etkilenendir. Hizmet bağı yoksa ya da kritiklik girilmemişse etki bilinmiyor sayılır (Orta) ve gerekçe bunu söyler.
- **Kaydırmalar** (birer basamak):
  - Acil tür yukarı, standart (önceden onaylı model) tür aşağı.
  - Penceresi (toleransla) örtüşen ve aynı CI'a ya da aynı hizmete dokunan başka bir değişiklik yukarı (yetkilendirmede, planlanmış ya da uygulamada olanlar).
  - CI'larda son 90 günde iki ve daha fazla yetkisiz değişiklik yukarı.
- **Tabanlar:**
  - Kurumun dondurma takvimiyle örtüşen pencere en az takvimdeki düzey (örnek: yıl sonu → Yüksek).
  - 30 günden uzun süredir hiçbir kaynakta görülmeyen CI en az Orta.
  - Planlı pencerenin olmaması en az Orta (çakışma ve dondurma denetlenemez).
- Politika metadata'dadır ve ürün adı içermez (kural 8). Değişiklik setiyle yayınlanır, `load_metadata --check` doğrular.

### 2. Görme yetkisi ve risk

Risk **bütün** etkilenen hizmetlerden hesaplanır. Görme yetkisi dışında kalan kritik bir hizmet riski düşürmemeli: aksi hâlde Talep eden rolüyle bakan biri gerçekte Yüksek olan değişikliği Düşük görürdü.

Gerekçe görülemeyen hizmetin adını ve kritiklik değerini söylemez ("görme yetkiniz dışındaki bir hizmet"). Bilinçli bir takastır: düzey, görülemeyen kritik bir hizmetin var olduğunu sezdirir; riskin olduğundan düşük gösterilmesi daha büyük zarardır.

Ayrıca:

- Değişiklik listede ancak CI'larından biri okunabiliyorsa görünür; yoksa ayrıntı 404 döner.
- Görülemeyen çakışan kaydın numarası, CI'ı ve hizmeti yazılmaz.

### 3. Planlanan ↔ gözlenen

Uygulanan değişikliğin gerçekleşen (yoksa planlı) penceresinde, toleransla, keşfin gözlemlerine bakılır:

- **Plana uygun:** gözlenen değişiklik planlı CI'larda ve planda olmayan değişiklik yok.
- **Planda olmayan değişiklik:** planlı bir CI'a doğrudan bağlı (bir ilişki adımı), planda olmayan bir CI'da pencere içinde yetkisiz değişiklik var. Bu değişikliğe ait olabilir: kapsam güncellenmeli ya da ayrıca incelenmeli.
- **Değişiklik gözlenmedi:** izlenen öznitelikler değişmedi. Yazılım ve yapılandırma dosyası değişiklikleri izlenmez; bu durum başarısızlık sayılmaz ve cümle bunu söyler.
- Uygulama sürerken sonuç "ara sonuç" olarak gösterilir.

### 4. "Ne değişti?" — değişiklik–olay bağına hazırlık

`GET /api/v1/ci/{sys_id}/recent-changes?hours=72` bir CI'da ve bağımlı olduğu CI'larda (3 düzey) son saatlerdeki gözlenen değişiklikleri ve değişiklik kayıtlarını tek listede ve tek cümleyle verir. CI panelinde "Ne değişti? (son 72 saat)" bölümü aynı cevabı gösterir.

Olay kayıtları Evren'e E1'de gelecek (F4-01). Olay–değişiklik bağı o zaman bu sorgunun üzerine kurulur: olayın CI'ı ve anı verilir, aday değişiklikler döner.

### 5. Uç noktalar ve ekran

- `GET /api/v1/changes?view=upcoming|recent&q=`: yaklaşan ve süren ya da son 30 günde kapanan değişiklikler, risk düzeyi ve kapananlarda planlanan ↔ gözlenen özeti.
- `GET /api/v1/changes/{number}`: gerekçeler, etkilenen hizmetler, CI'lar, çakışmalar, planlanan ↔ gözlenen ve penceredeki gözlemler.
- `GET /api/v1/change-risk?ci=…&start=…&end=…&type=…`: henüz kaydı olmayan (taslak) değişikliğin riski. Self-service ve kurum MCP uygulaması değişiklik açmadan önce sorar; her CI'da okuma yetkisi gerekir. Taşıyıcı belirteçle de okunur (ADR-0064).
- Yetki: CI okuma (koşullu da olur). Talep eden rolü yalnız kendi CI'larının değişikliklerini görür.
- Arayüz: CMDB bölümünde "Değişiklikler" sekmesi (yaklaşan/kapanan, risk ve doğrulama kartları, sağdan açılan ayrıntı) ve CI panelinde "Ne değişti?".

## Değerlendirilen ve reddedilen seçenekler

- **0–100 tek risk puanı:** Açıklanamaz ("62 ile 71 arasındaki fark ne?"); değişiklik kurulunda tartışma gerekçeler üzerinden yapılır. Düzey ve gerekçe seçildi.
- **Riski ServiceNow'daki değişiklik kaydına yazmak:** Kural 11 gereği ServiceNow'da alan ve iş kuralı değişikliği önerilmez. Risk Evren'de ve API'de görünür; ServiceNow'un kendi risk değerlendirmesi değişmez.
- **Yapay zekâyla risk tahmini:** Belirleyici kurallar açıklanabilir, sınanabilir ve modelden bağımsızdır. Modelin işi gerekçeyi doğal dille özetlemek ya da değişiklik planı taslağı önermek olabilir. Bu, operasyon yardımcısında (F3-09) ele alınacak ve yine yalnız öneri olacak (kural 10).
- **Dondurma takvimini ServiceNow'dan çekmek:** Kurumun takvimi ServiceNow'da tutulmuyor olabilir; bağlayıcı ve eşleme gerektirir. Takvim önce metadata'da, değişiklik setiyle tutulur. ServiceNow takvimi kullanılıyorsa çekilmesi U10'da değerlendirilir.
- **Olay–değişiklik bağını şimdi kurmak:** Evren'de olay verisi yok (E1, F4-01). Veri gelmeden kurulan bağ sınanamaz. Bunun yerine "ne değişti?" sorgusu ve ekranı hazırlandı.

## Sonuçlar

- Değişiklik kurulu yaklaşan değişiklikleri gerekçeli riskle ve çakışmalarıyla görür. Kapanan değişikliklerde planın dışına taşan yetkisiz değişiklik ortaya çıkar.
- Self-service ve kurum MCP uygulaması kayıt açmadan önce riski sorabilir.
- Olay incelemesinde "ne değişti?" sorusu tek tıkla cevaplanır.
- Plan bağı düzeltmesi: F3-06 yanlışlıkla "Değişim süzgeci" bileşenine (alım içerik özeti) bağlıydı; "Yetkisiz değişiklik" bileşenine bağlandı.

## Sınırlar

- ServiceNow değişiklik süreciyle canlı kabul yapılmadı (U10); testler sentetik kayıtlarla.
- Değişikliğin sonucu (başarılı, geri alındı) ve kapanış kodu alınmıyor. Geçmiş, yalnız yetkisiz değişiklik sayısıyla temsil ediliyor; başarısız değişiklik oranı alınınca etken eklenir.
- "Planda olmayan değişiklik" yalnız bir ilişki adımındaki komşulara bakar. Aynı hizmetin uzak CI'ları sayılmaz.
- İzlenen öznitelik kümesi dar (`metadata/change_control.yaml`). Yazılım ve yapılandırma dosyası değişiklikleri görülmez.
- Dondurma takvimi metadata'da örnektir; kurumca onaylanmalıdır.
- Liste en çok 200 değişiklik, çakışma adayları en çok 1000 etkin değişiklik.
