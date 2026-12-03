# ADR-0093: Üretim kurulum paketi, ön denetim ve duman testi

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (D1.1; plan D1). Proje sahibinin kuralı: dış girdiler en sona, şirket sunucularına aktarımda
  tek listede toplanır.

## Bağlam

Evren'in kurulum biçimi şimdiye kadar iki yerdeydi:

- **Geliştirme yığını** (`deploy/compose.dev.yaml`): yalnız 127.0.0.1, dev oturumu, şifresiz Kafka, güvenlik
  eklentisi kapalı OpenSearch.
- **Test sunucusu** (`deploy/server`): sentetik veri, simülatörler, yerel giriş (ADR-0083).

Kurum ortamına kurulum için üç soru açıktı:

1. Hangi ayarlar zorunlu, hangileri yasak? Servisler 80'i aşkın `EVREN_*` ayarı okuyor ve bunlar kod içinde dağınık.
   Geliştirme kolaylıkları üretimde yanlışlıkla açık kalırsa servis yine açılıyordu. Bunlar simülatörler, düz HTTP,
   dev oturumu ve ortam değişkeninde sır.
2. Kurulumun doğru olduğu nasıl anlaşılır? Elle yapılan denetim tekrarlanamaz ve unutulur.
3. Yükseltme ters giderse nasıl geri dönülür?

Hedef ortam (VM üzerinde Docker mı, Kubernetes/OpenShift mi) kesinleşmedi.

## Karar

### 1. Ortamdan bağımsız sözleşme, başvuru biçimi compose

- Tek imaj, servis başına komut (ADR-0016) korunur. Başvuru biçimi VM üzerinde Docker Compose'tur
  (`deploy/production/compose.yaml`). Kubernetes karşılığı aynı sözleşmenin birebir çevirisidir (docs/17 bölüm 8).
- Altyapı Evren paketinde **yoktur**, kurumdan gelir: PostgreSQL 16 (DBA), Kafka (SASL_SSL, servis başına kimlik, konu
  ACL'leri), OpenSearch (güvenlik eklentisi, TLS).
- **Sırlar servis başına klasördedir.** `$EVREN_SECRETS/<servis>/` konteynerde `/run/secrets`'e salt okunur bağlanır.
  Dosyalar 0400, sahibi 10001. Bütün servislerde yol aynıdır (`/run/secrets/database_url`), içerik servise özeldir:
  her servisin bağlantı dizesi kendi giriş rolüyledir. Böylece ortak ortam dosyası tek kalır, en az yetki korunur.
- Sır olmayan yapılandırma (kurum CA paketi, bağlayıcı örnekleri) `/etc/evren`'e salt okunur bağlanır.
- **Kullanıcıların tek girişi TLS ters vekilidir** (Caddy, kurum sertifikası, yalnız 443, TLS 1.2/1.3). Vekil sürüm
  başlığını kaldırır. API dışa açılmaz. Vekilin adresi sabittir, böylece API'de `EVREN_TRUSTED_PROXIES` tek adrestir.
- Alım geçidi bağlayıcı ağına kendi TLS'iyle açılır.
- Sıkılaştırma her serviste aynıdır: root olmayan kullanıcı, salt okunur kök, `cap_drop: ALL`, `no-new-privileges`,
  süreç ve bellek sınırı, sağlık denetimi, sınırlı günlük. Vekil imajı özetle sabittir.

### 2. Ayar kataloğu tek kaynak (`evren_core.preflight`)

- Her `EVREN_*` ayarı bir kez tanımlanır: hangi servis okur, türü (değer, sır dosyası, dosya, klasör), kuralı ve
  Türkçe açıklaması. Kural şunlardan biridir: zorunlu, önerilen, isteğe bağlı, öntanımlı, servis başına, **yasak**,
  araç, compose.
- Yapılandırma şablonu (`evren.env.example`) ve compose değişkenleri şablonu bu katalogdan **üretilir**. CI depodaki
  şablonların güncel olduğunu denetler (`tools/preflight.py --check-template`).
- Bir test koddaki bütün `EVREN_*` adlarını tarar. Katalogda olmayan bir ad testi kırmızı yapar: yeni ayar ön
  denetimden ve şablondan kaçamaz. İlk çalıştırmada `EVREN_GATEWAY_ALLOW_HTTP` yakalandı ve yasaklar listesine eklendi.

### 3. Ön denetim iki katmanlı, açılışta kapı

- **Üretim kuralları:**
  - yasak ayar: simülatörler, düz HTTP izinleri, dev oturumu, ortam değişkeninde sır;
  - şifresiz Kafka ya da SMTP, `EVREN_AI_MODEL=simulate`;
  - eksik zorunlu ayar; `https` olmayan adres; değiştirilmemiş yer tutucu (`.example` alan adı, sıfır GUID);
  - sır dosyasının varlığı, boş olmaması ve izinleri;
  - servisin kendi giriş rolüyle bağlanması; veritabanı TLS doğrulaması;
  - bağlayıcı örneklerinde simülatör ve sır dosyası izinleri.
- **Servisin kendi yükleyicisi:** servis açılırken ne diyecekse ön denetim de onu söyler.
- `EVREN_ENV=production` iken her servis açılmadan önce kuralları çalıştırır. Hata varsa açılmaz: çıkış kodu 2,
  günlükte neden yazar. Bu "kapalıyken güvenli" bir kapıdır: geliştirme kolaylığı üretimde unutulsa da servis açılmaz.
- Bulgular sır değeri, parola ya da bağlantı adresi taşımaz. Dosya için yol, sahiplik ve izin; bağlantı dizesi için
  yalnız rol adı ve TLS kipinin uygunluğu yazılır.

### 4. Duman testi salt okunur, sistem durumuyla aynı hesap

- `tools/smoke_check.py` (`evren smoke`) kurulumdan ve her yükseltmeden sonra çalışır. Denetledikleri:
  - kullanıcı adresi: canlılık, hazırlık, sertifika, güvenlik başlıkları (`evren_core.web` ile birebir), oturumsuz
    isteğin 401 alması, `/metrics`'in kapalı olması, giriş yolu, sürüm sızıntısı;
  - alım geçidi;
  - veritabanı: sistem durumu bileşenleri.
- Veritabanı denetimi API'nin sistem durumu sayfasıyla **aynı işlevi** kullanır (`platform_components`). Bağlantı
  `default_transaction_read_only=on` ile açılır; yanlışlıkla bir yazım olursa reddedilir.
- Sistem durumu sayfasına "Denetim izi mühürleri" bileşeni eklendi. Mühür gecikmesi ve son 30 günde doğrulanamayan
  mühür bu bileşende görünür. Aynı adımda yerel giriş kipinin sistem durumunda "dev" görünmesi düzeltildi.

### 5. Yükseltme ve geri dönüş

- Sıra: ön denetim → yedek → göç → servisler → duman testi.
- Göçler yalnız ileri yazılır ve **genişlet → daralt** biçimindedir. Önceki sürümün kullandığı nesne aynı sürümde
  kaldırılmaz. Böylece olağan geri dönüş önceki imaj özetine dönmektir; veri kaybı olmaz.
- Daraltma içeren sürümde ya da veri bozulmasında geri dönüş, belirli ana geri yüklemedir (ADR-0057, `tools/backup.py
  restore --time`). Sürüm notu daraltma göçlerini yazar.
- docs/12'deki "migrasyonlar geri alınabilir yazılır" ifadesi bu karara göre düzeltildi: geri alma betiği yoktur.

## Değerlendirilen seçenekler

- **Yalnız belge (kontrol listesi):** Ucuz ama tekrarlanamaz. Kod yeni ayar eklediğinde belge geride kalır.
- **Helm şeması:** Hedef ortam kesinleşmeden yazmak boşa iş olabilir. Compose başvurusu ve eşleme tablosu, Helm'e
  çeviriyi mekanik kılar.
- **Ayrı yapılandırma doğrulama servisi:** Yeni bir bileşen getirir. Kapı servisin kendi giriş noktasında olunca atlanamaz.
- **Ortak sır klasörü (bütün servislere aynı sırlar):** Daha basit ama en az yetkiyi bozar: API'nin konteyneri
  çalışanın Kafka parolasını ve sahip rolünün bağlantı dizesini görürdü.
- **Sırların ortam değişkeninde verilmesi:** Ortam değişkenleri süreç listesinde ve hata dökümlerinde görünür. Kurum
  standardı ve ADR-0016 dosyadan okumayı ister. Üretimde ortam değişkeninde sır yasaktır.

## Sonuçlar

- Kurulum beş komuttur. Her adımın denetimi koddadır ve CI'da sınanır: şablon güncelliği, katalog bütünlüğü, compose
  sıkılaştırması, kural testleri, gerçek HTTP sunucusuna karşı duman testi.
- Yeni bir ayar eklemek kataloğa bir satır eklemektir. Şablon ve ön denetim kendiliğinden güncellenir.
- **Sınırlar:**
  - Paket gerçek kurum altyapısına karşı kurulmadı. Kurum PostgreSQL'i, SASL/ACL'li Kafka ve güvenlik eklentili
    OpenSearch ilk kurulumda sınanır.
  - Helm şeması yok.
  - Alım geçidinde karşılıklı TLS isteğe bağlıdır: Evren'in çalıştırıcısı istemci sertifikası sunmaz.
  - Duman testi MFA'lı gerçek girişi denetlemez.
