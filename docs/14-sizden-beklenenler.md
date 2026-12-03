# Sizden beklenenler (tek liste)

Bu belge Evren'in tamamlanması için **yalnız proje sahibinin ve kurumun verebileceği** erişim, karar ve onayların tek
ve son listesidir. [Kurulum belgesinin](17-kurulum-ve-yukseltme.md) "kurumdan gelenler" bölümü ve yol haritasındaki
"Sizden gereken" satırları buraya bağlanır; liste başka yerde çoğaltılmaz. Kod, test, belge ve kurulum paketi
Claude'un işidir. Buradaki maddeler onların yerine geçmez: bir madde gelmezse yalnız ona bağlı iş bekler, öteki işler
sürer.

**Sırlar hakkında tek kural:** parola, anahtar ve belirteç hiçbir zaman sohbete, Git'e, e-postaya ya da arayüze
yazılmaz. Test sunucusu için GitHub deposunun gizli değerlerine (Settings → Environments → `evren-test`), kurum
ortamında sır kasasına ya da sunucudaki yalnız ilgili servisin okuyabildiği dosyaya konur. Evren sırları yalnız dosya
yolundan okur. Aşağıda "hesap" ya da "anahtar" geçen her maddede istenen, sırrın **kasaya konmasıdır**; değeri bize
iletilmez.

## Öncelik sırası

| Öncelik | Anlamı | Gelmezse |
| --- | --- | --- |
| **1 · Şimdi** | Test sunucusunda Evren'i demo verisiyle açmak | Önizleme dışında çalışan bir Evren göremezsiniz |
| **2 · Kurulum için zorunlu** | Kurum sunucusuna kurulumun ön koşulları | Kurulum başlamaz |
| **3 · İlk veri** | Her biri bir kaynağı ya da kanalı açar | Yalnız o kaynak ya da kanal bekler |
| **4 · Yazma ve bağlantı onayları** | Evren'in başka sisteme yazması ya da başka sistemin Evren'i okuması | Evren yalnız okur; ServiceNow ve GRC eskisi gibi çalışır |
| **5 · Kurum kararları** | Evren'de başlangıç önerisi hazır; kesinleşmesi kurumun kararı | Başlangıç önerisiyle çalışılır |
| **6 · Acele değil** | Geçişin sonraki aşamaları | Hiçbir şey beklemez |

Her maddenin kodu (T1, K3 …) yazışmada kısaltma olarak kullanılabilir: "K3 hazır" demek yeterlidir.

## 1. Şimdi: test sunucusu (C1.2, F2-17)

Evren, GRC Platformu'nun çalıştığı test sunucusuna onu etkilemeden kurulur: ayrı compose projesi, ayrı klasör
(`/opt/evren`), ayrı iç ağ. Adım adım rehber: [docs/15](15-test-sunucusu.md). Test sunucusuna **gerçek kurum verisi
konmaz**; demo verisiyle çalışır.

| Kod | Ne | Kimden | Nereye / not |
| --- | --- | --- | --- |
| T1 | `EVREN_SSH_HOST`, `EVREN_SSH_USER`, `EVREN_SSH_KEY`, `EVREN_SSH_KNOWN_HOSTS` | Proje sahibi | `Gokhanagingil/evren` → Settings → Environments → `evren-test`. GRC'deki değerler ayrı depoda; aynı anahtar olur, ayrı anahtar daha iyidir |
| T2 | `EVREN_ADMIN_INITIAL_PASSWORD` (en az 12 karakter) | Proje sahibi | Aynı yer. İlk girişte değiştirilir; sonra gizli değer silinebilir |
| T3 | 8443/tcp girişine izin | Proje sahibi | Hetzner Cloud güvenlik duvarı (varsa). 443 GRC'de, 80 başka uygulamada |
| T4 | Boş kaynak: ~2 GB bellek (`lite`) ya da ~8 GB (`full`), 10 GB disk | Proje sahibi | `lite`: API, uzlaştırıcı, görev çalışanı; `full`: + Kafka, OpenSearch, alım geçidi |
| T5 | Karar (isteğe bağlı): tarayıcı uyarısını kaldırmak | Proje sahibi | Bugün sertifikayı Evren'in kendi sertifika otoritesi üretir. Ya GRC'nin ters vekili Evren'i de karşılar (GRC deposunda küçük değişiklik, onayınızla) ya da Evren'e 443'ü boş bir sunucu/alan adı verilir |

Sonra Actions → **Test sunucusuna dağıt (yalıtılmış)** → Run workflow. Test sunucusunda yerel kullanıcı girişi
(parola) açılır; kurumsal giriş (Entra) şirket sunucularına aktarımda gelir.

## 2. Kurulum için zorunlu (D1, docs/17)

Ayrıntılar ve komutlar [docs/17](17-kurulum-ve-yukseltme.md)'dedir; "Not" sütunu ilgili bölümü gösterir.

| Kod | Ne | Kimden | Not |
| --- | --- | --- | --- |
| K1 | Hedef ortam kararı: sanal makinede Docker mı, Kubernetes/OpenShift mi | Altyapı + proje sahibi | Paket ikisine de uyar (docs/17 bölüm 8); seçim yedekleme ve yüksek erişilebilirliği belirler |
| K2 | Sanal makine: Linux, Docker Engine 24+, Compose v2 | Altyapı | Boyut: [docs/12 Başlangıç kapasitesi](12-operasyon-ve-olcek.md#başlangıç-kapasitesi-öneri) |
| K3 | PostgreSQL 16 veritabanı, `CREATEROLE` yetkili sahip rolü, TLS; üretimde yüksek erişilebilirlik (Patroni, eş zamanlı yedek) ve donanım bilgisi | DBA | docs/17 4.2; F2-09 |
| K4 | Kafka: servis başına SCRAM kullanıcısı, konular ve ACL'ler; çoğaltma ayarı için kurum standardı ya da Evren'e ayrılacak küme | Kafka ekibi | docs/17 4.3 (konu izinleri tablosu) |
| K5 | OpenSearch: güvenlik eklentisi açık, TLS, Evren kullanıcısı; kurum kümesi mi ayrı küme mi | Arama ekibi | docs/17 4.4 |
| K6 | Kurum sertifikaları (kullanıcı adresi ve alım geçidi, zincirle) ve kurum CA paketi | PKI | `ca/kurum-ca.pem`; bütün iç bağlantılar bununla doğrulanır |
| K7 | Alan adı ve DNS kaydı (kullanıcı adresi, alım geçidi adresi) | Ağ | Ters vekil standardı varsa birlikte |
| K8 | Ağ erişimleri: Evren → PostgreSQL, Kafka, OpenSearch, kaynaklar, ServiceNow, GRC, SMTP; bağlayıcı ağı → alım geçidi (8089) | Ağ + Güvenlik | docs/17 bölüm 8 ağ satırı |
| K9 | Kurum kayıt defteri ve taranmış imaj özeti | Altyapı | `…/evren@sha256:…` |
| K10 | Sır kasası (Vault, CyberArk …) ya da dosya tabanlı yöntem kararı | Güvenlik | Sırlar kasadan dosya olarak gelir; ortam değişkenine yazılmaz |
| K11 | Entra uygulama kaydı: kiracı ve istemci kimliği, uygulama rolleri, rol grupları, MFA koşullu erişim; GRC Platformu'nun kaydı mı genişletilecek, ayrı kayıt mı | Kimlik ekibi | Dönüş adresi `https://<ad>/auth/entra/callback`; [docs/07](07-yetkilendirme.md); F0-09. Gelmezse geçici yerel giriş (docs/17 4.8) |
| K12 | Yedek deposu: yedeklerin başka siteye şifreli kopyası (nesne deposu ya da paylaşım) | Altyapı | docs/12; F2-09 |
| K13 | Evren'e makine olarak bağlanacak her uygulamanın Entra istemci kimliği ve hangi kapıyı kullanacağı (GRC Platformu'nun CMDB modülü: Table API; kurum MCP uygulaması: MCP; self-service: REST okuma) | Kimlik ekibi + uygulama sahipleri | `config/integration_consumers` (docs/17 4.5); kayıtsız uygulamaya kapı kapalıdır (ADR-0097) |

## 3. İlk veri: kaynak hesapları ve kanallar (hepsi salt okunur)

| Kod | Ne | Kimden | Plan |
| --- | --- | --- | --- |
| V1 | ServiceNow CMDB salt okunur servis hesabı: CMDB sınıfları, `sys_db_object`, `sys_dictionary`, `sys_choice`, `cmdb_identifier`, referans tabloları, `sys_user_grmember`; SaaS mı, MID Server var mı | ServiceNow platform ekibi | F0-07, F0-08 |
| V2 | ServiceNow Change: `change_request` ve `task_ci` okuma | ServiceNow platform ekibi | F1-04 |
| V3 | vCenter salt okunur servis hesabı ve ağ erişimi | Sanallaştırma ekibi | F0-11 |
| V4 | Zabbix salt okunur API kullanıcısı | İzleme ekibi | F0-11 |
| V5 | BMC Helix Discovery API kullanıcısı; kurulum on-prem mi SaaS mı | Keşif ekibi | F1-01 |
| V6 | NNMi web servis kullanıcısı ve NNMi sürümü | Ağ ekibi | F1-03 |
| V7 | Defender: Entra uygulama izinleri `Machine.Read.All`, `Vulnerability.Read.All`; vekil sunucu çıkış izni | Güvenlik ekibi + Kimlik ekibi | F1-02, F2-12 |
| V8 | Kurum dizini (kişi, grup, üyelik; bağlayıcı hazır, ADR-0101): Graph uygulama izni `User.Read.All` ve `GroupMember.Read.All` (yalnız okuma), kiracı ve istemci kimliği, istemci sırrı dosyası; hangi güvenlik gruplarının alınacağı (tümü ya da önekle); ServiceNow'da `user_name` ile Entra UPN'inin aynı olduğunun teyidi (aynı değilse eşleme e-postayla yapılmalı, söyleyin) | Kimlik ekibi + ServiceNow ekibi | F1-42 |
| V9 | Self-service ve Automic: veri erişimi (API ya da salt okunur görünüm), Automic salt okuma hesabı, talep türleri ve form alanları | Self-service ve otomasyon ekipleri | F1-31 |
| V10 | E-posta ve Teams: SMTP aktarıcısı, Teams gelen webhook adresi; izleme sistemi kararı (Prometheus/OpenTelemetry) | Mesajlaşma + İzleme ekibi | F1-15 |
| V11 | SIEM: ürün ve teslim biçimi (Kafka'dan doğrudan, HEC ya da Syslog/CEF); harici zaman damgası hizmeti (RFC 3161) | Güvenlik (SOC) | F1-16 |
| V12 | Lisans haklarının ilk yükleme dosyası (satın alma ve sözleşme kayıtları) | Lisans yönetimi / satın alma | F3-11 |
| V13 | Başlangıç referans verileri: konum listesi (üst konumla; yetkili kaynağı Evren, iki kişiyle girilir), alt kategori ve kuruma özgü seçim değerleri. Destek grubu, kişi, şirket, departman ve maliyet merkezi Evren'de girilmez; yetkili kaynağından gelir | CMDB sahibi | F1-41, F1-44 (ADR-0098). Ekranlar hazır: Yönetim → Referans verileri (konum CSV'si), Veri modeli → Değerler. Sizden beklenen listelerin kendisidir |

## 4. Yazma ve bağlantı onayları

| Kod | Ne | Kimden | Plan |
| --- | --- | --- | --- |
| Y1 | ServiceNow replikası: ServiceNow'da "Evren" veri kaynağı ve uzlaştırma kuralı için platform ekibi onayı; IRE'ye yazan entegrasyon hesabı | ServiceNow platform ekibi | F2-01, F2-02 |
| Y2 | ServiceNow görev kanalı: görevlerin açılacağı tablo ve atama grubu kararı; o tabloya yazma izni olan entegrasyon hesabı | ServiceNow platform ekibi + CMDB sahibi | F1-24 |
| Y3 | GRC Platformu: CMDB modülünün Evren bağlantısıyla yapılandırılması, makine anahtarı, otomatik kontrollerin seçimi. GRC deposunda önerilen değişiklikler ([docs/16](16-grc-ile-sik-bag.md)): G1 eşleme ayarı (yaşam sonu sütunları, iş uygulamasında `business_criticality`), G2 haftalık tam senkron, G3 politika istisnalarına makine okuması. Karar: test sunucusunda GRC'nin Evren'i okuması için Entra'yı beklemek (önerim) ya da yerel kipte süreli makine belirteci | GRC Platformu ekibi + proje sahibi | F2-08, F2-16 |
| Y4 | Kurum MCP uygulaması: Evren bağlantısı için Entra uygulama kaydı ve uygulama rolleri | Kimlik ekibi + MCP uygulaması ekibi | F2-07 |
| Y5 | Self-service'in kişi adına okuması: Entra "on-behalf-of" izni | Kimlik ekibi | F2-14 |

## 5. Kurum kararları (başlangıç önerisi Evren'de hazır)

Bu maddelerin hepsi Evren'de bir başlangıç değeriyle çalışır ve panelden değişiklik setiyle (hazırlayan ve onaylayan
ayrı) değiştirilir. İstenen, kurumun kararıdır.

| Kod | Ne | Kimden | Nerede |
| --- | --- | --- | --- |
| P1 | Rol–yetki matrisinin onayı; Konfigürasyon yöneticisi ve Veri sorumlusu rollerinin kime verileceği | Süreç sahipleri + iç denetim | [docs/07](07-yetkilendirme.md); F1-10 |
| P2 | Saklama süreleri: değişim geçmişi, güvenlik olayları, görev ve süreç geçmişi (çevrimiçi ve arşiv) | Hukuk (KVKK görüşü) | Politikalar → Saklama; F2-10 |
| P3 | Değişiklik politikası: dondurma takvimi, risk düzeyine göre onay grupları | Değişiklik yöneticisi (CAB) | Politikalar → Değişiklik politikası; F3-10 |
| P4 | İş süresi hedefleri: yanıt ve çözüm süreleri, mesai takvimi, resmî tatiller | Süreç sahipleri | Politikalar → İş süresi hedefleri; F4-06 |
| P5 | Kampanya takvimi: sahiplik onayı, uygulama gözden geçirmesi, veri güncelliği | CMDB sahibi | Görevler → Kampanyalar; F1-25, F1-37 |
| P6 | Maruziyet görev eşiği ve süreleri | Güvenlik ekibi | Politikalar → Maruziyet; F2-12 |
| P7 | Yapay zekâ: onaylı model, veri yerleşimi politikası, kurum yapay zekâ politikasının onayı | Yapay zekâ yönetişim kurulu / BT güvenlik | Politikalar → Yapay zekâ yönetişimi; F3-05 |

## 6. Acele değil

| Kod | Ne | Kimden | Plan |
| --- | --- | --- | --- |
| A1 | ITOM abonelik birimi sayımının teyidi | ServiceNow hesap yöneticisi | F2-04 |
| A2 | ServiceNow'a doğrudan yazan eski entegrasyonların kapatılma planı | ServiceNow platform ekibi | F2-03 |
| A3 | ServiceNow formlarında Evren araması için MID Server ya da API ağ geçidi kapasitesi | ServiceNow platform ekibi | F3-01 |
| A4 | Şirket sunucularına aktarımdan sonra ESM (süreç kayıtları) adımlarının sürdürülmesi: süreç kataloğu, yeniden onay, pilot kapsamı (E1.6–E1.13) | Proje sahibi + süreç sahipleri | — |

## 7. Gerçek veriyle canlı kabul (U10)

Bunlar girdi değil, sizin ortamınızda ve gerçek veriyle yapılacak kabul işleridir. Evren tarafında hazırdır ve sentetik
veriyle sınanmıştır; sentetik sınama canlı kabul sayılmaz.

| Ne | Kimle |
| --- | --- |
| Bağlayıcıların gerçek kaynaklarla kabulü; `verify: true` işaretli alan adlarının doğrulanması | Kaynak sahipleri (V1–V9) |
| ServiceNow sözlüğünün dışa aktarımıyla kalan 82 öğenin ve kurum özelleştirmelerinin (`u_` alanları) doğrulanması | ServiceNow platform ekibi (V1) |
| Gölge mod raporunun değerlendirilmesi (F0-13) | CMDB sahibi + süreç sahipleri |
| Kimlik eşleştirme skor ağırlıklarının ve devre kesici eşiklerinin gerçek kararlarla ayarı | CMDB sahibi + Veri sorumlusu |
| Yük testinin üretim donanımında yinelenmesi; ilk gerçek yedekten dönüş tatbikatı ve kurtarma süresi | Altyapı + DBA (K2, K3, K12) |
| Kullanım kılavuzunun kullanıcı kabulü (içerik D1.2'de son ekranlarla yazıldı) | Pilot kullanıcılar |
| Sızma testi (ServiceNow replikası etkin moda alınmadan) | Güvenlik |

## Bilinen açık sorular

Yukarıdaki maddelerin içinde de geçer; tek bakışta:

- BMC Helix Discovery on-prem mi, SaaS mı? (V5)
- ServiceNow SaaS mı, MID Server var mı? (V1)
- Hedef ortam: Kubernetes/OpenShift mi, sanal makinede Docker mı? (K1)
- Sır kasası ve SIEM ürünü hangisi? (K10, V11)
- Yapay zekâ için onaylı model ve veri yerleşimi politikası nedir? (P7)
