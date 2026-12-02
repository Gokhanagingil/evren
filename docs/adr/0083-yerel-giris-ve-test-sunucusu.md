# ADR-0083: Yerel kullanıcı girişi ve test sunucusunda yalıtılmış yayın

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.2; plan F2-17)

## Bağlam

Proje sahibi Evren'in önizleme sayfası olmaktan çıkıp gerçek bir sunucuda çalışmasını istedi ve yer olarak GRC
Platformu'nun test sunucusunu seçti. Evren'in iki giriş kipi vardı:

- `dev`: kimlik doğrulamasız, yalnız geri döngü adresinde.
- `entra`: kurumsal giriş; kurum kiracısı ve uygulama kaydı gerektirir. Bu kayıt şirket sunucularına aktarımda gelir.

Herkese açık bir adreste `dev` kullanılamaz, `entra` için kiracı yoktur. GRC Platformu aynı durumu yerel hesaplarla
çözmüştü (`tedarik.bootstrap`, ilk girişte parola değişimi).

Sunucuda 443 portu GRC'nin TLS ters vekilinde, 80 portu başka bir uygulamadadır. Let's Encrypt doğrulaması (HTTP-01 ya da
TLS-ALPN-01) için bu portlardan birine sahip olmak gerekir.

## Karar

### 1. Üçüncü giriş kipi: `local`

- **Hesap:** `iam.local_account` (göç 0080). Kişi kaydına (`ref.sys_user`) kullanıcı adıyla bağlanır. Roller her
  zamanki gibi `iam.principal_role`'dedir; hesap rol taşımaz. Hesap silinmez, devre dışı bırakılır. Kullanıcı adı ve
  açılış bilgisi değişmez. Parola özetini yalnız API okur; denetçi hesabı görür, özeti göremez.
- **Parola:** tuzlu scrypt (N=2^15, r=8, p=1; standart kütüphane `hashlib.scrypt`, yeni bağımlılık yok;
  `evren_core.passwords`). Parametreler kayıtla saklanır; ileride artırılırsa girişte yeniden özetlenir. Bozuk ya da
  aşırı parametreli kayıt reddedilir (bellek tüketme saldırısına karşı).
- **Kural (OWASP ASVS 2.1):** 12–128 karakter, kullanıcı adını ya da ad parçalarını içermez, en az 4 farklı karakter,
  yaygın parola listesi. Bileşim kuralı (büyük harf, rakam zorunluluğu) bilerek yoktur.
- **Giriş:**
  - Bilinmeyen kullanıcı, yanlış parola, kilitli ya da kapalı hesap aynı genel iletiyi alır ve aynı maliyette
    doğrulanır (`DUMMY_HASH`). Hesabın varlığı ne iletiden ne süreden anlaşılır.
  - Art arda 5 hatalı denemede hesap 15 dakika kilitlenir.
  - IP başına istek sınırı uygulanır (dakikada 10, `TokenBucket`); her aşım bir kez denetim izine yazılır.
  - İlk girişte ve her sıfırlamadan sonra parola değişimi zorunludur: yeni parola verilmeden oturum açılmaz (409).
  - Giriş ve parola değişimi `fetch` ile yapılır, CSRF başlığı ister. Satır içi betik yoktur; CSP değişmez.
- **Oturum:** mevcut şifreli ve süreli çerez (Fernet; `__Host-`, `HttpOnly`, `SameSite=Strict`). Yerel oturum çerezi
  hesabın **oturum sürümünü** taşır. Sürüm parola değişince, sıfırlanınca ve giriş kapatılıp açılınca artar. Her istekte
  hesap okunur; sürüm tutmuyorsa ya da hesap kapalıysa oturum düşer (401). Saat karşılaştırması yapılmaz: sunucular
  arası saat farkı oturumu bozmaz. Parolasını değiştiren kişinin bu oturumu yeni çerezle sürer, ötekiler kapanır.
- **Yönetim:**
  - Yetki yöneticisi Kullanıcılar ekranından kişiye giriş hesabı açar, parolasını sıfırlar, girişi kapatır ya da açar
    (gerekçeyle).
  - Geçici parola yalnız o yanıtta bir kez gösterilir (`Cache-Control: no-store`).
  - Kimse kendi hesabını bu yoldan yönetemez; kendi parolasını Hesabım'dan değiştirir.
  - Her işlem `audit.security_event`'e yazılır (yeni olay türleri `local_account_*`, `password_change`).
- **Kurulum komutu:** `tools/local_account.py` (`evren local-account`). `bootstrap` ilk yöneticiyi açar: kişi kaydı,
  hesap ve kurulum rolleri. Roller yükseltilmiş olmayan geniş bir kümedir; Yetki yöneticisi 90 gün sürelidir. Denetçi
  rolü görevler ayrılığı gereği verilmez. Parola yalnız standart girdiden okunur.
- **Sınır:** `local` kipi `EVREN_ENTRA_*` ile birlikte açılmaz. Geri döngü dışında HTTPS çerezi
  (`EVREN_COOKIE_SECURE=1`) ve dosyadan oturum anahtarı ister. Kurum ortamında öntanımlı kip `entra`'dır; yerel hesaplar
  Entra bağlanana kadar ve acil durum (break-glass) için düşünülmüştür.

### 2. Test sunucusunda yalıtılmış yayın

- `deploy/server/`: ayrı compose projesi (`evren`), ayrı iç ağ (çakışma denetimi), sunucuda bir kez üretilen sırlar
  (`/opt/evren/secrets`, 0400, konteyner kullanıcısına ait).
- GRC dağıtımındaki yalıtım ilkeleri aynen uygulanır: öteki konteynerlerin önce/sonra karşılaştırması, prune ve
  `down -v` yok, port denetimi, son 5 sürüm.
- Profiller:
  - `lite` (~2 GB): API, uzlaştırıcı, görev çalışanı, replika.
  - `full` (~8 GB): `lite` + Kafka, OpenSearch, alım geçidi.
- Dış sistemlere giden her kanal simülatördedir.
- **TLS:** `internal` (öntanımlı) — kendi Caddy'si 8443'te, kendi sertifika otoritesi; tarayıcı ilk girişte uyarır.
  `acme` — 443 boşsa Let's Encrypt (TLS-ALPN-01). API yalnız ters vekilin sabit iç adresinden gelen
  `X-Forwarded-For`'a güvenir. HTTPS kurulumunda API `Strict-Transport-Security` ekler.
- `.github/workflows/deploy-test.yml`: elle başlatılır.
  - Önce hızlı testler çalışır.
  - Kaynak git arşivi SSH ile gider (bilinen sunucu anahtarı zorunlu).
  - Yönetici parolası gizli değerden standart girdiyle iletilir ve günlükte maskelenir.
  - Sonunda dışarıdan HTTPS denetimi yapılır.
  - Eylemler commit SHA ile sabittir.

## Değerlendirilen seçenekler

- **Yalnız Entra:** kiracı ve uygulama kaydı şirkete aktarımdan önce yok; yayın bekler.
- **`dev` kipini parola duvarı (ters vekilde temel kimlik doğrulama) arkasında açmak:** herkes aynı kimlikle görünür.
  Denetim izi, görevler ayrılığı ve rol sınaması anlamını yitirir.
- **GRC'nin ters vekilini paylaşmak:** sertifika uyarısını kaldırır. GRC deposunda değişiklik gerektirir (ikinci site
  bloğu ve ortak ağ); proje sahibinin onayıyla sonra yapılabilir. Evren tarafında yalnız `edge` ayarı değişir.
- **bcrypt/argon2 kütüphanesi:** yeni bağımlılık ister; `hashlib.scrypt` ASVS'nin kabul ettiği bellek-zor bir işlevdir.

## Sonuçlar

- Evren gerçek bir sunucuda gerçek oturumla denenebilir: roller, görevler ayrılığı ve denetim izi her kişi için ayrı
  işler.
- Yerel hesap yönetimi Kullanıcılar ekranına eklendi. Entra kurulumunda bu düğmeler görünmez (`login` alanı yalnız yerel
  kipte gelir).
- `internal` seçeneğinde tarayıcı uyarısı kalır. Kalıcı çözüm ortak ters vekil ya da kurum alan adıdır (D1).
- Tehdit modeli: parola tahmini (kilit + istek sınırı), kullanıcı sayımı (tek ileti + sabit maliyet), oturum ele
  geçirme (sürüm + `__Host-` çerez), geçici parolanın sızması (tek gösterim, ilk girişte değişim).
  Ayrıntı: `docs/06-guvenlik.md`.
- İlgili: ADR-0034 (yetki), ADR-0039 (denetim izi), ADR-0064 (istek sınırı), docs/15-test-sunucusu.md.
