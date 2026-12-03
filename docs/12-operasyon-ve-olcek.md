# 12 · Operasyon ve ölçek

## Hacim tahmini (40.000 sunucu + 100.000 ağ cihazı)

| Veri | Tahmin | Not |
| --- | --- | --- |
| Ana CI (sunucu + ağ cihazı + VM örneği) | ~180.000 | VM'ler ayrı CI |
| Ağ adaptörü + IP CI | 0,5–1 M | Sunucu adaptörleri ve IP'ler |
| Switch portu | 2–4 M | Başlangıçta CI değil (docs/02) |
| Yazılım kurulumu | 8–10 M | `cmdb_sam_sw_install`, hash bölümlü |
| İlişki | 10–20 M | |
| Günlük kaynak gözlemi | 5–10 M | Büyük kısmı değişmez → süzgeç |
| Günlük uzlaştırmaya giren | 50.000–500.000 | %1–5 |
| Denetim satırı | ~100 M/yıl | Aylık bölüm |

## Başlangıç kapasitesi (öneri)

Sentetik yük testi (aşağıda, 30.11.2026) tek 4 çekirdekli makinede alımın ve sorguların ölçeklendiğini gösterdi; bu donanımla üretim donanımında yinelenmeli.

| Bileşen | Düğüm | Kaynak |
| --- | --- | --- |
| PostgreSQL | 1 birincil + 1 senkron yedek (+ okuma replikası) | 16–32 vCPU, 128 GB RAM, NVMe, ≥ 2 TB |
| Kafka | 3 broker (KRaft) | 8 vCPU, 32 GB, 1 TB |
| OpenSearch | 3 düğüm | 8 vCPU, 32 GB, 1 TB |
| Valkey | 1 + yedek | 2 vCPU, 8 GB |
| Uygulama servisleri | api ×2, reconciler ×2–4, gateway ×2, sn-sync ×1, mcp ×1 | Yatay ölçeklenir |

## Yüksek erişilebilirlik ve felaket kurtarma

RPO ve RTO iş etki analiziyle kesinleşir (ISO 22301). Başlangıç hedefleri `evren_core.backup.BackupPolicy`'de tanımlıdır; Sistem Durumu ve uyarılar bu değerleri kullanır (ADR-0057):

| Hedef | Değer | Karşılığı |
| --- | --- | --- |
| RPO (site kaybı) | 15 dakika | Sürekli WAL arşivi; `archive_timeout = 300` |
| RPO (aynı sitede yük devri) | ≈ 0 | Senkron yedek (`synchronous_commit = on`) |
| RTO | 4 saat | Aylık tatbikatta ölçülür |
| Temel yedek | Günde bir | `tools/backup.py base` (zamanlanmış) |
| Geri yükleme tatbikatı | Ayda bir | `tools/backup.py drill` |

CMDB çökerse ServiceNow replikası okunmaya devam eder.

### Neyin yedeği alınır

| Bileşen | Kayıt sistemi mi | Kurtarma |
| --- | --- | --- |
| PostgreSQL | Evet (tek) | Temel yedek + WAL arşivi → belirli bir ana dönüş |
| Kafka | Hayır | Konular yeniden kurulur (`deploy/kafka/create-topics.sh`); `tools/backup.py outbox-replay --since ZAMAN` olayları yeniden yayına alır. Uzlaştırılmamış alım kayıtları için bağlayıcı yeniden çalıştırılır veya ham yük arşivinden yeniden işlenir (ADR-0024). |
| OpenSearch | Hayır | `python -m evren_indexer --reindex` (yeni dizin + atomik takma ad) |
| Ham yük arşivi, yedek deposu | Ayrı depo | Kurumun depolama yedeği; anahtarlar sır kasasında, depodan ayrı |

### Kurulum (DBA ile)

1. Anahtar üretilir ve kurum sır kasasına konur:

   ```bash
   python tools/backup.py keygen --out /run/secrets/evren-backup.key
   ```

   Anahtar yedekle aynı yerde durmaz. Anahtar kaybı yedeğin kaybıdır.
2. Yedek hesabı oluşturulur: `CREATE ROLE evren_backup LOGIN REPLICATION IN ROLE evren_app_backup;`. pg_hba'da bu hesaba `replication` izni verilir. Bağlantı dizgesi dosyaya yazılır (`EVREN_BACKUP_DSN_FILE`); parola varsa yalnızca o dosyadadır.
3. PostgreSQL'de WAL arşivi açılır:

   ```
   archive_mode = on
   archive_timeout = 300
   archive_command = 'python3 /opt/evren/tools/backup.py --repo /yedek/evren --key-file /run/secrets/evren-backup.key wal-push %p %f'
   ```

4. Temel yedek günde bir alınır, eski yedekler haftada bir temizlenir, tatbikat ayda bir yapılır (cron veya kurum zamanlayıcısı):

   ```bash
   python tools/backup.py base
   python tools/backup.py prune --keep 7
   python tools/backup.py drill --run-as postgres
   ```

Kurumun standart aracı (ör. pgBackRest) kullanılıyorsa 1–4 yerine o araç kurulur. Tatbikatta o araçla geri yüklenen kopya Evren denetimlerinden geçirilir ve sonuç aynı yere yazılır:

```bash
python tools/backup.py check --restored-dsn-file /run/secrets/geri-yuklenen.dsn --label <yedek> --seconds <süre>
```

### Tatbikat ne denetler

`drill`:

- Yedeği boş bir dizine açar ve geçici kümeyi yalnızca özel bir soketle başlatır (ağ dinlenmez).
- Kurtarma bitince şunları denetler:
  - kurtarma tamamlandı mı;
  - yedekteki göçlerin hepsi var mı ve bu sürümle uyumlu mu;
  - CI'lar okunabiliyor mu;
  - WAL arşivinin sonuna kadar ilerlendi mi;
  - geri dönülen an;
  - denetim izi mühür zinciri.
- Süreyi (RTO) ölçer ve sonucu `ops.backup_event`'e yazar.

Arşivde boşluk varsa PostgreSQL hata vermeden erken yükselir. Tatbikat bunu "WAL arşivinin sonuna kadar" denetimiyle yakalar.

### Gerçek bir kurtarma

1. **Geri yükleme.** Hedef dizin boş olmalıdır. Küme başlatılınca kurtarma WAL arşivinden ilerler ve kendiliğinden yükselir.

   ```bash
   python tools/backup.py restore <KİMLİK> --target /var/lib/postgresql/16/main --time 2026-11-30T14:00:00+03:00
   ```

2. **Uygulamayı başlatmadan önce:** geri yüklenen kopyada `check` çalıştırılır. Sonra Kafka konuları kurulur ve kesinti anından itibaren `outbox-replay` yapılır. Son olarak dizinleyici `--reindex` ile çalıştırılır.
3. **Kaynaklar yeniden çalıştırılır.** Geri dönülen andan sonra kaynaklarda olan değişiklikler, kaynakların bir sonraki çalışmasıyla gelir (uzlaştırma aynı girdide aynı sonucu verir). Elle yapılmış ve kaybolmuş değişiklikler ancak denetim izi dışa aktarımından (SIEM) izlenebilir.

### Değişim geçmişinin saklanması ve arşivi (ADR-0058)

Büyüyen geçmiş tabloları ve saklama süreleri `metadata/retention.yaml`'dadır (yükleyici `meta.retention_policy`'ye yazar):

| Tablo | Çevrimiçi | Arşiv | Not |
| --- | --- | --- | --- |
| `audit.ci_change` (CI değişim geçmişi) | 24 ay | 10 yıl | Aylık bölümlü; bölümler 3 ay önceden açılır |
| `audit.security_event` (güvenlik ve yönetim olayları) | 24 ay | 5 yıl | Kişi ve IP: kişisel veri |
| `gov.task_event` (görev olayları) | 36 ay | 10 yıl | |
| `events.outbox` (olay kaydı) | 30 gün | — | Türetilmiş; yalnızca yayımlanmış olay silinir |

Süreler başlangıç önerisidir; kurumun saklama ve imha politikasıyla (KVKK) kesinleşir.

- **Görev çalışanı** saatte bir bölümleri önceden açar ve süresi dolmuş yayımlanmış olayları siler. Bir ayın kayıtları bölüm açılmadan varsayılan bölüme düşmüşse, bölüm yine açılır ve kayıtlar aynı kimlikle taşınır. Gelecek ayın bölümü yoksa `gecmis_bolumu_yok` uyarısı açılır.
- **Arşiv aracı** ayda bir zamanlanır. Arşiv hesabı `evren_app_archive` üyesidir: geçmişi okur, golden record'u okuyamaz.

  ```bash
  python tools/backup.py history-archive --purge
  python tools/backup.py history-verify
  python tools/backup.py history-prune --dry-run
  ```

  - `history-archive`: Çevrimiçi süresi dolan ayı en eskiden başlayarak şifreli arşive alır (yedek anahtarı ve deposu). Arşivi o ayın mühürleriyle karşılaştırır. Ancak doğrulanmışsa `audit.history_purge` ile kaldırır. Veritabanı süreyi, mühür hizasını, en eskiden başlamayı ve arşiv kaydını kendisi denetler.
  - `history-verify`: Arşivleri yeniden doğrular.
  - `history-prune`: Arşiv süresi dolanı imha eder ve imha kaydı tutar (KVKK periyodik imha). Önce `--dry-run` ile bakılır.
- **Zaman içinde sorgu** çevrimiçi ufka kadar çalışır. Daha eski bir an sorulursa API ve arayüz "arşivde" der; arşivlenmiş dönemin mühür zinciri yine doğrulanır.

### Yüksek erişilebilirlik

- **PostgreSQL:** kurum standardı (Patroni veya eşdeğeri) ile bir birincil ve bir senkron yedek; uzak sitede asenkron yedek veya WAL arşivinden geri yükleme. Servisler sanal adrese veya çok sunuculu bağlantı dizgesine bağlanır (`host=pg1,pg2 target_session_attrs=read-write`). Yük devrinde servisler geri çekilmeli yeniden bağlanır.
- **Yatay ölçeklenen servisler:** API, alım geçidi, alım tüketicisi, dizinleyici, uzlaştırıcı, bağlayıcı çalıştırıcı (iş kilitleri: `SKIP LOCKED`, danışma kilidi).
- **Tek etkin örnekli servisler:** görev çalışanı ve ServiceNow replikası. Oturum düzeyindeki danışma kilidiyle (`evren_core.leader`) aynı anda yalnızca bir örnek iş yapar; ikinci örnek bekler. Etkin örnek düşerse bekleyen örnek en geç bir yoklama aralığında devralır. Sistem Durumu etkin ve bekleyen örnekleri gösterir.
- **Kafka:** 3 replika, `min.insync.replicas=2`. **OpenSearch:** 3 düğüm. İkisi de kayıt sistemi değildir.

## Gözlemlenebilirlik

- **Metrikler (OpenTelemetry):**
  - Kaynak başına kayıt, değişim ve hata.
  - Devre kesici durumu.
  - Uzlaştırma gecikmesi ve kuyruk derinliği.
  - Eşleştirme kuyruğu yaşı.
  - sn-sync bekleyen ve hata sayısı.
  - API gecikmesi (p95).
- **Loglar:** yapılandırılmış JSON, korelasyon kimliği; sır ve kişisel veri yok.
- **Alarmlar:**
  - Devre kesici OPEN.
  - Eşleştirme kuyruğu 3 günden eski.
  - sn-sync hata oranı.
  - Denetim tetikleyicisi ihlal denemesi.
  - Break-glass kullanımı.
- **Uzlaştırıcı çalışanı (F0-10, ADR-0013):** `ingest.worker_heartbeat` son görülme, işlenen ve başarısız istek sayısı; `/api/v1/summary` → `worker` (durum `ok`/`stale`/`none`, bekleyen istekler). Alarm önerisi: bekleyen istek varken çalışan 2 tarama aralığından uzun süre görülmüyor; başarısız istek sayısı artıyor.
- Evren kendi altyapısını kendi CMDB'sinde CI olarak tutar.

### Bugün hazır olan (U8.9, ADR-0040)

- **`/metrics` (Prometheus metin biçimi):** API'de; `EVREN_METRICS_TOKEN_FILE` ile açılır, `Authorization: Bearer` ister.
  Kurumun Prometheus'u, Grafana Agent'ı veya OpenTelemetry Collector'ı (prometheus alıcısı) kazır. Yeni bağımlılık yok.
  - `evren_http_requests_total{method,route,status}`, `evren_http_request_duration_seconds` (rota şablonu; kişi yok).
  - `evren_service_up{kind}`, `evren_kafka_consumer_lag{kind}`, `evren_outbox_backlog`,
    `evren_outbox_oldest_age_seconds`, `evren_alerts_firing{severity}`, `evren_tasks_open`, `evren_tasks_overdue`,
    `evren_findings_open`, `evren_audit_seal_age_seconds`, `evren_notification_deliveries{status}`, `evren_db_up`.
  - Dış alarm önerisi: `evren_service_up{kind="governance"} == 0` (uyarıları görev çalışanı değerlendirir; o durunca
    Evren içi uyarı açılamaz), `evren_db_up == 0`.
- **Platform uyarıları:** `metadata/alerts.yaml` kuralları (servis yanıt vermiyor, Kafka'ya ulaşılamıyor, tüketici
  gecikmesi, olay yayını birikmesi, devre kesici açık, çalıştırma isteği alınmıyor, görev teslim edilemiyor, denetim
  mührü gecikti/bozuk). Koşul süre boyunca sürerse ateşlenir, rollere bildirilir, olay omurgasına (`ops.alert.*`)
  gider; Platform operatörü gerekçeyle onaylar; koşul kalkınca çözülür. Sistem Durumu → Uyarılar.
- **Bildirimler:** uygulama içi (zil), e-posta (SMTP, `EVREN_SMTP_*`) ve Teams (iş akışı gelen web kancası,
  `EVREN_TEAMS_WEBHOOKS_FILE`). Sırlar yalnızca görev çalışanının sır dosyalarında.
- **ServiceNow replikası (sn-sync, ADR-0042):** `evren sn-sync`, giriş rolü `evren_sync_svc` → `evren_app_sync`.
  ServiceNow adresi ve kimliği `EVREN_SN_REPLICA_URL` + `EVREN_SN_REPLICA_TOKEN_FILE` (veya kullanıcı + parola dosyası),
  `EVREN_SN_REPLICA_CA_FILE`; istek başına `EVREN_REPLICA_BATCH` (25), tur başına `EVREN_REPLICA_LIMIT` (500) CI. Mod ve
  toplu değişiklik sınırı panelden. İlk yükleme önce gölge modda denenir, sonra onayla sınıf sınıf ve gece penceresinde
  etkinleştirilir (IRE kapasitesi). Sistem Durumu'nda "ServiceNow replikası (sn-sync)"; dışarıdan
  `evren_service_up{kind="sn_sync"}` izlenir.
- **Olay abonelikleri (imzalı webhook, ADR-0059):** teslimi görev çalışanı yapar; kaynak olay kaydıdır, Kafka
  gerekmez. Abonelik sırrı veritabanında şifreli durur; şifreleme anahtarı API'ye ve görev çalışanına **aynı dosyadan**
  verilir. Dosya kurum sır kasasından bağlanır, depoya ve imaja konmaz.
  - Anahtar üretimi:

    ```bash
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    ```

  - Ortam değişkenleri:

    | Değişken | Nerede | Anlam |
    | --- | --- | --- |
    | `EVREN_WEBHOOK_KEY_FILE` | api, governance | Abonelik sırlarını şifreleyen anahtar |
    | `EVREN_WEBHOOK_ALLOWED_HOSTS` | api, governance | Özel ağ adresine çözülmesine izin verilen alıcı adları (virgülle; tam ad veya `.alan.local` soneki) |
    | `EVREN_WEBHOOK_CA_FILE` | governance | Kurum iç CA paketi (iç alıcının sertifikası için) |

  - Anahtar yoksa abonelik oluşturulmaz, teslim yapılmaz. Sistem Durumu görev çalışanında "Olay abonelikleri
    (webhook): kapalı (anahtar yok)" gösterir.
  - Anahtar değişirse kayıtlı sırlar açılamaz ve abonelikler askıya alınır. Sırları panelden yenileyin ve alıcılara
    yeniden girin.

- **API oturumlarında JIT kapalı.** API havuzundaki her bağlantı `SET jit = off` ile açılır. API'nin sorguları kısa
  (milisaniyeler); istatistik eskiyken maliyet tahmini JIT eşiğini aşınca derleme 1–5 saniye sürüp sorguyu zaman
  aşımına düşürüyordu (A1.5). Görev çalışanı ve uzlaştırıcı gibi uzun çalışan işler veritabanı ayarını kullanır.

- **GRC Platformu aktarımı (ADR-0061).** Görev çalışanı, bağlı kontrollerin sonucunu ve kanıtını GRC Platformu'na
  gönderir. Ayar yoksa aktarım "kapalı"dır; bağlar kurulabilir, gönderim adres tanımlanınca başlar.

    | Değişken | Nerede | Anlam |
    | --- | --- | --- |
    | `EVREN_GRC_URL` | governance | GRC Platformu adresi (https; düz http yalnız `EVREN_GRC_ALLOW_HTTP=1`) |
    | `EVREN_GRC_API_KEY_FILE` | governance | GRC makine anahtarı (`TEDARIK_API_KEY`, en az 32 karakter); her istekte okunur, döndürmede yeniden başlatma gerekmez |
    | `EVREN_GRC_CA_FILE` | governance | Kurum iç CA paketi |
    | `EVREN_GRC_SIMULATE` | governance | Yalnız geliştirme: bellek içi GRC simülatörü |

  - Sistem Durumu'nda "GRC Platformu aktarımı" bileşeni kipi, bekleyen ve reddedilen gönderimleri gösterir.
  - GRC'deki kontrol listesi saatte bir okunur. Yeni bir otomatik kontrol açıldıysa panelde bir saat içinde görünür.
  - GRC tarafında (öneri, ADR-0061): Evren'den sonuç alacak kontroller `execution_mode=automatic` olmalı. CMDB
    senkronu için Entra uygulama kaydı ve belirteç dosyasını yenileyen zamanlanmış iş gerekir (docs/08).
  - Güvenlik duvarında görev çalışanından alıcılara giden 443 açılır. Teslim geçmişi 30 gün tutulur
    (`metadata/retention.yaml`).
  - Sistem Durumu'nda "Olay abonelikleri" bileşeni vardır. Askıya alınan abonelik `webhook_askida` uyarısını açar.

- **Maruziyet yönetimi (ADR-0062).** Ayar `metadata/exposure.yaml`'dadır (değişiklik setiyle yayınlanır): duruş kaynağı
  rolü, görev eşiği (`task_band`), gözlem tazeliği (`max_age_days`), kademe süreleri, görev başlığı ve talimatı, tur
  sınırı, isteğe bağlı kanal (`channel: evren` görevleri dış kanallara çıkarmaz). Dosya yoksa görevler kapalıdır;
  liste ve CMDB-07 yine hesaplanır.
  - Defender uygulama kaydına `Vulnerability.Read.All` (yalnız okuma) eklenir; yönetici onayı gerekir. İzin yoksa
    bağlayıcı uyarı yazar ve sayılar bilinmiyor kalır, makine envanteri yine gelir.
  - Görev çalışanı maruziyet adımını beş dakikada bir çalıştırır; nabızda (`exposure`) açılan, kapanan ve iptal edilen
    görev sayısı ve kararın durumu (`ok` / `kesin değil`) görünür. Kısıtlı veri nabza girmez.
  - Büyük kurulumda zafiyet ucu makine × zafiyet × yazılım satırı döndürür (40.000 sunucuda milyonlar olabilir);
    bağlayıcı yalnız sayar. Süre ölçümü canlı kabulde (U10); gerekirse toplu dışa aktarma ucuna geçilir.

## Dağıtım

Kurum ortamına kurulum, yükseltme ve geri dönüş adım adım **[docs/17](17-kurulum-ve-yukseltme.md)**'dedir
(ADR-0093). Özet:

- Başvuru biçimi VM üzerinde Docker Compose'tur (`deploy/production`). Kubernetes/OpenShift aynı sözleşmenin
  karşılığıdır (docs/17 bölüm 8). Her iki durumda:
  - imaj taranmış ve özetle sabit;
  - root olmayan kullanıcı, salt okunur kök dosya sistemi, bütün yetkiler bırakılmış;
  - sırlar servis başına klasörde, dosya olarak;
  - ağ servis bazında sınırlı; kullanıcıların tek girişi TLS ters vekili.
- `EVREN_ENV=production` iken her servis açılmadan önce üretim kurallarını denetler, hata varsa açılmaz. Kurulumdan
  önce ön denetim (`deploy/production/preflight.sh`), sonra salt okunur duman testi (`evren smoke`).
- Göçler sürüm kontrollüdür ve **yalnız ileri** yazılır; geri alma betiği yoktur. Yıkıcı değişiklikler iki sürümde
  yapılır: önce genişlet, sonra daralt. Olağan geri dönüş önceki imaj özetidir. Daraltmadan sonra geri dönüş belirli
  ana geri yüklemedir (yukarıda "Gerçek bir kurtarma").
- Ortamlar: geliştirme → test → ön üretim → üretim. Ön üretimde anonimleştirilmiş veri kullanılır.

### Bugün hazır olan (U1, ADR-0016)

Aşağıdaki sözleşme dağıtım biçiminden bağımsızdır ve CI'da her değişiklikte sınanır. Üretim paketi bu sözleşmenin üstündedir (docs/17).

| Parça | Ne | Nerede |
| --- | --- | --- |
| İmaj | Tek Evren imajı; komut servisi seçer: `api`, `gateway`, `worker`, `ingest`, `migrate`, `connector`, `demo`, `healthcheck <servis>`, `preflight`, `smoke`. uid 10001, hash'li bağımlılıklar, temel görüntü özetle sabit | `deploy/Dockerfile`, `deploy/evren.py` |
| Alım geçidi | Bağlayıcıların tek giriş noktası (`/ingest/v1`). TLS (`EVREN_GATEWAY_TLS_CERT_FILE`/`_KEY_FILE`), mTLS için `EVREN_GATEWAY_TLS_CLIENT_CA_FILE`. Ağa TLS'siz açılmaz. Yatay ölçeklenir (hız sınırı örnek başına) | ADR-0017 |
| Alım tüketicisi | `evren ingest`: `evren.ingest.record.v1` tüketici grubu (`evren-reconciler`). En fazla bölüm sayısı (6) kadar örnek paralel çalışır; aynı nesneyi anlatan farklı kaynak kayıtları kimlik kilidiyle sıraya girer, mükerrer CI açılmaz. Kayıtlar 20'lik işlemlerle uygulanır (kayıt başına kayıt noktası) | ADR-0017, ADR-0048 |
| Arama dizinleyicisi | `evren indexer`: `evren.cmdb.ci.changed.v1` (grup `evren-indexer`) → güncel CI → OpenSearch `evren-cmdb-ci` takma adı. Açılışta dizini doğrular/kurar; `evren indexer --reindex` tam yeniden dizinleme (kesintisiz). Giriş rolü `evren_indexer_svc` → `evren_app_indexer` | ADR-0018 |
| Çalışan | `evren worker`: insan istekleri, çalışma kapanışı, outbox → Kafka. Birden çok örnek güvenli (`SKIP LOCKED`) | ADR-0013, ADR-0017 |
| Göç | Bir kez çalışan iş. Göçler `meta.schema_migration` defterine (sürüm + SHA-256) yazılır; içeriği değişmiş göçte durur. Metadata tohumu ve servis giriş rolleri de bu işte | `tools/migrate.py` |
| Veritabanı bağlantısı | Servis başına giriş rolü (`evren_api_svc`, `evren_worker_svc` …), NOINHERIT, yalnızca kendi grup rolü | ADR-0016 madde 4 |
| Sırlar | `EVREN_DATABASE_URL_FILE`, `EVREN_SESSION_KEY_FILE` (+ Entra'da istemci sırrı dosyası); servis başına parola dosyası `<dizin>/<giriş rolü>` | kurum sır kasası → dosya |
| Sağlık | API: `/readyz` (veritabanı erişimi), `/healthz`. Çalışan: nabız dosyası (`EVREN_WORKER_HEALTH_FILE`) + `ingest.worker_heartbeat` | `deploy/evren.py healthcheck` |
| Kafka | KRaft; otomatik konu açma kapalı; konular, bölüm sayısı ve saklama süresi `deploy/kafka/topics.txt`'te. İstemci: `EVREN_KAFKA_BOOTSTRAP`, `EVREN_KAFKA_SECURITY_PROTOCOL` (varsayılan `SASL_SSL`), `EVREN_KAFKA_USERNAME` + `EVREN_KAFKA_PASSWORD_FILE`, `EVREN_KAFKA_CA_FILE`; `PLAINTEXT` yalnızca `EVREN_KAFKA_ALLOW_PLAINTEXT=1` ile | ADR-0017 |
| OpenSearch | Tek düğüm (geliştirme). İstemci: `EVREN_OPENSEARCH_URL` (https), `EVREN_OPENSEARCH_USERNAME` + `EVREN_OPENSEARCH_PASSWORD_FILE`, `EVREN_OPENSEARCH_CA_FILE`; düz HTTP yalnızca `EVREN_OPENSEARCH_ALLOW_HTTP=1`. API'de tanımlı değilse arama PostgreSQL'e düşer | ADR-0018 |

Geliştirme yığını (yalnızca 127.0.0.1):

```bash
python tools/dev_stack.py up --demo    # sırlar → imaj → göç → demo verisi → Kafka konuları → servisler
python tools/dev_stack.py smoke        # uçtan uca duman testi (CI "Yığın" işiyle aynı)
python tools/dev_stack.py status       # servis durumları; logs [servis] ile günlükler
python tools/dev_stack.py down         # durdur; --volumes veriyi de siler
```

| Adres | Servis |
| --- | --- |
| http://127.0.0.1:8088 | Evren arayüzü ve API (dev oturumu) |
| 127.0.0.1:55432 | PostgreSQL (`evren`; parola `deploy/secrets/pg_owner_password`) |
| http://127.0.0.1:8089/ingest/v1 | Alım geçidi (bağlayıcılar; belirteç: `docker compose -f deploy/compose.dev.yaml run --rm migrate connector issue …`) |
| 127.0.0.1:59092 | Kafka (dış dinleyici) |
| http://127.0.0.1:59200 | OpenSearch |

- **TLS denetimli kurumsal vekil sunucu arkasında derleme:** `EVREN_BUILD_CA_FILE=/yol/kurum-ca.pem python tools/dev_stack.py up`. CA yalnızca bağımlılık kurulum adımına derleme sırrı olarak bağlanır; imaja yazılmaz.
- **Debian güvenlik güncellemeleri** derlemede zorunludur; depoya erişilemezse derleme durur. Debian deposuna erişimi olmayan geliştirme makinesinde: `EVREN_BUILD_OS_UPDATES=0` (yalnızca geliştirme; CI'daki Trivy imaj kapısı bu imajı kabul etmeyebilir).
- **Görüntü güncelleme:** `python tools/dev_stack.py digests --pull` sabit özetle bugünkü özeti karşılaştırır. Yeni özet tek değişiklik olarak yazılır ve incelenir.
- **Psql ile kurulmuş mevcut veritabanı:** `python tools/migrate.py --baseline 0011_change_sets` (veritabanına son uygulanan göç) o sürüme kadarki göçleri bir kez deftere alır; sonrasında `python tools/migrate.py` yalnızca yeni göçleri uygular.
- **Geliştirme kolaylıkları üretimde yoktur:** dev oturumu (`EVREN_DEV_CONTAINER`), Kafka düz metin, OpenSearch güvenlik eklentisi kapalı. Üretimde Entra, Kafka SASL/TLS + konu ACL'leri, OpenSearch güvenlik eklentisi + TLS zorunludur.

## Yük testi (F1-20, 30.11.2026)

`tools/load_test.py` boş bir veritabanında sentetik kaynak kayıtlarını gerçek uzlaştırıcıdan geçirir: kimlik çözümleme, uzlaştırma, denetim izi ve outbox. Paralel çalışanlar Kafka bölümü gibi davranır: kayıt `<kaynak>:<anahtar>`'a göre (bağımlı kayıt ana kaydının anahtarına göre, ADR-0050) bölümlenir ve her çalışanın kendi bağlantısı olur. Kaynaklar karışık gelir, her bağlayıcının kendi sırası korunur. Kafka ve alım geçidi bu ölçümün dışındadır.

```bash
python tools/load_test.py --servers 40000 --network 100000 --workers 4 --report build/load-test.json
python tools/load_test.py --reuse --report build/load-test-yeniden.json   # aynı veride görev çalışanı ve API (dizin değişikliğinden sonra)
```

**Hacim.** 40.000 sunucu ve 100.000 ağ cihazı. Kapsama oranları:

| Kaynak | Sunucular | Ağ cihazları |
| --- | --- | --- |
| ServiceNow (sys_id ile ilk yükleme) | %90 | %60 |
| Keşif | %100 | — |
| Ağ | — | %100 |
| İzleme | %85 | %50 |
| Uç nokta güvenliği | %90 | — |

Toplam 356.000 kaynak kaydı, 140.000 CI ve 718.000 değişim satırı (veritabanı 1,4 GB). Kaynak başına altı geçmiş çalışma tohumlanır, böylece devre kesici taban çizgisiyle karar verir.

**Ortam.** 4 vCPU ve 15 GB'lık geliştirme konteyneri. Uygulama ve PostgreSQL 16 aynı makinededir. Ayarlar varsayılandır: `shared_buffers` 128 MB, `synchronous_commit` açık. Üretim boyutlandırması değildir; önerilen kapasite yukarıdaki tablodadır.

### Sonuçlar (4 çalışan, 20 kayıtlık işlem)

| Aşama | Kayıt | İlk ölçüm | İyileştirmeden sonra |
| --- | --- | --- | --- |
| ServiceNow ilk yükleme | 96.000 | 183 sn · 524 kayıt/sn | 177 sn · 542 kayıt/sn |
| Birinci gün: keşif, ağ, izleme, uç nokta güvenliği aynı anda | 260.000 | 1.174 sn · 221 kayıt/sn | 431 sn · 603 kayıt/sn |
| Günlük tekrar, değişiklik yok (izleme) | 84.000 | 24 sn · 3.447 kayıt/sn | 23 sn · 3.588 kayıt/sn |
| Günlük tekrar, %5 değişti (keşif) | 40.000 | 26 sn · 1.561 kayıt/sn | 24 sn · 1.686 kayıt/sn |
| Toplam alım | 480.000 | 1.432 sn | 679 sn |
| Çalışma kapanışı (devre kesici, görülmeyenler) | çalışma başına | ≤ 0,3 sn | ≤ 0,3 sn |
| Kapsam kuralı (28.000 üretim sunucusu, 3.600 bulgu, öncelikli görev) | — | 611 sn | 36 sn |
| CMDB sağlık ölçümü | — | 0,4 sn | 0,5 sn |

**Bütünlük.** İki koşuda da her sentetik nesne tek CI çıktı: 140.000 CI, aynı adı taşıyan ikinci CI yok, eşleştirme kuyruğunda bekleyen kayıt yok. Yeniden deneme olmadı, bütün devre kesiciler OK verdi. Birinci gün dört kaynak aynı anda gönderdiği için aynı sunucunun kayıtları farklı çalışanlara düştü; mükerrer çıkmaması kimlik kilidinin (ADR-0048) sonucudur.

**API gecikmesi** (istek içi, iyileştirmeden sonra; 30 tekrar, p50 / p95):

| Uç nokta | p50 | p95 |
| --- | --- | --- |
| CI listesi, ilk sayfa | 11 ms | 13 ms |
| CI listesi, sınıf süzgeci | 49 ms | 65 ms |
| CI listesi, ad süzgeci (`q`) | 100 ms | 119 ms |
| CI listesi, kaynak süzgeci | 190 ms | 238 ms |
| CI ayrıntısı | 11–13 ms | 14–23 ms |
| Kapsam dosyası | 11 ms | 15 ms |
| Etki analizi (yukarı, derinlik 4) | 9 ms | 11 ms |
| Kalite bulguları (ilk 100) | 166 ms | 224 ms |
| Kural merkezi etkisi (7 gün) | 811 ms | 870 ms |

### Bulunan ve düzeltilen

Ayrıntı ve gerekçe ADR-0048'dedir.

1. **Paralel tüketicide mükerrer CI riski.** Kilit yalnız kaynak anahtarındaydı. Bağı olmayan kaydın kimlik anahtarlarına işlem kilidi eklendi.
2. **Kayıt başına işlem onayı.** Tüketici artık 20 kayıtlık işlem kullanır, her kayıt kendi kayıt noktasındadır. Tek çalışanla değişmeyen tekrar 384'ten 768 kayıt/sn'ye çıktı. 200 kayıtlık işlem paralel birinci günü sıraya sokuyordu (4 çalışanla 105 kayıt/sn).
3. **Aday başına profil sorgusu.** Profiller artık tek sorguda okunur.
4. **Ortak ad öneki.** Tek önek 100.000 satır taşıyordu; önek başına 50 aday sınırı kondu.
5. **Kapsam kuralının mükerrer ipucu.** Kısa ad karşılaştırması dizinsizdi; ifade dizini eklendi (göç 0047).
6. **CI listesinin sıralaması.** Sıralama için dizin yoktu; ad sırası dizini eklendi (göç 0047).
7. **Süzülmüş liste dizinden yürüyordu.** Süzgeç varken artık önce süzülür, sonra sıralanır.

### Bağımlı CI hacmi (S1.3, F1-23, ADR-0050)

`--dependents 8`: keşif kaynağı her sunucu için 8 bağımlı kayıt gönderir (4 çalışan yazılım, 4 dosya sistemi). 10.000 sunucu, 80.000 bağımlı kayıt, 4 çalışan, aynı makine. Komut:

```bash
python tools/load_test.py --servers 10000 --network 0 --dependents 8 --workers 4 --skip-api --skip-governance
```

| Aşama | Kayıt | Uygulama | Çalışma kapanışı |
|---|---|---|---|
| Birinci gün (keşif + bağımlılar, izleme, uç nokta güvenliği aynı anda) | 107.500 | 201 sn (535 kayıt/sn) | 83 sn |
| Tekrar: keşif, %5 değişti | 90.000 | 49 sn (1.856 kayıt/sn) | 40 sn |

- Bütünlük: her sunucuda 8 bağımlı CI (80.000), mükerrer yok, ana kaydını bekleyen kayıt yok.
- **Bulunup düzeltilen:** İlk koşuda kaynaklar tamamen karışık gönderiliyordu ve bağımlı kayıt kendi anahtarıyla bölümleniyordu. Bu yüzden 40.080 bağımlı kayıt ana sunucusundan önce işlendi ve çalışma kapanışında tek iş parçacığıyla çözüldü (408 sn).
  - Düzeltme: bağımlı kayıt Kafka'ya ana kaydının anahtarıyla gönderilir (`partition_key`). Böylece ana kaydıyla aynı bölümde, bağlayıcının sırasıyla (önce ana kayıt) işlenir. Eski anahtarla gelmiş mesaj da kabul edilir.
  - Yük testi artık kaynakları karıştırırken her bağlayıcının kendi sırasını korur.
  - Sonuç: bekletme 0, birinci günün toplam süresi 542 → 284 sn.
- **Kalan darboğaz giderildi (F1-33, S1.8, ADR-0056):** Çalışma kapanışı kaynak ilişkilerini ilişki başına yazıyordu. Artık hedefler tek sorguda çözülüyor; ilişkiler, bildirenler, değişim kayıtları ve olaylar toplu yazılıyor; değişmeyen satır yazılmıyor. Aynı ortamda yeniden ölçüldü:

  | Aşama | Önce | Sonra |
  |---|---|---|
  | Birinci gün kapanışı (40.000 ilişki) | 68,7 sn | 10,5 sn |
  | Tekrar kapanışı (keşif, %5 değişti) | 21,3 sn | 4,3 sn |

  Sonuç birebir aynı: 40.000 ilişki ve bildiren, 80.000 ilişki değişim kaydı ve olay; toplam değişim kaydı iki koşuda eşit (439.500). Yukarıdaki tablonun 83/40 sn değerleri S1.3 koşusuna aittir; ortam yükü farklıydı.

### Sınırlar (dürüstçe)

- Veri sentetiktir. Adlar düzenlidir (`lt-srv-…`, `lt-net-…`). Gerçek veride kirli ad, eksik seri ve yeniden kullanılan IP kuyruğu ve aday sayısını artırır. Canlı kabul değildir (U10).
- Kafka ve alım geçidi ölçülmedi. Geçit bölümleri ayrıca sınanmıştır (ADR-0017); üretimde tüketici sayısı bölüm sayısıyla sınırlıdır (6).
- Bağımlı CI hacmi 10.000 sunucu × 8 kayıtla ölçüldü (yukarıda); ağ adaptörü ve IP hacmi (milyonlar) ve dizinleyici (OpenSearch) ölçüm dışıdır. F0 planındaki 5 milyon kaynak kaydı / 3 milyon CI hedefi tek makinede denenmedi; hedef ortamda aynı araçla yinelenmeli (U10).
- Ad süzgeci (`q`, `%…%`) PostgreSQL'de tam taramadır: 140.000 CI'da 100 ms, milyonlarca CI'da saniyeler. Ctrl+K araması OpenSearch'tedir (ADR-0018).
- Kural merkezi etkisi (811 ms) değer kaynağını her istekte sayar. Milyonlarca CI'da görev çalışanının periyodik özetine taşınmalıdır (K1.1'de yazılı sınır).
- Ad öneki adayı ölçekte bulanık eşleştirme sağlamaz (ADR-0048).
- Ölçüm tek makinede yapıldı: uygulama ve veritabanı aynı 4 çekirdeği paylaştı. Ayrı veritabanı sunucusunda ve ayarlı PostgreSQL'de (`shared_buffers`, `effective_io_concurrency`) sayıların artması beklenir; bu bir tahmindir, ölçülmedi.
