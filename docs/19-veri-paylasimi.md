# Uygulamalar arası veri paylaşımı: share_v1 (P2)

Evren, GRC ve ITSM uygulamaları (ve ileride gelecek PPM, CRM gibi uygulamalar) PostgreSQL Foreign Data Wrappers
(`postgres_fdw`) ile bağlanır; en üstte ortak arayüz durur. Bu belge **Evren'in tarafını** anlatır: Evren yalnız
üreticidir, başka uygulamaya CI bilgisinden fazlasını vermez ve başka uygulamanın rolünü almaz. Kararlar
[ADR-0108](adr/0108-fdw-veri-paylasimi.md)'dedir; kapsam ilkesi [ADR-0095](adr/0095-evrenin-kapsami-ve-federasyon.md).

İki örnek akış:

- **ITSM:** Olay kaydında CI seçilirken ITSM, Evren'deki CI'ları salt okunur görür; seçim ITSM'de yapılır ve ITSM kendi
  kaydına CI'ın `sys_id`'sini yazar.
- **GRC:** Bir sunucunun işletim sisteminin destek sonu (EOS) GRC'de risk kaydıyla izlenir; risk kaydında sunucu
  Evren'den salt okunur seçilir, destek sonu tarihi Evren'in hesabıdır.

Evren'in içindeki akış değişmez: kaynaklar → akıl katmanı (kimlik, uzlaştırma, kalite) → tekil ve temiz CMDB.

## 1. Sözleşme

Sözleşme Evren veritabanındaki **`share_v1`** şemasıdır. Yalnız görünümler vardır; temel tablolar hiçbir zaman açılmaz.

| Görünüm | Ne verir | Tipik kullanım |
| --- | --- | --- |
| `ci` | Kimlik, ad, sınıf ve Türkçe adı, durumlar ve adları, emekli mi, mükerrerse ana CI, şirket ve müşteri, konum, departman, sahip ve yöneten (ad, Entra nesne kimliği), destek ve atama grubu (ad, Entra grup kimliği), üretici, IP, FQDN, seri, demirbaş, işletim sistemi (kaynak yazımı), iş kritikliği, kullanım amacı, kategori, keşif ve güncelleme zamanları | CI seçici, kayıtta CI gösterimi |
| `ci_support` | İşletim sisteminin katalog adı ve ailesi, işletim sistemi ve ürünün destek sonu, durum (`supported`, `extended`, `ending`, `ended`), hesaplandığı an | GRC'de destek sonu riski |
| `ci_redirect` | Mükerrer birleştirmede eski CI → geçerli ana CI (zincir sonuna kadar) | Tüketicideki eski başvuruyu güncellemek |
| `ci_relation` | İlişkiler (iki ucu da tüketicinin kapsamında olanlar), tip adı ve bakış adları | Etki gösterimi |
| `ci_class` | Sınıf ağacı (ServiceNow adlarıyla, Türkçe ad) | Sınıf süzgeci |
| `choice` | CI alanlarının seçim değerleri ve adları | Değer gösterimi |
| `consumer` | Bağlanan tüketicinin kendi kapsamı, sözleşme sürümü, destek sonu hesabının zamanı | Kendini doğrulama |
| `contract` | Bütün görünüm ve sütunlar, tipleri ve açıklamaları (makinece okunur) | Ara uygulama, sözleşme denetimi |

Kurallar:

- **Sürüm.** `share_v1`'de sütun kaldırılmaz, adı ve tipi değişmez; sütun eklenebilir (belgeye ve sözleşme testine girer).
  Kırıcı değişiklik `share_v2` olarak yayınlanır; v1 bir geçiş dönemi boyunca yanında kalır ve kaldırılma tarihi önceden
  duyurulur.
- **Tipler.** Yalnız PostgreSQL'in yerleşik tipleri (`text`, `smallint`, `integer`, `boolean`, `date`, `uuid`, `text[]`,
  `timestamp with time zone`). Evren'in iç alan tipleri (ör. `meta.sysid`) tüketicide olmadığı için `IMPORT FOREIGN
  SCHEMA` kırılırdı; sözleşme testi bunu denetler.
- **Açıklama.** Her görünüm ve sütunun Türkçe açıklaması vardır (`contract` görünümünde); sözleşme testi denetler.
- **Seçim değerleri** ServiceNow değeriyle gelir (ör. `operational_status = 1`); en sık kullanılan iki durumun adı `ci`'da
  hazır, ötekiler `choice`'tadır.
- **Emekli CI.** `retired` Evren'in tek tanımıdır (yaşam döngüsü End of Life ya da kurulum durumu 7). Yeni kayıtta emekli
  CI seçtirilmemelidir; eski kayıtta gösterilir.
- **Mükerrer.** Evren iki CI'ı birleştirince eski CI emekli olur ve `duplicate_of` ana CI'ı gösterir. Tüketici
  `ci_redirect` ile kendi kayıtlarındaki eski `sys_id`'yi günceller (birleştirme geri alınırsa satır kalkar). Eski CI
  emekli olduğu için yönlendirme, emekli CI'ları görmeyen tüketiciye de görünür.
- **Destek sonu** kurum politikasına (normalleştirme ve yaşam sonu kataloğu; panelden) bağlıdır. Görev çalışanı saatte bir
  ve politika değişince yeniden hesaplar; `computed_at` tazeliği söyler. Hesap Evren'in Yaşam sonu radarıyla aynıdır.

## 2. Satır kapsamı ve güvenlik

- Her tüketici uygulamanın kendi giriş rolü vardır (`evren_share_<ad>`). Rol yalnız `share_v1`'i okur: başka hiçbir
  şemada yetkisi yoktur, yazamaz (testli).
- Satır süzgeci **tüketici rolüne göredir**: kök sınıflar (alt sınıflarıyla), sağlayıcının kendi CI'ları, müşteriler
  (bütün, hiçbiri ya da liste), emekli CI'lar. Kayıtlı olmayan rol hiçbir satır görmez; kapatılan tüketicinin girişi
  kapanır ve şemaya erişimi kalkar.
- Görünümler `security_barrier`'dır: tüketicinin koşulu (ör. hata üreten bir ifade) süzgeçten önce çalışıp gizli satır
  hakkında bilgi sızdıramaz.
- **Kullanıcı kimliği FDW'den geçmez.** Süzgeç uygulama düzeyindedir; son kullanıcıya göre süzme (ör. ITSM'in müşteri
  portalında yalnız kendi şirketinin CI'ları) tüketici uygulamanın işidir. Evren her CI'da `customer` sütununu verir.
  Evren'in dış müşteri personeli (Müşteri görüntüleyici rolü) FDW'yi değil Evren'in kendi arayüzünü ve API'sini kullanır.
- **Kısıtlı veri yoktur:** Defender maruziyet ve zafiyet bilgisi, kişilerin e-posta ve telefonu sözleşmede yer almaz.
  Kişi için yalnız ad ve Entra nesne kimliği verilir (tüketici kendi kişi kaydıyla eşleştirir).
- **Kimlik doğrulama:** tüketici rolü parolasızdır; kurumun sertifika altyapısından verilen istemci sertifikasıyla
  bağlanır (`pg_hba.conf`: `hostssl evren evren_share_<ad> <ağ> cert`, sertifika CN'si rol adı). Bağlantı sayısı rol
  başına sınırlıdır.
- **Okuma izi:** Evren FDW okumalarını kişi bazında kaydedemez (kişi bilinmez). Tüketici uygulama kendi kullanıcı
  erişimini kaydeder. Tüketici kaydındaki her değişiklik (tanımlama, değişiklik, kapatma) Evren'in denetim izine düşer.

## 3. Tüketicilerin yönetimi (istenen durum)

Tüketiciler bir YAML dosyasında tanımlanır (örnek: `deploy/production/share-consumers.example.yaml`) ve **sahip rolüyle**
uygulanır. Servislerin rol açma yetkisi olmadığı için panelden değil bu araçla yapılır; panel (Sistem durumu → Veri
paylaşımı) yalnız gösterir. Ara bir bağlantı yönetim uygulaması kurulursa istenen durumu o tutar; Evren'in tarafı aynı
dosya ve araçtır.

```yaml
consumers:
  - name: itsm
    description: ITSM uygulaması — olay, problem ve değişiklik kayıtlarında CI seçimi (salt okunur)
    connection_limit: 20
  - name: grc
    description: GRC Platformu — destek sonu (EOS) gibi risk kayıtlarında sunucu seçimi (salt okunur)
    classes: [cmdb_ci_server, cmdb_ci_appl, cmdb_ci_business_app]
```

Alanlar: `name`, `description`, `classes` (yoksa hepsi), `provider` (varsayılan true), `customers` (`all` varsayılan,
`none` ya da müşteri adı/sys_id listesi; ad kanonik müşteriye çözülür), `retired` (varsayılan true), `connection_limit`
(varsayılan 10).

```bash
python tools/share_consumers.py check --file share-consumers.yaml           # dosya doğru mu
python tools/share_consumers.py plan  --file share-consumers.yaml           # veritabanıyla farkı
python tools/share_consumers.py apply --file share-consumers.yaml --by <kişi>   # uygula (tek işlem)
python tools/share_consumers.py list                                         # kayıtlı tüketiciler ve kapsamları
python tools/share_consumers.py hint --name itsm                             # pg_hba satırı ve tüketici tarafı komutları
```

Üretimde aynı komut konteynerde: `docker compose run --rm migrate share-consumers apply --file … --by …`.
Uygulama tek işlemdir; bir hata varsa hiçbir şey değişmez. Var olan bir rol başka bir role üyeyse ya da ayrıcalıklıysa
reddedilir (bir servis rolü tüketiciye çevrilemez). Dosyadan çıkarılan tüketici kapatılır; kayıt ve denetim izi kalır.

## 4. Tüketici tarafı

Tüketici kendi veritabanında bir kez:

```sql
CREATE EXTENSION IF NOT EXISTS postgres_fdw;
CREATE SERVER evren FOREIGN DATA WRAPPER postgres_fdw
  OPTIONS (host '<evren-veritabanı>', dbname 'evren', sslmode 'verify-full', fetch_size '1000',
           options '-c statement_timeout=15000');
CREATE USER MAPPING FOR <uygulama_rolü> SERVER evren
  OPTIONS (user 'evren_share_itsm', sslcert '/yol/istemci.crt', sslkey '/yol/istemci.key');
CREATE SCHEMA evren;
IMPORT FOREIGN SCHEMA share_v1 FROM SERVER evren INTO evren;

-- CI seçici (olay formu)
SELECT sys_id, name, class_label, ip_address, support_group_name
  FROM evren.ci
 WHERE NOT retired AND name ILIKE '%' || $1 || '%'
 ORDER BY name LIMIT 20;
```

Öneriler: sorgu süresi sınırı ve `fetch_size` sunucu seçeneğinde; seçilen CI'ın `sys_id`'si ile birlikte gösterim için
adı da kayıtta saklanabilir (Evren kapalıyken kayıt okunabilsin); `ci_redirect` günde bir taranır. Evren veritabanı
kapalıyken FDW sorgusu hata verir; tüketici CI seçimini bu durumda ertelemelidir.

## 5. FDW'nin yapmadıkları

- **Yazma yok.** Golden record'a tek yazan uzlaştırıcıdır (kural 1). Başka uygulamanın Evren'de bir CI'ı değiştirmesi
  gerekiyorsa Evren API'sini kullanır (elle düzenleme isteği, uzlaştırmadan geçer).
- **Olay yok.** FDW yalnız çeker. "CI emekliye ayrıldı" gibi bildirimler için olay akışı (Kafka, imzalı webhook) kullanılır.
- **Öteki yollar kalır.** REST API (self-service, betikler), ServiceNow uyumlu Table API, Evren MCP sunucusu ve ServiceNow
  replikası FDW'ye geçmez.
- **Ters yön (öteki uygulamaların verisi Evren'e)** henüz yoktur. Örneğin GRC'deki yapay zekâ sistemleri ya da ITSM'deki
  değişiklik kayıtları ileride o uygulamaların kendi paylaşım şemalarından bir **kaynak** gibi okunabilir
  (bağlayıcı → alım → uzlaştırma); bu, o uygulamaların şeması belli olunca ayrı adımdır.

## 6. Sınama

- Birim: tüketici dosyası doğrulaması, kapsam cümlesi, destek durumu, görünüm listesi (`test_share.py`).
- PostgreSQL: sözleşmenin dondurulmuş sütunları ve tipleri, her sütunun açıklaması, rolün yalnız `share_v1` okuması ve
  yazamaması, satır kapsamı, müşteri ve emekli sütunlarının Evren'in tanımıyla aynılığı, mükerrer zinciri, ilişki
  kapsamı, destek sonu değerleri, hatalı istenen durumun reddi, kapatma ve denetim izi; **gerçek postgres_fdw** ile
  ikinci veritabanında içe aktarma, CI seçici sorgusu ve yazma reddi (`test_share_pg.py`).
- Görev çalışanı turunda destek sonu değerleri, API'de Sistem durumu kartı.

Bilinen sınırlar: canlı kurum ortamında sertifikayla bağlantı, ağ ve başarım (büyük CMDB'de seçici sorgusu) kurulumda
sınanacaktır (U10). Ad aramasında dizin yoktur (`ILIKE '%…%'` tam tarama yapar; 140 bin CI'da kabul edilebilir, gerekirse
trigram dizini eklenir).
