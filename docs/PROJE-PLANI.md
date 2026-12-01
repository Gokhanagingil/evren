# Evren CMDB — proje planı

> Bu dosya `apps/web/content/roadmap.json` dosyasından üretilir (`python tools/build_plan.py`); elle düzenlemeyin. Aynı plan uygulamadaki **Yol Haritası** sayfasında, mimari ise **Büyük Resim** ve **Mimari Harita** sayfalarındadır.

**Son güncelleme:** 01.12.2026 · **Etkin faz:** F0 — Temel ve gölge mod · **İlerleme:** 49/86 adım tamamlandı

## Nasıl izlenir

- Adımlar faz içinde **yapılış sırasıyla** listelenir. İşaretli kutu tamamlanan adımdır; durum etiketi devam eden, planlanan veya engelli adımı gösterir.
- **Sizden gereken** satırı, adımın başlaması için kurumdan gelmesi gereken karar veya erişimdir. Bunlar zamanında gelmezse ilgili adım bekler; diğer adımlar sürer.
- Bir faz, çıkış kriterlerinin tamamı karşılanınca kapanır.

## Uçtan uca izlek — şu anki çalışma sırası

> Proje sahibinin beklentisi (25.11.2026): PostgreSQL, Kafka ve OpenSearch altyapısı kurulsun; kaynak verisi anlamlandırılarak akıl katmanından geçsin (elle girdi dahil); veri modeli oluşsun; büyük resim uçtan uca tamamlansın ve tek arayüzden yönetilsin. Fazlar yönetişim için kalır; sıra bu izlekle belirlenir. Dış girdiler (Entra, ServiceNow hesabı, kaynak hesapları, hedef ortam) en sondadır. Revizyon (30.11.2026, proje sahibinin isteği): izlek gelecekteki işleri de tahminleriyle listeler; tahmin yalnız Claude'un işidir (şirket sunucularına aktarım, Entra, hesaplar ve gerçek veriyle çalışma proje sahibindedir, U10). Bir adım bitince proje sahibi 30 dakika içinde dönmezse önerilen sıradaki adımla devam edilir (zamanlayıcıyla). Kurum tarafı maddeler (F2-02, F2-03, F2-04, F3-01; isteğe bağlı F2-15) izleğe girmez.

**İzlek ilerlemesi:** 13/17 adım tamamlandı

- [x] **U1** Altyapı yığını: Evren konteyner imajı; tek komutla PostgreSQL + Kafka + OpenSearch + Evren servisleri; şema/rol kurulum aracı; CI'da yığın ayağa kalkar ve sağlık denetlenir — _Tamamlandı_ (ilgili: F0-10)
- [x] **U2** Olay omurgası: alım geçidi (bağlayıcı kimliği) → Kafka → uzlaştırıcı tüketicisi → golden record → değişiklik olayları Kafka'ya (outbox yayını) — _Tamamlandı_ (ilgili: F0-10)
- [x] **U3** Arama: OpenSearch dizinleyici; arayüz araması ve CI listesi OpenSearch'ten (PostgreSQL yedek) — _Tamamlandı_ (ilgili: F1-08)
- [x] **U4** CMDB veri modeli: ServiceNow uyumlu (ve daha iyisi) sınıf kütüphanesi ve CSDM katmanları, ilişki tipleri, yaşam döngüsü durumları; sınıf ağacı ve alan gezgini sayfası (değişiklik setleriyle bütünleşik) — bağlayıcıların yazacağı hedef sınıflar hazır olur — _Tamamlandı_ (ilgili: F0-17, F0-07, F1-11)
- [x] **U5** Bağlayıcılar ve kaynak yönetimi: 6 kaynağın istemcisi (kaydedilmiş örnek yanıtlarla); arayüzden şimdi çalıştır, zamanlama, çalışma geçmişi — _Tamamlandı_ (ilgili: F0-11, F1-01, F1-02, F1-03, F1-04, F1-14)
- [x] **U6** Elle girdi: arayüzden CI oluşturma, ilişki ekleme/kaldırma, CSV ile toplu içe aktarma — hepsi akıl katmanından geçer — _Tamamlandı_ (ilgili: F1-21, F1-17)
- [x] **U7** Yaşam döngüsü ve ilişkiler: eskime işletimi, bağımlı CI kimliği, uygulama/hizmet katmanı, ilişki haritası — _Tamamlandı_ (ilgili: F1-06, F1-07, F1-19)
- [x] **U8** Yönetim ekranları: tek yönetim paneli ve kullanım kılavuzu altyapısı, sistem durumu, kullanıcılar ve roller, yönetişim görevleri (ServiceNow ve Evren kanalı; zamanlanmış kampanyalar, kural tabanlı bulgu görevleri), sağlık panosu, sihirbazlar, denetim izi — _Tamamlandı_ (ilgili: F1-09, F1-10, F1-15, F1-16, F1-18, F1-24, F1-25, F1-26, F1-28)
- [x] **U9** ServiceNow replika ve MCP yapısı: yazma yönü (IRE) ve Evren MCP sunucusu, kaydedilmiş örneklerle — _Tamamlandı_ (ilgili: F2-01, F2-02, F2-03, F2-05, F2-07)
- [x] **K1** Kural merkezi: akıl katmanının bütün kurallarını tek yerden görmek, panelden değiştirmek ve istisna kaydı açmak — değişiklik setiyle (taslak → onay → yayın), yayın öncesi etki provasıyla, istisnalar gerekçeli ve süreli — _Tamamlandı_ (ilgili: F1-32, F1-05)
- [x] **P1** Pilot senaryosu — kapalı döngü kapsam güvencesi: üretimde çalışan ama izlenmeyen veya uç nokta koruması olmayan sunucuyu bul, taşıdığı uygulama/hizmeti, kaynak başına son görülmeyi ve sorumluyu tek ekranda göster, sorumluya görev aç, giderildiğini sonraki kaynak çalışmasında doğrulayıp kanıtla kapat — _Tamamlandı_ (ilgili: F1-30)
- [x] **S1** Temel sağlamlaştırma (F1 kalanları): ölçek ve yük testi (40.000 sunucu + 100.000 ağ cihazı, sentetik); eşleştirme kuyruğunda toplu karar ve atama; ilişki tipi ve izinli ilişki kuralının değişiklik setiyle yönetimi; bağımlı CI kapsamının genişletilmesi (yazılım, dosya sistemi); ServiceNow'da elle yapılan değişikliklerin çekilmesi (simülatörle); hazırlama rolü ve self-service bağlayıcısı (simülatörle); yetkide ABAC koşulları; sağlık panosunun kalan ölçümleri (mükerrer adayı, kopuk referans, sahiplik onayı oranı); çalışma kapanışında ilişki yazımının toplu yapılması — _Tamamlandı_ (ilgili: F1-20, F1-29, F1-22, F1-23, F1-12, F1-31, F1-10, F1-09, F1-33)
- [x] **A1** Evren ana kaynak (F2): yedekleme, felaket kurtarma ve yüksek erişilebilirlik (PostgreSQL PITR, Kafka, OpenSearch; geri yükleme tatbikatı); değişim geçmişi bölüm yönetimi; olay akışı ve imzalı webhook; görev kanalının Evren'e devri; GRC Platformu entegrasyonu (CMDB modülünün Evren'den beslenmesi, kanıt aktarımı); maruziyet yönetimi (zafiyet × kritiklik × hizmet); öznitelik güven puanı; self-service'in Evren'den okuması — _Tamamlandı_ (ilgili: F2-09, F2-10, F2-06, F2-11, F2-08, F2-12, F2-13, F2-14)
- [ ] **Z1** Zekâ (F3): değişiklik zekâsı (risk puanı, planlanan ↔ gözlenen); dondurma takvimi, risk eşikleri ve onay kurallarının panelden yönetimi; yaşam sonu, lisans ve maliyet radarı; "ya şöyle olursa?" simülasyonu; eşleşme açıklama asistanı; anomali açıklamaları; doğal dille CI sorgulama; operasyon yardımcısı (MCP); yapay zekâ etki değerlendirmesi ve ISO/IEC 42001 eşlemesi. Model bağımsız ve simülatörle; onaylı model seçimi şirket ortamında — _Devam ediyor_ (ilgili: F3-06, F3-08, F3-10, F3-07, F3-05, F3-03, F3-04, F3-02, F3-09) — tahmin: 12 adım · ~24–30 saat (tamamlandı: Z1.1, Z1.2, Z1.2b, Z1.3, Z1.3b, Z1.4, Z1.4b; kalan 5 adım: Z1.5–Z1.9 · ~10–13 saat)
- [ ] **E1** ESM omurgası (F4): task veri modeli (ServiceNow task deseni); metadata ile süreç uygulaması kurma (kayıt türü, form, onay, SLA; üç adım); süreç olaylarının ortak denetim izi; ESM süreç kataloğu ve ISO/IEC 20000-1 eşlemesi; olay → CI bağlama; alarm korelasyonu ve hizmet sağlığı; Teams ve e-postadan etkileşimli onay; kapalı döngü self servis; deneyim göstergeleri (XLA); otomasyon kataloğu; Incident/Change pilot kapsamı ve lisans çıkış planı — _Planlandı_ (ilgili: F4-02, F4-06, F4-04, F4-05, F4-01, F4-07, F4-08, F4-09, F4-10, F4-11, F4-03) — tahmin: 13 adım · ~26–32 saat
- [ ] **D1** Şirket sunucularına aktarım paketi: üretim kurulumu (konteyner, yapılandırma şablonu, sır dosyaları), yükseltme ve geri dönüş yönergesi, kurulum sonrası duman testi, tek seferlik "sizden gerekenler" listesi (Entra kaydı, ServiceNow ve kaynak hesapları, ağ), kullanım kılavuzunun son hâli, son güvenlik gözden geçirmesi — _Planlandı_ (ilgili: F1-27) — tahmin: 3 adım · ~6–8 saat
- [ ] **U10** Canlı kabul: Entra, ServiceNow, kaynak hesapları ve hedef ortam bilgileriyle bağlantılar ve kabul testleri — _Planlandı_ (ilgili: F0-07, F0-08, F0-09, F2-09, F1-27) — tahmin: proje sahibi: şirket sunucularına aktarım, Entra, hesaplar, gerçek veri (tahmine dahil değil; Evren tarafında destek)
  - Sizden gereken: Entra uygulama kaydı, ServiceNow salt okunur hesabı, kaynak servis hesapları, hedef çalışma ortamı (en sonda)

## Sıradaki adımlar (fazlara göre)

1. **F0-07** ServiceNow metadata dışa aktarımı; işaretli öğelerin (sınıf, alan, seçim listesi, ilişki tipi/kuralı) doğrulanması — _Devam ediyor_  
   Sizden gereken: Kalan 82 öğe ve kurum özelleştirmeleri için ServiceNow salt okunur servis hesabı (sys_db_object, sys_dictionary, sys_choice, cmdb_identifier okuma) — canlı kabulde
1. **F0-09** API servisi, Entra ID oturumu ve Entra grup → rol eşlemesi — _Devam ediyor_  
   Sizden gereken: Entra ID uygulama kaydı (kiracı ve istemci kimliği), rol grupları, MFA kimlik doğrulama bağlamı
1. **F0-08** ServiceNow CMDB ve referans verilerinin ilk yüklemesi (sys_id korunarak, salt okunur) — _Devam ediyor_  
   Sizden gereken: ServiceNow salt okunur hesap ve Evren ortamından SN'ye ağ erişimi; SaaS/MID Server bilgisi
1. **F0-11** vCenter ve Zabbix bağlayıcıları — _Devam ediyor_  
   Sizden gereken: vCenter ve Zabbix salt okunur servis hesapları; ağ erişimi
1. **F0-13** Gölge mod raporları: SN CMDB'deki mükerrerler ve kaynaklar arası kapsam boşlukları — _Devam ediyor_  
   Sizden gereken: Gölge mod raporunu değerlendirecek CMDB sahibi ve süreç sahipleri

## Sizden gerekenler (karar ve erişim)

| Adım | Gereken | Durum |
| --- | --- | --- |
| F0-07 | Kalan 82 öğe ve kurum özelleştirmeleri için ServiceNow salt okunur servis hesabı (sys_db_object, sys_dictionary, sys_choice, cmdb_identifier okuma) — canlı kabulde | Devam ediyor |
| F0-09 | Entra ID uygulama kaydı (kiracı ve istemci kimliği), rol grupları, MFA kimlik doğrulama bağlamı | Devam ediyor |
| F0-08 | ServiceNow salt okunur hesap ve Evren ortamından SN'ye ağ erişimi; SaaS/MID Server bilgisi | Devam ediyor |
| F0-11 | vCenter ve Zabbix salt okunur servis hesapları; ağ erişimi | Devam ediyor |
| F0-13 | Gölge mod raporunu değerlendirecek CMDB sahibi ve süreç sahipleri | Devam ediyor |
| F1-01 | BMC Helix Discovery API kullanıcısı; kurulum on-prem mi SaaS mı | Devam ediyor |
| F1-02 | Entra uygulama izni Machine.Read.All (yalnızca okuma); vekil sunucu çıkış izni | Devam ediyor |
| F1-03 | NNMi web servis kullanıcısı ve NNMi sürümü | Devam ediyor |
| F1-04 | ServiceNow change_request ve task_ci okuma izni | Devam ediyor |
| F1-24 | ServiceNow'da görevin açılacağı tablo ve atama grubu kararı; o tabloya yazma izni olan entegrasyon hesabı (canlı kabul U10) | Devam ediyor |
| F2-01 | ServiceNow tarafında Evren veri kaynağı için platform ekibi onayı | Devam ediyor |
| F2-04 | ServiceNow hesap yöneticisiyle abonelik birimi görüşmesi | Planlandı |
| F3-01 | MID Server veya API ağ geçidi kapasitesi | Planlandı |
| F3-02 | Onaylı yapay zekâ modeli ve veri yerleşimi politikası | Planlandı |

### Açık sorular

- BMC Helix Discovery kurulumu on-prem appliance mı, Helix SaaS mı? (API aynı; ağ yolu ve kimlik bilgisi farklı)
- ServiceNow örneği SaaS mı; MID Server mevcut mu?
- Hedef çalışma ortamı: Kubernetes/OpenShift mi, sanal makine üzerinde Docker mı?
- Kurumun sır kasası ve SIEM ürünü hangisi?
- Yapay zekâ için onaylı model ve veri yerleşimi politikası nedir?

## F0 · Temel ve gölge mod

_Ay 0–3 · Ara 2026 – Şub 2027 (öneri)_ · 12/17 adım

Güvenli temel, ServiceNow CMDB'nin aynı sys_id'lerle yüklenmesi ve ilk iki kaynağın gölge modda eşleştirilmesi. ServiceNow'a hiçbir yazma yapılmaz.

- [x] **F0-01** Proje iskeleti, Claude Code yönergeleri ve durum dosyası
- [x] **F0-02** Çekirdek kütüphane: normalizasyon, kimlik çözümleme, uzlaştırma, devre kesici (testli)
- [x] **F0-03** PostgreSQL şeması, metadata sözlüğü ve sn.* görünümleri
- [x] **F0-04** Veritabanı güvenlik temeli: en az yetkili roller, salt ekleme denetim izi, görevler ayrılığı
- [x] **F0-05** Uygulama içi Mimari Harita ve Yol Haritası sayfaları
- [x] **F0-14** Kaynak rolleri: kurallar ürüne değil role bağlı; gölge/devir/emeklilik yaşam döngüsü (ADR-0009)
- [x] **F0-15** Büyük resim çizimi ve adım adım proje planı
- [x] **F0-16** Arayüzün GRC Platformu görsel diline taşınması; Veri Kaynakları, Eşleştirme Kuyruğu, CI 360°, Kurallar ve GRC Kontrolleri önizleme ekranları (sentetik demo)
  - Not: Demo verisi çekirdeğin gerçek hattından üretilir (tools/build_demo.py); kalıcı kararlar API ile (F0-09, F0-10).
- [x] **F0-06** CI güvenlik kapıları: gitleaks, Trivy, bandit, pip-audit, SBOM
  - Not: 25.11.2026: hash'li kilitler (14 gün bekleme), imaj digest'i, gitleaks istisnası olumsuz testli; iki iş akışı yeşil.
- [ ] **F0-07** ServiceNow metadata dışa aktarımı; işaretli öğelerin (sınıf, alan, seçim listesi, ilişki tipi/kuralı) doğrulanması — _Devam ediyor_
  - Not: 26.11.2026: herkese açık ServiceNow belgeleriyle doğrulandı (proje sahibinin yönlendirmesi; instance gerekmedi). Kanıt defteri metadata/verification.yaml: 181 kayıt, 95 kaynak; 74 doğrulandı, 18 düzeltildi, 5 kaldırıldı, 2 Evren tanımı; 55 kısmi + 27 bulunamadı (82 öğe işaretli kaldı). Kalanlar ve kuruma özgü özelleştirmeler canlı kabulde salt okunur sözlük dökümüyle (U10).
  - Sizden gereken: Kalan 82 öğe ve kurum özelleştirmeleri için ServiceNow salt okunur servis hesabı (sys_db_object, sys_dictionary, sys_choice, cmdb_identifier okuma) — canlı kabulde
- [ ] **F0-09** API servisi, Entra ID oturumu ve Entra grup → rol eşlemesi — _Devam ediyor_
  - Not: Kod ve testler tamam (services/api, ADR-0010, ADR-0012): okuma uç noktaları, kalıcı kuyruk kararı, birleştirmeyi ayırma, elle düzenleme (Manual kaynak kaydı, alan başına sonuç), Entra OIDC + PKCE, rol eşlemesi, girişte SoD; arayüz API modunda çalışıyor. Canlı Entra kaydıyla kabul bekliyor. Makine hesapları ve ilişki düzenleme sırada.
  - Sizden gereken: Entra ID uygulama kaydı (kiracı ve istemci kimliği), rol grupları, MFA kimlik doğrulama bağlamı
- [ ] **F0-08** ServiceNow CMDB ve referans verilerinin ilk yüklemesi (sys_id korunarak, salt okunur) — _Devam ediyor_
  - Not: 26.11.2026: CI tarafı hazır — ServiceNow Table API istemcisi (U5.2) ve alım yolunda sys_id koruması (uzlaştırıcı; sync.sn_ci_map ile replikadan dönen CI), simülatör ve yığın duman testiyle sınandı. Referans verileri de hazır (ADR-0022, göç 0020): grup, kişi, konum, şirket, departman, maliyet merkezi ve model aynı çalışmada çekilir, uzlaştırıcı aynı sys_id ile ref.* tablolarına yazar (kişisel veri en az, yalnızca ITSM rolü, sütun düzeyi yetki). Canlı yükleme sırada.
  - Sizden gereken: ServiceNow salt okunur hesap ve Evren ortamından SN'ye ağ erişimi; SaaS/MID Server bilgisi
- [x] **F0-10** Alım geçidi, Kafka ve uzlaştırıcı servisi
  - Not: PostgreSQL deposu, aday dizini, devre kesici, sürekli çalışan uzlaştırıcı (ADR-0013); alım geçidi (bağlayıcı belirteci, kaynak yetkisi), Kafka alım tüketicisi (en az bir kez, kalıcı sayaçlar, DLQ), çalışma kapanışı ve outbox yayını (ADR-0017). Canlı kurum ortamında kabul U10'da.
- [ ] **F0-11** vCenter ve Zabbix bağlayıcıları — _Devam ediyor_
  - Not: 26.11.2026: Zabbix (U5.1) ve vCenter (U5.2, VI/JSON) istemcileri hazır; simülatör, geçit, uzlaştırıcı ve yığın duman testiyle sınandı. Gerçek kaynaklarda kabul U10'da (salt okunur servis hesapları).
  - Sizden gereken: vCenter ve Zabbix salt okunur servis hesapları; ağ erişimi
- [x] **F0-12** Eşleştirme kuyruğu ekranı (yan yana karşılaştırma, birleştir/ayır)
  - Not: Yan yana karşılaştırma, kanıtlar, kalıcı kararlar (birleştir, yeni CI, ertele, kaynakta düzelt) ve CI panelinden birleştirmeyi ayırma (ADR-0011: kimlik profili yeniden kurulur, ayrılan kaynağın değerleri temizlenir); uzlaştırıcı uygular. Sentetik veriyle test edildi.
- [ ] **F0-13** Gölge mod raporları: SN CMDB'deki mükerrerler ve kaynaklar arası kapsam boşlukları — _Devam ediyor_
  - Not: Rapor (kapsam, sınıf × rol, mükerrer adayları, değer farkları, gölge kaynak uyumu), arayüz sayfası ve değiştirilemez SHA-256 kanıt kaydı hazır (ADR-0014); sentetik veriyle test edildi. Gerçek ServiceNow verisiyle ilk rapor F0-08 yüklemesinden sonra; değerlendirme CMDB sahibinde. Kalan (28.11.2026): ServiceNow CMDB'ye bugün yazan kaynakların dökümü (discovery_source dağılımı; ServiceNow CMDB bağlayıcısı alanı henüz okumuyor). IRE uyumlu alım ucunun (ADR-0045) hangi araçlar için gerektiğini bu döküm gösterir.
  - Sizden gereken: Gölge mod raporunu değerlendirecek CMDB sahibi ve süreç sahipleri
- [x] **F0-17** CMDB veri modeli: ServiceNow uyumlu sınıf kütüphanesi (uç nokta, bulut, Kubernetes, depolama, ara katman yazılımı), CSDM katmanları, ilişki tipleri ve yaşam döngüsü durumları
  - Not: 26.11.2026 büyük resim incelemesinde planda karşılığı olmadığı görüldü; U4 ile tamamlandı (ADR-0019). Adların kurum örneğinden doğrulanması F0-07'de.

**Çıkış kriterleri**

- [ ] ServiceNow CMDB aynı sys_id'lerle yüklendi; sınıf bazında kayıt sayıları eşit
- [ ] vCenter ve Zabbix kayıtlarının en az %95'i otomatik eşleşti
- [ ] Örneklem denetiminde yanlış birleştirme oranı %0,5'in altında
- [x] ServiceNow'a hiçbir yazma yapılmadı
- [x] CI güvenlik kapıları yeşil; yüksek veya kritik bulgu yok
- [ ] İlk kapsam raporu GRC Platformu'na kanıt olarak aktarıldı

**Riskler**

- BMC Helix Discovery kurulum tipi (on-prem/SaaS) ve API erişiminin zamanında açılması
- ServiceNow örneğindeki sınıf/alan farkları
- Kaynak sistemlere salt okunur servis hesabı erişimlerinin zamanında açılması

## F1 · Tüm kaynaklar ve uzlaştırma

_Ay 3–6 · Mar – May 2027 (öneri)_ · 24/33 adım

Beş kaynağın tamamı canlı. Öznitelik düzeyinde uzlaştırma, devre kesici, eskime, kaynak bilgisi ve sağlık ölçümü çalışır.

- [ ] **F1-01** BMC Helix Discovery bağlayıcısı ve alan adlarının kurum örneğinde doğrulanması — _Devam ediyor_
  - Not: 30.11.2026: istemci çalışan yazılım (SoftwareInstance) ve yerel dosya sistemi (FileSystem) sorgularıyla genişledi (F1-23, ADR-0050); eşleme sorgudaki takma adları okur, doğrulanacak olan sorgu metnidir. 26.11.2026: eşleme ve REST istemcisi hazır (U5.2: data/search, results_id ile sayfalama, sayı denetimi, simülatör; uzlaştırıcı ve yığın duman testiyle sınandı). On-prem ve SaaS aynı REST API'yi kullanır. Alan adlarının ve sorgudaki ilişki yolunun kurum örneğinde doğrulanması U10'da.
  - Sizden gereken: BMC Helix Discovery API kullanıcısı; kurulum on-prem mi SaaS mı
- [ ] **F1-02** Defender bağlayıcısı; kısıtlı güvenlik duruşu tablosu — _Devam ediyor_
  - Not: 26.11.2026: istemci hazır (U5.2: Entra istemci kimliği, nextLink güvenliği, belirteç yenileme, simülatör; uzlaştırıcı ve yığın duman testiyle sınandı). Risk ve maruziyet CI özniteliği olmaz; kısıtlı duruş yolu da hazır (ADR-0023): zarfta ayrı posture bölümü, yalnızca uç nokta güvenliği rolü cmdb.ci_security_posture'a yazar, API yalnızca restricted yetkiyle gösterir ve her okumayı denetim izine yazar. Zafiyet sayıları (ayrı API) sırada.
  - Sizden gereken: Entra uygulama izni Machine.Read.All (yalnızca okuma); vekil sunucu çıkış izni
- [ ] **F1-03** NNMi: düğüm, arayüz ve L2 bağlantıları — _Devam ediyor_
  - Not: 26.11.2026: düğüm istemcisi hazır (U5.2: WS-I SOAP getNodes, id sırasıyla sayfalama ve sıralama güvencesi, güvenli XML ayrıştırma, simülatör; uzlaştırıcı ve yığın duman testiyle sınandı). Arayüzler ve L2 de hazır: getInterfaces ile MAC adresleri kimlik eşleşmesine ve fiziksel arayüz sayısına, aynı connectionId'yi paylaşan arayüzler cihazlar arası 'Connects to' ilişkisine (kimliği küçük uç üst). Ağ adaptörü CI'ı bağımlı CI kimliğiyle (U7); süzgeç ve alan adları kurum sürümünde doğrulanacak.
  - Sizden gereken: NNMi web servis kullanıcısı ve NNMi sürümü
- [ ] **F1-04** ServiceNow Change bağlayıcısı ve yetkisiz değişiklik tespiti — _Devam ediyor_
  - Not: 26.11.2026 (ADR-0025, U5.5, göç 0021): servicenow_change bağlayıcısı (change_request + task_ci, açık ve son 30 gün, delta; durum/onay/tür Evren sözlüğüne çevrilir), yalnızca değişiklik rolüyle ref.sn_change_request ve ref.sn_task_ci; gözlemci rolünün kendi kaydındaki izlenen öznitelik değişikliği insight.config_change'e; bekleme süresinden sonra onaylı pencereye göre karar, unauthorized_change anomalisi, sonradan gelen kayıtla kanıtlı kapanış, devre kesici açıkken bastırma; CI ayrıntısında değişiklik denetimi, Veri sorumlusu kararı (anomaly_review), CMDB-05. Simülatör, uzlaştırıcı, API, tarayıcı ve yığın duman testiyle sınandı. Gerçek ServiceNow kabulü U10.
  - Sizden gereken: ServiceNow change_request ve task_ci okuma izni
- [x] **F1-05** Uzlaştırma kuralları ve "bu değer nereden geldi?" görünümü
  - Not: 29.11.2026 tamam (K1.1, ADR-0047): Kural merkezi'nde uzlaştırma kuralları sade dille ve "bu değer nereden geldi?" toplu görünümü (kural başına değer sayısı, kazanan rol, ayrışma, engellenen yazma); CI başına görünüm zaten vardı.
- [x] **F1-06** Devre kesici ve eskime işletimi; tatbikat
  - Not: 26.11.2026 (ADR-0028, U7.1, göç 0026): yalnızca gözlemci roller (keşif, izleme, güvenlik; ITSM/elle/platform canlı tutmaz); bütün gözlemciler görmüyor ve son çalışmaları tam ve OK ise eskimiş → emekliye ayırma adayı (insight.staleness_case), aksi hâlde bastırılır; golden record kendiliğinden değişmez; Veri sorumlusu gerekçeyle emekliye ayırır (yaşam döngüsü Manual kaydına, neden staleness) veya korur; uzlaştırıcı uygulama anında yeniden denetler; yeniden görülme öneriyi kapatır, emekli CI görülürse anomali. Tatbikat: gerçek devre kesiciyle 5 senaryolu PostgreSQL testi (test_staleness_pg). Eskime sayfası ve CI panelinde bölüm.
- [x] **F1-07** Bağımlı CI kimliği (uygulama, ağ adaptörü)
  - Not: 26.11.2026 (ADR-0029, U7.2, göç 0027): alım zarfında parent (ana kaydın kaynak anahtarı); uzlaştırıcı ana CI'ı bulur, yerel anahtarı ana CI bağlamında ingest.dependent_key'de arar (küresel dizine girmez), ana kayıt sonra gelirse çalışma sonunda çözer, eksik veri tahmin edilmez; başvuru alanı veya ilişki (yön ilişki kurallarından). NNMi MAC'li arayüzleri ağ adaptörü CI'ı olur; CI ayrıntısında bağımlı CI'lar.
- [ ] **F1-08** OpenSearch araması ve CI 360° ekranı — _Devam ediyor_
  - Not: Arama tamam (U3, ADR-0018); CI 360° ekranı (ilişkiler, etki) U7'de.
- [x] **F1-09** CMDB sağlık panosu: tamlık, doğruluk, uyum, kapsam
  - Not: 27.11.2026 (ADR-0037, U8.6, göç 0033): CMDB Sağlığı sayfası: genel puan ve derece, dört boyut (tamlık: health_rules alanları; doğruluk: eskime; uyum: üretim sunucusunda yönetişim alanları; kapsam: rol bazında görülme) ve her etkin kuralın ölçümü; görev çalışanı saatte bir (ve kural çalışınca) ölçer, insight.health_snapshot; 30 günlük eğilim (klavye, tablo görünümü). Kalan: doğrulukta mükerrer adayı ve kopuk referans, uyumda sahiplik onayı oranı ve GRC kontrol sonuçları. 30.11.2026 (ADR-0055, S1.7, göç 0055): doğrulukta mükerrer adayı (aynı sınıf ailesinde güçlü kimlik anahtarı paylaşımı veya kuyrukta çoklu aday; ad ve IP sayılmaz) ve kopuk referans (alan başına, sözlükten; referans kaynağı sağlıksızsa sonuçsuz, boş referans tablosu ölçülmez); uyumda sahiplik onayı geçerliliği ve onaysız yapılandırma değişikliği (GRC kontrolleri CMDB-05/06 panoda); her ölçümden CI listesine iniş, pano ile liste aynı SQL. Kalan: trend anomalisi (F3-04). GRC kontrollerinin GRC Platformu'na teslimi 30.11.2026'da tamamlandı (F2-08, ADR-0061).
- [x] **F1-10** Rol–yetki matrisi ekranı (RBAC + ABAC)
  - Not: 27.11.2026 (ADR-0034, U8.3, göç 0030): rol–yetki matrisi ekranı, kişiler ve gruplar, panelden rol verme ve geri alma (gerekçe zorunlu, yetkili rol süreli, makine rolü kişiye verilmez, kendine rol yok, görevler ayrılığı önceden), Evren'de kişi açma, Entra kimliği bağlama, yetki geçmişi; veritabanı rolleri her istekte okunur. 30.11.2026 (ADR-0054, S1.6, göç 0053): ABAC koşulları — koşullu izin yalnızca koşulu sağlayan CI'da (alan sözlükten, değer parametre; kişinin grupları/kendisi/departmanı), liste, ayrıntı, arama, Table API ve MCP aynı koşulu uygular, yazmada koşul değişiklikten sonra da sağlanmalı, izin alan listesi; panelden koşul düzenleme ve kişiye göre prova (gerekçe zorunlu, koşul kaldırılamaz, kendi rolünün koşulu değişmez, denetim izinde). Kalan: süreç sahiplerinin matris ve koşul onayı (U10).
- [x] **F1-11** Şema tasarımcısı ve değişiklik setleri
  - Not: Şema ve Değişiklikler sayfası: 7 işlem (sınıf/alan ekle, alan değiştir, kullanımdan kaldır, seçim değeri, veri kaynağı ekle (gölge), yaşam döngüsü); taslak → onaya gönderme (doğrulama + etki analizi) → onay (hazırlayan onaylayamaz: API + kısıt + tetikleyici) → yayın = metadata/changes/ dosyası (ADR-0015). Alan silme ve fiziksel kolona taşıma sonraki sürümde.
- [x] **F1-12** ServiceNow'da elle yapılan değişikliklerin çekilmesi
  - Not: 30.11.2026: tamam (S1.4, ADR-0051, göç 0050). ServiceNow CMDB kaynağı sys_updated_by ve sys_updated_on'u da çeker. Son güncelleyeni Evren'in entegrasyon kullanıcısı olan kayıt yankıdır, değerleri alınmaz. İnsan değişikliği uzlaştırmadan geçer: ServiceNow'un yönettiği alanda Evren'e alınır, başka kaynağın yönettiği alanda Evren değeri replikaya yeniden yazılır (sync.sn_edit; CI ayrıntısında ve replika sayfasında). sn-sync çekilmemiş elle değişikliğin üzerine yazmaz (önce çek, sonra yaz). Simülatörle; gerçek ServiceNow kabulü U10.
- [x] **F1-13** Ürün değişimi tatbikatı: ikinci bir keşif kaynağını gölge modda çalıştırıp kapsam ve değer farkını raporlama
  - Not: Sentetik tatbikat (tools/build_drill.py, Veri Kaynakları sayfası): BMC → Keşif-B gölge → etkin/devir → emekli; 9 denetim geçti, kural dosyaları değişmedi. Gerçek veritabanında rereconcile_source ile aynı geçişler testli. Bulgular: eşleme kapsamı farkı, adlandırma farkı. Gerçek ikinci ürün geldiğinde tatbikat onunla tekrarlanır.
- [x] **F1-14** Ham yük arşivi ve arşivden yeniden işleme (saklama politikasıyla)
  - Not: 26.11.2026 (ADR-0024, U5.4): çalıştırıcı tarafında şifreli parça dosyaları (Fernet, anahtar döndürme), veri içermeyen manifest ve özet denetimi, göreli raw_ref, saklama süresiyle günlük temizlik, connector_run --from-archive ile kaynaksız yeniden işleme; yığın duman testinde sınandı. S3 yazıcısı ve saklama süresinin kurum onayı U10.
- [ ] **F1-15** Gözlemlenebilirlik: servis metrikleri, Kafka tüketici gecikmesi, uyarılar (OpenTelemetry) — _Devam ediyor_
  - Not: 28.11.2026 (U8.9, ADR-0040, göç 0035): platform uyarıları (metadata kuralları, süre koşulu, rollere bildirim, gerekçeli onay, geçmiş), bildirim merkezi (uygulama içi, e-posta, Teams; görev atama, hatırlatma, süre aşımı ve tırmanma), /metrics (Prometheus metin biçimi; OpenTelemetry Collector prometheus alıcısıyla da okunur). Kalan: izleme (tracing) ve kurumun izleme sistemiyle canlı kabul (U10).
- [ ] **F1-16** Denetim ve güvenlik olaylarının kurum SIEM'ine aktarımı — _Devam ediyor_
  - Not: 27.11.2026 (U8.8, ADR-0039, göç 0034): tek denetim izi görünümü, istek kimliği ve kaynak IP, saatlik zincirli mühür ve doğrulama, dönem incelemesi kanıtı, Denetim İzi sayfası; olay, mühür ve doğrulama evren.audit.v1 konusunda. Kalan: SIEM ürününe özgü teslim ve canlı kabul (U10).
- [x] **F1-17** Sahiplik ve sertifikasyon: CI sahibinin periyodik onayı, sahipsiz CI raporu
  - Not: 26.11.2026 (ADR-0027, U6.4, göç 0025): metadata/attestation.yaml (üretim 180 gün, diğer 365 gün; alt sınıflara kalıtılır, emekli CI kapsam dışı); attest izni (CI sahibi rolü) + oturumun sys_user eşlemesi (Entra'da yalnızca entra_oid) + owned_by/managed_by; ingest.attestation_request → uzlaştırıcı yeniden denetler, Manual kaydına yazar (neden attestation); ret neden+gerekçe ister ve Veri sorumlusuna anomali açar, sonraki onay kapatır; süre dolumu ve sahip değişikliği Not Yet Reviewed yapar; Sahiplik Onayı sayfası (Bende/toplu onay, Onay bekleyen, Reddedilen, Sahipsiz), CI panelinde bölüm; GRC kontrolü CMDB-06. Entra kullanıcılarının entra_oid eşitlemesi U8.
- [x] **F1-18** Uyum denetimi (beklenen–gerçek): metadata ile tanımlı kurallar, ör. üretim sunucusunun destek grubu, izlemesi ve korunması
  - Not: 27.11.2026 (ADR-0037, U8.6): uyum kuralları panelden (metadata dosyası yerine onaylı panel tanımı; tür kataloğu sözlükle doğrulanır): boş alan (ör. üretim CI'ında sahip, destek grubu), rolce görülmeyen CI (izleme, uç nokta koruması), koşula uyan CI, izinli olmayan ilişki (kaynaktan gelen kuralsız ilişki atılmaz, bulgu olarak raporlanır). Şablonlar ürün adı içermez.
- [x] **F1-19** Zaman içinde sorgu: CI'ın geçmiş bir andaki hâli ve değişiklik zaman çizelgesi
  - Not: 26.11.2026 (ADR-0031, U7.4, göç 0028): CI'ın geçmiş bir andaki öznitelikleri ve ilişkileri değişim geçmişi bugünden geri sarılarak çıkarılır (evren_core/timeline.py; ikinci kopya tutulmaz); bugünle farkı, sonradan açılan/kalkan ilişkiler; CI o anda yoksa açıkça söylenir. Zaman çizelgesi aynı çalışmanın veya elle isteğin değişikliklerini tek an olarak gösterir. Bunun için ilişki yaşam döngüsü eklendi: ilişkiyi bildiren kaynak kaydı tutulur (cmdb_rel_ci_source), tam ve sağlıklı çalışmada bildirilmeyen ilişki kalkar, açılma/kalkma değişim geçmişindedir. İlişki haritası seçilen ana göre çizilir.
- [x] **F1-20** Ölçek ve yük testi: 40.000 sunucu + 100.000 ağ cihazı hacmiyle alım, uzlaştırma ve arama
  - Not: 30.11.2026 (S1.1, ADR-0048, göç 0047, docs/12): tools/load_test.py — 356.000 kaynak kaydı, 140.000 CI, 4 paralel çalışan (Kafka bölümü gibi), gerçek uzlaştırıcı. İyileştirmeden sonra: ServiceNow ilk yükleme 542, birinci gün (dört kaynak aynı anda) 603, değişmeyen tekrar 3.588, %5 değişen tekrar 1.686 kayıt/sn; toplam alım 1.432 → 679 sn; kapsam kuralı (28.000 sunucu) 611 → 36 sn; CI listesi p50 134 → 11 ms, ayrıntı/kapsam dosyası/etki 9–13 ms. Bütünlük her ölçekte temiz (mükerrer CI yok). Bulunup düzeltilen: paralel tüketicide mükerrer CI riski (kimlik kilidi), kayıt başına onay (20 kayıtlık işlem), aday başına profil sorgusu, ortak ad öneki (önek başına 50 aday), dizinsiz kısa ad ve ad sırası (göç 0047), süzülmüş listenin dizinden yürümesi. Sınırlar: sentetik veri, tek 4 çekirdekli makine, Kafka/geçit/OpenSearch ve bağımlı CI hacmi (milyonlar) ölçüm dışı; ad süzgeci 100 ms ve kural merkezi etkisi 811 ms ölçekte özet ister; canlı kabul U10.
- [x] **F1-21** Elle girdi: arayüzden CI oluşturma, ilişki ekleme/kaldırma, CSV ile toplu içe aktarma — kimlik çözümlemesi ve uzlaştırmadan geçer
  - Not: 26.11.2026 (ADR-0026, U6.1, göç 0022): arayüzden CI oluşturma tamam — istek ingest.manual_create'e, uzlaştırıcı kimlik çözümlemesinden geçirir (kesin eşleşme açılmaz, belirsiz eşleşme veya aynı ad gerekçeli karar ister), açılan CI'ın kimlik anahtarları dizine girer, keşif sonradan bağlanır. U6.2 elle ilişki tamam (göç 0023): izinli ilişki kuralı zorunlu, ilişki CI'ın Manual kaydında ve cmdb_rel_ci'da Manual kaynağıyla, yalnızca elle girilmiş ilişki kaldırılır, iki uçta değişim geçmişi. U6.3 CSV ile toplu içe aktarma tamam (göç 0024): önizleme yazmaz, onay dosyayı yeniden doğrular, geçerli satırlar toplu iş altında oluşturma isteği olur ve sırayla kimlik çözümlemesinden geçer; güncelleme yok, formül enjeksiyonu reddedilir, satır sonuçları izlenir.
- [x] **F1-22** Değişiklik setiyle ilişki tipi ve izinli ilişki kuralı yönetimi (etki yönü dahil; taslak → onay → yayın)
  - Not: 30.11.2026 (S1.2, ADR-0049, göç 0048): değişiklik setinde dört işlem — ilişki tipi ekle, tipi değiştir (Türkçe ad, etki yönü; tip adı ServiceNow anahtarı, değişmez), izinli kural ekle ve kaldır. Ters yönlü kural kalıtımla da reddedilir. Etki bugünkü ilişkilerle sayılır: kaç ilişki izinli/izinsiz olur, kaç ilişkinin etki yönü değişir; ≥50'de onay gerekçesi; ilişkiler silinmez. Doğrulama defterindeki kural kaldırılınca defter kaydı da düşer (karar set dosyasında). Kural ekleme/kaldırma ve etki yönü geri alınabilir (K1.4), tip ekleme alınamaz. Arayüz: Veri modeli → İlişki kuralları (Kural ekle…, Kaldır…, Değiştir…, İlişki tipi ekle…; Etkiyi gör → Taslak oluştur). Kalan: zorlama kipinin panelden değişmesi.
- [x] **F1-23** Bağımlı CI kapsamının genişletilmesi: keşif kaynağının yazılım ve dosya sistemi verisi, Kubernetes bileşenleri; ana CI ayrılınca bağımlıların taşınması
  - Not: 30.11.2026: tamam (S1.3, ADR-0050, göç 0049). Keşif kaynağı sırayla Host, SoftwareInstance ve FileSystem sorgular: çalışan yazılım cmdb_ci_appl ve alt sınıflarına (ad = ürün tipi + örnek; sürüm kimliğe girmez; "Runs on"), yerel dosya sistemi cmdb_ci_file_system'e (computer alanı) bağımlı CI olarak gider; masaüstü ve uzak bağlama kapsam dışı. Kubernetes: tanımlama kuralında class_scoped (aynı adlı Deployment ve Service ayrı CI), ad alanı ve düğüm kuralı, IRE alımında bağımlı uç her iki yönde. Ayırmada bağımlılar taşınır: yalnızca bu kaynağın desteklediği bağımlı bütün olarak (sys_id korunur), paylaşılan bağımlıda yalnızca kayıt; zincir izler. Kalan: sorgu yollarının kurum örneğinde doğrulanması (F1-01, U10); Kubernetes için ayrı kaynak yok (IRE uyumlu alım).
- [ ] **F1-24** Yönetişim görevi altyapısı: görev modeli, sorumluya atama (CI sahibi, yöneten, destek grubu), son tarih, hatırlatma ve tırmanma; kanal soyutlaması: Evren içi kanal ve ServiceNow kanalı (standart görev tablosuna Table API ile açma, correlation_id ile tekillik, durum eşitleme; SN'de kural, ACL veya alan değişikliği yok) — _Devam ediyor_
  - Not: 27.11.2026 (ADR-0035, U8.4, göç 0031): gov.task (kime, ne için, neden, ne zamana kadar, sonuç; tekillik anahtarı; kapanan görev değişmez), sorumlu CI'dan (sahip → yöneten → destek grubu), kanal soyutlaması (Evren; ServiceNow: standart görev tablosu ve alanları, correlation_id ile tekillik), görev çalışanı (services/governance, evren_app_governance: teslim, eşitleme, kararla kapatma; ServiceNow sırrı yalnızca onda), tek seferlik görev, Görevler sayfası, kanal ayarı panelden; geliştirmede ServiceNow simülatörü, yığın duman testi uçtan uca. Kalan: hatırlatma ve tırmanma, kurumun ServiceNow hesabıyla canlı kabul (U10). U8.5 (ADR-0036): hatırlatma (son tarihe 3 gün kala) ve süre aşımı olayları; kampanyalar aynı altyapıyla.
  - Sizden gereken: ServiceNow'da görevin açılacağı tablo ve atama grubu kararı; o tabloya yazma izni olan entegrasyon hesabı (canlı kabul U10)
- [x] **F1-25** Zamanlanmış yönetişim kampanyaları yönetim panelinden: veri güncelliği teyidi (sahiplik onayına bağlı), erişim gözden geçirme, serbest kontrol listesi; kapsam (sınıf ve koşul), sıklık, sorumlu alanı, önizleme (kaç görev, kime), etkinleştirme; sonuç ve kanıt (GRC Platformu'na)
  - Not: 27.11.2026 (ADR-0036, U8.5, göç 0032): kampanya tanımı panelden (Görevler → Kampanyalar; Yönetim → Zamanlanmış görev tanımla): tür (veri güncelliği teyidi, erişim gözden geçirme, kontrol listesi), kapsam (sınıf + koşul; alanlar sözlükten, değerler parametre, emekli CI hariç), hazır sıklık veya cron (İstanbul), süre, kapsam sınırı; önizleme (kaç CI, sahibine/yönetenine/grubuna/atanmamış, kaç kişi ve grup, örnekler); taslak → etkin ↔ duraklatıldı → emekli (gerekçeli), şimdi çalıştır; görev çalışanı yürütür (CI başına tek açık görev), API yalnızca ister (sütun yetkisi); sahiplik onayı teyit görevini kapatır (tetikleyici); hatırlatma ve süre aşımı olayları; başarısız çalışma Size düşen işler'de. Kalan: kampanya sonucunun GRC Platformu'na kanıt olarak aktarımı (GRC entegrasyonuyla, F2-08) ve süreç sahiplerinin takvimi. 30.11.2026 (A1.5, ADR-0061): kampanya sonucu GRC'ye kanıt olarak gider — çalışma sonuçlanınca bir kez (görevler kapandı veya süre doldu), örnek = kapsam, istisna = doğrulanmayan CI, kanıt dosyası ve SHA-256. Kalan yalnız süreç sahiplerinin kampanya takvimi (U10).
- [x] **F1-26** Kural tabanlı bulgu görevleri: veri kalitesi ve uyum kuralları (ör. hiçbir uygulama veya sunucuyla ilişkisi olmayan veritabanı, sahipsiz üretim CI'ı) bulgu üretir, bulgu sorumlusuna görev açar; bulgu sürerken mükerrer görev açılmaz, bulgu kapanınca görev kapanır; kural tanımı panelden
  - Not: 27.11.2026 (ADR-0037, U8.6, göç 0033): kural tanımı panelden (Yönetim → Kuraldan görev aç; CMDB Sağlığı → Kurallar), şablondan başlama, önizleme (kaç bulgu, kime, neden); görev çalışanı değerlendirir, bulgu (kural × CI, tek) ve sorumluya tek görev; bulgu kapanınca görev "Bulgu giderildi" ile kapanır; "Geçerli değil" süreli istisna, "Reddedildi" sorumlu değişene kadar ayıklama (tetikleyiciler); ilk şablon: uygulama veya sunucuyla ilişkisi olmayan veritabanı → sahibine görev.
- [ ] **F1-27** Kullanım kılavuzu içeriğinin son hâli: ürün oturduktan sonra her konunun ekranlarla doğrulanması, ekran görüntüleri (hedef ortamla), taslak notunun kaldırılması — _Planlandı_
  - Not: 27.11.2026 proje sahibi kararı: altyapı U8.2'de hazır (ADR-0033); içerik ekranlar değişebileceği için en sonda yazılır.
- [x] **F1-28** Arayüz sadeleştirme ve kullanıcı deneyimi gözden geçirmesi: bütün ekranlarda aşamalı bilgi (önce özet ve asıl eylem), gereksiz bilgi ve tıklamanın ayıklanması, modern gezinme (U8.10)
  - Not: 28.11.2026: U8.10 tamam (ADR-0041). Bütün ekranlar 1440 ve 390 px'te gözden geçirildi. Sabit kenar menü yerine dar uygulama çubuğu (altı bölüm: Ana sayfa, İşlerim, CMDB, Kaynaklar, Yönetim, Kılavuz; mobilde alt çubuk), bölüm sayfaları üst çubukta sekme (son sekme hatırlanır, sayfa izi kalktı), hesap paneli; tek cümlelik alt başlıklar, yinelenen demo bandı kalktı, Size düşen işler önce en acil dört iş, eskime karar mantığı katlanır, süzgeçler tek satır; "null" ve İngilizce "Details" kusurları giderildi. Kullanıcı kabulü U10'da.
- [x] **F1-29** Eşleştirme kuyruğunda toplu karar ve atama: benzer adayları birlikte birleştirme veya ayrı tutma (önizlemeli, gerekçeli), kuyruk kaydını kişiye veya gruba atama
  - Not: 30.11.2026 (S1.2, ADR-0049, göç 0048): kuyrukta çoklu seçim ve "Benzerlerini seç" (aynı tür, kaynak, sınıf ve neden); toplu karar önce önizlenir (yazmaz), gerekçe zorunlu, istek başına en çok 200 kayıt; tek kararın kuralları kayıt başına ve daha sıkı uygulanır (birleştirme yalnız inceleme kaydında, en iyi aday ≥ %50 ve ikinciden ≥ 0,2 ayrık; birleştirme yasağı ve sınıf uyumsuzluğu atlanır); kayıtlar toplu karar kimliğini taşır, denetim izinde kayıt başına ve toplu olay; uzlaştırıcı tek karar gibi uygular. Atama: kişiye ve/veya gruba, "Bana ata", "Bana atananlar" süzgeci, Size düşen işler; atama karar yetkisi vermez. Sınır: atanana bildirim (e-posta/Teams) yok.
- [x] **F1-30** Kapalı döngü kapsam güvencesi: kapsam politikası (kapsam başına zorunlu kaynak rolleri ve tazelik), tek CI'a tek bulgu ve görev, kapsam/kimlik boşluğu ayrımı, kaynak çalışmasıyla olay tetikli doğrulama ve kanıtlı kapanış, kritikliğe göre öncelik, kapsam dosyası ekranı; aynı motorla yedekleme, zafiyet tarama, yama ve log gönderimi kapsamı
  - Not: 28.11.2026 proje sahibinin önerisi; izlekte P1 pilot senaryosu. Ürüne değil role yazılır (kural 8); Evren kaynak sisteme yazmaz (kural 2). Maruziyet yönetimi (F2-12) bunun üstüne kurulur. P1.1 kapsam politikası tamam (ADR-0046): coverage_gap kural türü, CI başına tek bulgu/görev, tazelik ve çalışıyor kanıtı. P1.2 kapsam/kimlik boşluğu ayrımı tamam. P1.3 olay tetikli doğrulama ve kanıtlı kapanış tamam (30.11.2026, göç 0045): sağlıklı kaynak çalışması role bağlı kuralları hemen değerlendirir; kapanış notu kaynak, zaman ve çalışmayı yazar, denetim izine girer; kanıtsız kapanış görevi iptal eder. P1.4 kritikliğe göre öncelik tamam (30.11.2026, göç 0046): taşıdığı hizmetin kritikliği × kural önemi → görev önceliği ve süresi, kritiklik değişince güncellenir, ServiceNow'a standart priority. P1.5 kapsam dosyası tamam (30.11.2026): tek cümle özet ve rol × kaynak × son görülme, hizmet, öncelik, sorumlu, görev. F1-30 tamamlandı. Yedekleme, zafiyet tarama, yama ve log gönderimi kapsamı o kaynaklar gelince metadata'da yeni rolle (kod değişmez); GRC Platformu'na otomatik kanıt aktarımı F2-08 ile.
- [x] **F1-31** Hazırlama rolü ve self-service bağlayıcısı: talep kaydından niyet verisi (talep eden, sahip, uygulama/hizmet, ortam, maliyet merkezi, istenen boyut, talep numarası) kaynak kaydı olarak; Atomic (UC4) iş geçmişinden yapılan işlem (kaynak artırma vb.) onaylı değişiklik kanıtı olarak yetkisiz değişiklik tespitine; talep ile keşif karşılaştırması (hazırlandı ama görülmüyor, görülüyor ama talebi yok); doğuştan kapsam güvencesi (F1-30)
  - Not: 30.11.2026 S1.5b (ADR-0053, göç 0052): Automic (UC4) bağlayıcısı (AE REST /executions, simülatörlü) ve self-service kaynak artırma/emekliye ayırma talepleri ref.change_evidence'a onaylı değişiklik kanıtı olarak; yetkisiz değişiklik değerlendirmesi ServiceNow kaydının yanında bunlara da bakar (işin onayı aynı makinenin bağlı talebinden); kalite kural türü provisioning_gap ve dört şablon; görev çalışanı dar görünümden okur. F1-31 tamam; canlı kabul (gerçek self-service ve Automic arayüzü, talep türleri, değişken adları) U10. 30.11.2026 S1.5 (ADR-0052, göç 0051): Hazırlama rolü (provisioning; gözlemci değil, yönetişim alanlarını ITSM'den sonra yazar, keşfin alanlarında en sonda), SelfService veri kaynağı ve self_service bağlayıcısı (Evren'in önerdiği salt okunur sözleşme: GET /api/v1/requests, imleç, delta; simülatör ve sentetik örnek), onaylı yeni sunucu talebi "kurulum bekliyor" CI'ı (kurulum durumu talepten), keşifle FQDN kuralıyla birleşme, uygulama hizmeti bağı, CI ayrıntısında Talep bölümü; talep numarası, durumu ve talep eden kaynak kaydının bağlamında (context, kimlik değil). Kalan (S1.5b): Atomic (UC4) iş geçmişi → onaylı değişiklik kanıtı; talep–keşif karşılaştırma kuralları (hazırlandı ama görülmüyor, görülüyor ama talebi yok, boyut sapması); doğuştan kapsam güvencesi. Canlı kabul U10. 28.11.2026 proje sahibinin isteği: self-service uygulaması Evren'in paydaşıdır, daha çok ondan veri alınır. Kural role yazılır (Hazırlama rolü; ürün adı kurallarda yok, kural 8); bağlayıcı yalnızca okur (kural 2); niyet verisi uzlaştırmadan geçer, Manual her zaman önce gelir; keşif niyet alanlarını ezemez (kural 5).
- [x] **F1-32** Kural merkezi: tanımlama (IRE), uzlaştırma önceliği, tazeleme, eskime, ilişki, kalite ve kapsam, yetkisiz değişiklik kuralları tek sayfada sade dille ve son 7 günlük etkileriyle; panelden kural değişikliği değişiklik setiyle (taslak → onay → yayın, hazırlayan onaylayamaz) ve yayın öncesi etki provasıyla (kuru çalıştırma, eşik üstü etkide ek onay, önceki sürüme dönüş); istisna kayıtları (birleştirme yasağı, öznitelik kilidi/rol engeli, kaynak kaydını yok sayma, kural muafiyeti) gerekçeli, süreli, onaylı, denetim izinde ve uzlaştırıcı tarafından uygulanır
  - Not: 29.11.2026: tamam (K1.1–K1.5). K1.5 dağıtım sonrası yeniden uzlaştırma: dağıtılan kural (ileri/geri, değişiklik dosyası veya doğrudan YAML) var olan CI'lara kendiliğinden yansır, ilerleme panelde. Sapmalar ADR-0047'de: rol engeli ve ayrı kural muafiyeti yerine alan başına engel ve bulgu istisnası; bağımlı tanımlama kuralı panelden değişmez. 29.11.2026: K1.4 tamam (önceki sürüme dönüş: yayında saklanan tersten geri alma taslağı, prova ve dört göz, en yeniden eskiye). Kalan: K1.5 dağıtım sonrası yeniden uzlaştırma (dağıtılan kural var olan CI'lara kendiliğinden yansımıyor). 29.11.2026: K1.3 tamam (istisna kayıtları: öznitelik engeli, kayıt yok sayma, birleştirme yasağı; dört göz, süre, bildirim, birikme uyarısı). Kalan: K1.4 önceki sürüme dönüş (yayımlanmış kural değişikliğinin tersi panelden taslak olarak). 29.11.2026: K1.2b tamam (tanımlama kuralı ve yeniden çözme provası). Kalan: K1.3 istisna kayıtları. 29.11.2026: K1.2a tamam (panelden uzlaştırma/tazeleme/eskime değişikliği, etki provası, kural 5 doğrulayıcıda). Kalan: K1.2b tanımlama kuralı, K1.3 istisna kayıtları. 29.11.2026: K1.1 tamam (ADR-0047). Kalan: K1.2 panelden değişiklik ve etki provası, K1.3 istisna kayıtları. 28.11.2026 proje sahibinin tespiti (Kaynaklar → Kurallar salt okunur). Değişmezler: golden record'a yine yalnızca uzlaştırıcı yazar (kural 1), şema/kural değişikliği metadata ve değişiklik setiyle (kural 6), kurallar role yazılır (kural 8), keşif yönetişim alanlarını ezemez (kural 5). Risk: tanımlama kuralı sistemin en tehlikeli ayarıdır (tek hatalı kural yüzlerce CI'ı birleştirebilir); bu yüzden doğrudan düzenleme yok, etki provası ve geri dönüş zorunlu. İstisna gölge bir kural kitabına dönüşmesin diye süreli; birikirse kural değişikliği önerilir. F1-05 ('bu değer nereden geldi?') K1.1'in parçası. İzlekte K1.
- [x] **F1-33** Çalışma kapanışında ilişki yazımının toplu (küme tabanlı) yapılması: kaynak ilişkileri, bildiren kayıtları ve yeni ilişkinin değişim kaydı ilişki başına değil tek sorgu gruplarıyla
  - Not: 30.11.2026 (S1.3 ölçümü, ADR-0050): 10.000 sunucu × 8 bağımlı kayıtta çalışma kapanışı 40.000 "Runs on" ilişkisini ilişki başına yazıyor: ilk çalışmada 83 sn, değişmeyen tekrarda 40 sn (tek iş parçacığı, ilişki başına ~1–2 ms). 40.000 sunucu × 10 yazılımda kapanış dakikalarca sürer. Hedef: tekrar çalışmada birkaç saniye; yeni ilişkinin değişim kaydı ve olayı korunur. 30.11.2026 (ADR-0056, S1.8): küme tabanlı yazım — hedefler tek sorguda, ilişkiler/bildirenler/değişim kayıtları/olaylar toplu, değişmeyen satır yazılmaz. Aynı ortamda: ilk gün kapanışı 68,7 → 10,5 sn, tekrar 21,3 → 4,3 sn; sonuç birebir aynı (40.000 ilişki, 80.000 değişim kaydı ve olay).

**Çıkış kriterleri**

- [ ] Beş kaynak üretimde; her biri için devre kesici taban çizgisi oluştu
- [ ] Devre kesici tatbikatı yapıldı (kısmi çalışma hiçbir CI'ı emekliye ayırmadı)
- [ ] Sağlık metrikleri haftalık raporlanıyor
- [ ] Rol–yetki matrisi süreç sahipleri ve iç denetim tarafından onaylandı
- [ ] Ürün değişimi tatbikatında kurallar dosyası değişmeden yeni kaynak gölge moddan etkin moda alındı

**Riskler**

- Kaynak API hız sınırları
- NNMi API sürüm farkları
- Yönetişim alanlarının sahipliği konusunda organizasyonel uzlaşı

## F2 · Evren ana kaynak, ServiceNow replika

_Ay 6–9 · Haz – Ağu 2027 (öneri)_ · 9/15 adım

Evren ana kaynak olur. ServiceNow CMDB'yi IRE API üzerinden besler. Task kayıtları ve business rule'lar değişmeden çalışmaya devam eder.

- [ ] **F2-01** sn-sync servisi; sınıf ve alan kapsamı — _Devam ediyor_
  - Not: 28.11.2026 (U9.1, ADR-0042): servis, kapsam, gölge → etkin, önce doğrula sonra yaz, toplu değişiklik freni, ilişkiler ve arayüz hazır; IRE simülatörüyle sınandı. Kalan: gerçek ServiceNow örneğiyle kabul (U10).
  - Sizden gereken: ServiceNow tarafında Evren veri kaynağı için platform ekibi onayı
- [ ] **F2-02** ServiceNow tarafında "Evren" veri kaynağı ve uzlaştırma kuralı — _Planlandı_
  - Not: Yapılacaklar ADR-0042'de: discovery_source değer listesine Evren, kapsamdaki sınıf/alanlarda en yüksek öncelikli uzlaştırma kuralı, en az yetkili entegrasyon kullanıcısı. İş kuralı, ACL veya görev alanı değişikliği yok (kural 11).
- [ ] **F2-03** ServiceNow'a doğrudan yazan eski entegrasyonların kapatılması — _Planlandı_
- [ ] **F2-04** ITOM abonelik birimi sayımının ServiceNow ile teyidi — _Planlandı_
  - Sizden gereken: ServiceNow hesap yöneticisiyle abonelik birimi görüşmesi
- [x] **F2-05** ServiceNow uyumlu API: /api/now/table ve /identifyreconcile
  - Not: 28.11.2026 (U9.3a, ADR-0044): Table API okuma tarafı tamam: GET /api/now/table/{tablo} ve /{sys_id} (v2 yolu da), CMDB sınıfları tablo kalıtımıyla, cmdb_rel_ci, cmdb_rel_type ve referans tabloları; sysparm_query (encoded query → güvenli SQL), sysparm_fields, sysparm_limit (varsayılan ve en çok 10000, ServiceNow gibi)/offset, sysparm_exclude_reference_link; ServiceNow yanıt ve hata biçimi, X-Total-Count ve Link; Entra taşıyıcı belirteci (MCP ile ortak doğrulama); görülmeyen alan yanıtta da sorguda da yok, reddedilen alt sınıf üst tabloda ve ilişkilerde görünmez. Biçim ServiceNow'un herkese açık belgeleri ve topluluk yanıtlarıyla doğrulandı; sentetik veriyle sınandı. 28.11.2026 (U9.3b, ADR-0045): IRE uyumlu alım ucu alım geçidinde: POST /api/now/identifyreconcile (ve /query yalnızca doğrulama); bağlayıcı belirteci ve sysparm_data_source ile tek kaynak; yük tek bir delta çalışması olur, öğeler kaynak kaydı olarak Kafka → uzlaştırıcı (golden record'a geçit yazmaz); source_native_key zorunlu, ya hep ya hiç, bağımlı sınıfın ana CI'ı kuraldaki ilişkiden; yanıt IRE biçiminde (QUEUED, sysId Unknown, çalışma kimliği); Kafka hatasında eksik kapanış; uçtan uca test: yük CI ve ilişki olur. Kalan: görünen değer, dot-walk ve related (F2-15, gerçek tüketici isterse); kurum betikleri ve IRE araçlarıyla canlı kabul (U10).
- [x] **F2-06** Olay akışı ve imzalı webhook
  - Not: 30.11.2026 (A1.3, ADR-0059, göç 0058): dış sistem CI olaylarına (oluşturuldu, değişti, birleştirme ayrıldı) HTTPS ile abone olur. Kaynak olay kaydı, teslimi görev çalışanı yapar (tek etkin örnek; Kafka gerekmez; satır işaretiyle dağıtım). CloudEvents toplu gövdesi (en çok 100 olay), olay kimliğiyle en az bir kez teslim; Standard Webhooks imzası (HMAC-SHA256, 5 dk pencere; alıcı örneği belgede ve testte çalıştırılır). Sır bir kez gösterilir, anahtar dosyasıyla şifreli; abonelik makine rolüne bağlı (koşulsuz okuma izni, hassasiyet süzgeci; kısıtlı veri gitmez). SSRF: yalnız https, bütün adresler denetlenir, bağlantı sabitlenir, yönlendirme izlenmez, özel ağ yalnız izin listesiyle. Üstel yeniden deneme, 10 başarısızlıkta askıya alma ve uyarı; duraklatılan veya askıdaki abonelik biriktirir; elle yeniden gönderme. Olay Abonelikleri sayfası, Sistem Durumu bileşeni, kılavuz konusu. Bilinen sınır: canlı alıcıyla kabul U10'da; testler simülatör alıcı ve yerel TLS sunucusuyla.
- [ ] **F2-07** Evren MCP sunucusu ve kurum MCP uygulaması sözleşmesi — _Devam ediyor_
  - Not: 28.11.2026 (U9.2, ADR-0043): Evren MCP sunucusu API'de (POST /mcp): sekiz okuma ve iki öneri aracı, çağıranın rolleriyle; Entra taşıyıcı belirteci; öneriler ai.proposal (göç 0037), İşlerim → Öneriler, öneren karar veremez. Kalan: kurum MCP uygulamasıyla uçtan uca kabul (U10).
- [x] **F2-08** GRC Platformu (tedarik) entegrasyonu: CMDB modülünün Evren'den beslenmesi ve CMDB tabanlı otomatik kontroller
  - Not: 30.11.2026 (A1.5, ADR-0061, göç 0060): CMDB modülü Evren'i Table API ile okur (görünen değer true/all, tek düzey dot-walk ilişki türü ve referans tablolarına; GRC'nin birebir isteğiyle sözleşme testi; Entra istemci kimliği; GRC'de kod değişikliği yok). Kontroller tek yerde (CMDB-01…06, kalite kuralları, kampanyalar; örnek ve istisna; emekli CI kapsam dışı; kısmi veride inconclusive). Bağ Evren kontrolü ↔ GRC otomatik kontrolü (iki yönde tekil, gerekçeli, Platform operatörü); görev çalışanı kanıtı salt eklenir anlık görüntüyle sabitler, GRC'ye kanıt dosyası ve sonuç gönderir (işlem anahtarı, iki sistemde SHA-256, yeniden deneme, kalıcı ret); GRC Kontrolleri sayfasında bağ, şimdi gönder, gönderim geçmişi; Sistem Durumu bileşeni. İtirazla yapılmayanlar: webhook ile besleme, GRC itme ucu, MCP aracılığı, yeni yerel makine kimliği. Kalan: GRC ve Entra ile canlı kabul (U10); u_ alanları Z1 ve A1.6.
- [x] **F2-09** Yedekleme, felaket kurtarma ve yüksek erişilebilirlik: PostgreSQL PITR, Kafka/OpenSearch çoğaltma, geri yükleme tatbikatı
  - Not: 30.11.2026 (A1.1, ADR-0057, göç 0056): yalnız PostgreSQL yedeklenir — temel yedek + WAL arşivi = belirli ana dönüş; RPO 15 dk, RTO 4 sa, günlük yedek, aylık tatbikat. Şifreli parçalı biçim (AES-256-GCM, yeni bağımlılık yok), manifesto ve dosya özeti; tatbikat boş dizine geri yükler, geçici kümeyi özel soketle başlatır, göçleri, CI'ları, WAL arşivinin sonuna kadar ilerlemeyi ve denetim izi mühür zincirini doğrular, süreyi ölçer. ops.backup_event salt ekleme; Sistem Durumu bileşeni ve 4 uyarı. Kafka: olay yeniden yayını; OpenSearch: yeniden dizinleme. Yüksek erişilebilirlik: Patroni senkron yedek (tasarım), durumsuz servisler, görev çalışanı ve replikada tek etkin örnek kilidi. Olumsuz senaryolar gerçek PostgreSQL kümesinde testli (yanlış anahtar, bozuk yedek, eksik WAL, kopuk mühür zinciri). Kurum ortamında tatbikat ve yük devri U10'da.
- [x] **F2-10** Değişim geçmişi saklama ve bölüm yönetimi: aylık bölümlerin otomatik açılması, saklama süresi kararı (denetim ve KVKK), eski bölümlerin arşivlenmesi; zaman içinde sorgunun ufku
  - Not: 30.11.2026 (A1.2, ADR-0058, göç 0057): tablo kataloğu ve metadata/retention.yaml (amaç ve hukuki dayanakla; CI geçmişi 24 ay çevrimiçi + 10 yıl arşiv, güvenlik olayları 24 ay + 5 yıl, görev olayları 36 ay + 10 yıl, olay kaydı 30 gün); görev çalışanı bölümleri 3 ay önceden açar, varsayılan bölüme düşen ayı aynı kimlikle kurtarır; süresi dolan ay şifreli arşive alınır, mühürlerle satır satır doğrulanır, yalnız denetimli işlevle kaldırılır (süre, en eskiden başlama, mühür hizası, doğrulanmış arşiv, kayıt sayısı); arşivlenmiş dönemin zinciri çevrimiçi doğrulanır; zaman içinde sorgu ve harita ufuktan önceki anı açık iletiyle reddeder; arşiv süresi dolunca imha kaydıyla; Sistem Durumu ve uyarı. Ölçüm: CI başına okumada bölümleme hafif ek yük (≤3 ms), bir ayı kaldırma 0,035 sn (silme yolunda 0,28 sn). Saklama sürelerinin kurumca onayı açık soru.
- [x] **F2-11** Görev kanalının ServiceNow'dan Evren'e devri: Evren görev ekranı (Görevlerim), e-posta ve Teams bildirimi, kanal başına gölge → etkin → emekli (ADR-0009 deseni); açık görevlerin taşınması
  - Not: 30.11.2026 (A1.4, ADR-0060, göç 0059): kanal yaşam döngüsü davranışa bağlandı (devrediliyor kanal yeni görev almaz, açık görevleri eşitlenir; etkin olmayan kanala görev ve açık görevi olan kanalın emekliye ayrılması veritabanında engelli). Devir üç adım ve gerekçeyle: yeni görevler Evren'de (Evren varsayılan) → açık görevlerin taşınması (görev çalışanı ServiceNow kaydını standart alanlarla "atlandı" durumuna kapatır, görevin kimliği, numarası ve geçmişi korunur; yarıda kesilirse sürer; ServiceNow hatası yeniden denenir) → emekli. Gölgede iki kanala gönderim yerine devir hazırlığı ölçümü (karar zaten yalnız Evren'de; görevi göremeyecek sorumlu, e-postasız sorumlu, ServiceNow'da kararsız kapatma oranı). Taşınan göreve bildirim; Bana atanan'da toplu "Doğrulandı" kararı. Görev ekranı ve e-posta/Teams bildirimi zaten vardı (U8.4, U8.9). Bilinen sınır: canlı ServiceNow ve e-posta/Teams kabulü U10.
- [x] **F2-12** Maruziyet yönetimi: zafiyet × CI kritikliği × etkilediği iş hizmeti ile önceliklendirme; sahibine görev, GRC Platformu'na kanıt
  - Not: 01.12.2026 (A1.6, ADR-0062, göç 0061): Defender zafiyet sayıları makine başına kritik/yüksek olarak toplanır (CVE, ürün, KB alınmaz; izin yoksa ve değerlendirilmemiş makinede bilinmiyor, sıfır değil). Duruştan tek kademe saklanmadan cmdb.ci_exposure_band görünümünde (Python ile aynı, 270 birleşim testli); görev çalışanı kısıtlı tabloyu değil yalnız görünümü okur. Eşik ve üstündeki CI'ın sahibine genel metinli görev (P1.4 önceliği, aciliyet metni çıkarılmış; düzey, puan, sayı, CVE yok; kaynak sağlıksızsa açılmaz ve kapanmaz; kapanış yalnız kararı kendisi doğrulayan işlevle; kişi kapattıysa yalnız yeni gözlemle yeniden açılır). Kısıtlı okuyuculara öncelikli liste (GET /api/v1/exposure, Maruziyet sayfası; her açılış denetim izinde). GRC'ye CMDB-07 yalnız sayı, kısmi veride inconclusive. İtirazla yapılmayanlar: GRC'nin u_ yama alanlarını CI başına beslemek, görevde CVE, Evren'de zafiyet kaydı ve risk kabulü, kademeyi CI alanı yapmak, ayrı öncelik matrisi. Kalan: Defender ve GRC ile canlı kabul (U10).
- [x] **F2-13** Her öznitelikte güven puanı (kaynak bilgisinden): API ve raporlarda "yalnızca doğrulanmış veri" süzgeci
  - Not: 01.12.2026 (A1.7, ADR-0063): puan değil düzey ve gerekçe — Doğrulanmış (yetkili ve taze kaynak; başka bağımsız kaynak aynı değeri bildiriyor ya da yönetişim alanında sahiplik onayı geçerli), Tek kaynak, Zayıf (eski, kuralsız, tazeleme yedeği, görülmeyen kayıt, eski elle değer), Çelişkili (yetkili başka kaynak taze gözlemde farklı değer), Bilinmiyor. Değerler normalleştirilerek karşılaştırılır; sağlıksız ve istisnalı kaynak doğrulamaz. Saklanmaz, okuma anında kaynak bilgisinden türetilir (uzlaştırıcı yalnız kararın türünü yazar). CI ayrıntısında her öznitelikte güven ve özet; Table API'de sysparm_evren_min_trust (verified/single; alan boşaltır, satır gizlemez, X-Evren-Trust-Masked). İtirazla yapılmayanlar: tek sayı, saklama, kaynak katsayısı, satır gizleme, yapay zekâ güveni. Ertelenen: sağlık panosunda doğrulanmış değer oranı (ölçek maliyeti) ve REST CI listesinde süzgeç.
- [ ] **F2-15** ServiceNow uyumlu API genişletmesi (yalnızca gerçek bir tüketici isterse): görünen değer (sysparm_display_value), dot-walk, IRE related öğeleri, değişiklik ve görev tabloları — _Planlandı_
- [x] **F2-14** Self-service uygulamasının Evren'den okuması: talep formlarında seçim listeleri (uygulama/hizmet, maliyet merkezi, destek grubu, konum), talep edenin sorumlu olduğu CI'lar, değişiklik öncesi etki ve kritiklik, ad ve IP çakışma denetimi; REST veya ServiceNow uyumlu Table API, gerekirse olay aboneliği (F2-06)
  - Not: 01.12.2026 (A1.8, ADR-0064, göç 0062): ayrı self-service API'si açılmadı — seçim listeleri ve talep edenin CI'ları Table API'den, etki ve ad/IP çakışması REST'ten. Kişi adına okuma (Entra on-behalf-of) ve Talep eden rolü: CI okuma koşullu (sahip, yönetici, atanan, destek grubu), seçim listesi izni tabloya özel, kişi listesi yok. /api/v1 taşıyıcı belirteçle yalnız okunur. Çakışma denetimi kimlik motorunun normalleştirmesiyle (kullanımda, ayrılmış, kuyrukta, emekli, boş; görülemeyen CI yalnız sayıyla); Evren'in CI oluşturma penceresinde de çalışır. Etki yanıtında en kritik hizmet ve tek cümle. Kimlik başına istek sınırı (429, Retry-After). Olay aboneliği gerekmedi. Canlı kabul (kurum self-service'i ve Entra on-behalf-of) U10. 28.11.2026: Evren self-service'e veri itmez; self-service ihtiyacı olanı Evren'den okur. Böylece doğru veri talep anında doğar. Bugün ServiceNow CMDB'sini Table API ile okuyorsa yalnızca adres ve kimlik değişir (ADR-0044).

**Çıkış kriterleri**

- [ ] 30 gün kesintisiz eşleme
- [ ] Kapsamdaki sınıflarda ServiceNow CMDB ile Evren arasındaki fark %0,1'in altında
- [ ] ServiceNow'da hiçbir business rule, ACL veya atama kuralı değişmedi
- [ ] Geri dönüş planı test edildi

**Riskler**

- ServiceNow IRE API kapasitesi
- Lisans sayımı belirsizliği
- Geçiş döneminde çift yönetim alışkanlıkları

## F3 · CI seçici ve yapay zekâ

_Ay 9–12 · Eyl – Kas 2027 (öneri)_ · 4/10 adım

ServiceNow formlarında CI seçimi Evren aramasıyla yapılır. Yapay zekâ önerileri insan onayıyla, ISO/IEC 42001 uyumlu biçimde devreye alınır.

- [ ] **F3-01** ServiceNow formlarında Evren araması (MID Server / API ağ geçidi) — _Planlandı_
  - Sizden gereken: MID Server veya API ağ geçidi kapasitesi
- [ ] **F3-02** Doğal dil ile CI sorgulama — _Planlandı_
  - Sizden gereken: Onaylı yapay zekâ modeli ve veri yerleşimi politikası
- [ ] **F3-03** Eşleşme açıklama ve öneri asistanı — _Planlandı_
- [ ] **F3-04** Anomali açıklamaları ve kök neden ipuçları — _Planlandı_
- [ ] **F3-05** Yapay zekâ etki değerlendirmesi ve ISO/IEC 42001 kontrol eşlemesi — _Planlandı_
- [x] **F3-06** Değişiklik zekâsı: risk puanı (etki alanı, CI geçmişi, dondurma penceresi, bağımlı CI'larda çakışan değişiklik), kapanışta planlanan ↔ gözlenen doğrulama, değişiklik–olay bağı
  - Not: 01.12.2026 (Z1.1, ADR-0065): puan değil düzey ve gerekçe (temel en kritik etkilenen hizmet; tür, aynı CI veya hizmette örtüşen değişiklik, yakın geçmişte yetkisiz değişiklik kaydırır; dondurma takvimi, bayat CI, pencere yokluğu taban); risk bütün hizmetlerden, görülemeyen hizmetin adı yazılmaz; kapanışta planlanan ↔ gözlenen (planda olmayan komşu CI'da yetkisiz değişiklik); taslak değişikliğin riski; Değişiklikler sekmesi ve CI'da "ne değişti?". Olay–değişiklik bağı olay verisiyle E1'de (F4-01); ServiceNow süreciyle kabul U10. Plan bağı düzeltildi: önceki bileşen (değişim süzgeci) alım içerik özetiydi.
- [x] **F3-07** Yaşam sonu, lisans ve maliyet radarı: desteği biten işletim sistemi ve donanım, lisans uyumu, hizmet ve birim bazında maliyet; bulgular kalite kuralı ve kampanyayla sahibine görev
  - Not: 01.12.2026 Z1.4 (ADR-0068, göç 0066): yaşam sonu radarı — katalog kurum politikası (metadata/lifecycle.yaml; panelden ürün başına düzenleme, ekleme, kaldırma; kurumun ek sözleşme tarihi; tohum: Windows Server, RHEL, SQL Server, Oracle 19c, PostgreSQL, Tomcat, herkese açık üretici sayfalarından), düzenli ifadesiz eşleme (normalleştirilmiş metin ve sürüm öneki; Python ve SQL aynı anlam, testli), durum okuma anında (bitti, bitiyor, yalnız güvenlik desteği, destekte, kataloğa eşlenmedi), risk hizmet zinciriyle en kritik hizmete bağlanır, CI listesinde ayrıntıya iniş, CI ayrıntısında satır; kalite kuralı lifecycle_risk sahibine öncelikli görev açar, yükseltme ya da ek sözleşme bulguyu kapatır. Lisans: yalnız kullanım tarafı (ürün ve sürüm başına kurulu CI); hak tarafı SAM verisi kaynak rolü olarak gelince (itiraz: veri yok). 01.12.2026 Z1.4b (ADR-0069, göç 0067): hizmet ve birim bazında maliyet — ServiceNow cost ve cost_cc kök alanları (yönetişim alanı, keşif ezemez; ServiceNow ilk yüklemesi, elle düzenleme ya da toplu güncelleme), genel toplu güncelleme (sys_id sütunlu CSV; önizleme önce → sonra, satır başına yetki ve doğrulama, onayda elle düzenleme isteği, uzlaştırmadan geçer), eşit paylı dağıtım (hizmetten aşağı, başka hizmette durulur; dağıtılmayan ve başka para birimindeki maliyet ayrı), birim ve maliyet merkezi toplamları, kapsama oranı ve maliyeti eksik CI'ların dosyası; para birimi, maliyetin anlamı ve beklenen sınıflar panelden (onuncu politika). Sınır: eşit pay (ağırlık yok), kur çevrimi yok, veri sentetik (U10).
- [x] **F3-08** "Ya şöyle olursa?" simülasyonu: planlanan kesinti veya felaket senaryosunda etkilenen hizmet ve kullanıcılar, yedeği olmayan hizmetler (ilişki grafiği ve zaman içinde sorgu üzerine)
  - Not: 01.12.2026 (ADR-0066, Z1.2): Senaryo sekmesi: bir veya birkaç CI ve/veya bir konumdaki bütün CI'lar düşerse kesilen ve kapasite kaybıyla çalışan hizmetler (iş kritikliği, üretim, sahip, destek grubu), yedekli grupların durumu, hizmete bağsız CI sayısı, tek cümle özet. Yedekli grup metadata/redundancy.yaml (işletim sistemi ve sanallaştırma kümesi; en az çalışan üye): üye kaldıkça grup kesilmez. Hizmet panelinde tek hata noktaları; yedeklilik modellenmemişse "bilgi yok" denir. Sonuç bütün graftan, görülemeyen CI ve hizmet yalnız sayıyla. İtirazla yapılmayanlar: kullanıcı sayısı tahmini (CMDB'de yok; sahip ve destek grubu gösterilir), geçmiş bir anda senaryo (ihtiyaç doğrulanınca), kayıtlı senaryo. Kalan: kurumun küme verisiyle canlı kabul (U10). 01.12.2026 Z1.2b (proje sahibinin değerlendirmesiyle güçlendirildi): varsayım ve yöntem açıklaması, her hizmet için gerekçe zinciri ve kısa cümle ("neden"), sonucun güvenilirliği nedenleriyle (hizmete bağlı olmayan CI oranı, bayat veri, girilmemiş kritiklik, modellenmemiş yedeklilik), "Ne yapmalı?" önerileri, etkilenen ve bağsız CI dökümü, tek hata noktasına giden yol, Temizle düğmesi.
- [ ] **F3-09** Operasyon yardımcısı (yapay zekâ ajanı, MCP): etki sorusu, değişiklik planı taslağı, eşleştirme önerisi; öneri–onay, model ve gerekçe kaydı — _Planlandı_
- [x] **F3-10** Kurum politikalarının panelden yönetimi: değişiklik dondurma takvimi (ekle, düzenle, kaldır), risk eşikleri ve risk düzeyine göre onay kuralları (kim onaylar; ServiceNow'daki onay durumuyla karşılaştırma); ardından metadata'daki öteki politika dosyaları (öncelik, maruziyet, güven, sahiplik onayı, saklama, uyarı). Değişiklik seti akışıyla (taslak → onay → yayın, hazırlayan onaylayamaz), etki provası ve denetim izi
  - Not: 01.12.2026: proje sahibinin isteğiyle eklendi (Z1.1 sonrası): takvim, eşik ve onaylar dosyada değil panelden yönetilmeli. Değişikliğin kendisini Evren'de onaylamak (ServiceNow yerine) Change pilotunda ve etkileşimli onayda (F4-03, F4-08). 01.12.2026 Z1.3 (ADR-0067, göç 0064): değişiklik politikası panelden — Yönetim → Politikalar: dondurma takvimi (ekle, düzenle, kaldır), risk düzeyine göre onay kuralları (onay gerekli mi, onaylayan ServiceNow grupları, önceden onaylı türler), risk eşikleri; değişiklik setinde set_policy işlemi, etki provası (yaklaşan değişikliklerin düzeyi ve onay durumu), dört göz, geri alma; yayınlanan politika hemen yürürlükte (dosya yine PR ile). Politika yöneticisi rolü (şema izinlerinden ayrı). ServiceNow onayıyla karşılaştırma: onay gerekirken onaysız planlanan değişiklik "onay eksik". 01.12.2026 Z1.3b (ADR-0067 7. bölüm, göç 0065): öteki yedi politika da panelden — görev önceliği, maruziyet, öznitelik güveni, yedeklilik, sahiplik onayı, saklama, platform uyarıları. Düzenleme penceresi politikanın form tanımından (tür, sınır, seçenek); yapısal alanlar dosyada. API, görev çalışanı (tur başında) ve uzlaştırıcı (istek turunda) yürürlükteki politikayı aynı katmanla (policy_layer, meta.policy_in_force) okur; saklama süresi veritabanına yalnız onaylı setten uygulanır (meta.apply_published_retention, sınırlar yeniden denetlenir). Etki provası politika başına: önce → sonra ve etkilenen görev/CI/uyarı sayısı; saklama kısaltması her zaman yüksek etki. Politikalar sayfası genel bakış kartlarıyla. Kalan: kimin onayladığının denetimi ServiceNow onaylayan tablolarının alan adları kurum örneğinden doğrulanınca (U10); yapısal alanlar (sınıf eşlemesi, kapsam, hukuki dayanak) PR ile.

**Çıkış kriterleri**

- [ ] CI seçici için kullanıcı kabul testi imzalandı
- [ ] İnsan onayı olmadan yapay zekâ kaynaklı hiçbir yazma yok (denetim izinden doğrulanır)
- [ ] Öneri kabul oranı ve hata oranı ölçülüyor

**Riskler**

- Model seçimi ve veri yerleşimi kararı
- SN tarafında MID Server kapasitesi

## F4 · Task tarafına hazırlık

_Ay 12+ · 2028 (öneri)_ · 0/11 adım

Aynı kimlik motoruyla olay–CI bağlama. ServiceNow task desenine uygun veri modeli ve Incident/Change pilotunun tasarımı.

- [ ] **F4-01** Olay → CI bağlama (event management) için kimlik motorunun kullanımı — _Planlandı_
- [ ] **F4-02** Task veri modeli tasarımı (ServiceNow task deseni) — _Planlandı_
- [ ] **F4-03** Incident/Change pilot kapsamı ve ServiceNow lisans çıkış planı — _Planlandı_
- [ ] **F4-04** Süreç uygulaması olaylarının ortak denetim izine bağlanması (olay, değişiklik, talep: aynı görünüm, mühür, SIEM akışı; ADR-0039) — _Planlandı_
- [ ] **F4-05** ESM süreç kataloğu ve ISO/IEC 20000-1 süreç eşlemesi (hangi süreç hangi kayıt ve kanıtı üretir) — _Planlandı_
- [ ] **F4-06** Metadata ile süreç uygulaması kurma (ESM omurgası): kayıt türü, form, onay akışı ve iş süresi hedefi kod yazmadan, değişiklik setiyle (taslak → onay → yayın); İK, idari işler, hukuk gibi birimler aynı platformda — _Planlandı_
- [ ] **F4-07** Topolojiye dayalı alarm korelasyonu ve hizmet sağlığı: alarm → CI → bağımlı hizmet, aynı kök nedenli alarmlar tek olayda, kurum içi hizmet durumu sayfası — _Planlandı_
- [ ] **F4-08** Teams ve e-postadan etkileşimli onay: görev kararı ve değişiklik onayı karttan, kimlik doğrulamalı ve denetim izli — _Planlandı_
- [ ] **F4-09** Kapalı döngü self servis: talep → onay → otomasyon → keşif doğrular → CI kendiliğinden bağlanır — _Planlandı_
- [ ] **F4-10** Deneyim göstergeleri (XLA): iş süresi hedeflerinin yanında izleme ve olay verisinden çalışan deneyimi — _Planlandı_
- [ ] **F4-11** Otomasyon kataloğu ve talep karşılama: Atomic (UC4) iş akışlarının envanteri (hangi talep türü, girdiler, etkilediği CI sınıfları, sahibi, son çalışma) ve ESM hizmet kataloğundan insan onaylı tetiklenmesi; iş akışlarının bilgi birikimi korunur, yürütme Atomic'te kalır; tamamlanan iş CMDB'ye her zamanki yoldan (hazırlama kaynağı → uzlaştırıcı) yansır — _Planlandı_
  - Not: 28.11.2026 proje sahibinin isteği: Atomic scriptleri önemli bir bilgi birikimidir, atılmamalı. Evren'den otomasyon tetiklemek yeni bir eylem kanalıdır; ayrı karar kaydı (ADR) ve insan onayı gerekir (kural 2 ve 10 korunur).

**Çıkış kriterleri**

- [ ] Pilot kapsamı ve başarı ölçütleri yönetim tarafından onaylandı

**Riskler**

- Task tarafının iş akışı karmaşıklığı (SLA, onay, bildirim)

## İlkeler

- Önce gölge mod: ServiceNow'a yazmadan önce ölç, karşılaştır, kanıtla.
- Kurallar ürüne değil kaynak rolüne bağlıdır: keşif ürünü değişirse yalnızca bağlayıcı, eşleme ve kaynak kaydı değişir (ADR-0009).
- Golden record'a tek yazan uzlaştırıcıdır; elle düzenleme de kurallardan geçer.
- Her faz bir çıkış kriteriyle kapanır; kriter karşılanmadan sonraki faza geçilmez.
- Güvenlik kapıları her değişiklikte çalışır; yüksek/kritik bulgu ile yayın yapılmaz.
