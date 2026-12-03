# Test sunucusunda yayın

Evren'i bir test sunucusunda, aynı sunucudaki öteki uygulamalara (ör. GRC Platformu) dokunmadan çalıştırmanın yolu.
Karar ve gerekçe: [ADR-0083](adr/0083-yerel-giris-ve-test-sunucusu.md). Kurum ortamına kurulum ayrıdır
([docs/17](17-kurulum-ve-yukseltme.md), ADR-0093).

**Bu bir test kurulumudur.** Gerçek kurum verisi konmaz; sentetik demo verisiyle çalışır. ServiceNow, GRC Platformu,
e-posta, Teams ve webhook teslimleri simülatöre gider: sunucudan kurum sistemlerine istek çıkmaz.

## 1. Bir kez: GitHub'a eklenecek gizli değerler

`Gokhanagingil/evren` deposunda **Settings → Environments → New environment** ile `evren-test` ortamını açın (ya da
Settings → Secrets and variables → Actions). Şu gizli değerleri ekleyin:

| Ad | Değer | Nasıl bulunur |
| --- | --- | --- |
| `EVREN_SSH_HOST` | Sunucunun adresi (IP ya da ad) | GRC dağıtımındaki `TEDARIK_SSH_HOST` ile aynı olabilir |
| `EVREN_SSH_USER` | SSH kullanıcısı (root ya da parolasız `sudo -n` yetkili) | GRC'deki `TEDARIK_SSH_USER` |
| `EVREN_SSH_KEY` | Dağıtım için SSH özel anahtarı | Aynı anahtar kullanılabilir; ayrı anahtar daha iyidir (`ssh-keygen -t ed25519`, açık kısmını sunucuda `authorized_keys`'e ekleyin) |
| `EVREN_SSH_KNOWN_HOSTS` | Sunucunun bilinen anahtarı | Kendi bilgisayarınızda `ssh-keyscan -t ed25519 <adres>` çıktısı; satır adresle başlamalı |
| `EVREN_ADMIN_INITIAL_PASSWORD` | İlk yönetici parolası (en az 12 karakter) | Siz belirlersiniz; ilk girişte değiştirilir, sonra bu gizli değeri silebilirsiniz |

Gizli değerler sohbete, Git'e ya da e-postaya yazılmaz. İş akışı anahtarın ve sunucu kimliğinin yalnız **parmak izini**
günlüğe yazar; değerleri doğru girdiğinizi oradan doğrularsınız.

## 2. Bağlantı noktası ve sertifika: neden 8443?

Test sunucusunda 443 portunu GRC Platformu'nun TLS ters vekili, 80 portunu başka bir uygulama kullanıyor. Let's Encrypt
sertifikası almak için bu portlardan birine sahip olmak gerekir. Bu yüzden Evren üç yoldan biriyle yayınlanır:

| Seçenek (`edge`) | Ne olur | Ne zaman |
| --- | --- | --- |
| `internal` (öntanımlı) | Evren kendi ters vekilini **8443** portunda açar, sertifikayı kendi sertifika otoritesi üretir. Tarayıcı ilk girişte "güvenli değil" uyarısı verir; "Gelişmiş → devam et" ile geçilir. İsteyen kök sertifikayı (`/opt/evren/evren-kok-sertifika.crt`) bilgisayarına yükleyip uyarıyı kaldırır. | 443 ve 80 başka uygulamadayken (bugünkü durum) |
| `acme` | Evren 443 portunda Let's Encrypt sertifikası alır (TLS-ALPN-01). | Evren'e ayrı bir sunucu ya da 443'ü boş bir sunucu verilirse |
| Ortak ters vekil (ileride) | GRC'nin ters vekili Evren'in adresini de karşılar ve Evren'e iletir; tarayıcı uyarısı olmaz. | GRC deposunda küçük bir değişiklik gerektirir (Caddyfile'a ikinci site); onayınızla yapılır |

Sunucunun önünde Hetzner Cloud güvenlik duvarı varsa **8443/tcp** girişine izin verilmelidir (sunucu içindeki `ufw`
etkinse dağıtım betiği uyarır, kendisi değiştirmez).

## 3. Dağıtım

GitHub'da **Actions → "Test sunucusuna dağıt (yalıtılmış)" → Run workflow**. İlk kurulumda:

| Girdi | İlk kurulum | Sonraki güncellemeler |
| --- | --- | --- |
| `domain` | `evren.<IP'nin tireli hâli>.sslip.io` (ör. sunucu 203.0.113.7 ise `evren.203-0-113-7.sslip.io`; DNS kaydı gerekmez) | boş (kayıtlı ayar korunur) |
| `edge` | `internal` | `keep` |
| `edge_port` | `8443` | boş |
| `profile` | `lite` (~2 GB bellek) ya da `full` (Kafka, OpenSearch, alım geçidi; ~8 GB) | `keep` |
| `seed_demo` | işaretli | işaretsiz |
| `install_docker` | sunucuda Docker yoksa işaretli | işaretsiz |
| `admin_account` | `evren.yonetici` (parola `EVREN_ADMIN_INITIAL_PASSWORD`'den) | boş |

İş akışı sırasıyla: hızlı testler (çekirdek birim testleri, metadata doğrulaması, arayüz betiklerinin sözdizimi, compose
dosyası) → kaynak arşivi `/opt/evren/releases/<sürüm>` → `deploy/server/deploy.sh` → yönetici hesabı → dışarıdan HTTPS
denetimi (güvenlik başlıkları, oturumsuz isteğin 401 alması, sertifika).

### Dağıtım betiğinin yaptıkları (`deploy/server/deploy.sh`)

1. Yalnız `evren` compose projesine ve `/opt/evren` klasörüne dokunur. Başlamadan ve bitince öteki konteynerlerin
   kimliğini ve başlama zamanını karşılaştırır; fark varsa hata verir. Port ve iç ağ çakışmasını önceden denetler.
2. Sırları **bir kez** sunucuda üretir (`/opt/evren/secrets`, 0400): veritabanı sahibi ve her servisin ayrı giriş
   rolü, oturum ve webhook anahtarları. Hiçbiri Git'e, imaja ya da günlüğe girmez.
3. Güncellemeden önce veritabanını yedekler (`/opt/evren/backups`, 14 gün; her gece 02:29'da da).
4. İmajı derler, göçleri uygular, servisleri başlatır, API hazır olana kadar bekler.
5. Hiç yerel hesap yoksa ilk yöneticiyi açar; geçici parolayı yalnız root'un okuyabildiği `/opt/evren/.first-login`
   dosyasına yazar (iş akışında `admin_account` verirseniz parola sizin gizli değerinizden gelir).
6. İstenirse demo verisini yükler (yalnız boş veritabanına).
7. Ters vekil üzerinden uçtan uca denetler, son 5 sürümü tutar.

## 4. İlk giriş ve kullanıcılar

1. `https://<adres>:8443` adresini açın; uyarıyı geçin. Giriş sayfası gelir.
2. `evren.yonetici` ve ilk parolayla girin; Evren sizden yeni parola ister (en az 12 karakter; adınızı ya da kullanıcı
   adınızı içermesin — uzun bir cümle iyidir).
3. **Yönetim → Kullanıcılar → Kişi ekle** ile kişi açın, **Rol ver** ile rolünü verin, **Giriş hesabı aç** ile geçici
   parola üretin. Geçici parola bir kez gösterilir; kişiye güvenli bir yoldan iletin. Kişi ilk girişte kendi parolasını
   belirler.
4. Parolasını unutan için **Parolayı sıfırla**; ayrılan için **Girişi kapat** (gerekçeyle). İkisi de kişinin açık
   oturumlarını hemen kapatır. Her işlem denetim izine yazılır.

İlk yöneticinin rolleri geniş ama yükseltilmiş değildir; **Yetki yöneticisi** rolü 90 gün sürelidir (yetkili rol
kuralı). Görevler ayrılığı gereği denetçi rolü ayrı bir kişiye verilir.

## 5. Sunucuda elle yapılabilecekler

```bash
sudo sh /opt/evren/current/deploy/server/admin.sh list
```

```bash
sudo sh /opt/evren/current/deploy/server/admin.sh reset evren.yonetici
```

```bash
sudo sh /opt/evren/current/deploy/server/backup.sh elle
```

### Test ortamı referans verisi (ServiceNow ve dizin bağlanmadan)

Destek grubu, şirket, departman, maliyet merkezi, kişi ve grup üyeliği Evren'de açılmaz (kural 13). Test sunucusunda
ServiceNow ya da kurum dizini bağlanana kadar bu listeleri CSV olarak verin; araç onları ServiceNow'dan gelmiş gibi
uzlaştırıcıdan geçirir. Konum Evren'de girilir (Yönetim → Referans verileri).

Klasöre koyulacak dosyalar (UTF-8, `;` ya da `,` ayraçlı, ilk satır başlık; olmayan dosya atlanır):
`sys_user_group.csv` (name, email, manager, active), `core_company.csv` (name, customer, manufacturer, vendor,
parent), `cmn_department.csv` (name, company), `cmn_cost_center.csv` (name, account_number, manager, parent, active),
`sys_user.csv` (user_name, name, email, department, company, active), `sys_user_grmember.csv` (group, user).
Başvurular adla yazılır (kişi kullanıcı adıyla). Ayrıntı: `tools/testenv_reference.py`.

```bash
sudo sh /opt/evren/current/deploy/server/admin.sh reference /opt/evren/testveri
```

Yükleme `delta` kipindedir: dosyadan çıkarılan satır pasifleşmez, bir satırı kapatmak için `active` sütununa `false`
yazın. Aynı dosya tekrar yüklenince aynı satırlar güncellenir. Gerçek ServiceNow bağlanınca bu satırlar "Olası
mükerrerler"de görünür ve kanonik kayda eşlenir. Üretimde (`EVREN_ENV=production`) araç ve `connector-run --simulate`
çalışmaz.

### Yedekten geri yükleme (yeni ve boş bir veritabanına)

```bash
cd /opt/evren/current/deploy/server && sudo env EVREN_SECRETS=/opt/evren/secrets docker compose -p evren -f compose.yaml exec -T postgres pg_restore -U evren_owner -d evren --clean --if-exists < /opt/evren/backups/<yedek>.dump
```

Bu basit yedek test sunucusu içindir. Üretimdeki yedek ve felaket kurtarma düzeni şifreli taban yedeği ve WAL
arşividir (`tools/backup.py`, ADR-0057).

## 6. Bilinen sınırlar

- `internal` seçeneğinde tarayıcı uyarısı vardır; Entra girişi ve kurum alan adı şirket sunucularına aktarımda gelir.
- `lite` profilinde Kafka ve OpenSearch yoktur: arama PostgreSQL'den yapılır, bağlayıcılar alım geçidinden veri
  gönderemez (demo verisi doğrudan yüklenir). Bağlayıcı denemesi için `full` profili gerekir.
- Simülatörler gerçek entegrasyon kabulü değildir (bkz. `docs/14-sizden-beklenenler.md`, bölüm 7).
