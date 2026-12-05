# CLAUDE.md — Evren CMDB

Bu dosya Claude Code için proje yönergesidir. Her oturumun başında bunu ve `DURUM.md`'yi oku.

## Proje

Evren, kurum içi ve on-prem çalışan bir CMDB platformudur. Amaç ServiceNow'dan kademeli çıkıştır: önce CMDB, sonra task tarafı.

- Kaynaklar: vCenter, BMC Helix Discovery, NNMi, Zabbix, Defender ve ServiceNow (ilk yükleme ve Change kayıtları). Kaynaklar değişebilir ve bunlarla sınırlı değildir: kurallar ürüne değil **kaynak rolüne** bağlıdır (ADR-0009).
- Ara katmanda kaynak verisi anlamlandırılır, kimliği çözülür ve uzlaştırılır.
- Veri deseni ServiceNow CMDB ile aynıdır: `cmdb_ci` soyağacı, `sys_id`, `cmdb_rel_ci`, IRE semantiği.
- Geçiş döneminde Evren ana kaynaktır, ServiceNow CMDB replikadır.

Mimarinin tamamı uygulamanın içindedir: **Mimari Harita** sayfası. İş planı da aynı şekilde: **Yol Haritası** sayfası. İkisinin tek kaynağı:

- `apps/web/content/architecture.yaml` → `python tools/build_architecture.py`
- `apps/web/content/roadmap.json` → `python tools/build_plan.py` (docs/PROJE-PLANI.md) ve `python tools/build_big_picture.py`
- `apps/web/content/components.json` → büyük resimdeki her kutunun tek cümlelik görevi (`purpose`), teknolojisi (`tech`), tamamlanma yüzdesi, var olanı, eksiği ve plan bağı (`python tools/build_big_picture.py`; çizim A3 yatay, 420 × 297 mm). %100'ün altındaki her bileşen bir plan maddesine bağlıdır; bağlı değilse test kırmızıdır.

## Çalışma biçimi (proje sahibinin beklentisi)

- İstenen işi yürüt; yalnızca plan veya öneri sunma. Yetki ve erişim kapsamındaki adımları tamamla.
- Verilmiş onayları dikkate al; aynı işlem için tekrar onay isteme.
- Gerçek bir engelde üç şeyi açıkça yaz: neyin eksik olduğu, etkisi ve uygulanabilir alternatifler.
- Uzun işlerde kısa ve anlamlı ilerleme bilgisi ver.
- **Her büyük adımdan önce** büyük resmin yaklaşık yüzde kaçının tamamlandığını (`roadmap.json`'dan; faz bazında da) ve sıradaki adımın ne olduğunu kısaca söyle, sonra çalışmaya başla.
- **Her oturumun sonunda** `DURUM.md`'yi güncelle (kararlar, yapılanlar, bilinen eksikler, sıradaki adımlar). `roadmap.json` durumlarını ve `components.json` yüzdelerini eşitle, `updated_at` alanlarını güncelle. Kesinti sonrası kaldığın yerden buradan devam edilir.
- **Kapsam süzgeci:** proje sahibinin her talebini ve kendi önerini plana koymadan önce ADR-0095'teki üç soruyla süz: Tekil ve güvenilir CMDB'ye ya da tüketicilere veri sağlamaya hizmet ediyor mu? Hangi uygulamanın işi? Evren'in değilse Evren ne sağlamalı? Sonucu ve eleştiriyi açıkça yaz; kapsam dışını gerekçesiyle reddet.
- **Önce temel:** CMDB (ServiceNow uyumlu ve daha iyisi veri modeli), yanında akıl katmanı ve kaynak verisinin akacağı ortam. Bunlar oturmadan çevre işlere (ör. CMDB sağlık panosu) girme; büyük resimde boşluk görürsen plana ekle.
- Kalite yalnızca kodla ölçülmez: kullanım kolaylığı, görsel kalite, içerik, mantık bütünlüğü, testler ve tamamlanmış ürün davranışı birlikte değerlendirilir.

## Dil

- Arayüz metinleri, dokümanlar, hata mesajları ve commit açıklamaları **Türkçe**.
- Kod tanımlayıcıları İngilizce.
- ServiceNow tablo ve alan adları değiştirilmeden kullanılır: `cmdb_ci`, `sys_id`, `sys_class_name`. SN'deki yazım hataları da korunur, örneğin `busines_criticality`.
- Türkçe büyük/küçük harf dönüşümünde `toLocaleLowerCase('tr')` kullan. Python'da kimlik anahtarları için `evren_core.normalize.ascii_fold`.

## Değişmez mimari kurallar

1. **Golden record'a tek yazan uzlaştırıcıdır.** API ve arayüzdeki elle düzenlemeler `Manual` kaynak kaydı olarak yazılır ve uzlaştırmadan geçer. Veritabanı rolleri bunu zorlar (`db/migrations/0003_security.sql`).
2. **Bağlayıcılar** yalnızca veri çeker ve eşleme dosyasıyla `IngestRecord` üretir. CMDB'ye yazmaz, eşleştirme yapmaz, CI silmez.
3. **Birleştirme geri alınabilir.** Kaynak → CI bağı `ingest.identity_link` tablosundadır. CI fiziksel olarak silinmez; yaşam döngüsü durumuyla emekliye ayrılır.
4. **Devre kesici** `OK` değilse eskime, emekliye ayırma ve ilişki silme gibi yıkıcı işlemler yapılmaz.
5. **Keşif araçları yönetişim alanlarını ezemez:** sahiplik, destek grubu, yaşam döngüsü. Bu `metadata/reconciliation_rules.yaml` ile tanımlıdır.
6. **Şema değişikliği metadata ile yapılır.** Yeni sınıf veya alan `metadata/*.yaml`'a eklenir ve `tools/load_metadata.py` ile yüklenir. Sınıf alanı için DDL yazılmaz. Üretimde değişiklik setiyle yayınlanır: taslak → onay → yayın; hazırlayan onaylayamaz.
7. **Ad tek başına kimlik değildir.** Kural eşleşse bile seri, UUID, işletim sistemi, sınıf veya FQDN çelişkisi varsa kayıt eşleştirme kuyruğuna gider.
8. **Kurallar ürüne değil kaynak rolüne yazılır.** `reconciliation_rules.yaml` ürün adı (BMC, vCenter) içermez; doğrulayıcı reddeder. Yeni ürün aynı rolde yeni veri kaynağıdır: önce `shadow`, sonra `active`; eskisi `retiring` → `retired` (ADR-0009).
9. **MCP.** Kurumun kendi MCP uygulaması Evren'e Evren MCP sunucusu ve REST sözleşmesiyle bağlanır (`docs/09-mcp-sozlesmesi.md`). ServiceNow'un yerleşik MCP'si kullanılmaz. MCP veri replikasyonu için kullanılmaz; replikasyon REST ve IRE API ile yapılır.
10. **Yapay zekâ önerir, insan karar verir.** Yapay zekâ çıktısı doğrudan golden record'a yazılmaz. Her öneri model, girdi ve gerekçesiyle kaydedilir (ISO/IEC 42001).
11. **ServiceNow'da business rule, ACL veya task alanı değişikliği gerektiren bir çözüm önerme.** Replika deseni bunun için var (`docs/05-servicenow-gecisi.md`).
12. **Evren yalnız CMDB'nin görevini üstlenir; başka uygulamanın rolünü almaz.** Görevi: konfigürasyon ve varlık bilgisinin tek doğru kaynağı ve akıl katmanı. ITSM süreçleri (kayıt, onay, iş süresi, değişiklik riski) ITSM'in, kontrol değerlendirme ve istisna GRC'nin işidir; Evren onlara veri, olay ve API sağlar. Devredilecekler dondurulur, alan uygulama canlıya geçince kaldırılır. Tek arayüz kabuğu platformun işidir (ADR-0095).
13. **Ana veri Evren'de oluşturulmaz ve değiştirilmez.** Kişi, grup ve üyelik Entra'dan; şirket bugün ServiceNow'dan, ileride CRM'den; departman ve maliyet merkezi kurumun yetkili sisteminden gelir. **Tek istisna konumdur:** proje sahibinin kararıyla konumun yetkili kaynağı Evren'dir (tekil ad, geçmiş, onay; öteki uygulamalar Evren'den okur). Evren'de kalanlar veri yaratmaz: Evren'in kendi rol atamaları, kaynaktaki mükerrerin kanonik kayda eşlenmesi, test ortamında bildirilmiş dosya kaynağı. Uygulaması izlek M1 (ADR-0095 ve eki).

## Güvenlik kuralları (kurumsal standart)

- Repoya, loglara, test verisine ve hata mesajlarına **sır yazma**. Kimlik bilgileri dosya yolundan veya kurum sır kasasından okunur.
- SQL her zaman parametrelidir. Kullanıcıdan gelen alan adları yalnızca metadata sözlüğünden çözülür (`metadata_field_resolver`).
- Arayüzde `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `eval`, satır içi `<script>`/`style=` kullanılmaz. CSP `script-src 'self'`; dış kaynak (CDN, yazı tipi) yüklenmez. Testler bunu denetler.
- Yeni bağımlılık eklemeden önce gerekçeyi yaz ve ADR aç. Bağımlılıklar hash ile kilitlenir (`pip --require-hashes`). GitHub eylemleri commit SHA ile sabitlenir.
- Yeni tablo veya servis eklerken `0003_security.sql` rollerini ve yetki testlerini (`tests/test_postgres.py`) güncelle.
- Kısıtlı veri (Defender maruziyet ve zafiyet) yalnızca `cmdb.ci_security_posture` tablosunda tutulur.
- Hedef: OWASP ASVS Seviye 2. Tehdit modeli `docs/06-guvenlik.md`; yeni bir dış arayüz eklerken güncelle.

## Komutlar

```bash
# Birim testleri (çekirdek kütüphane)
cd packages/evren-core && python -m pytest

# PostgreSQL entegrasyon testleri (migrasyonlar + tohum uygulanmış boş veritabanı gerekir)
for f in db/migrations/*.sql; do psql -v ON_ERROR_STOP=1 -f "$f"; done
python tools/load_metadata.py --sql build/seed.sql && psql -v ON_ERROR_STOP=1 -f build/seed.sql
cd packages/evren-core && EVREN_TEST_PG=1 python -m pytest

# Tüm yığın konteynerde (PostgreSQL, Kafka, OpenSearch, api, gateway, worker, ingest, indexer, governance, sn-sync; connector-runner profili) — ADR-0016…0021, ADR-0035, ADR-0042
python tools/dev_stack.py up --demo && python tools/dev_stack.py smoke
python tools/migrate.py --status            # izlenen göçler (EVREN_DATABASE_URL_FILE veya libpq ortamı)
python tools/connector_credential.py issue --name zabbix-dc1 --data-source Zabbix --by <kişi>   # bağlayıcı belirteci (ADR-0017)
python tools/connector_run.py --connector zabbix --simulate connectors/zabbix/samples --dry-run   # bağlayıcı çalıştırıcı (ADR-0020); --customer "<müşteri>" kapsam (ADR-0102); --no-observe kaynak gözlemi yok (ADR-0106)
python tools/connector_archive.py list      # ham yük arşivi; yeniden işleme: connector_run.py --from-archive <çalışma> (ADR-0024)
EVREN_TEST_PG=1 python -m pytest services/connector-runner/tests   # çalıştırıcı servisi: istekler, zamanlama (ADR-0021)
EVREN_TEST_PG=1 python -m pytest services/ingest-gateway/tests services/indexer/tests   # alım geçidi, dizinleyici
EVREN_TEST_PG=1 python -m pytest services/governance/tests   # görev çalışanı: ServiceNow ve GRC simülatörleriyle, maruziyet görevleri (ADR-0035, ADR-0061, ADR-0062)
EVREN_TEST_PG=1 python -m pytest services/sn-sync/tests      # ServiceNow replikası: IRE simülatörüyle (ADR-0042)
EVREN_TEST_OPENSEARCH_URL=http://127.0.0.1:59200 python -m pytest packages/evren-core/tests/test_search_os.py   # arama alakası
python tools/load_test.py --servers 40000 --network 100000 --workers 4 --report build/load-test.json   # ölçek ve yük testi (boş veritabanı; docs/12, ADR-0048)
python tools/load_test.py --servers 10000 --network 0 --dependents 8 --workers 4 --skip-api --skip-governance   # bağımlı CI hacmi (F1-23)
python tools/backup.py base | verify | drill --run-as postgres | restore <kimlik> --target <dizin> [--time <an>]   # yedek ve tatbikat (ADR-0057; docs/12)
EVREN_TEST_PG=1 python -m pytest packages/evren-core/tests/test_backup_pg.py   # gerçek geçici kümede yedek → tatbikat (initdb, pg_basebackup gerekir)
python tools/backup.py history-archive --purge | history-verify | history-prune --dry-run   # süresi dolan geçmiş (ADR-0058)
python tools/local_account.py bootstrap --username evren.yonetici --name "Kurulum Yöneticisi"   # yerel giriş: ilk yönetici (ADR-0083)
python tools/testenv_reference.py --in <csv klasörü> --apply   # test ortamı referans verisi (CSV; üretimde reddedilir; F1-44)
sh deploy/server/deploy.sh                  # test sunucusu (yalnız sunucuda; iş akışı deploy-test.yml çalıştırır; docs/15)
python tools/preflight.py --check-template  # üretim yapılandırma şablonları ayar kataloğuyla aynı mı (--template, --compose-env, --layout; ADR-0093)
sh deploy/production/preflight.sh           # kurum ortamı: üretim ön denetimi (servis başına; docs/17)
python tools/smoke_check.py --url https://<ad> --database   # kurulum sonrası salt okunur duman testi (evren smoke)
python tools/share_consumers.py plan|apply --file <istenen durum> [--by <kişi>]   # FDW paylaşım tüketicileri (share_v1; list, hint, refresh-support; ADR-0108, docs/19)
EVREN_TEST_PG=1 python -m pytest packages/evren-core/tests/test_share_pg.py   # paylaşım şeması, gerçek postgres_fdw ile

# Metadata doğrula / tohum SQL üret
python tools/load_metadata.py --check

# Mimari harita (YAML → SVG + JSON), büyük resim, proje planı, arayüz demo verisi
python tools/build_architecture.py
python tools/build_big_picture.py
python tools/build_plan.py          # roadmap.json → docs/PROJE-PLANI.md
python tools/build_demo.py          # evren-core hattından sentetik demo.json
python tools/build_model.py         # metadata'dan Veri Modeli sayfasının demo verisi (model.json)
python tools/build_guide.py         # kullanım kılavuzu: docs/kilavuz → apps/web/content/guide.json (--check: sözcük sınırı, bağlantılar; ADR-0033)
python tools/export_schemas.py

# Arayüz (yerel, 127.0.0.1) ve tarayıcı duman testi
python tools/dev_server.py --port 8088
python -m evren_reconciler.worker            # uzlaştırıcı çalışanı (PYTHONPATH: packages/evren-core/src:services/reconciler)
python -m pytest apps/web/tests          # Playwright + Chromium

# ServiceNow sözlüğünü salt okunur dışa aktar ve karşılaştır
python tools/sn_metadata_export.py --out metadata/imported
```

## Tamamlanma tanımı

Bir iş ancak şu koşullar sağlanınca "tamamlandı" sayılır:

1. Birim, PostgreSQL ve tarayıcı testleri yeşil. Yeni davranışın testi var; olumsuz senaryolar da test ediliyor.
2. Güvenlik iş akışı yeşil: gitleaks, bandit, pip-audit, Trivy. Yüksek veya kritik bulgu yok.
3. Arayüz Türkçe, klavyeyle kullanılabilir (odak, Enter/Esc, `aria-*`) ve mobilde yatay taşma yok.
4. Mimari etkilendiyse `architecture.yaml` güncellendi ve yeniden üretildi.
5. `roadmap.json` ve `DURUM.md` güncel.
6. Kalıcı bir karar alındıysa `docs/adr/` altına ADR yazıldı.
7. Bilinen sınırlar dürüstçe yazıldı. Sentetik veriyle yapılan testler canlı entegrasyon kabulü sayılmaz.

## Dosya haritası

```
apps/web/                 Arayüz (derlemesiz ES modülleri), içerik: architecture.yaml, roadmap.json
packages/evren-core/      Saf alan mantığı + testler
  normalize.py            hostname/seri/MAC/UUID/IP normalizasyonu
  master_key.py           ana verinin tek ad anahtarı (M1.2, ADR-0099): açık harf eşlemesi (Türkçe, aksanlı, A–Z; yerel
                          ayardan bağımsız), şirkette tür ekleri; veritabanındaki meta.name_key ile aynı sonuç (testli)
  identity/               IRE kuralları, olasılıksal skor, çözümleyici; dependent.py bağımlı CI yerel anahtarı (ADR-0029;
                          sınıf başına kapsam class_scoped, ADR-0050); müşteri kapsamı (scope_relation: ad/FQDN/IP müşteri
                          içinde, seri/UUID/MAC küresel, farklı müşteri → kuyruk; SourceRecord.customer_scope,
                          CandidateProfile.customer; T1.3, ADR-0102)
  reconcile.py            öznitelik uzlaştırma (öncelik, veri tazeleme)
  circuit_breaker.py      kaynak sağlığı ve karantina
  encoded_query.py        ServiceNow sysparm_query → güvenli SQL; Evren eki INSUBNET/NOTINSUBNET (ağ bloğu, ADR-0084)
  normalization.py        normalleştirme (C1.4, ADR-0085): işletim sistemi kataloğu (metadata/normalization.yaml; kurum politikası,
                          panelden): okuma anında üç kademeli eşleme (adda sürüm, sürüm alanı, yalnız aile), sürüm türü,
                          ad–sürüm çelişkisi, Python ve SQL aynı anlam, sekme özeti (API ve demo ortak); üretici takma adları
                          ve şirket adı anahtarı (uzlaştırıcı metni core_company kaydına çözer; çözülemeyen gerekçeyle düşer)
  cmdb_overview.py        CMDB karşılama sayfasının sınıf aileleri (sunucular, sanal makineler, ağ…; ilk eşleşen aile);
                          API (/api/v1/cmdb/overview) ve demo üreticisi aynı hesabı kullanır (C1.3b, F1-40)
  envelope.py             alım zarfı (CloudEvents) → schemas/; kimlik olmayan bağlam ayrı alanda (context, ADR-0052)
  messaging.py            olay omurgası sözleşmesi: konular, anahtarlar, olay biçimi, Kafka ayarları (ADR-0017)
  kafka_client.py         Kafka G/Ç adaptörü (çekirdekte Kafka'ya dokunan tek modül)
  credentials.py          bağlayıcı belirteçleri (yalnızca SHA-256 özeti saklanır)
  passwords.py            yerel hesap parolaları: scrypt özeti (standart kütüphane), ASVS kuralı, geçici parola, sabit maliyetli
                          sahte doğrulama (ADR-0083)
  local_accounts.py       yerel giriş hesapları (iam.local_account): açma/sıfırlama, kapatma, parola değişimi, oturum sürümü;
                          API ve kurulum komutu (tools/local_account.py) ortak (ADR-0083)
  search.py               CI arama dizini: eşleme, belge, sorgu (ADR-0018); koşullu okumanın dizine inmesi için yönetişim
                          başvuruları belgede yalnız süzgeç alanı (FILTER_FIELDS, FILTERABLE; T1.5, ADR-0102)
  opensearch_client.py    OpenSearch G/Ç adaptörü (standart kütüphane; çekirdekte OpenSearch'e dokunan tek modül)
  connectors/             bağlayıcı sözleşmesi, YAML alan eşleme motoru; örnek tanımı doğrulaması (instances; çalıştırıcı ve
                          entegrasyon sihirbazı ortak, ADR-0038; müşteri kapsamı customer: yalnız CI kaydı veren kaynakta,
                          kayıt bağlamında context.customer_scope, ADR-0102); çalıştırıcı (http, gateway, runtime), şifreli
                          ham yük arşivi (archive, ADR-0024; panelden yeniden işleme C1.9c) ve kaynak istemcileri sources/
                          (ADR-0020; sırlar yalnızca dosyadan; vCenter veri merkezi, küme, datastore ağacı C1.9a; NNMi
                          getIPAddresses → adaptörün adresi C1.9e; ADR-0091; Entra ID dizini entra.py: Graph kişi, güvenlik
                          grubu, üyelik, salt okunur, ADR-0101)
  metadata.py             sözlük yükleme/doğrulama, tohum SQL, sn.* görünümler; seçim değerinin sırası, kullanımdan kaldırılması ve
                          eşlenen eski yazımları (choice_aliases; ADR-0090)
  relations.py            izinli ilişki kuralları (kalıtım, ters yön tespiti; ADR-0019); uygulama kipi off/warn/enforce
                          (ENFORCEMENT_TR/HELP; elle ilişki, kalite bulgusu ve uzlaştırıcı okur; panelden
                          set_relation_enforcement, ADR-0109)
  reference.py            ServiceNow referans ve değişiklik tabloları: izinli sütunlar, değer denetimi, değişiklik
                          sözlüğü (ADR-0022, ADR-0025); ServiceNow dışı onaylı değişiklik kanıtı (EVIDENCE_TABLES:
                          self-service talebi, otomasyon işi; ADR-0053); grup üyeliği sys_user_grmember (MEMBERSHIP_TABLES;
                          bekletilir, tam listede görülmeyince kalkar; rol vermez, C1.9d, ADR-0091); yetkili kaynağı Evren
                          olan tek tablo OWNED_BY_EVREN = konum (kural 13'ün istisnası, M1.1, ADR-0098); kurum dizininin
                          kayıtları DIRECTORY_TABLES (kişi, güvenlik grubu, üyelik; coerce_directory, directory_sys_id; M1.4,
                          ADR-0101); kişinin şirketi sys_user.company
  change_control.py       yetkisiz değişiklik: kural dosyası (metadata/change_control.yaml), onaylı pencere,
                          değerlendirme (ADR-0025)
  change_risk.py          değişiklik zekâsı: gerekçeli risk düzeyi (metadata/change_risk.yaml; en kritik hizmet, tür,
                          çakışma, geçmiş, dondurma, bayat CI), çakışma, planlanan ↔ gözlenen, "ne değişti?" (ADR-0065);
                          onay kuralları ve ServiceNow onayıyla karşılaştırma ("onay eksik", ADR-0067)
  policy_edit.py          kurum politikalarının değişiklik setiyle düzenlenmesi: set_policy işlemi, düzenlenebilen politika
                          kataloğu (POLICIES: 17 politika, panel form tanımı), bölüm doğrulaması, tersi, Türkçe açıklama ve
                          bölüm özeti/farkı (ADR-0067)
  policy_layer.py         yürürlükteki politika: dağıtılmış metadata + yayınlanmış ama dağıtılmamış politika setleri
                          (meta.policy_in_force); API, görev çalışanı ve uzlaştırıcı aynı katmanı kullanır (Z1.3b, ADR-0067)
  lifecycle.py            yaşam sonu: ürün kataloğu (metadata/lifecycle.yaml; kurum politikası, panelden), düzenli ifadesiz
                          eşleme (Python ve SQL aynı anlam), destek durumu (okuma anında); kalite kuralı lifecycle_risk (ADR-0068)
                          Table API'nin hesaplanan yaşam sonu sütunları (evren_os_end_of_support, evren_end_of_support;
                          SUPPORT_END_FIELDS, support_end_sql; GRC'nin yaşam sonu kuralları için, C1.7, ADR-0088)
  cost.py                 maliyet: politika (metadata/cost.yaml; para birimi, anlamı, beklenen sınıflar; panelden), hizmetten
                          aşağı zincir SQL'i (başka hizmette durur), eşit paylı dağıtım, kapsama (okuma anında; ADR-0069)
  licensing.py            lisans yönetimi: katalog (metadata/licensing.yaml; kurum politikası, panelden; ürünün CMDB'de
                          tanınması düzenli ifadesiz, ölçüt), kullanım ölçütleri (kurulum, çekirdek, host, host çekirdeği;
                          okuma anında), dürüst uyum (aşım kesin, eksik veride sonuçsuz); hak kaydı sam.alm_license (ADR-0071);
                          GRC köprüsü: tedarikçi/sözleşme kodunun GRC kaydıyla tutarlılığı (grc_notes), görev ayarları (Z1.6b)
                          hakkın cihaza atanması (sam.alm_entitlement_asset): atama durumu (atamasız kullanan, kullanmayan
                          atama, hakkı aşan), CI listesine iniş SQL'i (C1.5b, ADR-0086)
  ai_governance.py        yapay zekâ yönetişimi: kullanım kataloğu (USES; kodda), politika (metadata/ai_governance.yaml:
                          kullanım durumu, onaylı modeller, etki değerlendirmesi; panelden), kapı (gate: açık kullanım,
                          geçerli değerlendirme, kalan risk, onaylı model, veri hassasiyeti), ISO/IEC 42001 Annex A eşlemesi
                          (Evren'in kendi özeti; ADR-0070); GRC'deki yapay zekâ sistemi kaydı (G1, ADR-0107): kullanım
                          uses.<kullanım>.grc_system ile bağlanır, kapı kaydın risk sınıfına, yaşam döngüsüne, gözden geçirme
                          tarihine ve insan gözetimine bakar (with_grc: gov.grc_ai_system yansıması; yoksa ya da yedi günden
                          eskiyse yerel değerlendirme, karar kaynağı source)
  attestation.py          sahiplik onayı: politika (metadata/attestation.yaml), durum türetme, kapsam SQL'i (ADR-0027)
  staleness.py            eskime: kural seçimi (staleness), gözlemci kaynaklarla karar, emeklilik değerleri (ADR-0028)
  governance.py           emekliliğin tek tanımı (not_retired_sql: Retired ya da End of Life; her hesap bunu kullanır, ADR-0092);
                          yönetişim görevleri: sorumlu seçimi, kanal ayarı, ServiceNow görev kanalı (yalnızca standart
                          alanlar) ve simülatörü (ADR-0035); kampanya kapsamı ve sonraki çalışma (ADR-0036); kanal devri:
                          yaşam döngüsü geçişleri, devir adımı, hazırlık ölçümü, taşıma kapanışı (ADR-0060)
  quality.py              kalite ve uyum kuralları: tür kataloğu, şablonlar, kural → güvenli SQL planı, ilişki denetimi (ADR-0037);
                          kapsam politikası (coverage_gap: zorunlu roller, tazelik, çalışıyor kanıtı); kanıtlı kapanış (closure_evidence, coverage_recovered; ADR-0046);
                          talep ile keşif karşılaştırması (provisioning_gap: hazırlandı ama görülmüyor, talebi yok, boyut sapması,
                          talebi kalmayan kurulum bekliyor; ADR-0053); ağ ile kullanım amacı (network_mismatch: CI'ın ağı VLAN
                          üyeliği ya da IP'yi içeren en dar alt ağ) ve süresi dolan sertifika (certificate_expiry; sahipsizse
                          görev kullananın sorumlusuna, steward; C1.5, ADR-0086); müşteri kapsamı ile şirket çelişkisi
                          (customer_scope_conflict: farklı, çözülmeyen, iki müşteri; dar görünümden, T1.2, ADR-0102)
  coverage_file.py        kapsam dosyası: rol × kaynak × son görülme, tek cümle özet (P1.5, ADR-0046)
  priority.py             görev önceliği: taşıdığı hizmetin kritikliği × kural önemi (metadata/priority.yaml), hizmet zinciri
                          SQL'i (P1.4, ADR-0046)
  controls.py             CMDB tabanlı kontroller: hazır kontroller (CMDB-01…07; CMDB-07 maruziyet, yalnız sayı; LIS-01 lisans uyumu, ADR-0071; YZ-01 etki
                          değerlendirmesi, YZ-02 karara bağlanmayan öneri, içeriksiz görünümlerden; ADR-0070), kalite kuralı ve
                          kampanya sonucu tek biçimde (örnek, istisna, kısmi veride inconclusive); API sayfası ve GRC gönderimi aynı
                          hesap (ADR-0061, ADR-0062); GRC'ye bağlı kalite kuralında kodsuz istisna sapma, verilen istisnalar
                          GRC koduyla kanıtta (exceptions_granted; C1.7, ADR-0088)
  exposure.py             maruziyet: duruştan kademe (SQL görünümüyle aynı hesap), politika (metadata/exposure.yaml; görev metninde
                          ürün adı ve kısıtlı bilgi ipucu reddedilir), öncelik gerekçesinin arındırılması (ADR-0062)
  grc.py                  GRC Platformu teslimi: kanıt dosyası ve sonuç gövdesi, işlem anahtarı, yanıt sınıflandırma, istemci
                          (makine anahtarı dosyadan, her istekte) ve GRC simülatörü (ADR-0061); politika istisnalarının okunması
                          (GRC bugün makine anahtarına açmıyor: 403; C1.7, ADR-0088); yapay zekâ sistemleri envanteri
                          ai_systems (G1, ADR-0107; bugün 403)
  health.py               CMDB sağlık puanlaması (boyut ve genel puan; ölçümü görev çalışanı yapar); ortak ölçüm SQL'leri:
                          mükerrer adayı, kopuk referans, geçersiz sahiplik onayı (pano ve CI listesi aynı; ADR-0055)
  audit.py                denetim izi: olay kataloğu (Türkçe ad, kategori), mühür biçimi, özet ve zincir, dönemler,
                          doğrulama, CSV hücre koruması (ADR-0039; mühürleyen görev çalışanı, doğrulayan API ile ortak);
                          dört akış: security, ci, task, itsm (süreç kaydı geçmişi, ADR-0082)
  ops.py                  platform uyarıları: kural doğrulama (metadata/alerts.yaml), anlık görüntü, sinyal
                          değerlendirmesi, uyarı yaşam döngüsü (ADR-0040)
  notify.py               bildirim merkezi: tür kataloğu, görev/uyarı bildirim taslağı (tırmanma), teslim hedefleri,
                          e-posta ve Teams ileti metni (ADR-0040); iş süresi uyarısı/ihlali ve onay hatırlatması (ADR-0080);
                          emekliye ayırma adayı: Veri sorumlusuna günlük özet, sahibe bir kez (C1.9b, ADR-0091)
  metrics.py              Prometheus metin biçimi (sayaç, gösterge, histogram; bağımlılıksız, ADR-0040)
  replica.py              ServiceNow replikası: kapsam doğrulaması (metadata/sn_sync.yaml), IRE yükü ve özeti, yanıt
                          yorumu (önce doğrula: çelişki kararı), IRE istemcisi ve simülatörü (ADR-0042); replikadan geri
                          okuma: elle değişen alanlar, son güncelleyen sorgusu (önce çek, sonra yaz; ADR-0051)
  ire_inbound.py          IRE uyumlu alım: ServiceNow IRE yükü → alım kayıtları (doğrulama, bağımlı sınıfın ana CI'ı),
                          IRE biçiminde yanıt; geçit kullanır, golden record'a yazmaz (ADR-0045)
  rule_center.py          kural merkezi: kural aileleri, sade dil cümleleri, ortak kurallar görünümü, etki sayılarının
                          kurallara eşlenmesi ("bu değer nereden geldi?"), kural değişikliğinin etki provası (uzlaştırıcı
                          ve eskime motoruyla kuru çalıştırma, yüksek etki eşikleri), istisna türleri (öznitelik engeli,
                          kayıt yok sayma, birleştirme yasağı; uzlaştırıcı uygular), kural izi (dağıtım sonrası yeniden
                          uzlaştırma kapsamı; ADR-0047); bağımlı tanımlama kuralının provası (ayırt edilemeyen, alanı eksik
                          bağımlı CI) ve izi ident:<sınıf> → yerel anahtarların yeniden yazılması (rekey_scope; ADR-0089)
  authz.py                yetki kararı: rol izinleri, alan hassasiyeti, koşullu izin (API, MCP ve görev çalışanı aynı
                          kararı verir; A1.3'te API'den çekirdeğe taşındı)
  webhooks.py             olay aboneliği (imzalı webhook): olay türleri, Standard Webhooks imzası ve doğrulaması, sır
                          kutusu (anahtar dosyası), adres denetimi (SSRF: bütün adresler, sabitlenmiş bağlantı, yönlendirme
                          yok), rol görünümü, toplu gövde, geri çekilme, durum bulguları, simülatör alıcı (ADR-0059)
  abac.py                 yetkide nitelik koşulları: koşul dili (alan sözlükten, değer parametre, $user.*; $user.company müşteri
                          personelinin şirketi ve takma adları, T1.4), doğrulama, tek kayıt kararı, SQL satır süzgeci ve arama
                          dizini süzgeci compile_search (üçü aynı anlam, testli; T1.5), Türkçe cümle (ADR-0054; API, MCP ve
                          Table API uygular)
  backup.py               yedekleme ve kurtarma: şifreli parçalı biçim (AES-256-GCM), anahtar dosyası ve döndürme, manifesto
                          ve doğrulama, WAL adı ve tar yolu denetimi, kurtarma ayarı, hedefler (BackupPolicy) ve durum
                          bulguları (ADR-0057; araç tools/backup.py, sonuçlar ops.backup_event)
  retention.py            değişim geçmişinin saklanması: tablo kataloğu, politika (metadata/retention.yaml), ay hesapları,
                          arşivin mühürlerle doğrulanması, durum bulguları (ADR-0058; bölüm açma ve kaldırma veritabanı
                          işlevlerinde, arşivleme tools/backup.py history-*)
  leader.py               tek etkin örnek: oturum düzeyinde danışma kilidi (görev çalışanı ve ServiceNow replikası; ADR-0057)
  trust.py                öznitelik güveni: düzey ve gerekçe (doğrulanmış, tek kaynak, zayıf, çelişkili), normalleştirilmiş
                          karşılaştırma, politika (metadata/trust.yaml); saklanmaz, okuma anında türetilir; CI ayrıntısı ve
                          Table API "yalnız doğrulanmış veri" süzgeci aynı hesabı kullanır (ADR-0063)
  name_check.py           ad ve IP çakışma denetimi: girdi → kimlik anahtarı (kimlik motorunun normalleştirmesi), durum
                          (kullanımda, ayrılmış, kuyrukta, emekli, boş), görülemeyen CI yalnız sayıyla (ADR-0064)
  ratelimit.py            istek sınırı: kimlik başına jeton kovası, aşımın bir kez işaretlenmesi (ADR-0064)
  scenario.py             "ya şöyle olursa?": senaryonun yukarı yayılımı, yedekli grup (metadata/redundancy.yaml; en az
                          çalışan üye, kapasite kaybı), tek hata noktaları, tek cümle özet (ADR-0066)
  dedup.py                mükerrer CI giderme (D1.2b, ADR-0094): iki tarafın özeti (SIDE_SQL), engeller (tür ailesi,
                          seri/UUID çelişkisi, farklı müşteri (T1.3), emekli ya da mükerrer ana CI; önizleme, API ve uzlaştırıcı aynı kural),
                          kuyruk birleştirmesinde seri/UUID engeli link_blockers (kayıt ↔ hedef CI'ın öteki etkin kaynakları; API, toplu
                          karar ve uzlaştırıcı; Q2, ADR-0111),
                          gerekçeli ana CI önerisi (ServiceNow'da kaydı olan, en çok ilişki, en eski), yalnız mükerrerde
                          elle girilmiş değerin aktarımı, yaşam döngüsünün geri yüklenmesi, Türkçe özet
  admission.py            CMDB'ye alma politikası (V1, ADR-0103): kural (sınıf alt sınıflarıyla, isteğe bağlı kaynak rolü ve
                          tek öznitelik koşulu; ascii_fold), eylem exclude (alınmaz) ya da wait (wait_hours görülmeye devam
                          ederse alınır), ilk uyan karar verir; doğrulama (kök sınıf, ürün adı, sözlük alanı); politika
                          metadata/admission.yaml (panelden); yalnız yeni CI açılmadan önce, var olan CI'a dokunmaz
  baseline.py             CMDB taban çizgisi (B1, ADR-0104): kapsam (sınıf, hizmet zinciri, sorgu; kök sınıf reddedilir, en çok
                          10.000 CI), içerik (konfigürasyon öznitelikleri ve ilişkiler; türetilen zaman damgaları ve sahiplik
                          onayı hariç), kanonik SHA-256 özeti, değişim geçmişinden geri sarma (timeline motoru; load_current,
                          reconstruct), fark, sıkıştırılmış kopya; API ve görev çalışanı ortak
  share.py                uygulamalar arası veri paylaşımı (P2, ADR-0108; docs/19): share_v1 sözleşmesi (VIEWS, yalnız yerleşik
                          tipler), tüketici istenen durum dosyası (load_consumers: sınıf, sağlayıcı, müşteri, emekli, bağlantı
                          sınırı), plan/apply (sahip rolüyle parolasız giriş rolü, okuyucu grubu, meta.share_consumer; ayrıcalıklı
                          ya da başka role üye rol reddedilir; dosyadan çıkan kapatılır), kapsam cümlesi, refresh_support
                          (gov.ci_support: işletim sisteminin katalog adı, destek sonu ve durumu; yaşam sonu ve normalleştirme
                          modülünün kendi SQL'i ve Product.state)
  observation.py          kaynak gözlemi (V2, ADR-0106): politika (metadata/observation.yaml; panelden "Kaynak gözlemi":
                          değer yazımı, saklama günü, sapma eşikleri, yalnız ekleyen ek dışlama), temel dışlamalar (sır, kişisel
                          iletişim, kısıtlı güvenlik alanı; sır biçimli değer; kişi ve üyelik türleri), values_allowed (güvenlik
                          duruşu ve dizin rolünde değer yok), Observer (eşlemeden önce düzleştirme, [*] yolları, değersiz
                          profil), mapping_paths (yol → Evren hedefleri), field_coverage, drift, refilter, dizin belgesi
                          (fields dizinlenmez; text alanı)
  handover.py             devredilen modüllerin dondurulması (O1, ADR-0096): tek katalog (itsm, change, exposure, cost →
                          rotalar, politikalar, şema işlemleri, MCP araç ve şablonları, kontroller); öntanımlı kapalı,
                          EVREN_ENABLE_HANDOVER yalnız sınamada (üretimde yasak); API 410 devredildi (deps.module_gate),
                          /me frozen, görev çalışanı atlar, arayüz gizler
  gates.py                entegrasyon kapıları (D1.3, ADR-0097): belirteçle girilen üç kapı (rest, table_api, mcp) yalnız
                          adı konmuş tüketiciye (EVREN_INTEGRATION_CONSUMERS_FILE: ad istemci-kimliği kapılar; belirteçteki
                          azp); kayıt yoksa kapalı, biçim hatası servisi durdurur; öteki kapıların adlı kimlikleri
                          (NAMED_ELSEWHERE); API deps.bearer_principal(gate=…) uygular, ret gate_denied, sistem durumunda görünür
  event_ci.py             olaydan CI'a bağlama (C2.3, F4-01, ADR-0109): olaydaki ad/FQDN/IP/seri/UUID/MAC → kaynak kaydı
                          gibi kimlik motoruyla (her ailede, her müşteri kapsamında; yazma yok); karar bulundu (güven),
                          olası (yalnız IP), belirsiz (adaylar), bulunamadı; emekli adaş elenir, olaydaki adın sahibi söylenir
  dataflow.py             veri akışı (R1.5, ADR-0110): kaynak kaydının akıl katmanından sonraki sonucu (CMDB'de, bekliyor,
                          alınmadı, artık gelmiyor; OUTCOME_SQL, saklanmaz), bağ cümlesi (yeni CI, kimlik kuralı, olasılık,
                          analist), öznitelik sonucu (kullanıldı, aynı değer, başka kaynak, gölge, yazamaz, geçersiz) ve özet
  match_explain.py        eşleşme açıklaması: kuyruk kaydı ile adayların kimlik bilgisi karşılaştırması (uyuşan, çelişen, tek
                          taraflı), gerekçeli önerilen karar (modelsiz), model istemi ve yanıt sınırı (yalnız adaylar; ADR-0072)
  anomaly_explain.py      anomali açıklamaları: tür başına kurallı ve ilişkilendirmeli olası nedenler (toplu işlem, ortak
                          altyapı, pencere dışı kayıt, tekrar, dalgalanma, kaynakta kalmış emekli CI, sahiplik; güven, kanıt,
                          ne yapmalı), model istemi ve yanıt sınırı (yalnız ipuçlarından biri; ADR-0073)
  nl_query.py             doğal dille CI sorgulama: sözlükten dağarcık (sınıf, alan ve seçim değeri adları, konum, kaynak,
                          kapsam), Türkçe ekli kurallı ayrıştırma, sayılı koşullar, sınıfa uydurma, sorgu planı ve encoded
                          query; model planının sözlükle doğrulanması (SQL yazamaz; ADR-0074)
  llm.py                  dil modeli istemcileri: şablon simülatörü (evren-sablon, model değil) ve OpenAI uyumlu şirket içi uç
                          (anahtar dosyadan, yalnız HTTPS, yönlendirme yok; çekirdekte modele dokunan tek modül, ADR-0072)
  change_plan.py          değişiklik planı taslağı: etki (kümede sırayla alınırsa kesilmeyen hizmet), risk, onay,
                          en yakın uygun pencere, uygulama sırası, ön kontroller, bildirim, doğrulama, bilinmeyenler;
                          ServiceNow planlama alanları için metin (Evren yazmaz; modelsiz, ADR-0075)
  trend.py                eğilim anomalileri: sağlık puanında ani düşüş ve süregelen kötüleşme (en çok düşen ölçümle),
                          gözlemci kaynakta süregelen azalma (ilk/son çalışmaların ortancası); politika metadata/trend.yaml
                          (panelden); kararı görev çalışanı uygular (ADR-0076)
  task_model.py           süreç kayıtlarının veri modeli: ServiceNow task deseni (metadata/task_model.yaml; task → incident,
                          problem, change_request, sc_request, sc_req_item, sc_task), alan ve seçim kalıtımı, sınıfa göre
                          durumlar, etki × aciliyet önceliği, önekli numara, değer denetimi (coerce; ADR-0077); süreç uygulaması: form
                          bölümleri, izinli geçişler (türe göre, onaylı, yeniden açma), duruma girerken zorunlu alanlar
                          ve damgalar, plan_create/plan_update (ADR-0078); durumun iş süresi rolü (sla: pause/stop/cancel),
                          mahsur durum denetimi, bölümün sahibi (owner; E1.4b, ADR-0081)
  process_edit.py         süreç tanımının değişiklik setiyle düzenlenmesi: set_process şema işlemi (form, geçişler, durum
                          kuralları), kalıtılan bölümün sınıfa özgü kopyası, tersi, Türkçe özet (E1.4b, ADR-0081)
  sla.py                  iş süresi hedefleri: ServiceNow SLA deseni (metadata/sla.yaml; kurum politikası, panelden): takvim
                          (mesai, tatil, sabit saat farkı), bildirimsel koşullar (sınıf, öncelik, durum; betik yok), olay
                          değerlendirmesi (bağla, duraklat, sürdür, tamamla, iptal; geriye dönük başlangıç), okuma anında
                          ilerleme; iş süresinin takvime göre okunuşu (ör. "5 iş günü"; ADR-0080); durum kuralı süreç
                          modelinden (task_model.yaml durumunda sla; E1.4b)
  task_history.py         süreç kaydının değişiklik geçmişi: itsm.sys_audit satırlarından değişiklikler (aynı an ve kişi tek
                          değişiklik; seçim ve başvurular adıyla, görülemeyen CI gizli, not özeti denetimi), onaydan sonra
                          onaylananın içeriğinde değişenler (onay durumunun review alanları; E1.5, ADR-0082)
  approval.py             süreç kayıtlarında onay: satır durumları, kaydın onay durumu (hepsi onay, bir ret), karar sonrası
                          satırlar (ret bekleyenleri artık gerekmez yapar), dört göz ve grup üyeliği (actor_block; ADR-0079)
  app_review.py           uygulama sahibinin gözden geçirmesi: kampanya kontrol listesi doğrulaması, şablon maddeleri, beyan,
                          yanıtlar, sonuç (doğrulandı/düzeltildi), kaydın anlık görüntüsü ve kararlı SHA-256 özeti, GRC kanıt
                          satırı (C1.6, ADR-0087)
  readiness.py            teslim denetimi (C1.8, ADR-0089): on altı soru (veri akışı, kurallar, referans verisi, yetki, görev,
                          kalite, katalog, politika, GRC, yedek); sayıdan durum (hazır, eksik, yapılmadı, bilgi), düzeltecek
                          rol ve ekran; sayıları API toplar (GET /api/v1/admin/readiness, yalnız sayı)
  refdata.py              referans verilerinin panelden yönetimi (C1.8b, ADR-0090; M1.1, ADR-0098): tablo başına yetkili
                          kaynak (authority; yalnız konum Evren'in, evren_owned), alan doğrulaması (başvuru adla, kişi
                          kullanıcı adıyla), CSV okuma ve planı (yeni, güncelleme, ServiceNow konumunun devralınması adopt,
                          kaynaktaki kayıt dokunulmaz, tekrar, hatalı)
  timeline.py             zaman içinde sorgu: geçmiş bir andaki öznitelik ve ilişkiler, zaman çizelgesi anları (ADR-0031)
  model_view.py           Veri Modeli sayfasının görünümü (API ve model.json aynı kaynaktan)
  schedule.py             5 alanlı cron zamanlaması (çalıştırıcı servisi, metadata doğrulaması; ADR-0021)
  sources.py              kaynak rolleri, veri kaynağı yaşam döngüsü (ADR-0009); hazırlama rolü türü (provisioning:
                          self-service talebi, gözlemci değil; ADR-0052); dizin rolü türü (directory: kişi, grup ve üyeliğin
                          yetkili kaynağı, writes_directory; ADR-0101)
  web.py                  güvenlik başlıkları (tek kaynak)
  preflight.py            üretim ön denetimi (D1.1, ADR-0093): ayar kataloğu (kodda okunan her EVREN_* burada; test denetler),
                          şablonların üretimi (deploy/production/*.example), kurallar (yasak ayar, yer tutucu, https, sır
                          dosyası izinleri, servisin kendi giriş rolü, bağlayıcı simülatörü); EVREN_ENV=production iken
                          servis açılış kapısı (deploy/evren.py); araç tools/preflight.py, duman testi tools/smoke_check.py
connectors/<kaynak>/      kaynak başına eşleme dosyaları; samples/ sentetik örnek veri (simülatör)
metadata/                 ServiceNow uyumlu sözlük tohumları (doğruluk kaynağı)
  changes/                yayınlanmış değişiklik setleri (şema ve kural işlemleri); yükleyici ad sırasıyla uygular
                          (ADR-0015, ADR-0047); kural setinin tersi yayında saklanır, panelden geri alma taslağı (K1.4)
db/migrations/            0001 çekirdek · 0002 rol/izin tohumu · 0003 güvenlik · 0004 kaynak rolleri … 0019 çalıştırma istekleri · 0020 referans alımı · 0021 değişiklik denetimi · 0022 elle oluşturma · 0023 elle ilişki · 0024 toplu içe aktarma · 0025 sahiplik onayı · 0026 eskime · 0027 bağımlı kimlik · 0028 ilişki bildirenleri · 0029 sistem durumu · 0030 kullanıcı ve rol yönetimi · 0031 yönetişim görevleri · 0032 kampanyalar · 0033 kalite kuralları · 0034 denetim izi ve mühürler · 0035 uyarılar ve bildirimler · 0036 ServiceNow replikası · 0037 yapay zekâ önerileri · 0038 kapsam boşluğu kuralı · 0039 kapsam/kimlik ayrımı · 0040 kural değişikliği işlemleri · 0041 tanımlama kuralı işlemi · 0042 kural istisnaları · 0043 kural geri alma · 0044 dağıtım sonrası yeniden uzlaştırma · 0045 olay tetikli kural değerlendirme ve kanıtlı kapanış · 0046 görev önceliği · 0047 ölçek dizinleri · 0048 toplu kuyruk kararı, atama ve ilişki işlemleri · 0049 bağımlı kaydın ana kayda göre dizini · 0050 ServiceNow'da elle değişiklikler · 0051 kaynak kaydının bağlamı ve hazırlama rolü · 0052 onaylı değişiklik kanıtı (talep, otomasyon işi) ve talep–keşif görünümü · 0053 yetki koşulunun panelden yönetimi · 0054 makine rolü izni panelden değişmez · 0055 mükerrer adayı görünümü · 0056 yedekleme ve kurtarma kaydı · 0057 saklama, bölüm yönetimi ve arşiv · 0058 olay aboneliği (webhook) ve teslimler · 0059 görev kanalının devri · 0060 GRC Platformu aktarımı · 0061 maruziyet kademesi, maruziyet görevi ve kapatma işlevi · 0062 Talep eden rolü ve kimlik dizininde değerle arama · 0063 mükerrer adayı görünümünün istatistikten bağımsız planı · 0064 politika işlemi ve Politika yöneticisi rolü · 0065 yürürlükteki politika görünümü ve saklamanın onaylı setten uygulanması · 0066 yaşam sonu kalite kuralı türü · 0067 maliyet alanları (cost, cost_cc) · 0068 yapay zekâ kapısı (öneride kullanım ve model kimliği, içeriksiz istatistik görünümleri) · 0069 lisans hakkı (sam.alm_license, salt eklenir geçmiş, Lisans yöneticisi rolü) · 0070 lisansın GRC köprüsü (tedarikçi ve sözleşme yansıması, lisans görevi ve kapatma işlevi, LIS-01) · 0071 anomali incelemesi öneri türü (yalnız incelendi; yanlış alarm önerilemez) ve anomali dizinleri · 0072 eğilim anomalisi türleri ve görev çalışanının anomali ekleme yetkisi · 0073 süreç kayıtları (itsm şeması: task, task_ci, sys_journal_field, numara sayacı; Süreç uzmanı rolü) · 0074 süreç kaydında kapanış notu yetkisi · 0075 Süreç uzmanı izin açıklaması (güncelleme ve durum geçişi) · 0076 onay satırları (itsm.sysapproval_approver; silinmez, karar değişmez) ve Onaylayıcı rolü · 0077 iş süreleri (itsm.task_sla; silinmez, bitince değişmez; görev çalışanı yalnız işaret yazar) · 0078 süreç tanımı işlemi (set_process) · 0079 süreç kaydı geçmişi (itsm.sys_audit; yalnız tetikleyiciler yazar, denetim izinin itsm akışı, saklama) · 0080 yerel giriş hesapları (iam.local_account; silinmez, oturum sürümü) · 0081 liste araçları (meta.try_inet, kayıtlı liste görünümü ui.list_view) · 0082 normalleştirme (yeniden uzlaştırma işinde düşürülen alan kapsamı, norm: izi) · 0083 ağ ve sertifika kural türleri (network_mismatch, certificate_expiry) · 0084 lisansın cihaza atanması (sam.alm_entitlement_asset; silinmez, hakkı aşamaz) · 0085 uygulama sahibinin gözden geçirmesi (kampanya kontrol listesi, gov.task_review; yalnız eklenir) · 0086 GRC ile sıkı bağ (bulguda GRC istisna kodu ve istisna talebi, GRC politika istisnalarının yansıması gov.grc_exception, GRC'ye bağlı kuralda "geçerli değil" → talep) · 0087 bağımlı kuralın yerel anahtarlarının yeniden yazılması (rule_rollout.rekey_classes, conflicts; ident: izi) · 0088 seçim listesi yönetimi (eşlenen eski yazımın yeniden uzlaştırılması: rule_rollout.value_match, norm:choice izi) · 0089 referans verisinin panelden girilmesi (ingest.reference_edit; konum, departman, şirkette kaynak koruması; reference/write) · 0090 emekliye ayırma adayı bildirimi (görev çalışanı önerinin aşamasını okur) · 0091 arşivden yeniden işleme isteği (from_archive_run; yalnız elle, tam liste) · 0092 ServiceNow grup üyeliğinin alımı (üyelikte kaynak; uzlaştırıcı yalnız ServiceNow satırını değiştirir/kaldırır, rol vermez) · 0093 emekliye ayrılan CI'ın açık kampanya görevinin iptali (yalnız işlevle, görev çalışanı) · 0094 mükerrer CI giderme (ingest.merge_request: birleştirme ve geri alma; açık süreç kayıtlarının ana CI'a taşınması yalnız itsm.merge_move_records işleviyle) · 0095 ana veri yetkisi (konum dışında yalnız eski Evren satırının etkinliği; konumda dört göz: proposed → ingest.decide_reference_edit → pending; ServiceNow konumunun devralınması; replika rolünün ref yazma yetkisi geri alındı) · 0096 tek ad anahtarı (meta.name_key, beş referans tablosunda üretilmiş name_key, kanonik eşleme canonical; konumda kanonik Evren satırları tekil; alias/unalias istekleri) · 0097 şirket modeli (core_company.customer ve parent, ServiceNow adlarıyla) · 0098 kurum dizininin alımı (dizin rol türü, kişinin şirketi sys_user.company, uzlaştırıcının dizin yetkileri, alım Evren üyeliği yazamaz, replika karşılığı ref.sn_counterpart) · 0099 müşteri kapsamı (kalite kuralı türü customer_scope_conflict, görev çalışanı ve API için dar görünüm ingest.customer_scope_record) · 0100 kimlik müşteri kapsamında (CI'ın müşterisi ref.customer_of, mükerrer adayında FQDN müşteri içinde) · 0101 Müşteri görüntüleyici rolü (iam.role.customer: görevler ayrılığı ve panelden değişmeyen izin; okuma koşulu company in $user.company) · 0102 müşteri yalıtımının çevresi (rol hem makine hem müşteri olamaz; bildirimin ilgili CI'ı notify.notification.ci) · 0103 CMDB'ye alma politikası (ingest.admission_hold: alınmayan ya da bekletilen kayıt ve nedeni, yalnız bugünkü durum; yalnız uzlaştırıcı yazar) · 0104 taban çizgisi (gov.baseline: an, kapsam, üyeler, özet; silinmez, değişmez, dört göz, kopyayı yalnız görev çalışanı bir kez yazar; baseline izinleri) · 0105 kaynak gözlemi (ingest.source_run.observation_profile: değersiz profil, yalnız geçit ve bir kez; anomali türü field_drift; observation/read Konfigürasyon yöneticisinde; dizinleyici yürürlükteki politikayı okur) · 0106 GRC'deki yapay zekâ sistemlerinin yansıması (gov.grc_ai_system, gov.grc_ai_sync; yalnız görev çalışanı yazar; G1) · 0107 uygulamalar arası veri paylaşımı (share_v1 görünümleri: ci, ci_support, ci_redirect, ci_relation, ci_class, choice, consumer, contract; okuyucu grubu evren_share_reader; tüketici kaydı meta.share_consumer ve satır süzgeci meta.share_ci_scope, security_barrier; gov.ci_support yalnız görev çalışanı yazar; P2, ADR-0108) · 0108 bildirim boşlukları (görev çalışanı kuyruğun yalnız atama sütunlarını okur) · 0109 ilişki kurallarının uygulama kipi işlemi (set_relation_enforcement) · 0110 replikada ilişki silme (replica_setting.delete_relations, sn_rel_map deleted/kept; C2, ADR-0109) · 0111 webhook sırrının geçişli döndürülmesi (eski sır süreli, yalnız events.webhook_rotate_secret; R1.4, ADR-0110) · 0112 "kaynakta düzeltilecek" kararının dizini (veri akışı; Q1) · 0113 çelişen bağın askıya alınması (identity_link.suspended, denetim nedeni suspension; Q2, ADR-0111) (tools/migrate.py uygular)
services/                 api, reconciler (çalışan + alım tüketicisi + outbox; dağıtım sonrası yeniden uzlaştırma, ADR-0047;
                          müşteri kapsamından şirket: Platform rolüyle en düşük öncelik, tek kapsam ve tek müşteri, ADR-0102;
                          kaydın müşteri kapsamı _record_scope (örneğin kapsamı ya da yetkili kaynağın şirketi; T1.3);
                          ayırmada bağımlıların taşınması, ADR-0050; bağımlı CI'ın şirketi ana CI'dan Platform rolüyle,
                          ana CI'ın şirketi değişince bağımlılar yeniden uzlaştırılır (T1.6, ADR-0102);
                          mükerrer birleştirme ve geri alma, ADR-0094;
                          bağlı kayıt CI'ıyla çelişince bağın askıya alınması (CI'ın son hâli korunur, kaynak düzelince döner; Q2, ADR-0111); CMDB'ye alma politikası yeni CI açılmadan önce,
                          bekletilenlerin yeniden değerlendirilmesi (süresi dolan her turda, hepsi 10 dakikada bir; alınanın
                          ilişkileri hemen), ADR-0103; kurum dizini: kişi ve grubu kimlikle devralma,
                          görülmeyen dizin satırının pasifleşmesi, ADR-0101), ingest-gateway (alım geçidi; kaynak gözlemleri
                          /ingest/v1/runs/{id}/observations → evren.ingest.observation.v1, değersiz profil /profile, ADR-0106),
                          indexer (arama; gözlem dizini evren-observations: yürürlükteki politikayla yeniden süzme, nesne başına
                          son hâl, saatlik saklama temizliği, ADR-0106),
                          connector-runner (şimdi çalıştır + zamanlama; kaynak sırları yalnızca burada, ADR-0021),
                          governance (görev çalışanı: kampanya ve kural değerlendirme, sağlık ölçümü, ServiceNow'a görev teslimi, eşitleme,
                          kapatma, denetim izi mühürleme ve günlük doğrulama, platform uyarıları, bildirim üretimi ve
                          e-posta/Teams teslimi, olay aboneliği teslimi (imzalı webhook; olay kaydından, tek etkin örnek,
                          ADR-0059), GRC Platformu'na kontrol sonucu ve kanıt teslimi (makine anahtarı yalnızca burada,
                          ADR-0061), maruziyet görevleri (yalnız kademe görünümünü okur; kapanış işlevle, ADR-0062);
                          lisans görevleri ve GRC'deki tedarikçi/sözleşme kodlarının yansıması (ADR-0071);
                          GRC'deki yapay zekâ sistemleri envanterinin yansıması (refresh_ai_systems; G1, ADR-0107);
                          paylaşım sözleşmesinin destek sonu değerleri (share_support.py: saatte bir ve politika değişince; ADR-0108);
                          eğilim anomalileri: saatlik sağlık ölçümünden sonra health_decline, source_decline (ADR-0076);
                          iş süresi uyarısı ve ihlali, karar bekleyen onaya hatırlatma (sla_watch.py, ADR-0080);
                          ADR-0035…0037, ADR-0039, ADR-0040), sn-sync (ServiceNow replikası: gölge → etkin,
                          önce doğrula sonra yaz, toplu değişiklik freni; ServiceNow yazma kimliği yalnızca burada, ADR-0042;
                          ayar açıksa Evren'de kalkan ilişkiyi Table API ile siler: yalnız Evren'in oluşturduğu, tur
                          sınırı içinde, C2.5, ADR-0109;
                          dizinde doğan kişinin ve kanonik grubun ServiceNow karşılığı ref.sn_counterpart, ADR-0101);
                          müşteri personeli (T1.4, ADR-0102): Müşteri görüntüleyici rolü yalnız izin listesindeki uçlara
                          (deps.CUSTOMER_PATHS, customer_gate; öteki her uç 403 musteri_kapsami_disi), personel rolüyle
                          birleşmez (effective_roles ve rol verme), kurum içi paylaşılan görünümleri görmez; MCP'ye kapalı,
                          bildirimde yalnız kişiye gönderilen ve okunabilen CI'la ilgili olanlar, paylaşılan altyapı
                          (sağlayıcının CI'ı) ayrıntı ilişkisinde, ilişki haritasında ve etkide yalnız ad, sınıf ve durumla
                          (deps.shared_infra; haritada genişlenmez), arama dizini koşulla süzülür (deps.search_filter; T1.5);
                          CI ayrıntısı müşteriye en az veriyle (routers/ci.py CUSTOMER_DETAIL), /me customer bayrağı,
                          arayüzde yalnız CMDB başlangıcı, CI listesi ve ilişki haritası (app.js CUSTOMER_ROUTES; T1.6);
                          Evren MCP sunucusu ayrı servis değil, API'de POST /mcp (araçlar çağıranın rolleriyle; öneriler
                          ai.proposal, insan karar verir; ADR-0043); /api/v1 taşıyıcı belirteçle yalnız okunur, belirteçli
                          istemciye istek sınırı, ad/IP çakışma denetimi GET /api/v1/identity/check (olaydan CI'a bağlama /identity/resolve, C2.3, ADR-0109; self-service, ADR-0064;
                          customer ile müşteri içinde, T1.3);
                          değişiklik zekâsı /api/v1/changes, /change-risk, /ci/{id}/recent-changes (change_view.py, ADR-0065);
                          "ya şöyle olursa?" /api/v1/scenario, /ci/{id}/spof (ADR-0066);
                          yaşam sonu radarı /api/v1/lifecycle, CI listesinde yasam-sonu kapsamları (ADR-0068);
                          maliyet /api/v1/cost, eksik maliyet dosyası /cost/template, CI listesinde maliyet-* kapsamları;
                          genel toplu güncelleme /api/v1/bulk-edits (sys_id sütunlu CSV → elle düzenleme istekleri; ADR-0069);
                          yapay zekâ yönetişimi /api/v1/ai/governance; yapay zekâ kapısı öneri ucunda ve MCP tools/call'da
                          (proposals.ai_gate, 403 yz_kapisi; ADR-0070); kapının GRC kaydını okuması için her çağıran
                          policy_state.ai_policy kullanır, sayfada grc ve kullanım başına assessment_source (G1, ADR-0107;
                          devir sözleşmesi docs/18);
                          eşleşme açıklaması /api/v1/match-queue/{id}/explain, yapay zekâdan ikinci görüş …/second-opinion
                          (EVREN_AI_MODEL; öneren yz:eslesme-aciklama, analist karar verir; ADR-0072);
                          anomaliler /api/v1/anomalies, açıklama ve olası nedenler …/{id}/explain, yapay zekâ görüşü
                          …/second-opinion (öneri türü anomaly_review; routers/anomalies.py, ADR-0073); MCP explain_anomaly;
                          doğal dille sorgu /api/v1/query/interpret (+ /ai), CI listesinde encoded query (query parametresi,
                          Table API görünürlüğüyle; routers/nl_query.py, ADR-0074);
                          değişiklik planı taslağı /api/v1/change-plan (routers/change_plan.py); MCP operasyon araçları
                          (recent_changes, change_risk, draft_change_plan, what_if, single_points_of_failure) ve iş akışı
                          şablonları (prompts); operasyon-yardimcisi ek kapısı (ADR-0075);
                          lisans yönetimi /api/v1/licenses, hak girişi, gerekçeli değişiklik, emeklilik, CSV ile yükleme;
                          CI listesinde lisans.<ürün> kapsamı, Table API'de alm_license, LIS-01 kontrolü (ADR-0071);
                          süreç kayıtları /api/v1/records (ServiceNow task deseni; kayıt açma, günlük; Süreç uzmanı
                          evren_itsm_agent; routers/tasks_itsm.py, ADR-0077); form /api/v1/record-forms/{sınıf},
                          güncelleme ve durum geçişi PATCH /records/{numara} (okunan sürümle; ADR-0078);
                          onay: Yetkilendirme'ye girişte Z1.3 onay kuralıyla satırlar (itsm_approval.py), karar
                          POST /records/{numara}/approvals/{satır}, onay kutusu /api/v1/approvals; Onaylayıcı evren_approver (ADR-0079);
                          iş süreleri: kayıt açma, güncelleme ve onay kararında olaylar (itsm_sla.py), ayrıntıda slas,
                          listede sla=breached|warning (ADR-0080);
                          süreç tanımı /api/v1/processes, etki provası /schema/process-preview (process_view.py; açık
                          kayıtlara etki), set_process şema seti (ADR-0081);
                          değişiklik geçmişi /records/{numara}/history, ayrıntıda after_approval; kayıt yazan uçlar tek
                          işlem (ADR-0082);
                          CMDB karşılama sayfası /api/v1/cmdb/overview (routers/cmdb_home.py; arayüzde CMDB → Başlangıç);
                          işletim sistemleri /api/v1/operating-systems (routers/os_catalog.py; CI listesinde isletim-sistemi.*
                          ve uretici-cozulemedi kapsamları, CI ayrıntısında os_catalog; ADR-0085);
                          CI ayrıntısında ağ (networks: VLAN üyeliği, IP'nin ve ağ adaptörlerinin adreslerinin en dar ağı,
                          C1.9e), sertifika (certificates) ve lisans
                          atamaları (licenses) (network_view.py); hakkın cihaza atanması POST /licenses/entitlements/{id}/allocations,
                          kaldırma /licenses/allocations/{id}/remove, CI listesinde lisans.<ürün>.atanmis|atamasiz|kullanmayan
                          (C1.5, ADR-0086);
                          uygulama sahibinin gözden geçirmesi GET/POST /api/v1/tasks/{id}/review (routers/reviews.py): kontrol
                          listeli kampanya görevi yalnız buradan teyit edilir, kanıt gov.task_review, sahiplik onayı yenilenir;
                          kampanyada checklist ve templates; arayüzde #/gozden-gecir/<görev> (C1.6, ADR-0087);
                          GRC ile sıkı bağ (C1.7, ADR-0088; docs/16): Table API'de hesaplanan yaşam sonu sütunları, iş
                          uygulamasında business_criticality; GRC'ye bağlı kuralda istisna talebi ve GRC koduyla istisna
                          (routers/quality.py: requested süzgeci, grc_exception, yansımaya karşı denetim); görev çalışanı GRC
                          politika istisnalarını yansıtır, GRC'de kalkan istisnanın bulgusunu yeniden açar (governance/grc.py);
                          müşteri süzgeci /ci?customer=<sys_id>|saglayici ve görülebilen müşteriler /ci/customers (T1.2,
                          ADR-0102; dışa aktarma ve kayıtlı görünüm aynı süzgeç; sihirbazda örneğin müşterisi);
                          liste araçları: /api/v1/ci/columns, /ci?fields=&sort=, /ci/export (CSV), kayıtlı görünümler
                          /api/v1/list-views (routers/list_views.py; arayüzde ortak bileşen lib/listtools.js, ADR-0084);
                          seçim listeleri: liste dışı değerler GET /api/v1/choices/{tablo}/{alan}/unlisted (routers/choices.py),
                          değer değişikliği modify_choice şema seti (Veri modeli → Değerler; ADR-0090); Evren'in u_ metin alanını
                          seçim listesine çevirme modify_field choice, aynı uçta bugünkü yazımların provası (M1.5);
                          referans verileri /api/v1/refdata (routers/refdata.py): okuma; elle giriş ve CSV yalnız konumda
                          (öteki tablolar 409 ana_veri_kaynakta), onay bekleyenler /refdata/requests ve dört gözlü karar
                          /refdata/requests/{id}/decision (istek ingest.reference_edit, uzlaştırıcı yazar), geçmiş; Entra
                          kipinde kişi açılmaz (Settings.person_entry); olası mükerrerler /refdata/{tablo}/duplicates (JSON, CSV),
                          kanonik eşleme /refdata/{tablo}/{id}/alias ve /unalias (dört göz; uzlaştırıcı CI başvurularını
                          kanonik kayda çözer); grup üyeleri /refdata/sys_user_group/{id}/members (kaynağıyla, e-posta yok);
                          arayüzde CMDB → Ana veriler (ADR-0090, ADR-0098, ADR-0099, ADR-0100; X1, ADR-0105);
                          mükerrer CI giderme (routers/merge.py, D1.2b, ADR-0094): CI ayrıntısında dedup (olası
                          mükerrerler, birleştirme geçmişi), GET /ci/{id}/merge-preview, POST /ci/{id}/merge,
                          POST /merges/{id}/undo; istek ingest.merge_request, uzlaştırıcı uygular; arayüzde CI panelinin
                          Mükerrer giderme bölümü (pages/ci-merge.js), Ayır… kaydı var olan bir CI'a da taşır;
                          devredilen modüller (O1, ADR-0096): itsm/change/exposure/cost uçları app.py'de
                          deps.module_gate ile 410 devredildi; politika, şema, MCP ve GRC bağı aynı katalogla;
                          teslim denetimi GET /api/v1/admin/readiness (routers/admin.py; yönetim izinlerine açık, yalnız sayı;
                          arayüzde Yönetim Paneli'nde, ADR-0089);
                          yerel giriş /auth/local/login, /auth/local/password, giriş sayfası giris.html; yetki yöneticisi için
                          /api/v1/iam/people/{sys_id}/login ve /login/active (EVREN_AUTH_MODE=local; ADR-0083);
                          taban çizgileri /api/v1/baselines (routers/baselines.py): kapsam önizlemesi, alma, ayrıntı,
                          karşılaştırma ?with=now|<taban> (format=csv; sapmanın nedeni insight.config_change ve
                          audit.ci_change'den), dört gözlü onay, emeklilik; görev çalışanı saklama sınırında kopya
                          (governance/baselines.py); arayüzde CMDB → Taban (ADR-0104);
                          sade arayüz (X1, ADR-0105): CI listesinde scope=benim (sorumlu olduğum CI'lar, sahiplik onayının
                          sorumlu alanlarıyla); arayüzde bölüm başına en çok altı sekme + "Daha fazla" (app.js HUBS.more),
                          Ana veriler (pages/master-data.js: referans tabloları, seçim listeleri, işletim sistemi kataloğu;
                          eski adresler MOVED ile yönlenir), Ana sayfada rol kısayolları (pages/start.js), Ctrl+K eylemleri
                          (admin.js actionItems);
                          CMDB'ye alınmayanlar GET /api/v1/admission (routers/admission.py: kural başına sayı, kayıt listesi
                          yalnız connector_read ile; etki provası notları admission_view.py; arayüzde Kural merkezi →
                          CMDB'ye alma, ADR-0103);
                          veri akışı /api/v1/dataflow, /dataflow/records, /dataflow/record (routers/dataflow.py; sayılar cmdb_ci okuyana, kayıt ve iz
                          connector_read ile; arayüzde Kaynaklar → Veri akışı, pages/dataflow.js; R1.5, ADR-0110);
                          kaynak verisi gezgini /api/v1/observations, /observations/fields, /observations/records[/{id}]
                          (routers/observations.py; observation/read, her erişim denetim izinde; alan kapsamı ve sapma profilden,
                          kayıtlar gözlem deposundan, yoksa 503; arayüzde Kaynaklar → Kaynak verisi, pages/observations.js;
                          görev çalışanı alan sapması anomalisi field_drift, trend.detect_field_drift; ADR-0106);
                          veri paylaşımı (P2, ADR-0108): Sistem durumunda share bileşeni (tüketiciler, kapsamları, sözleşme sürümü,
                          destek sonu değerlerinin tazeliği; yalnız gösterir, tüketiciyi araç uygular);
                          kurum politikaları /api/v1/policies, /schema/policy-preview; yayınlanan politika hemen yürürlükte
                          (policy_state.py ve çekirdekte policy_layer: dağıtılmamış politika setleri katmanlanır; 17 politika;
                          saklama süresi veritabanına onaylı setten uygulanır, ADR-0067)
deploy/                   tek imaj (Dockerfile, evren.py giriş noktası), compose geliştirme yığını, Kafka konuları, connectors.dev.yaml;
                          server/ test sunucusu (yalıtılmış compose projesi lite/full, Caddy ters vekili internal/acme,
                          deploy.sh, backup.sh, admin.sh; iş akışı .github/workflows/deploy-test.yml; ADR-0083, docs/15);
                          production/ kurum ortamı (compose: servis başına sır klasörü, sıkılaştırma, Caddy TLS ters vekili;
                          evren.env.example ve compose.env.example katalogdan üretilir; preflight.sh; ADR-0093, docs/17; share-consumers.example.yaml FDW tüketicileri, ADR-0108)
docs/                     mimari belgeler, ADR'ler; kilavuz/ kullanım kılavuzu (kilavuz.yaml + konu başına Markdown, ADR-0033)
tools/                    yükleyici, harita/büyük resim/plan/demo üreticileri, SN dışa aktarım, geliştirme sunucusu, yedek aracı (backup.py)
```

## GRC Platformu uyumu

Belgelerdeki GRC uygulaması `github.com/Gokhanagingil/tedarik` reposundaki **GRC Platformu**dur (eski KS GRC / `control` reposu artık kullanılmıyor). Aynı ilkeler: Entra ID (`tedarik/vendor/entra_auth.py`), API sözleşmesinde `idempotency_key` ve `provenance`, kısmi toplamada `inconclusive` sonucu ve **aynı görsel dil** (`tedarik/static/app.css`: beyaz yüzeyler, üst çubukta Ctrl+K arama, sağdan açılan detay paneli, kırmızı vurgu). Gezinme biçimi Evren'de ayrıştı: gruplu kenar menü yerine uygulama çubuğu ve bölüm sekmeleri (ADR-0041); GRC Platformu'na da önerilir. GRC Platformu'nun CMDB modülü Evren'den beslenecek (karar 25.11.2026). Uygulamalar (GRC, ITSM ve sonrakiler) PostgreSQL Foreign Data Wrappers ile bağlanır; Evren yalnız üreticidir: CI bilgisini sürümlü `share_v1` paylaşım şemasından salt okunur verir (ADR-0108, `docs/19-veri-paylasimi.md`); yazma ve olay FDW'den geçmez. Uyum gerektiren işlerde repoyu yan klasöre klonla ve ilgili dosyayı oku. GRC'nin işi olan özellikler (kontrol değerlendirme, istisna talebi, yapay zekâ etki değerlendirmesi, maruziyet; lisans hakları GRC isterse) Evren'de dondurulur ya da GRC'yi okur ve GRC sahibinin onayıyla GRC'ye devredilir (F2-18, izlek G1). Devir sözleşmesi, GRC'den istenen değişiklikler (G1–G6) ve kaldırma planı `docs/18-grc-devri.md`'dedir (ADR-0107): kontrollerde devredilecek parça yok, lisans Evren'de kalır, yapay zekâ kapısı GRC'deki kaydı okur. GRC deposunda çalışmak proje sahibinin açık onayını ve depo erişimini ister.
