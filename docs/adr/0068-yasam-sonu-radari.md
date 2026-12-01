# ADR-0068: Yaşam sonu radarı — katalog, eşleme, hizmete bağlanan risk ve sahibine görev

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.4; plan F3-07)

## Bağlam

F3-07 üç şey ister:

- desteği biten işletim sistemi ve donanımın görülmesi;
- lisans uyumu;
- hizmet ve birim bazında maliyet.

Bulgular kalite kuralı ve kampanyayla sahibine görev olarak gitmelidir.

Evren'de var olanlar:

- işletim sistemi adı ve sürümü (keşif ve sanallaştırma rolleri);
- ara katman ve veritabanı örneklerinin sürümü (bağımlı CI, ADR-0050);
- donanım modeli (`model_id`);
- hizmet zinciri ve iş kritikliği (P1.4);
- kalite kuralı, bulgu ve görev altyapısı (ADR-0037, ADR-0046);
- panelden yönetilen kurum politikaları (ADR-0067).

Eksik olan iki şey vardı. Destek bitiş tarihlerini tutan bir katalog yoktu. Evren'in hiçbir kaynağı lisans hakkı ya da maliyet verisi taşımıyor.

## Karar

### 1. Katalog bir kurum politikasıdır (`metadata/lifecycle.yaml`, `evren_core.lifecycle`)

Ürün başına şu bilgiler tutulur:

- ad ve tür (işletim sistemi, yazılım, donanım modeli);
- eşleme;
- üreticinin destek bitişi ve isteğe bağlı ana destek bitişi;
- kurumun ek sözleşmesiyle geçerli bitiş (`extended_until`);
- bilginin kaynağı.

Katalog bir kurum politikasıdır. Üreticinin ilan ettiği tarih kurumun sözleşmesiyle değişir: Windows Server ESU, Red Hat ELS, Oracle Extended Support. Doğru tarihi kurum bilir.

Katalog panelden değişiklik setiyle düzenlenir (ADR-0067, dokuzuncu politika). Ürün başına "Düzenle…", ürün ekleme ve kaldırma vardır. Yayınlanan değer API'de ve görev çalışanında hemen geçerlidir.

Tohum katalog herkese açık üretici sayfalarından alındı (01.12.2026) ve kurumca doğrulanmalı:

- Windows Server 2012/R2, 2016, 2019, 2022;
- Red Hat Enterprise Linux 7, 8, 9;
- SQL Server 2016, 2019, 2022;
- Oracle Database 19c;
- PostgreSQL 13–17;
- Apache Tomcat 8.5 ve 9.

Durumlar bugüne göre türetilir, saklanmaz:

| Durum | Anlamı |
| --- | --- |
| Desteği bitti | Geçerli bitiş geçmişte. |
| Desteği bitiyor | Bitişe `warn_months` (varsayılan 12) aydan az var. |
| Yalnız güvenlik desteği | Ana destek bitti, güvenlik güncellemesi sürüyor. |
| Destekte | Ana destek sürüyor. |
| Kataloğa eşlenmedi | CI'ın sınıfı katalogda var ama sürümü yok. |

### 2. Eşleme düzenli ifade almaz

Ürün satırı iki şeyle tanımlanır:

- **Aranan metin:** değerin harf ve rakamlarında aranır. Büyük/küçük harf ve boşluk önemsizdir; "Microsoft Windows Server 2012 R2 Standard" ile "WindowsServer2012R2" aynıdır.
- **Sürüm öneki:** "13" → "13" ve "13.0.6300" eşleşir, "130" eşleşmez.

Satırlar sırayla denenir, ilk eşleşen kazanır. Doğrulayıcı, daha genel bir satırın sonraki özel satırı gölgelemesini reddeder ("2012" satırı "2012 R2"den önce gelirse).

Python eşlemesi CI ayrıntısında kullanılır. SQL eşlemesi radarda, CI listesinde ve kalite kuralında kullanılır. İkisi aynı anlamdadır ve testlidir: 12 örnek, gerçek PostgreSQL. Kullanıcıdan alınan metin sorguya parametre olarak gider; alan adları sözlükten çözülür.

### 3. Risk hizmete bağlanır

Radar (`GET /api/v1/lifecycle`) şunları gösterir:

- duruma göre CI sayıları;
- ürünler (CI sayısı ve CI listesine iniş);
- risk taşıyan hizmetler: desteği biten veya bitmek üzere olan CI'ların etki zinciriyle dayandığı hizmetler. P1.4'ün hizmet zinciri sorgusu kullanılır; sıra en kritik hizmetten başlar, sonra en erken bitişe göre;
- hiçbir hizmete bağlı olmayan riskli CI sayısı ("etkisi bilinmiyor");
- kataloğa eşlenmeyen değerler (katalog bakımı için).

Sayılar kişinin okuyabildiği CI'lardan hesaplanır. Görülemeyen hizmetin adı yazılmaz, yalnız sayılır.

CI ayrıntısında, risk varsa bir "Yaşam sonu" satırı görünür. CI listesine yeni kapsamlar eklendi: `yasam-sonu-bitti`, `yasam-sonu-bitiyor` ve ürün kapsamı `yasam-sonu.<ürün>`.

### 4. Sahibine görev: kalite kuralı türü `lifecycle_risk` (göç 0066)

Kural, seçilen durumlardaki (varsayılan: bitti, bitiyor) ve seçilen türlerdeki CI'ları bulur.

- **Bulgu:** ürünü, durumu ve bitişi yazar ("Windows Server 2012 R2: desteği bitti (10.10.2023)").
- **Görev:** sahibine gider; öncelik CI'ın taşıdığı hizmetin kritikliğinden gelir (P1.4).
- **Kapanış:** CI yükseltilince ya da kurum ek sözleşme tarihini kataloğa girince bulgu kendiliğinden kapanır.

Görev çalışanı kuralı her turda yürürlükteki katalogla derler. Panelde hazır şablon vardır: "Desteği biten veya bitmek üzere olan bileşen".

### 5. Genel politika düzenleyicisine eklenenler

- tarih alanı;
- satır başına düzenleme (`per_row`);
- satır ekleme (`add`, kimlik addan üretilir, yeni satır başa girer);
- satır kaldırma (`removable`);
- boş kalabilen alanlar (`optional`, `always`);
- sınıf seçimi (`class`, API sözlükten seçim listesine çevirir).

Bunlar yaşam sonu kataloğu için eklendi. Öteki politikalar da aynı tanımla kullanabilir.

## Değerlendirilen ve reddedilen seçenekler

- **Lisans uyumunu bu adımda kurmak:** Hak ile kullanımı karşılaştırmak satın alma kaydı, hak sayısı ve lisans ölçütü ister (çekirdek, kullanıcı, kurulum). Bunlar yazılım varlık yönetiminin (SAM) verisidir ve Evren'in hiçbir kaynağında yoktur. Veri olmadan "lisans uyumu" ekranı yanıltır. Bu adımda yalnız kullanım tarafı var: ürün ve sürüm başına kurulu CI sayısı. Hak tarafı SAM verisi bir kaynak rolü olarak gelince eklenir.
- **Maliyeti bu adımda kurmak:** Hiçbir kaynak maliyet vermiyor ve metadata'da maliyet alanı yok. Ortak altyapının (sanallaştırma kümesi, depolama) hizmetlere dağıtımı ayrı bir karar ister. Ayrı adım olarak ayrıldı (Z1.4b): alan, CSV ile içe aktarma yolu, kapsama oranıyla hizmete ve birime dağıtım.
- **Destek bitişini dış servisten çekmek (ör. endoflife.date):** On-prem kurulumda dış bağlantı istenmez. Kurumun sözleşme tarihi dış serviste de yoktur. Gerekirse ileride bir kaynak rolü olur: önce gölge, sonra etkin (ADR-0009).
- **Eşlemede düzenli ifade:** Python ve PostgreSQL düzenli ifadeleri arasında fark var (geriye başvuru, bakma). Kullanıcıdan alınan ifade sorgu maliyeti riskidir. Normalleştirilmiş metin ve sürüm öneki gerçek değerlerin hepsini karşıladı (sınamada 12 biçim).
- **Durumu CI'a yazmak (alan ya da tablo):** Durum bugüne ve kataloğa göre değişir. Saklanırsa bayatlar ve golden record'a ikinci bir yazar gerekir (kural 1). Okuma anında türetiliyor.

## Sonuçlar

- Desteği biten bileşen ve ona dayanan kritik hizmet tek ekranda görülür. CI listesine ve CI'a inilir.
- Bulgular sahibine öncelikli görev olarak gider. Yükseltme ya da ek sözleşme bulguyu kapatır.
- Kurum kendi sözleşme tarihlerini panelden, dört gözle girer.

## Sınırlar

- Lisans hakkı yok. Maliyet Z1.4b'de geldi (ADR-0069).
- Tohum katalog herkese açık sayfalardan alındı, kurumun sözleşmesiyle doğrulanmalı (U10). Tomcat 9 bitişi beklenen tarihtir (en erken 31.03.2027).
- Donanım modeli eşlemesi var, tohum katalogda donanım satırı yok: model adları kuruma göre değişir, kurum ekler.
- Veriler sentetik; gerçek keşif verisinde değer biçimleriyle kabul U10'da. Kataloğa eşlenmeyen değerler listesi bu kabul için var.
