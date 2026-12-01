# ADR-0064: Self-service'in Evren'den okuması — var olan sözleşme, kişi adına okuma, ad/IP çakışma denetimi, istek sınırı

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari, güvenlik (A1.8; plan F2-14)

## Bağlam

Kurumun self-service uygulaması sunucu taleplerini alır; arkasındaki Atomic iş akışları sunucuyu hazırlar. S1.5'te Evren talepleri okumaya başladı (ADR-0052). F2-14 ters yönü ister: self-service, talep formunda ihtiyaç duyduğunu ServiceNow yerine Evren'den okur. Böylece doğru veri talep anında doğar. Evren self-service'e veri itmez.

Talep formunun ihtiyaçları:

1. **Seçim listeleri:** uygulama ve hizmet, maliyet merkezi, destek grubu, konum.
2. **Talep edenin sorumlu olduğu CI'lar:** kaynak artırma, emekliye ayırma gibi değişiklik talepleri bunlar için açılır.
3. **Değişiklik öncesi etki ve kritiklik:** "Bu sunucuya dokunursam hangi hizmet etkilenir, en kritiği hangisi?"
4. **Ad ve IP çakışma denetimi:** önerilen ad veya IP başka bir makinede kullanılıyor mu?

### Önce var olan incelendi

| İhtiyaç | Var olan | Eksik |
| --- | --- | --- |
| Seçim listeleri | Table API: CMDB sınıfları, `cmn_cost_center`, `sys_user_group`, `cmn_location`; görünen değer, tek düzey dot-walk, `LIKE` ile yazdıkça arama, sayfalama (ADR-0044, ADR-0061) | Referans tablosu okumak bütün CMDB'yi okuma yetkisi istiyordu |
| Sorumlu olunan CI'lar | Koşullu okuma ve `$user.sys_id`, `$user.groups` (ADR-0054); Table API koşulu uygular | Kişi adına okuyan uygulama için rol yoktu |
| Etki ve kritiklik | Etki analizi `GET /api/v1/ci/{id}/impact` (ADR-0030); P1.4'te hizmet kritikliği → etki eşlemesi (`metadata/priority.yaml`) | Etki yanıtında kritiklik yoktu. Okunabilirlik sınıf düzeyindeydi: koşullu okuyucu kendi sunucusunun etkisini isteyemiyordu |
| Ad ve IP çakışması | Kimlik motorunun normalleştirmesi ve kimlik dizini (`ingest.identity_key`) | Sorgulayacak bir uç nokta yoktu. ServiceNow'daki `name=` sorgusu biçim farkını, emekli CI'ı ve kuyrukta bekleyen makineyi kaçırır |
| Makine veya kişi adına istemci | Table API ve MCP Entra taşıyıcı belirtecini kabul ediyordu | **`/api/v1` yalnız oturum çereziyle çalışıyordu.** Belirteçli bir istemci etki analizini çağıramıyordu |
| Aşırı istek | Sayfa ve koşul sınırları | İstek sınırı yoktu (ADR-0044'te sınır olarak yazılı) |

## Karar

### 1. Ayrı bir self-service API'si açılmaz

- Seçim listeleri ve "benim CI'larım" **Table API**'den okunur: self-service bugün ServiceNow'u bu sözleşmeyle okuyor; adres ve kimlik değişikliği yeter.
- Etki ve çakışma denetimi **REST**'tedir (`/api/v1`). Tarifler `docs/08-api.md` → "Self-service için tarifler".

### 2. Kişi adına okuma ve "Talep eden" rolü

- Self-service, Evren'i kişi adına çağırır: Entra "on-behalf-of" akışıyla kişinin erişim belirteci alınır. Evren kişinin kapsamını **kendisi uygular**; uygulamanın süzmesine güvenilmez.
- Yeni rol: `evren_requester` ("Talep eden"), Entra uygulama rolü `Evren.Requester`. Kişiye veya gruba atanır, örneğin bütün çalışanlar grubuna (göç 0062).
  - **CI okuma koşullu:** yalnız kişinin sahibi (`owned_by`), yöneticisi (`managed_by`) veya atananı (`assigned_to`) olduğu ya da destek grubunda (`support_group`) bulunduğu CI'lar. Koşul panelden düzenlenebilir (ADR-0054).
  - **Seçim listeleri koşulsuz:** hizmetler ve iş uygulamaları (iç kullanım alanları: ad, iş kritikliği), maliyet merkezi, destek grubu, konum.
  - **Verilmeyenler:** kişi listesi (`sys_user`), kişi e-postası, ilişki tablosu, kısıtlı veri.
- Table API'de referans tablosu artık tabloya özel okuma izniyle de okunur. Eski kural (bütün CMDB'yi okuma izni) ayrıca geçerlidir.
- Etki analizi ve çakışma denetimi koşullu okumayı uygular: kişi kendi sunucusunun etkisini görür. Başkasının sunucusu için 403 alır.

### 3. `/api/v1` taşıyıcı belirteçle yalnız okunur

- `Authorization: Bearer` ile gelen GET ve HEAD istekleri Entra erişim belirteciyle doğrulanır (MCP ve Table API ile aynı doğrulama).
- Belirteçle yazma isteği **403** döner (`belirtecle_yazma_yok`). Değişiklik insan oturumu ve CSRF başlığı ister. Makine yazımları kendi yollarından geçer: alım geçidi, IRE uyumlu alım ucu, MCP öneri araçları.
- Kimlik bilgisi tarayıcıdan değil, self-service'in sunucu tarafından gönderilir. Evren CORS açmaz.

### 4. Ad ve IP çakışma denetimi: `GET /api/v1/identity/check?name=…&ip=…`

- Tek istekte en çok 5 ad ve 5 IP. Ad, kimlik motorunun normalleştirmesiyle aranır: `CORP\ANK_WEB_01`, `ank-web-01` ve `ANK-WEB-01.corp.local` aynı kısa addır; tam ad (FQDN) verilirse önce o aranır.
- **Durumlar** (bulunan en yüksek):

  | Durum | Anlamı | Çakışma mı? |
  | --- | --- | --- |
  | `in_use` | Etkin bir CI taşıyor | Evet |
  | `reserved` | Yalnız sipariş edilmiş ya da kurulum bekleyen CI taşıyor (onaylı başka talep) | Evet |
  | `seen` | CMDB'de kayıt yok ama bir kaynak görüyor (eşleştirme kuyruğunda) | Evet |
  | `retired` | Yalnız emekli CI'lar taşıyor: yeniden kullanılabilir, yeni makine kuyruğa düşebilir | Hayır |
  | `free` | Evren'in bildiği kayıtlarda yok | Hayır |

- **Sezdirme yok:** çağıranın okuyamadığı CI'ın adı, sınıfı ve kimliği yanıtta yoktur. Okunamama nedeni sınıf izni, koşullu okumada koşul ya da ad alanının hassasiyeti olabilir. Böyle bir CI yalnız durumu belirler ve `hidden` sayısına girer. Kuyruktaki kayıt için yalnız kaynağın rolü söylenir.
- **IP için `free`, adresin ağda boş olduğunu göstermez:** Evren IP adres yönetimi (IPAM) değildir; cümle bunu söyler.
- Geçersiz girdi 400 döner; ileti değeri yansıtmaz, sırasını söyler.
- Aynı denetim Evren'in **CI oluşturma penceresinde** de çalışır: ad, tam ad veya IP alanından çıkınca. Boşsa sessiz kalır; çakışmada uyarı ve CI bağlantısı gösterir.

### 5. Etki yanıtında kritiklik

- `summary.highest_criticality`, etkilenen hizmetlerin en yüksek iş kritikliğidir. Eşleme P1.4 ile aynıdır (`metadata/priority.yaml`); emekli hizmet sayılmaz.
- `summary.text` tek cümlelik özettir. Self-service ve CI ayrıntısı aynı cümleyi gösterir.
- Okunabilirlik tek sorguda hesaplanır: sınıf izni, reddedilen alt sınıf ve koşul.
- Gizli bir ara katman (ör. başkasının uygulaması) gösterilmez ama yürüyüş onun üzerinden devam eder: okunabilir hizmetin etkilendiği saklanmaz. Kritiklik yalnız görülebilen hizmetlerden hesaplanır ve cümle bunu söyler.

### 6. İstek sınırı

- Kimlik başına jeton kovası (`evren_core.ratelimit`), API süreci belleğinde:
  - **Taşıyıcı belirteçli istemciler** (makine ve kişi adına; `/api/v1`, `/api/now`, `/mcp`): dakikada 600 istek, en çok 120 birikim.
  - **Ad ve IP çakışma denetimi** herkes için ayrıca: dakikada 30 **denetlenen değer** (istek değil; beş IP'lik istek beş jeton harcar), en çok 10 birikim. Denetim ağ haritası çıkarmak için de kullanılabilir; sınır istek başına sayılsaydı tek istekteki beş IP taramayı beş kat hızlandırırdı.
- Aşımda **429** ve `Retry-After` döner; Table API'de hata ServiceNow biçimindedir.
- Her aşımın ilk reddi denetim izine `rate_limited` olarak bir kez yazılır, her reddedilen istek değil. Metrik: `evren_http_rate_limited_total`.
- Değerler `EVREN_RATE_LIMIT_PER_MINUTE`, `EVREN_RATE_LIMIT_BURST`, `EVREN_NAME_CHECK_PER_MINUTE` ve `EVREN_NAME_CHECK_BURST` ile değişir; 0 sınırı kapatır.
- Oturumlu insan kullanıcıya genel sınır uygulanmaz (CSRF korumalı, tarayıcıdan); çakışma denetiminin sınırı ona da uygulanır.

## Değerlendirilen ve reddedilen seçenekler

- **Self-service'e özel API (form başına uç nokta):** Sözleşmeyi self-service'in form tasarımına bağlar ve her form değişikliğinde Evren'i değiştirir. Table API bugünkü kullanım biçimidir; REST etki ve çakışmayı karşılar.
- **Seçim listelerini self-service'e itmek ya da önbellek için olay aboneliğini zorunlu kılmak:** Listeler küçüktür ve canlı okunur. Önbellek tutmak isteyen için CI olay aboneliği zaten var (ADR-0059).
- **Self-service'in geniş okuma yetkili makine hesabıyla okuyup kişinin CI'larını kendisinin süzmesi:** Bugünkü ServiceNow deseni budur. Ele geçirilen uygulama bütün CMDB'yi okur, süzme hatası başkasının CI'ını gösterir. Kapsamı Evren uygular.
- **Evren'de ad veya IP rezervasyonu (yazma):** Evren adlandırma ya da IP adres yönetimi otoritesi değildir. Onaylı talep zaten "kurulum bekliyor" CI'ı olur (ADR-0052); denetim onu "ayrılmış" gösterir. Self-service'e yazma yetkisi açılmaz.
- **Çakışan CI'ın ayrıntısını herkese göstermek:** Görme yetkisinin dışındaki kaydın adı ve sınıfı sızar. Durum ve sayı yeterlidir; ayrıntı yetkisi olan için.
- **Belirteçle REST yazımı:** Makine yazımları alım geçidinden ve öneri araçlarından geçer (kural 1, kural 10). Belirteçle değişiklik insan kararını atlatırdı.

## Sonuçlar

- Self-service üç şeyi değiştirir: Table API adresini, kimlik doğrulamayı (Entra "on-behalf-of") ve çakışma denetimi için yeni bir çağrıyı. Seçim listeleri ve CI sorguları aynı kalır.
- Kişinin göremeyeceği CI'ı Evren hiç döndürmez. Self-service'in kendi makine hesabına geniş okuma yetkisi verilmesi gerekmez.
- REST'i okuyan başka entegrasyonlar (raporlama, otomasyon) da artık belirteçle okuyabilir ve aynı istek sınırına tabidir.

## Sınırlar

- Kurumun self-service uygulaması ve Entra "on-behalf-of" akışıyla canlı kabul yapılmadı (U10). Testler sentetik veriyle ve sahte imza anahtarlarıyla yapıldı.
- Hangi istemcinin Evren adına kişi belirteci alabileceği Entra'da yönetici onayıyla sınırlanır. Evren belirtecin hangi uygulamadan geldiğini (`azp`) ayrıca denetlemez.
- Kişinin Evren'de kaydı yoksa (ServiceNow'dan gelen `ref.sys_user.entra_oid`) talep eden hiçbir CI görmez. Bu güvenli varsayılandır ama kişi kayıtlarının eşitlenmesine bağlıdır.
- İstek sınırı süreç belleğindedir: birden çok API örneğinde etkin sınır örnek sayısıyla çarpılır. Kesin küresel sınır ters vekilde uygulanır (docs/06). Kişi adına çalışan uygulamanın toplam yükü kişi sayısıyla büyür.
- Çakışma denetimi bir andaki durumu söyler. İki talep aynı adı aynı anda denetlerse ikisi de "boş" görebilir. Self-service onay anında yeniden denetlemelidir. Aynı tam adı taşıyan iki onaylı talep kimlik çözümlemesinde aynı CI'a bağlanabilir.
- Kuyruktaki kaynak kayıtları önce kalıpla süzülür (`LIKE`), sonra kimlik motoruyla kesinleşir. Ham adı Türkçe karakter taşıyan kayıt (ör. `ŞUBE-01`) ön süzgeçte kaçabilir.
- Etki yürüyüşü en çok 500 düğüm ve 10 düzeydir (ADR-0030).
- Kurum MCP uygulamasının REST öneri ucu (`POST /api/v1/proposals`) Entra kurulumunda belirteçle çalışmaz; MCP öneri araçları kullanılır.
