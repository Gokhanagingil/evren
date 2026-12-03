# ADR-0097: Son güvenlik gözden geçirmesi, entegrasyon kapıları ve SCRAM

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (D1.3; ADR-0095 §6'nın uygulaması). Gözden geçirme listesi: `.claude/commands/guvenlik-gozden-gecir.md`.

## Bağlam

Şirket sunucularına aktarımdan önce son güvenlik gözden geçirmesi plandaydı (D1). O1 ile devredilen modüller
dondurulduğu için yüzey küçülmüştü (ADR-0096); gözden geçirme bu küçülmüş yüzeye yapıldı. Üç açık iş birikmişti:

1. **Entegrasyon kapıları (ADR-0095 §6).** "Üretimde her kapı, adı konmuş bir tüketici bağlanınca açılır." Bugün
   Entra'da Evren için rolü olan bir belirteç alabilen her istemci uygulaması REST okuma, Table API ve MCP
   kapılarından girebiliyordu. Kimin girdiği değil, yalnız ne yapabildiği denetleniyordu.
2. **Servis rolü parolası.** Göç aracı servis giriş rollerinin parolasını `CREATE/ALTER ROLE … PASSWORD '<düz>'` ile
   gönderiyordu. Veritabanında `log_statement=ddl` ya da `pg_stat_statements` açıksa parola günlüğe düşer (D1.1'in
   bilinen sınırı).
3. **ASVS L2 durumu.** Hedef OWASP ASVS Seviye 2'ydi ama bölüm bölüm bir durum tablosu yoktu.

## Karar

### 1. Entegrasyon kapıları ve tüketici kaydı

`evren_core/gates.py` kapıları ve tüketici kaydını tanımlar.

- **Belirteçle girilen üç kapı:** `rest` (`/api/v1` okuma), `table_api` (`/api/now/table`), `mcp` (`/mcp`).
- **Tüketici:** belirtecin istemci uygulamasıdır (`azp`, v2.0 erişim belirteci). Kayıt
  `EVREN_INTEGRATION_CONSUMERS_FILE` dosyasındadır, satır başına `ad istemci-kimliği kapı[,kapı]`. Dosya sır değildir;
  `/etc/evren` altında durur.
- **Öntanımlı kapalı.** Kayıt yoksa üç kapı da kapalıdır. Geçerli belirteç de olsa yanıt 403 `kapi_kapali` olur.
  Geliştirme girişi (`dev`) ve yerel giriş (`local`) bu denetimin dışındadır: ilkinde belirteç yok, ikincisinde Entra
  yok.
- **Kapı yetki vermez.** Roller belirteçten gelmeye devam eder. Belirteçle yazma yine yasaktır (ADR-0064), istek
  sınırı yine uygulanır.
- **Biçim hatası servisi durdurur.** Bilinmeyen kapı, yinelenen ad ya da istemci kimliği, bozuk GUID açılışta hata
  verir; yanlış yazılmış satır bir kapıyı sessizce açamaz. Ön denetim aynı kuralı önceden söyler; kayıt yoksa
  "kapılar kapalı" bilgisi verir.
- **Ret denetim izinde.** Olay türü `gate_denied`; kişi, kapı, istemci uygulaması, yol, kaynak IP ve istek kimliği
  yazılır. Her (istemci, kapı) çiftinin yalnız ilk reddi yazılır; aynı uygulamanın tekrarı izi şişirmez.
- **Görünürlük.** Sistem durumunda "Entegrasyon kapıları" bileşeni her kapının açık ya da kapalı olduğunu ve
  tüketici adlarını gösterir. İstemci kimlikleri gösterilmez.

Öteki kapıların kendi adlı kimlikleri zaten vardı, değişmedi:

| Kapı | Adlı kimlik |
| --- | --- |
| Alım geçidi ve IRE uyumlu alım | Bağlayıcı belirteci: adıyla verilir, iptal edilir, yalnız özeti saklanır (ADR-0017, ADR-0045) |
| Olay aboneliği | Adlı abonelik, imzalı teslim, alıcı adresi denetimi (ADR-0059) |
| Olay omurgası | Servis başına SCRAM kullanıcısı ve konu ACL'leri (docs/17) |
| Metrikler | Belirteç dosyası verilmezse kapalı (ADR-0040) |
| GRC ve ServiceNow (giden) | Adres ve kimlik ayarı verilmezse kapalı |

### 2. Servis rolü parolası SCRAM doğrulayıcısıyla

Göç aracı parolayı istemci tarafında SCRAM-SHA-256 doğrulayıcısına çevirir: libpq'nun `PQencryptPasswordConn`
işlevi, psycopg'da `pgconn.encrypt_password`. Sunucuya giden DDL'de yalnız tuzlanmış doğrulayıcı bulunur. Algoritma
açıkça verilir; sunucunun `password_encryption` ayarı md5 olsa bile md5 üretilmez. Yeni bağımlılık yoktur. Test:
sunucuya giden hiçbir ifadede düz parola geçmez ve rol o parolayla gerçekten girer.

### 3. Gözden geçirmenin yöntemi

- **Tarayıcılar, eşik altı dahil.** bandit bütün düzeyleriyle çalıştırıldı. 102 B608 (metinle kurulan SQL) noktasının
  her biri kaynağına kadar izlendi; HTTP isteği, kaynak yükü ya da kullanıcı satırı izin listesi olmadan SQL'e girmiyor.
  pip-audit iki kilit dosyasında temiz, hash kilidi tam. gitleaks geçmişte ve çalışma ağacında temiz. Trivy CI'da
  yüksek ve kritik düzeyde temiz.
- **Yüzey testi.** Uygulamadaki 242 API ucunun her biri kimliksiz çağrılır; 230'u 401 döner. Kalan 12 uç bilinçli
  açıktır (giriş akışı, sağlık, arayüz işareti, statik dosya) ve gerekçesiyle test dosyasındadır. Aynı uçlar kayıtsız
  tüketici belirteciyle çağrılınca hiçbiri veri dönmez. Yeni eklenen uç bu testlerle kendiliğinden kapsanır.
- **Sertleştirmeler.**
  - Seed üreticisinde tanımlama önceliği tamsayıya çevrilerek yazılır ve doğrulamada tamsayı denetlenir.
  - Seed betiği `standard_conforming_strings` ayarını kendisi açar; literal kaçışı sunucu ayarına bırakılmaz.
  - Kampanya ve kalite kuralı güncellemesinde sütun adları modelin kodda tanımlı alanlarıyla açıkça süzülür.
  - SQL tanımlayıcısına giren adları denetleyen düzenli ifadeler sondaki satır sonunu artık kabul etmez.
- **ASVS L2 durum tablosu.** docs/06'da bölüm bölüm, kanıtıyla.

## Değerlendirilen seçenekler

1. **Tüketiciyi Entra'daki uygulama rolü atamasına bırakmak.** Entra'da "atama gerekli" ayarı ve yönetici onayı
   istemci uygulamaları sınırlar ama Evren'in dışındadır. Yanlış bir atama ya da kullanıcı adına belirteç alan başka bir
   uygulama sessizce kapıdan geçer. Evren kimin girdiğini göremez. Tek başına yeterli değil; derinlemesine savunma için
   ikisi birlikte. Reddedildi (tek başına).
2. **Kapı başına ayarla aç/kapa** (`EVREN_GATE_MCP=1` gibi). Kapıyı açar ama kime açtığını söylemez; "adı konmuş
   tüketici" kuralını karşılamaz. Reddedildi.
3. **Tüketici kaydını veritabanında tutup panelden yönetmek.** Kayıt bir yapılandırma ve dağıtım kararıdır; Evren'in
   yönetim paneline bir saldırı yolu daha ekler ve dört göz gerektirir. Dosya ön denetimle doğrulanır, yapılandırma
   yönetimiyle değişir. Tüketici sayısı az (GRC, kurum MCP'si, self-service). Şimdilik dosya; gerekirse sonra.
4. **Seçilen:** dosyada tüketici kaydı, belirteçteki `azp` ile eşleşme, öntanımlı kapalı, ret denetim izinde.

## Sonuçlar

- Üretimde Entra açıldığında hiçbir makine istemcisi tüketici kaydı yapılmadan içeri giremez. GRC Platformu'nun
  CMDB modülü, kurum MCP uygulaması ve self-service için istemci kimlikleri kurulumda istenir (docs/14).
- Servis rolü parolası veritabanı günlüğüne düşmez.
- Yeni bir uç eklendiğinde kimlik denetimi unutulursa yüzey testi kırmızı olur.

## Bilinen sınırlar

- **Sızma testi** yapılmadı. Bu bir dış testtir; ServiceNow replikası etkin moda alınmadan ve canlı yazıma geçmeden
  önce yapılmalı (U10).
- **Yerel giriş** (test sunucusu, Entra bağlanana kadar) MFA'sızdır. Üretimde Entra ve koşullu erişim kullanılır;
  ön denetim yerel girişi uyarır.
- **SIEM ürününe teslim** ve kurum sır kasası entegrasyonu açık iş olarak kalıyor. Konu sözleşmesi ve dosyadan sır
  okuma hazır; ürün seçimi kurumda.
- **Servisler arası karşılıklı TLS** isteğe bağlıdır (alım geçidi). Ağ bölütleme ve güvenlik duvarı kuralları
  kurumdadır (docs/17).
- **Ret kaydı süreç belleğinde tutulur.** (İstemci, kapı) ilk ret izi, API yeniden başlayınca yeniden yazılır.
  Birden çok API örneğinde her örnek kendi ilk reddini yazar.
- **MCP biçim hatası kimlikten önce döner.** Geçersiz JSON-RPC gövdesi kimlik denetiminden önce 400 alır. Yanıt veri
  içermez; geçerli istek kimlik ister.
