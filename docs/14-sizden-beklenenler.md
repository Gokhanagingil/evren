# Sizden beklenenler

Bu belge Evren'in tamamlanması için **yalnız proje sahibinin ve kurumun verebileceği** erişim, karar ve onayları tek yerde
toplar. Kod, test, belge ve kurulum paketi Claude'un işidir (yol haritasında C1 ve D1). Buradaki maddeler o işlerin
yerine geçmez: bir madde gelmezse yalnız ona bağlı kabul bekler, öteki işler sürer.

**Sırlar hakkında tek kural:** parola, anahtar ve belirteç hiçbir zaman sohbete, Git'e, e-postaya ya da arayüze
yazılmaz. Test sunucusu için GitHub deposunun gizli değerlerine (Settings → Secrets and variables → Actions), kurum
ortamında sır kasasına ya da sunucudaki yalnız root'un okuyabildiği dosyaya konur. Evren sırları yalnız dosya yolundan
okur.

Yol haritasında her maddenin "Sizden gereken" satırı vardır; Yol Haritası sayfasında **Sizden beklenenler** süzgeci
bunları listeler. Bu belge onların gruplanmış ve gerekçeli hâlidir.

## 1. Şimdi: test sunucusunda canlı yayın (C1.2, F2-17)

Evren, GRC Platformu'nun çalıştığı test sunucusuna onu etkilemeden kurulur: ayrı compose projesi, ayrı klasör
(`/opt/evren`), ayrı iç ağ. Kurulum paketi, dağıtım iş akışı ve yerel giriş hazır; adım adım rehber:
`docs/15-test-sunucusu.md`.

| Ne | Nereye | Neden |
| --- | --- | --- |
| `EVREN_SSH_HOST`, `EVREN_SSH_USER`, `EVREN_SSH_KEY`, `EVREN_SSH_KNOWN_HOSTS` | `Gokhanagingil/evren` deposu → Settings → Environments → `evren-test` (gizli değer) | Dağıtım iş akışı sunucuya bu anahtarla bağlanır. GRC'deki değerler ayrı depoda olduğu için yeniden eklenmeli; aynı anahtar kullanılabilir, ayrı anahtar daha iyidir |
| `EVREN_ADMIN_INITIAL_PASSWORD` (en az 12 karakter) | Aynı yerde | İlk yönetici girişi; ilk girişte değiştirilir, sonra gizli değer silinebilir |
| 8443/tcp girişine izin | Hetzner Cloud güvenlik duvarı (varsa) | 443 GRC'de, 80 başka uygulamada olduğundan Evren 8443'te yayınlanır |
| Yaklaşık 2 GB boş bellek (`lite`) ya da 8 GB (`full`) ve 10 GB disk | — | `lite`: API, uzlaştırıcı, görev çalışanı; `full`: + Kafka, OpenSearch, alım geçidi |
| Karar (isteğe bağlı): tarayıcı uyarısını kaldırmak | — | Bugün sertifikayı Evren'in kendi sertifika otoritesi üretir ve tarayıcı ilk girişte uyarır. Kaldırmanın iki yolu var: GRC'nin ters vekili Evren'in adresini de karşılar (GRC deposunda küçük değişiklik, onayınızla) ya da Evren'e 443'ü boş bir sunucu/alan adı verilir |

Sonra Actions → **Test sunucusuna dağıt (yalıtılmış)** → Run workflow; ilk kurulumun girdileri rehberde. Test
sunucusunda geliştirme girişi kapalıdır; yerel kullanıcı girişi (parola) açılır. Kurumsal giriş (Entra) şirket
sunucularına aktarımda gelir. Test sunucusuna **gerçek kurum verisi konmaz**; demo verisiyle çalışır.

## 2. Şirket sunucularına aktarımda (D1, U10)

### Ortam ve altyapı

- **Hedef ortam kararı:** Kubernetes/OpenShift mi, sanal makinede Docker mı (F0-10). Kurulum paketi ikisine de uyar; seçim
  yedekleme ve yüksek erişilebilirlik ayarlarını belirler.
- **PostgreSQL:** üretimde yüksek erişilebilirlik (Patroni, eş zamanlı yedek), başarım ayarı için donanım bilgisi (F2-09).
- **Kafka:** SASL/TLS, konu yetkileri ve çoğaltma ayarı için kurumun Kafka standardı ya da Evren'e ayrılacak küme.
- **OpenSearch:** kurum kümesi ya da Evren'e ayrılacak küme; gerçek CI adlarıyla arama alakasının kabulü.
- **Yedek deposu:** yedeklerin başka siteye şifreli kopyası için hedef (nesne deposu ya da paylaşım); ilk gerçek yedekten dönüş
  tatbikatı ve kurtarma süresi ölçümü (F2-09).
- **Sır kasası:** kurum sır kasası (ör. Vault, CyberArk) ya da dosya tabanlı yöntem kararı.
- **Alan adı ve sertifika:** Evren'in kurum içi alan adı ve TLS sertifikası; ters vekil standardı.
- **E-posta ve Teams:** bildirimler için SMTP aktarıcısı ve Teams gelen webhook adresi (F1-15).
- **SIEM:** ürün ve teslim biçimi (Kafka'dan doğrudan tüketim, HEC ya da Syslog/CEF) ve harici zaman damgası hizmeti
  (F1-16).

### Kimlik

- **Entra uygulama kaydı:** kiracı ve istemci kimliği, uygulama rolleri, rol grupları, MFA koşullu erişim (F0-09).
  GRC Platformu'nun kaydı mı genişletilecek, ayrı kayıt mı açılacak kararı.
- **Kurum MCP uygulaması:** Evren bağlantısı için Entra uygulama kaydı ve uygulama rolleri (F2-07).
- **Self-service:** kişi adına okuma için Entra "on-behalf-of" izni (F2-14).

### Kaynak hesapları (hepsi salt okunur)

| Kaynak | Gereken | Plan |
| --- | --- | --- |
| ServiceNow CMDB | Salt okunur servis hesabı: CMDB sınıfları, `sys_db_object`, `sys_dictionary`, `sys_choice`, `cmdb_identifier`, referans tabloları; SaaS mı, MID Server var mı | F0-07, F0-08 |
| ServiceNow Change | `change_request` ve `task_ci` okuma | F1-04 |
| ServiceNow replikası | Evren veri kaynağı ve uzlaştırma kuralı için platform ekibi onayı; IRE'ye yazan entegrasyon hesabı | F2-01, F2-02 |
| ServiceNow görev kanalı | Görevlerin açılacağı tablo ve atama grubu kararı; o tabloya yazma izni olan entegrasyon hesabı | F1-24 |
| vCenter | Salt okunur servis hesabı; ağ erişimi | F0-11 |
| Zabbix | Salt okunur API kullanıcısı | F0-11 |
| BMC Helix Discovery | API kullanıcısı; on-prem mi SaaS mı | F1-01 |
| NNMi | Web servis kullanıcısı ve NNMi sürümü | F1-03 |
| Defender | Entra uygulama izinleri `Machine.Read.All`, `Vulnerability.Read.All`; vekil sunucu çıkış izni | F1-02, F2-12 |
| Self-service ve Automic | Veri erişimi (API ya da salt okunur görünüm), Automic salt okuma hesabı, talep türleri ve form alanları | F1-31 |
| GRC Platformu | CMDB modülünün Evren bağlantısıyla yapılandırılması, makine anahtarı, otomatik kontrollerin seçimi. GRC deposunda önerilen değişiklikler (docs/16): G1 eşleme ayarı (yaşam sonu sütunları `evren_os_end_of_support`/`evren_end_of_support`, iş uygulamasında `business_criticality`), G2 haftalık tam senkron (emekli CI'ların eskimiş işaretlenmesi), G3 politika istisnalarına makine okuması (`machine="r"`). Karar: test sunucusunda GRC'nin Evren'i okuması için Entra'yı beklemek (önerim) ya da yerel kipte süreli makine belirteci | F2-08, F2-16 |
| Lisanslar | Lisans haklarının ilk yükleme dosyası (satın alma ve sözleşme kayıtları); GRC'de tedarikçi ve sözleşme kayıtları | F3-11 |
| Kurum dizini (kişi ve grup) | Entra ID'de Graph `User.Read.All` ve `GroupMember.Read.All` uygulama izni ya da on-prem Active Directory için salt okunur LDAPS bağlama hesabı; hangisinin esas olacağı kararı | F1-42 |

### Kurum kararları ve onaylar

- **Rol–yetki matrisi:** süreç sahipleri ve iç denetimin onayı (F1-10); konfigürasyon yöneticisi rolünün kime verileceği.
- **Saklama süreleri:** değişim geçmişi, güvenlik olayları, görev ve süreç geçmişi için çevrimiçi ve arşiv süreleri
  (başlangıç önerisi `metadata/retention.yaml`'da; hukuk biriminin KVKK görüşüyle kesinleşir; F2-10).
- **Başlangıç referans verileri:** konum listesi (üst konumla), ServiceNow'da olmayan destek grupları, alt kategori
  değerleri ve kuruma özgü seçim değerleri. Ekranlar hazır (F1-41, ADR-0090): referans verileri Yönetim → Referans
  verileri'nden CSV ile yüklenir, seçim değerleri Veri modeli → Değerler'den eklenir ve eşlenir. Sizden beklenen
  listelerin kendisidir. Kişi ve gruplar dizinden gelir (F1-42).
- **Kampanya takvimi:** sahiplik onayı, uygulama gözden geçirmesi ve veri güncelliği kampanyalarının sıklığı (F1-25, F1-37).
- **Güvenlik eşikleri:** maruziyet görev eşiği ve süreleri (güvenlik ekibi; F2-12).
- **Yapay zekâ:** onaylı model, veri yerleşimi politikası ve kurum yapay zekâ politikasının onayı (F3-05).
- **ServiceNow tarafı:** ITOM abonelik birimi sayımının teyidi (F2-04); ServiceNow'a doğrudan yazan eski entegrasyonların
  kapatılma planı (F2-03); ServiceNow formlarında Evren araması için MID Server ya da API ağ geçidi kapasitesi (F3-01).

## 3. Gerçek veriyle canlı kabulde (U10)

Bu maddeler Evren tarafında hazır, sentetik veriyle sınanmıştır. Canlı kabul sizin ortamınızda ve gerçek veriyle yapılır.

- Bağlayıcıların gerçek kaynaklarla kabulü ve `verify: true` işaretli alan adlarının doğrulanması.
- ServiceNow sözlüğünün dışa aktarımıyla kalan 82 öğenin ve kurum özelleştirmelerinin (`u_` alanları) doğrulanması.
- Gölge mod raporunun CMDB sahibi ve süreç sahipleriyle değerlendirilmesi (F0-13).
- Kimlik eşleştirme skor ağırlıklarının ve devre kesici eşiklerinin gerçek kararlarla ayarı.
- Yük testinin üretim donanımında yinelenmesi; yedekten dönüş tatbikatı ve kurtarma süresi.
- Kullanım kılavuzunun kullanıcı kabulü (F1-27) ve sızma testi (ServiceNow replikası etkin moda alınmadan).
- Şirket sunucularına aktarımdan sonra ESM (süreç kayıtları) adımlarının sürdürülmesi kararı: süreç kataloğu, yeniden onay,
  pilot kapsamı (E1.6–E1.13).
