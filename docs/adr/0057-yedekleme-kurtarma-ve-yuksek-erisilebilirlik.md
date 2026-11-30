# ADR-0057: Yedekleme, felaket kurtarma ve yüksek erişilebilirlik

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (A1.1; plan F2-09)

## Bağlam

Evren geçiş döneminde CMDB'nin ana kaynağıdır; ServiceNow replikadır. Veritabanı kaybolursa golden record, kimlik bağları (`ingest.identity_link`), değişim geçmişi ve mühürlü denetim izi kaybolur. Bunları başka bir yerden yeniden kurmanın yolu yoktur.

Hedefler docs/12'de yazılıydı ama karşılığı yoktu: RPO 15 dakika, RTO 4 saat, aylık geri yükleme tatbikatı (ISO 22301). Yedeğin alındığı, açılabildiği ve tatbikatın yapıldığı hiçbir yerde görünmüyordu.

Kafka ve OpenSearch de veri tutar, ama kayıt sistemi değildir. İkisi de PostgreSQL'den türetilir.

## Karar

1. **Yedeklenen tek şey PostgreSQL'dir.**
   - Kafka ve OpenSearch yedeklenmez, yeniden kurulur (madde 7 ve 8).
   - Yedekleme stratejisi tek bir şeye odaklanır: PostgreSQL'i belirli bir ana geri getirebilmek.
2. **Belirli bir ana dönüş (PITR) = temel yedek + sürekli WAL arşivi.**
   - Hedefler:

     | Hedef | Değer | Nasıl sağlanır |
     | --- | --- | --- |
     | RPO | 15 dakika | `archive_command` her WAL parçasını arşive yazar. `archive_timeout = 300` önerilir, böylece sakin saatte de en geç 5 dakikada bir parça kapanır. |
     | Temel yedek | Günde bir (26 saat payla) | Zamanlanmış `tools/backup.py base` |
     | Tatbikat | Ayda bir (35 gün payla) | `tools/backup.py drill` |
     | RTO | 4 saat | Tatbikat süresi ölçülür ve kaydedilir |

   - Hedefler tek yerde tanımlıdır: `evren_core.backup.BackupPolicy`.
   - Evren'in başvuru aracı yalnızca PostgreSQL'in kendi araçlarını kullanır: `pg_basebackup -Ft -X fetch` ve `archive_command` / `restore_command`.
   - Kurumun DBA'sı kendi aracını kullanıyorsa (pgBackRest gibi) o kullanılır. Evren, o araçla geri yüklenmiş kopyayı `check` komutuyla aynı denetimlerden geçirir ve sonucu aynı yere yazar.
3. **Yedek şifrelidir ve bütünlüğü doğrulanır. Yeni bağımlılık eklenmez.**
   - **Biçim (`EVRNBK1`):**
     - AES-256-GCM, 4 MiB'lık parçalar. Kitaplık `cryptography` (zaten bağımlılık).
     - Fernet bütün dosyayı bellekte şifrelediği için gigabaytlık yedeğe uymaz.
     - Her parçanın nonce'u dosyaya özgü önek ile sıra numarasından oluşur.
     - Ek doğrulanan veri başlık, sıra ve "son parça" bayrağıdır. Bu yüzden parçalar yer değiştiremez, dosya kesilemez, sona veri eklenemez.
   - **Anahtar dosyası:**
     - Satır başına bir anahtar. İlk anahtar şifreler, hepsi çözer (anahtar döndürme).
     - Başlıktaki anahtar kimliği yanlış anahtarı açıkça söyler.
     - Anahtar yalnızca dosyadan okunur. Hata iletilerinde anahtar ve içerik yer almaz.
   - **Manifesto:**
     - Her yedekte en son yazılır; manifestosuz dizin eksik yedek sayılır.
     - Her dosyanın boyutunu ve şifreli SHA-256 özetini tutar.
     - Yedek anındaki Evren durumunu da tutar: CI sayısı, uygulanmış göçler, son mühür. Veri tutmaz.
   - **WAL arşivi:**
     - Aynı ad aynı içerikle yeniden gelirse başarı sayılır, farklı içerikle gelirse hata. Arşivdeki dosya ezilmez (PostgreSQL belgesindeki kural).
     - Özet dosyası şifreli dosyadan önce, atomik yazılır.
   - **Geri yükleme:**
     - Tar üyesinin yolu denetlenir (mutlak yol ve `..` reddedilir), sonra `filter="data"` ile açılır.
     - WAL adı katı biçim denetiminden geçer (yol bileşeni olamaz).
4. **Geri yükleme tatbikatı Evren'e özgü denetimler yapar.**
   - `drill` şu adımları izler:
     1. Yedeği boş bir dizine açar.
     2. Geçici kümeyi yalnızca kendi özel soketiyle başlatır (ağ dinlenmez, arşivleme kapalı).
     3. Kurtarmanın bitmesini bekler.
     4. Kümenin kurucu süper kullanıcısıyla şunları denetler:
        - kurtarma tamamlandı mı;
        - yedekteki göçlerin hepsi var mı;
        - göçler bu sürümle uyumlu mu;
        - CI'lar okunabiliyor mu;
        - **WAL arşivinin sonuna kadar ilerlendi mi** (hedef zaman verilmediyse);
        - geri dönülen an;
        - **denetim izi mühür zinciri** (ADR-0039).
   - Süre RTO ölçümüdür. Sonuç `ops.backup_event`'e yazılır.
   - Olumsuz senaryo testinde bulunan:
     - PostgreSQL arşivdeki boşluğu veya `restore_command`'ın okuyamadığı dosyayı "arşivin sonu" sayar ve hata vermeden yükselir. Geri yükleme eksik kalır. "WAL arşivinin sonuna kadar" denetimi bunun için eklendi.
     - Hedef zaman boşluğun ötesindeyse küme başlamayı reddeder. Araç günlükteki nedeni raporlar; kümenin durduğunu fark eder, süre dolana kadar beklemez.
     - Tatbikat kökle çalışıyorsa küme kullanıcısının depoyu ve anahtarı okuyup okuyamadığı önceden denenir. Okuyamazsa aynı sessiz eksik geri yükleme olurdu.
     - Debian/Ubuntu düzeninde `postgresql.conf` veri dizininin dışında durur ve temel yedeğe girmez; tatbikat kümesi başlayamazdı. Önizleme ortamındaki gerçek tatbikatta bulundu. Ayar dosyası yoksa tatbikat varsayılanlarla ve kendi komut satırı ayarlarıyla başlar; kurumun ayarları gerçek geri yüklemede DBA tarafından yerine konur.
5. **Görünürlük ve uyarılar.**
   - Sistem Durumu'na **Yedekleme ve kurtarma** bileşeni eklendi:
     - son başarılı temel yedek;
     - son başarısız deneme;
     - WAL arşivi (açık mı, son arşivleme ne zaman);
     - son tatbikat (sonuç, süre, başarısız denetim);
     - hedefler.
   - WAL tazeliği PostgreSQL'in kendi istatistiğinden (`pg_stat_archiver`) okunur.
   - Platform uyarıları (`metadata/alerts.yaml`):
     - `yedek_eskidi` (26 saat);
     - `wal_arsivi_gecikiyor` (15 dakika);
     - `tatbikat_gecikti` (35 gün);
     - `tatbikat_basarisiz`.

     Eşikler `BackupPolicy` ile aynıdır, test bunu denetler.
   - Uyarılar yalnızca yedekleme kurulduysa çalışır (yedek kaydı var veya WAL arşivi açık). Kurulmamış geliştirme ortamı sürekli uyarı üretmez; Sistem Durumu "kurulmadı" der.
6. **Yetki (göç 0056).**
   - `evren_app_backup` bir grup rolüdür (NOLOGIN). Oturum açan hesabı DBA kurar; `pg_basebackup` için bu hesapta REPLICATION özniteliği gerekir.
   - Rolün yapabildikleri:
     - yedek kaydı eklemek;
     - yedek anındaki sayıları okumak: CI'ın yalnızca `sys_id` sütunu, göç defteri, mühürler;
     - Kafka kaybından sonra olayların yayın işaretini sıfırlamak.
   - Veri okuyamaz; kısıtlı tablo (`ci_security_posture`) da buna dahildir.
   - `ops.backup_event` yalnızca eklenir: tetikleyici, tablo sahibine bile güncelleme, silme ve boşaltmayı yasaklar. API, görev çalışanı ve denetçi okur. Bunlar testlidir.
7. **Kafka kaybı.**
   - Konular yeniden kurulur (`deploy/kafka/create-topics.sh`).
   - Olay kaydı (outbox) satırları silinmez. `tools/backup.py outbox-replay --since ZAMAN`, o andan sonraki olayları yeniden yayına alır; uzlaştırıcının yayıncısı sırayla gönderir.
   - Tüketiciler `sys_id` ile özdeşliği korur; dizinleyici üzerine yazar.
   - Alım konusunda bekleyen ama henüz uzlaştırılmamış kaynak kayıtları kaybolursa iki yol var: bağlayıcı yeniden çalıştırılır ya da ham yük arşivinden yeniden işlenir (ADR-0024). Uzlaştırma aynı girdide aynı sonucu verir.
8. **OpenSearch kaybı.** Yedek gerekmez: `python -m evren_indexer --reindex`. Yeni sürümlü dizin kurulur ve takma ad atomik olarak taşınır (ADR-0018).
9. **Yüksek erişilebilirlik.**
   - **PostgreSQL:** kurum standardıyla (Patroni veya eşdeğeri) bir birincil ve bir **senkron** yedek.
     - Ayarlar: `synchronous_commit = on`, `synchronous_standby_names`.
     - Aynı sitede yük devrinde onaylanmış işlem kaybolmaz (RPO ≈ 0).
     - Site kaybında WAL arşivinden geri yüklenir (RPO ≤ 15 dakika).
     - Servisler, Patroni'nin sanal adresine veya libpq'nun çok sunuculu bağlantı dizgesine bağlanır (`host=pg1,pg2 target_session_attrs=read-write`; dizge zaten dosyadan okunur). Yük devrinde bağlantı kopar ve servisler geri çekilmeli yeniden bağlanır.
   - **Durumsuz ve yatay ölçeklenen servisler:**
     - API ve alım geçidi;
     - dizinleyici ve alım tüketicisi (Kafka tüketici grubu);
     - uzlaştırıcı (`FOR UPDATE SKIP LOCKED` ve anahtar başına danışma kilidi);
     - bağlayıcı çalıştırıcı ve olay yayıncısı (`SKIP LOCKED`).
   - **Tek etkin örnek:**
     - Görev çalışanı ve ServiceNow replikası dışarıya yan etki üretir: ServiceNow'a yazma, e-posta ve Teams teslimi, mühürleme, ölçüm. Bu ikisi aynı anda tek örnekle çalışır.
     - Mekanizma oturum düzeyinde danışma kilididir (`evren_core.leader`). İkinci örnek sıcak yedektir ve yalnızca nabız yazar.
     - Etkin örneğin bağlantısı koparsa kilit kendiliğinden bırakılır; bekleyen örnek sonraki turunda (en geç bir yoklama aralığında) devralır.
     - Ek koordinasyon servisi gerekmez.
     - Sistem Durumu etkin ve bekleyen örnek sayısını gösterir. Hiçbir örnek etkin değilse uyarır.

## Sonuçlar

- **Uçtan uca test (`test_backup_pg.py`, CI'da):**
  - Kurulum:
    - gerçek bir geçici küme kurulur ve WAL arşivi bu araçla yapılır;
    - Evren göçleri ve tohumu uygulanır;
    - CI'lar ve mühürlü denetim izi yazılır.
  - Başarılı yol:
    - temel yedek;
    - doğrulama;
    - arşivin sonuna kadar tatbikat (10 CI, yedek anında 3);
    - belirli bir ana dönüş (5 CI; sonraki yazımlar yok).
  - Olumsuz senaryolar:
    - yanlış anahtar;
    - bozuk yedek (önce özetle, manifesto da kurcalanırsa şifre doğrulamasıyla yakalanır);
    - eksik WAL, hedef zamanlı ve zamansız;
    - dolu hedef dizin;
    - güvensiz WAL adı;
    - aynı adla farklı WAL;
    - kopuk mühür zinciri (kurcalama yedeğe de girer; tatbikat yakalar).
  - Kurtarma yolları: olay yeniden yayını ve eski yedeklerin temizliği.
  - Süre: tek makinede yaklaşık 30 saniye.
- **Birim testleri:**
  - Şifreli biçimde 9 kurcalama türü (bit, sıra, kesme, son bayrağı, uzunluk, sonradan ek veri…), anahtar döndürme, anahtar dosyası kuralları, manifesto, kurtarma ayarı.
  - Durum bulguları ve uyarı sinyalleri.
- **Hiçbir sır diskte açık durmaz.** Parola alt sürece ortam değişkeniyle geçer; `restore_command` yalnızca dosya yolları içerir.
- **Sınırlar:**
  - Canlı ortam yok (U10). Tatbikat geçici kümede ve CI'da yapıldı; kurumun PostgreSQL'inde, kurumun deposunda ve Patroni ile yapılmadı.
  - Senkron yedek ve yük devri tasarımdır, burada sınanmadı. Servislerin yeniden bağlanması ve tek etkin örnek kilidi sınandı.
  - Yedek deposu bir dosya sistemi dizinidir. NFS, nesne deposu bağlama ve depo kopyasının başka siteye taşınması kurumundur. S3 gibi doğrudan nesne deposu desteği yoktur (gerekirse pgBackRest).
  - Tablo alanı (tablespace) arşivleri geri yüklenmez; Evren tablo alanı kullanmaz.
  - `wal-push` her WAL dosyası için bir Python süreci başlatır. Saniyede birkaç WAL'a kadar yeter; daha yoğun yazımda kurumun aracı (pgBackRest) önerilir.
  - Anahtar kaybı yedeğin kaybıdır. Anahtar yedekten ayrı, kurum sır kasasında saklanır.
  - Tatbikat, veritabanı boyutu kadar geçici disk ister.
  - Senkron replikasyon yazma gecikmesi ekler. Yük testinin (ADR-0048) senkron yedekli yinelenmesi U10'dadır.
