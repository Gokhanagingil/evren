# ADR-0096: Devredilen modüllerin dondurulması — tek katalog, özellik bayrağı ve 410

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (O1; plan F4-03, F4-05, F4-07…F4-12, F2-18). Kapsam kararı ADR-0095.

## Bağlam

ADR-0095'e göre Evren yalnız CMDB'nin görevini üstlenir. Başka uygulamanın işi olan modüller, alan uygulama canlıya
geçene kadar **dondurulur**: menüden kalkar, özellik bayrağıyla kapanır, yeni geliştirme yapılmaz. Kod, veri ve
testler silinmez. ADR-0095 yöntemi söylüyordu ama nasıl uygulanacağını söylemiyordu. Dört soru açıktı:

1. Dondurma yalnız menüyü mü kapatır, yoksa API, görev çalışanı ve MCP'yi de mi? Yalnız menü kapanırsa uçlar açık
   kalır ve saldırı yüzeyi küçülmez. Görev çalışanı da iş süresi bildirimi ve maruziyet görevi üretmeye devam eder;
   bunlar ITSM ve GRC'nin işiyle çakışır.
2. Hangi parçalar donar? Değişiklik yönetimi ITSM'e gider. Ama "ne değişti?" ve yetkisiz değişiklik tespiti
   CMDB'nin işidir ve kalır. Sınır parça parça çizilmeli.
3. Testler ne olur? Donmuş modülün testleri çalışmazsa kod çürür. Alan uygulama gecikirse geri açmak zorlaşır.
4. Üretimde biri bayrağı açarsa ne olur?

## Karar

### 1. Tek katalog

`evren_core/handover.py` donmuş modüllerin tek kaynağıdır. API, görev çalışanı, MCP, ön denetim ve arayüz aynı
listeyi kullanır. Arayüz listeyi `/api/v1/me` içindeki `frozen` alanından alır; demoda `demo.json` aynı katalogdan
üretilir. Her modül şunları tanımlar: ne olduğu, nereye gittiği, Evren'de neyin kaldığı ve kapanan parçalar.

| Modül | Gider | Kapanan | Evren'de kalan |
| --- | --- | --- | --- |
| `itsm` süreç kayıtları | ITSM | Kayıtlar, Onaylar, Süreç tanımı sekmeleri; `/records`, `/record-forms`, `/approvals`, `/processes` uçları; `sla` politikası; `set_process` şema işlemi; iş süresi sınaması | CI tanıma, etki, "ne değişti?". Mükerrer birleştirmede açık kayıtların ana CI'a taşınması (veri bütünlüğü). |
| `change` değişiklik yönetimi | ITSM | Değişiklikler ve Plan taslağı sekmeleri; `/changes`, `/change-risk`, `/change-plan` uçları; `change_risk` politikası; MCP `change_risk` ve `draft_change_plan` araçları, `degisiklik-plani` şablonu | `/ci/{id}/recent-changes`, yetkisiz değişiklik (CMDB-05), değişiklik denetimi kuralları, ServiceNow Change bağlayıcısı |
| `exposure` maruziyet | GRC | Maruziyet sekmesi ve `/exposure` ucu; `exposure` politikası; CMDB-07 kontrolü; maruziyet görevleri | Defender duruş verisi (`cmdb.ci_security_posture`), kapsam (CMDB-02), CI eşlemesi |
| `cost` maliyet dağıtımı | PPM ya da finans | Maliyet sekmesi, `/cost` ve `/cost/template` uçları; `cost` politikası | Maliyet alanları CI özniteliği olarak; toplu güncelleme |

Lisans, yapay zekâ yönetişimi ve kontroller G1'e kadar Evren'de açık kalır (GRC sahibinin onayı ve depo erişimi
gerekir; ADR-0095 eki).

### 2. Öntanımlı kapalı; bayrak yalnız sınama içindir

`EVREN_ENABLE_HANDOVER` değeri `all` olabilir ya da virgülle ayrılmış modül kimlikleri (`itsm,change,exposure,cost`).
Verilen modülleri açar. Boşsa hepsi kapalıdır. Bilinmeyen kimlik verilirse servis açılmaz; sessizce açık kalmak yerine
hata verir.

Ayar ön denetim kataloğunda "yalnız geliştirme" grubundadır ve **üretimde verilemez** (ADR-0093): `EVREN_ENV=production`
iken servis bu ayarla açılmaz. Geçiş denemesi test ortamında yapılır.

### 3. Her yüzeyde aynı davranış

| Yüzey | Davranış |
| --- | --- |
| API | `410 devredildi`. Yanıt modülün nereye gittiğini ve Evren'de neyin kaldığını Türkçe söyler. Kapı oturum doğrulamasından sonra, yetki denetiminden önce çalışır: oturumsuz istek 401 alır; oturumlu ama yetkisiz kişi de 410 alır, çünkü bölüm yoktur. |
| `/me` | `frozen` listesi. `task`, `approve`, `process`, `exposure`, `changes`, `cost` yetenekleri kapalı. |
| Arayüz | Sekmeler, Ctrl+K sayfaları, Yönetim Paneli kartı, CI panelindeki "Değişiklik planı" düğmesi ve değişiklik kaydı bağlantıları görünmez. Adres doğrudan açılırsa devir notu ve "CMDB başlangıcına dön" bağlantısı çıkar; "?" yardımı da notu gösterir. |
| Politikalar | Listede yok. Okuma 410 döner. `set_policy` taslağı, provası ve onayı 410 alır. |
| Şema | `set_process` taslağı, provası ve onayı 410 alır. |
| MCP | Araç ve şablon listelenmez. `tools/call` "(devredildi)" diye `isError` sonucu döner. `prompts/get` bilinmeyen şablon gibi yanıt verir. |
| Kontroller ve GRC | CMDB-07 kontroller sayfasında ve GRC kataloğunda yer almaz. Yeni bağ, "şimdi gönder" ve bağı yeniden etkinleştirme 410 alır. Önceden kurulmuş bağ teslim edilmez; durdurulabilir ya da emekliye ayrılabilir. |
| Görev çalışanı | Maruziyet turu ve iş süresi sınaması çalışmaz. GRC teslimi donmuş kontrolü atlar. |

Veritabanı değişmez: göçler, tablolar, roller ve satırlar durur. Uzlaştırıcı etkilenmez.

### 4. Testler

API ve tarayıcı test istemcileri modülleri öntanımlı olarak açar (`make_client(handover="all")`). Böylece donmuş
modüllerin kendi testleri çalışmaya devam eder ve kod çürümez. Dondurma davranışı ayrı sınanır:

- çekirdek `test_handover.py`;
- API `test_api_handover.py`;
- görev çalışanı `test_handover_pg.py`;
- tarayıcıda `test_handed_over_modules_are_hidden_and_explained`.

Katalogdaki her ad gerçek bir rota, politika, şema işlemi ve kontrolle karşılaştırılır. Yanlış yazılmış bir ad hiçbir
şeyi dondurmaz; test bunu yakalar.

### 5. Kaldırma

Alan uygulama canlıya geçince modül kodu, rotaları, politikası, testleri ve tabloları kaldırılır. Veri gerekirse
aktarılır. Tablolar genişlet → daralt göçüyle kalkar (ADR-0093). Modül katalogdan çıkar. ITSM için I1, GRC için G1
izleği, maliyet için sahibi belirlenince.

## Değerlendirilen seçenekler

1. **Kodu hemen silmek.** Geri dönüşü yok. Veri kaybı riski var. ITSM ekibinin başvuru olarak kullanacağı kod (E1)
   kaybolur. Reddedildi.
2. **Yalnız menüden gizlemek.** API, MCP ve görev çalışanı çalışmaya devam eder; yüzey küçülmez. İş süresi
   bildirimleri gitmeye devam eder. Reddedildi.
3. **Rollerle kapatmak** (rol izinlerini kaldırmak). Bir yönetici rolü geri verince modül açılır. Görev çalışanı ve
   MCP'nin kullanım kapısı rolle kapanmaz. 403 "yetkiniz yok" der; doğrusu "bu bölüm burada değil"dir. Reddedildi.
4. **Seçilen: tek katalog, öntanımlı kapalı bayrak, her yüzeyde 410.** Tek noktadan açılıp kapanır. Üretimde açılamaz.
   Testler kodu canlı tutar.

## Sonuçlar

- Saldırı yüzeyi küçülür. 17 REST ucu, 2 MCP aracı, 1 şablon, 4 politika ve 1 şema işlemi kapanır (docs/06).
- Kullanıcı başka uygulamanın işini Evren'de görmez. Doğrudan bağlantıyla gelen kişi nereye gideceğini öğrenir.
- GRC'ye maruziyet sonucu gitmez; maruziyetin sonucunu GRC kendi üretir. ITSM'in işi olan iş süresi bildirimi Evren'den
  çıkmaz.
- Plan sayıları: devredilen maddeler `handed_over` durumundadır ve tamamlanma yüzdesine girmez (ADR-0095).

## Bilinen sınırlar

- Donmuş modüllerin rolleri (Süreç uzmanı, Onaylayıcı) Kullanıcılar ekranında hâlâ atanabilir. Rol atanır ama bir şey
  açmaz. Rollerin kaldırılması modülün kaldırılmasıyla birlikte yapılır.
- Kılavuz konuları silinmedi; başlarına devir notu eklendi.
- Önizleme ve demo da dondurulmuş hâli gösterir. Donmuş modüllerin ekranları önizlemede yoktur.
- Daha önce açılmış süreç kayıtları ve iş süreleri veritabanında durur. Evren onları artık işlemez. Bekleyen iş
  süresi ihlali bildirimi üretilmez.
