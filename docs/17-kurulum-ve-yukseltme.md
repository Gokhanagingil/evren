# Kurum ortamına kurulum, yükseltme ve geri dönüş

Evren'i şirket sunucularına kurmanın, yükseltmenin ve sorun çıkınca geri dönmenin yolu. Karar ve gerekçe:
[ADR-0093](adr/0093-uretim-kurulum-paketi.md). Test sunucusu kurulumu ayrıdır ([docs/15](15-test-sunucusu.md));
kapasite, yedekleme ve gözlemlenebilirlik [docs/12](12-operasyon-ve-olcek.md)'dedir.

**Kısaca:** Evren tek bir imajdır. Servisler aynı imajın farklı komutlarıdır. PostgreSQL, Kafka ve OpenSearch kurumdan
gelir. Kurulum beş adımdır ve her adım bir komuttur: ön denetim → yedek → göç → başlat → duman testi.

## 1. Pakette ne var

| Dosya | Ne işe yarar |
| --- | --- |
| `deploy/production/compose.yaml` | Üretim yığını: sekiz Evren servisi, TLS ters vekili (`edge`), tek seferlik işler (`migrate`, `smoke`). Her servis root olmayan kullanıcıyla (10001), salt okunur kök dosya sistemiyle, bütün yetkileri bırakarak ve kendi sır klasörüyle çalışır |
| `deploy/production/evren.env.example` | Ortak yapılandırma şablonu (sır değeri yok). Katalogdan üretilir; elle düzenlenmez |
| `deploy/production/compose.env.example` | Compose'un kendi değişkenleri (imaj, site adı, klasörler) → `.env` |
| `deploy/production/Caddyfile` | TLS ters vekili: yalnız 443, kurum sertifikası, TLS 1.2/1.3, sürüm başlığı yok |
| `deploy/production/preflight.sh` | Ön denetim: her servis kendi konteyner ayarıyla denetlenir |
| `tools/preflight.py` (`evren preflight`) | Ayar, sır dosyası ve servis yükleyicisi denetimi; şablon üretimi; sır klasörü düzeni |
| `tools/smoke_check.py` (`evren smoke`) | Kurulum sonrası salt okunur duman testi |
| `deploy/Dockerfile`, `deploy/kafka/topics.txt` | İmaj ve Kafka konuları |

Kubernetes/OpenShift'te aynı sözleşme karşılığına çevrilir (bölüm 8).

## 2. Kurumdan gelenler

Kurumdan gelecek her şeyin tek listesi [docs/14](14-sizden-beklenenler.md)'tedir: kimden geleceği ve önceliğiyle.
Kurulumun ön koşulları oradaki **bölüm 2, K1–K12** maddeleridir (hedef ortam kararı, sanal makine, PostgreSQL, Kafka,
OpenSearch, sertifikalar ve CA paketi, DNS, ağ erişimleri, kayıt defteri, sır kasası, Entra kaydı, yedek deposu). Bu
belge onların nasıl kullanılacağını anlatır; listeyi burada çoğaltmaz. Entra kaydı (K11) gecikirse kurulum geçici yerel
girişle yapılabilir (4.8).

## 3. Klasör düzeni (sanal makinede)

```
/opt/evren/
  compose.yaml, Caddyfile, preflight.sh     deploy/production'dan
  evren.env                                 evren.env.example'dan (0640, sahibi root)
  .env                                      compose.env.example'dan
  config/                                   → konteynerde /etc/evren (salt okunur, sır yok)
    ca/kurum-ca.pem
    connectors.yaml
    integration_consumers                   adı konmuş tüketiciler (sır değil; ADR-0097)
  secrets/                                  0700, sahibi root
    <servis>/                               0500, sahibi 10001 → konteynerde /run/secrets
      database_url …                        0400, sahibi 10001
    edge/                                   sahibi 0: tls.crt, tls.key
/var/lib/evren/archive                      ham yük arşivi (şifreli birim; 0700, sahibi 10001)
```

Her servis yalnız kendi klasörünü görür: API'nin sırları çalışana, çalışanın Kafka parolası API'ye bağlanmaz.
Hangi servise hangi dosyanın konacağını araç söyler:

```bash
docker compose run --rm --no-deps api preflight --layout
```

```
migrate/   (göç ve duman testi; tek seferlik işler)
  database_url           sahip rolünün bağlantı dizesi (şemayı kurar; CREATEROLE)
  evren_*_svc            servis giriş rollerinin parolaları (göç rolleri açar/parolalar; DBA açıyorsa gerekmez)
api/
  database_url           EVREN_DATABASE_URL_FILE (zorunlu; giriş rolü evren_api_svc)
  entra_client_secret    EVREN_ENTRA_CLIENT_SECRET_FILE (zorunlu)
  session_key            EVREN_SESSION_KEY_FILE (zorunlu)
  …
connector-runner/
  database_url           EVREN_DATABASE_URL_FILE (zorunlu; giriş rolü evren_connector_svc)
  archive_key            EVREN_ARCHIVE_KEY_FILE (önerilir)
  <kaynak sırları>       connectors.yaml'daki *_file yolları (kaynak parolası/belirteci, geçit belirteci)
edge/   (TLS ters vekili; sahibi 0)
  tls.crt                kurum sertifikası (zincirle)
  tls.key                özel anahtar
```

Anahtar üretimi (bir kez, kasaya da konur):

```bash
docker compose run --rm --no-deps --entrypoint python api -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Oturum anahtarı (`session_key`), webhook anahtarı ve arşiv anahtarı Fernet anahtarıdır. Veritabanı giriş rollerinin
parolaları en az 24 karakterdir.

## 4. İlk kurulum

### 4.1 İmaj

İmaj kurumun derleme hattında `deploy/Dockerfile`'dan derlenir, taranır (Trivy; yüksek/kritik bulgu yok) ve kurum
kayıt defterine konur. Compose imajı **özetiyle** çeker (`EVREN_IMAGE=kayit.kurum.local/evren@sha256:…`); etiket
kullanılmaz. Kurumsal vekil arkasında derlemede CA paketi derleme sırrı olarak verilir (`EVREN_BUILD_CA_FILE`, docs/12).

### 4.2 Veritabanı (DBA)

1. `evren` veritabanı ve sahip rolü açılır. Sahip rolü şemayı kurar ve Evren'in grup rollerini (`evren_app_*`) açar;
   bu yüzden `CREATEROLE` ister. Süper kullanıcı gerekmez.
2. TLS zorunludur: bağlantı dizelerinde `sslmode=verify-full` ve `sslrootcert=/etc/evren/ca/kurum-ca.pem`.
   Ön denetim yerel olmayan sunucuda doğrulamasız bağlantıyı uyarıyla bildirir.
3. Servis giriş rolleri iki yoldan açılır:
   - **Göç açar:** `secrets/migrate/evren_api_svc` … dosyalarına parolalar konur; göç `LOGIN NOINHERIT` rolleri açar
     ve yalnız kendi grup rolünü verir. Parola sunucuya düz metin gitmez: göç aracı istemcide SCRAM-SHA-256
     doğrulayıcısını üretir ve onu gönderir (`log_statement=ddl` açıkken de günlükte parola görünmez; ADR-0097).
   - **DBA açar:** aynı adlarla ve aynı özelliklerle (`docs/12`, ADR-0016 madde 4). O zaman `migrate/` altında parola
     dosyası olmaz.
4. Her servisin `database_url` dosyası **kendi giriş rolüyle** yazılır. Sahip rolüyle bağlanan servisi ön denetim
   reddeder (en az yetki; `0003_security.sql`). Örnek:
   `host=db.kurum.local dbname=evren user=evren_api_svc password=… sslmode=verify-full sslrootcert=/etc/evren/ca/kurum-ca.pem`
5. Yedekleme ve WAL arşivi [docs/12 Kurulum (DBA ile)](12-operasyon-ve-olcek.md#kurulum-dba-ile)'deki gibi kurulur.

### 4.3 Kafka

- Konular `deploy/kafka/topics.txt`'teki ad, bölüm sayısı ve saklama süresiyle açılır; otomatik konu açma kapalıdır.
- Her servis ayrı kimlikle (SCRAM-SHA-512, `SASL_SSL`) bağlanır. Kullanıcı adları compose dosyasında sabittir; parolalar
  servisin sır klasöründe `kafka_password` dosyasındadır.
- İzinler (koddaki gerçek üretici ve tüketicilere göre; ADR-0017 madde 7):

| Kimlik | İzin | Konu / grup |
| --- | --- | --- |
| `evren-gateway` | Write, Describe | `evren.ingest.record.v1`, `evren.ingest.run.v1` |
| `evren-ingest` | Read, Describe | `evren.ingest.record.v1`; tüketici grubu `evren-reconciler` |
| `evren-ingest` | Write, Describe | `evren.dlq.v1` |
| `evren-worker` | Write, Describe | `evren.cmdb.ci.changed.v1`, `evren.cmdb.activity.v1`, `evren.audit.v1` |
| `evren-indexer` | Read, Describe | `evren.cmdb.ci.changed.v1`; tüketici grubu `evren-indexer` |
| Üreten üç kimlik | IdempotentWrite | küme (idempotent üretici, `acks=all`) |
| Kurum SIEM'i | Read, Describe | `evren.audit.v1`; kendi tüketici grubu |

### 4.4 OpenSearch

Güvenlik eklentisinde bir Evren kullanıcısı açılır. Yetkisi `evren-cmdb-ci*` dizinleri ve `evren-cmdb-ci` takma adı
üzerinde dizin açma, yazma, okuma ve takma ad değiştirmedir. Dizinleyici açılışta dizini kendisi kurar. API
OpenSearch'e yalnız okur; OpenSearch tanımlı değilse arama PostgreSQL'den yapılır (ön denetim bilgi verir).

### 4.5 Yapılandırma

```bash
cd /opt/evren
cp evren.env.example evren.env          # değerleri kendi ortamınıza göre değiştirin
cp compose.env.example .env             # EVREN_IMAGE, EVREN_SITE
```

- `.example` ile biten adresler ve sıfır GUID yer tutucudur. Değiştirilmeden kalırsa ön denetim hata verir.
- `# AD=…` satırları isteğe bağlıdır (ServiceNow görev kanalı, replika, GRC, e-posta, Teams, yapay zekâ modeli).
  Bir özellik kapalıysa ön denetim bunu bilgi olarak yazar; açmak için satırın başındaki `#` kaldırılır.
- `EVREN_PUBLIC_URL` ile `.env`'deki `EVREN_SITE` aynı adı gösterir.
- `connectors.yaml` Yönetim → Entegrasyonlar sihirbazının ürettiği bloklarla doldurulur. Sır değerleri değil, sır
  dosyalarının yolları yazılır (`/run/secrets/…`). `simulate` taşıyan örnek üretimde reddedilir.
- `integration_consumers` Evren'e belirteçle bağlanacak uygulamaları adıyla açar (ADR-0097). Satır başına
  `ad istemci-kimliği kapı[,kapı]`; kapılar `rest` (REST okuma), `table_api` (ServiceNow uyumlu Table API), `mcp`.
  Örnek: `grc-platformu 11111111-2222-4333-8444-555555555555 table_api`. Dosya yoksa ya da boşsa üç kapı da kapalıdır;
  ön denetim bunu bilgi olarak yazar, bozuk satırı hata olarak. `EVREN_INTEGRATION_CONSUMERS_FILE=/etc/evren/integration_consumers`.
  Sistem durumunda "Entegrasyon kapıları" hangi kapının kime açık olduğunu gösterir.

### 4.6 Ön denetim

```bash
sh preflight.sh
```

Her servis kendi konteyner ayarıyla iki katmanda denetlenir:

1. **Üretim kuralları:**
   - simülatör, düz HTTP, geliştirme girişi ve şifresiz Kafka/SMTP olmamalı;
   - zorunlu ayarlar tanımlı, yer tutucular değiştirilmiş olmalı;
   - sır dosyaları var, boş değil ve başkasına kapalı (0400) olmalı;
   - her servis kendi giriş rolüyle bağlanmalı;
   - bağlayıcı sır dosyaları da aynı kurallara uymalı.
2. **Servisin kendi yükleyicisi:** servis açılırken ne diyecekse o (ör. geçersiz oturum anahtarı).

Çıktıda sır değeri, parola ya da bağlantı adresi yoktur. Hata varsa çıkış kodu 1'dir.

`EVREN_ENV=production` iken aynı kurallar **her servis açılırken** de çalışır: hatalı yapılandırmayla servis açılmaz
(çıkış kodu 2, günlükte neden yazar). Şablon denetimi dosyasız da yapılabilir:
`python tools/preflight.py --env-file evren.env --no-files`.

### 4.7 Göç, başlatma, duman testi

```bash
docker compose run --rm migrate          # göçler + metadata tohumu + servis giriş rolleri
docker compose up -d                     # servisler + TLS ters vekili
docker compose ps                        # hepsi "healthy" olmalı
docker compose run --rm smoke            # duman testi
```

Duman testi **salt okunurdur**: kayıt yazmaz, oturum açmaz. Denetledikleri:

- **Kullanıcı adresi:**
  - canlılık ve hazırlık;
  - sertifika (geçerli mi, 30 günden az mı kaldı);
  - güvenlik başlıkları (`evren_core.web` ile birebir, HSTS);
  - oturumsuz API isteğinin 401 alması;
  - `/metrics`'in belirteçsiz açılmaması;
  - girişin Entra'ya yönlenmesi;
  - sunucu sürümünün sızmaması.
- **Alım geçidi:** TLS, canlılık, belirteçsiz isteğin reddi.
- **Veritabanı:** sistem durumu sayfasının bileşenleri, aynı hesapla. Göçler, servis nabızları, olay yayını, Kafka
  gecikmesi, yedekleme, değişim geçmişi, denetim izi mühürleri …

Bağlantı salt okunur oturumla açılır. Sonuç Yönetim → Sistem durumu ekranında da görülür.

### 4.8 İlk yönetici

Entra'da Evren uygulama rolleri ([docs/07](07-yetkilendirme.md)) kişilere ya da gruplara atanır. İlk Yetki yöneticisi
`Evren.IAMAdmin` rolüyle girer ve öteki rolleri panelden süreli olarak verir. Denetçi rolü görevler ayrılığı gereği ayrı
kişiye verilir.

Entra henüz bağlanmamışsa geçici olarak yerel giriş kullanılabilir (`EVREN_AUTH_MODE=local`; ön denetim uyarır,
ADR-0083):

```bash
docker compose run --rm migrate local-account bootstrap --username evren.yonetici --name "Kurulum Yöneticisi"
```

Komut yönetici bağlantısıyla (göç işinin sır klasörü) çalışır. Geçici parolayı bir kez gösterir; ilk girişte
değiştirilir. Entra bağlanınca kip `entra` olur, yerel girişler kapatılır (docs/07).

### 4.9 Veri paylaşımı tüketicileri (ITSM, GRC; ADR-0108)

Evren'in CI bilgisini postgres_fdw ile okuyacak uygulamalar bir istenen durum dosyasında tanımlanır
(`deploy/production/share-consumers.example.yaml`) ve yönetici bağlantısıyla uygulanır:

```bash
docker compose run --rm migrate share-consumers plan  --file /etc/evren/share-consumers.yaml
docker compose run --rm migrate share-consumers apply --file /etc/evren/share-consumers.yaml --by <kişi>
docker compose run --rm migrate share-consumers hint --name itsm
```

Tüketici rolü parolasızdır. DBA `pg_hba.conf`'a tüketici sunucusu için `hostssl evren evren_share_<ad> <ağ> cert`
satırını ekler ve kurum sertifika altyapısından CN'si rol adı olan istemci sertifikası verir. Tüketici tarafı komutlar
`hint` çıktısındadır ve docs/19'da anlatılır. Sistem durumu → Veri paylaşımı kartı tüketicileri ve kapsamlarını gösterir.

## 5. Yükseltme

Her sürüm notunda yeni göçler, yeni ya da kaldırılan ayarlar ve geri dönüş biçimi yazılır. Sıra her zaman aynıdır:

```bash
cd /opt/evren
# 1. Yeni paket dosyaları (compose.yaml, Caddyfile, şablonlar) ve yeni imaj özeti (.env'de EVREN_IMAGE)
diff evren.env.example evren.env         # yeni ayar var mı (bilinmeyen ayar ön denetimde uyarıdır)
sh preflight.sh                          # yeni imajla ön denetim
# 2. Yedek: veritabanı sunucusunda (docs/12) temel yedek ve doğrulama
#    python3 /opt/evren/tools/backup.py base && python3 /opt/evren/tools/backup.py verify
# 3. Göç (servisler çalışırken; göçler genişletme biçimindedir)
docker compose run --rm migrate
# 4. Servisler yeni imajla
docker compose up -d
# 5. Duman testi
docker compose run --rm smoke
```

- Göç defteri (`meta.schema_migration`) her göçü sürüm ve SHA-256 ile tutar. İçeriği değişmiş bir göçte durur.
- `docker compose run --rm migrate migrate --status` uygulanan ve bekleyen göçleri listeler.
- Kesintisiz yükseltme için servisler tek tek de yenilenebilir (`docker compose up -d --no-deps api`). Görev çalışanı ve
  ServiceNow replikası tek etkin örnek kilidiyle çalışır; iki örnek aynı anda iş yapmaz (ADR-0057).

## 6. Geri dönüş

Göçler **yalnız ileri** yazılır; "aşağı" betiği yoktur. Bunun yerine her göç **genişlet → daralt** biçimindedir. Yeni
sütun, tablo, görünüm ya da işlev eklenir; bir önceki sürümün kullandığı nesne aynı sürümde kaldırılmaz. Kaldırma en
erken bir sonraki sürümde, ayrı bir göçle yapılır. Bu yüzden iki yol vardır:

| Durum | Ne yapılır | Veri kaybı |
| --- | --- | --- |
| Yeni sürüm hatalı, göç **genişletme** idi (olağan durum) | `.env`'de `EVREN_IMAGE` önceki özete döner → `docker compose up -d` → duman testi. Önceki sürüm yeni sütunları görmez, çalışır | Yok |
| Göç **daraltma** içeriyordu ya da veri bozuldu | Belirli bir ana geri dönüş: `python tools/backup.py restore <yedek> --target <dizin> --time <an>` ([docs/12 Gerçek bir kurtarma](12-operasyon-ve-olcek.md#gerçek-bir-kurtarma)), sonra önceki imaj | O andan sonraki değişiklikler; kaynaklar bir sonraki çalışmada yeniden getirir |

- Sürüm notu hangi göçün daraltma olduğunu yazar. Daraltma içeren sürümden önce yedeğin tatbikatı yapılmış olmalıdır
  (`tools/backup.py drill`).
- Önceki imaja dönmeden önce göç defterine bakılır (`docker compose run --rm migrate migrate --status`). Önceki sürümün bilmediği göçler genişletme
  olduğu sürece sorun değildir.

## 7. İşletim notları

- **Günlükler:** `docker compose logs <servis>`; json-file, servis başına en çok 5 × 20 MB. Günlüğe sır yazılmaz.
  Kuruma iletim için Docker'ın günlük sürücüsü (syslog/journald) kurum standardına göre değiştirilir.
- **Sağlık:** her servisin sağlık denetimi vardır (`evren healthcheck <servis>`); Yönetim → Sistem durumu ekranı
  bütün bileşenleri gösterir. Prometheus `/metrics` belirteçle açılır (`EVREN_METRICS_TOKEN_FILE`).
- **Sır döndürme:**
  - Veritabanı parolası: kasadaki yeni parola `migrate/evren_*_svc` ve servisin `database_url` dosyasına yazılır →
    `docker compose run --rm migrate` → `docker compose up -d --force-recreate <servis>`.
  - Oturum anahtarı değişince açık oturumlar düşer.
  - GRC ve ServiceNow anahtarları her istekte dosyadan okunur; yeniden başlatma gerekmez.
- **Sertifika yenileme:** `secrets/edge/tls.*` değiştirilir → `docker compose restart edge`. Duman testi 30 gün kala
  uyarır.
- **Ölçek:** alım tüketicisi (`ingest`) bölüm sayısı (6) kadar örnekle çalışır. Geçit ve API yatay ölçeklenir. Görev
  çalışanı ve replika tek etkindir. Ayrıntı docs/12.

## 8. Kubernetes / OpenShift eşlemesi

| Compose | Kubernetes |
| --- | --- |
| Servis başına `command` | Servis başına Deployment (aynı imaj, `args: [api]` …) |
| `evren.env` | ConfigMap (`envFrom`) |
| Servis başına `environment` (Kafka kullanıcısı, port) | Deployment'ta `env` |
| `secrets/<servis>/` → `/run/secrets` | Servis başına Secret (ya da kasa CSI sürücüsü), `defaultMode: 0400`, `/run/secrets`'e bağlanır |
| `config/` → `/etc/evren` | ConfigMap → `/etc/evren` |
| `user`, `read_only`, `cap_drop`, `no-new-privileges` | `securityContext`: `runAsNonRoot`, `runAsUser: 10001`, `readOnlyRootFilesystem`, `capabilities.drop: [ALL]`, `allowPrivilegeEscalation: false`; `/tmp` için `emptyDir` |
| `healthcheck` | `livenessProbe`/`readinessProbe` (exec `evren healthcheck <servis>`; API'de HTTP `/readyz`) |
| `migrate` | Her sürümde Job (Helm ön yükleme kancası) |
| `smoke` | Sürüm sonrası Job (Helm test kancası) |
| `edge` (Caddy) | Ingress (kurum sertifikası); API Service yalnız küme içi |
| Geçidin 8089'u | Yalnız bağlayıcı ağına açık Service (LoadBalancer/NodePort) + NetworkPolicy |
| `evren` ağı | NetworkPolicy: API ← Ingress; servisler → PostgreSQL, Kafka, OpenSearch; dışarı yalnız ServiceNow, GRC, SMTP, kaynaklar |

## 9. Bilinen sınırlar (dürüstçe)

- Paket compose sözdizimiyle (`docker compose config`) ve CI'da üretim kuralları, şablon ve sıkılaştırma testleriyle
  doğrulandı. **Gerçek kurum altyapısına karşı kurulmadı**: kurum PostgreSQL'i, SASL/ACL'li Kafka ve güvenlik
  eklentili OpenSearch ilk kurulumda sınanır. Yerelde yalnız geliştirme yığını ve test sunucusu çalıştırıldı.
- Kubernetes karşılığı tablo olarak verildi. Helm şeması hedef ortam kesinleşince yazılır.
- Alım geçidinde karşılıklı TLS isteğe bağlıdır. Evren'in bağlayıcı çalıştırıcısı bugün istemci sertifikası sunmaz;
  kimlik belirteç + TLS'tir (ADR-0017).
- Duman testi Entra girişinin yönlendirmesini denetler; gerçek bir kullanıcıyla MFA'lı girişi denetlemez. İlk girişi
  kurulum ekibi elle yapar.
- Geri dönüşte daraltma göçü varsa veri, belirli ana geri dönüşle kurtarılır. O andan sonra elle yapılan değişiklikler
  yalnız denetim izi dışa aktarımından izlenebilir.
