# ADR-0062: Maruziyet yönetimi — zafiyet × CI kritikliği × etkilediği iş hizmeti

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (A1.6; plan F2-12). Görev eşiği ve süreleri (`metadata/exposure.yaml`) güvenlik ekibinin ve süreç sahibinin onayına açıktır (U10).

## Bağlam

Uç nokta güvenliği kaynağı (bugün Defender) her sunucu için maruziyet düzeyi ve risk puanı verir. Bu duruş ADR-0023'ten beri kısıtlı veridir. Yalnız `cmdb.ci_security_posture` tablosunda durur ve yalnız Güvenlik okuyucu ile Denetçi API'den görür. Her gösterim denetim izine yazılır.

F2-12 bu veriyi işe dönüştürmeyi istiyor: zafiyeti, CI'ın taşıdığı hizmetin iş kritikliğiyle birleştirip önceliklendirmek, sahibine görev açmak ve GRC Platformu'na kanıt göndermek. Kısıtlı veri kuralı korunacak: duruş Table API'ye, olay akışına ve genel CI alanlarına açılmaz.

Var olanlar:

- **Kısıtlı duruş tablosu** (göç 0003) zafiyet sayısı sütunlarını taşıyordu. Bağlayıcı bu sütunları doldurmuyordu: Defender eşlemesi yalnız makine uç noktasını (`/api/machines`) okuyordu.
- **P1.4 öncelik matrisi** (`metadata/priority.yaml`): taşıdığı hizmetin iş kritikliği × kuralın önemi; hizmet zinciri SQL'i.
- **Görev altyapısı** (ADR-0035): sahip → yöneten → destek grubu sırasıyla sorumlu seçer; ServiceNow, e-posta ve Teams kanallarına gider.
- **GRC kontrol bağı** (ADR-0061): hazır kontroller CMDB-01…06; sonuç ve kanıt GRC'ye gider; kısmi veride sonuç `inconclusive`.
- **GRC Platformu'nun yama kuralları:** GRC'nin CMDB modülü kurumun ServiceNow'daki `u_` alanlarına bakar: son yama, eksik kritik yama. ADR-0061 bu alanların Evren'den beslenmediğini yazdı ve kararı bu adıma bıraktı.

Eksik olanlar:

1. Zafiyet sayıları gelmiyordu.
2. Duruştan tek bir öncelik çıkmıyordu: düzey, puan ve sayı ayrı ayrı duruyordu.
3. Görev açan servis (görev çalışanı) kısıtlı tabloyu okuyamıyordu ve okumamalıydı.
4. Güvenlik ekibinin "hangi CI önce" sorusunu cevaplayan bir ekran yoktu.
5. GRC'ye yama ve maruziyet için gidecek bir sonuç yoktu.

## Karar

### 1. Zafiyet sayıları: makine başına yalnız iki sayı

- Defender istemcisi `GET /api/vulnerabilities/machinesVulnerabilities` ucunu sayfa sayfa okur (`$top`, `$skip`; aynı kökenli `@odata.nextLink`). Uç ve izin Microsoft Learn'de doğrulandı: uygulama izni `Vulnerability.Read.All`.
- Satırlar makine başına **kritik** ve **yüksek** sayısına toplanır, sayılar kısıtlı duruşa yazılır. CVE kimliği, ürün ve KB alınmaz. Evren zafiyet listesi tutmaz; ayrıntının sistemi uç nokta güvenliği konsoludur.
- **İzin yoksa sayılar bilinmiyor kalır, sıfır yazılmaz.** Bu 401, 403 ve 404 için geçerlidir. Yanlış yapılandırma bütün sunucuları "temiz" göstermesin.
- **Değerlendirilmemiş makine de sıfır sayılmaz.** Özette satırı olmayan makine yalnız zafiyet değerlendirmesinden geçmişse (`exposureLevel` Low/Medium/High) temizdir.

### 2. Kademe: duruştan tek değer, saklanmaz

`evren_core.exposure.band` ile veritabanındaki `cmdb.ci_exposure_band` görünümü aynı hesabı yapar. Eşitlik testle denetlenir: 270 birleşimin tamamı.

| Kademe | Koşul |
| --- | --- |
| kritik | kritik zafiyet var **ve** maruziyet ya da risk yüksek |
| yüksek | maruziyet ya da risk yüksek, ya da kritik zafiyet var |
| orta | maruziyet ya da risk orta, ya da yüksek zafiyet var |
| düşük | maruziyet düşük, risk düşük ya da bilgi |
| yok | bilinen ve temiz |
| bilinmiyor | hiç veri yok ("yok" değildir) |

Görünüm sahibinin yetkisiyle çalışır ve yalnız CI kimliğini, kaynağı, gözlem anını ve kademeyi verir. Okuyabilenler yalnız görev çalışanı ve API'dir. Okuyucu rolü (MCP, dizinleyici), replika, bağlayıcı ve alım geçidi göremez.

### 3. Görev: genel metin, P1.4 önceliği, sağlıklı veriyle karar

Görev çalışanı `cmdb.ci_exposure_band` görünümünü okur. Kısıtlı tabloyu okuyamaz.

- **Hangi CI için görev açılır:** kademesi `task_band` ve üstünde (varsayılan yüksek), gözlemi taze (`max_age_days`, varsayılan 7) ve emekli olmayan CI'lar.
- **Kime ve hangi metinle:** görev sahibe gider, başlığı "Güvenlik bakımı gerekiyor — <CI>". Açıklama genel bir talimat ve öncelik gerekçesidir.
- **Öncelik ve süre:** öncelik P1.4 matrisinden gelir: taşıdığı hizmetin iş kritikliği × kademe. Süre, kademenin en uzun süresiyle sınırlıdır (kritik 7, yüksek 14, orta 30 gün).
- **Gerekçe metni kademeyi ele vermez:** aciliyet ve "kuralın önemi" metni çıkarılır (`redact_priority`).
- **Görev neyi taşımaz:** düzey, puan, sayı ve CVE. Bu görev başlığı, açıklaması, olayı ve nabız ayrıntısı için geçerlidir; dolayısıyla ServiceNow kaydı, e-posta ve Teams iletisi de bunları taşımaz.
- **Politika doğrulaması:** görev metninde ürün adı (kural 8) ve kısıtlı bilgi ipucu (`CVE-`, "risk puanı" vb.) varsa politika reddedilir.
- **Kanal:** isteğe bağlı `channel`. Kurum maruziyet görevlerini yalnız Evren içinde tutmak isterse `evren` yazar.
- **Kaynak sağlıksızsa karar yok:** duruş kaynağı rolünün son çalışması sağlıklı değilse (devre kesici `OK` değil veya tamamlanmadı) görev açılmaz ve "kademe düştü" diye kapanmaz. Bu kural 4'ün eşidir. Tek istisna emekli CI'ın görevinin iptalidir.
- **Kapanış yolu:** görev yalnız `gov.close_exposure_task` işleviyle kapanır. Görev çalışanının görev kararı sütunlarına yazma yetkisi yoktur.
  - İşlev kararı kendisi doğrular: görevden sonra gelmiş, taze bir gözlemde kademe eşiğin altında olmalı.
  - Not metni sabittir; çağıran kısıtlı bilgi yazamaz.
- **Kişinin kararı:**
  - "Bakım yapıldı" denirse bir sonraki tarama doğrular. Kapanıştan sonra gelen gözlem hâlâ eşiği aşıyorsa görev yeniden açılır.
  - "Reddedildi" denirse sorumlu değişene kadar aynı kişiye yeniden açılmaz.
  - "Geçerli değil" yoktur (bkz. itiraz 4).
- **Tur sınırı:** tur başına en çok `max_tasks_per_cycle` görev açılır, en yüksek kademe önce.

### 4. Güvenlik okuyucusu için liste: `GET /api/v1/exposure`

- **Kim görür:** yalnız kısıtlı veri okuyucuları (Güvenlik okuyucu, Denetçi).
- **Denetim izi:** yetkisiz istek 403 alır ve `restricted_read / deny` yazılır. Her gösterim `allow` yazılır.
- **Satır süzgeci:** CI okuma süzgecinden geçer (sınıf ve ABAC, ADR-0054).
- **İçerik:** kademe ve duruş (düzey, puan, sayılar, gözlem), öncelik, belirleyen hizmet, sahip, destek grubu ve görev. Sayımlarda bayat ve bilinmeyen gözlemler ayrı gösterilir.
- **Sıralama:** kademe, sonra öncelik.
- **Arayüz:** "Maruziyet" sayfası CMDB bölümündedir. Sekme yalnız kısıtlı okuyucuya görünür. Doğrudan bağlantıyla gelen başka bir kullanıcı açıklama görür; liste istenmez.

### 5. GRC'ye özet: CMDB-07, yalnız sayılar

- **Tanım:** yeni hazır kontrol CMDB-07 "Yüksek maruziyetli sunucu".
  - Örnek kümesi: taze duruş gözlemi olan canlı sunucular.
  - İstisna: kademesi görev eşiği ve üstünde olanlar.
- **Kanıt:** kanıt listesi boştur ve sonuç `restricted: true` taşır. Kanıt dosyası, GRC gövdesi ve sayfa CI adı veya kimliği taşımaz.
  - Ek sayılar: açık maruziyet görevi ve süresi geçen görev.
- **Kısmi veri:** duruş kaynağının son çalışması sağlıklı değilse sonuç `inconclusive` olur. GRC sözleşmesi bunu ister.
- **GRC'nin yama kuralları:** GRC'deki "eksik kritik yama" kontrolü, CMDB modülünün `u_` alanı kuralıyla değil, CMDB-07'ye bağlanmış otomatik kontrolle beslenir. Ham veri gitmez, kontrol sonucu gider.

## İtirazlar: önerilen ama yapılmayanlar

1. **GRC'nin `u_missing_critical_patches` / `u_last_patch` alanlarını CI başına Evren'den beslemek.** Bu, kısıtlı duruşun CI başına Table API'ye açılması demektir. GRC'nin CMDB modülünü okuyan herkes görür ve kural ADR-0023 bozulur. GRC'nin ihtiyacı CI listesi değil, denetlenebilir sonuçtur: kaç sunucu eşikte, toplama tam mı. CMDB-07 bunu verir. Ayrıntı isteyen denetçi Evren'de Denetçi rolüyle Maruziyet sayfasını açar; bu açılış da denetim izine yazılır.
2. **Görev metnine CVE, sayı veya düzey yazmak.** Görev ServiceNow'a, e-postaya ve Teams'e gider; bu kanalların okuyucu kitlesi kısıtlı veri okuyucusundan geniştir. Sahibin ihtiyacı "bu CI bakım istiyor, öncelik şu, son tarih şu"dur. Ayrıntıyı güvenlik ekibi ve uç nokta konsolu verir. Görevin varlığı ve önceliği kaba bir işaret verir; bu, F2-12'nin "sahibine görev" isteğinin kaçınılmaz bedelidir. İsteyen kurum `channel: evren` ile görevi dış kanallara hiç çıkarmaz.
3. **Evren'de CVE düzeyinde zafiyet kaydı tutmak.** Zafiyet yönetiminin kayıt sistemi uç nokta güvenliği aracıdır. Evren'in katkısı iş bağlamıdır: sahip, hizmet ve kritiklik. İkinci bir zafiyet veritabanı hem kısıtlı veri yüzeyini büyütür hem de eşitleme sorunu doğurur (yamalanan, istisna edilen, yeniden açılan CVE).
4. **Evren'de risk kabulü ("geçerli değil" istisnası).** Risk kabulü zafiyet yönetimi aracında yapılır. Defender Vulnerability Management öneriler için gerekçeli ve süreli istisna destekler; bazı gerekçeler maruziyet puanına yansır. Evren'de ikinci bir istisna tutmak iki sistemin çelişmesine yol açar. Bu yüzden maruziyet görevinde "geçerli değil" kararı yoktur. Araçtaki istisna maruziyete yansıdığında kademe düşer, görev de kendiliğinden kapanır.
5. **Kademeyi bir CI alanı olarak saklamak** (`cmdb_ci` üzerinde veya sözlükte). Alan olunca Table API'ye, olay akışına, replikaya ve aramaya gider. Bu kural 6 ile ADR-0023'ün çatıştığı yerdir. Kademe görünümde hesaplanır ve saklanmaz.
6. **Ayrı bir maruziyet öncelik matrisi.** P1.4 matrisi yeterlidir: kademe, kuralın önemi gibi aciliyet olur. İki matris, iki gerekçe dili demektir.

## Değerlendirilen seçenekler

| Seçenek | Neden seçilmedi / seçildi |
| --- | --- |
| Görev çalışanına kısıtlı tabloyu okuma izni vermek | Görev çalışanının işi kademe; düzey ve sayı gerekmez. En az yetki: görünüm. |
| Kapatmayı görev çalışanının UPDATE yetkisiyle yapmak | Görev kararı sütunlarına yazma yetkisi yeni bir saldırı yüzeyi olurdu. SECURITY DEFINER işlev kararı kendisi doğrular ve not metni sabittir (seçildi). |
| Zafiyet toplu dışa aktarma ucunu (`SoftwareVulnerabilitiesByMachine`) kullanmak | Daha büyük kurulumlarda verimlidir ama CVE düzeyinde dosya indirir; ihtiyaç iki sayıdır. Ölçek gerekirse aynı toplama bu uca taşınır (sınır olarak yazıldı). |
| Kademeyi Python'da hesaplayıp görev çalışanına sayıları okutmak | Kısıtlı sayılar başka bir servise geçerdi. SQL görünümü ile Python aynı hesabı yapar ve test eşitliği denetler (seçildi). |
| GRC'ye CI listesini maskeli göndermek (yalnız sys_id) | sys_id, Table API'den CI'a bağlanır; maske değildir. Yalnız sayılar (seçildi). |

## Sonuçlar

**Olumlu:**

- Güvenlik ekibi "hangi CI önce" sorusunu tek ekranda cevaplar: kademe × hizmet kritikliği, sahip ve görev durumu.
- Sahip, kısıtlı bilgi almadan önceliği ve süresi belli bir iş alır. Bakım yapılınca görev kendiliğinden kapanır.
- GRC'nin yama ve maruziyet kontrolü denetlenebilir bir sonuçla beslenir. Kısmi veride sonuç "kesin değil" olur.
- İzin eksikliği "temiz" görünmez. Sağlıksız kaynak görev açtırmaz ve kapattırmaz.

**Olumsuz:**

- Görevin varlığı ve önceliği kaba bir işarettir: "bu CI yüksek veya kritik kademede".
- Risk kabulü Evren'de görünmez; zafiyet yönetimi aracından okunmaz. İhtiyaç olursa araçtaki istisna durumu yalnız sayı olarak eklenebilir (sonraki iş).

**Riskler:**

- **Büyük kurulumda okuma yükü:** `machinesVulnerabilities` makine × zafiyet × yazılım satırı döndürür. 40.000 sunucuda milyonlarca satır olabilir. Bağlayıcı günde birkaç kez çalışır ve yalnız sayar. Süre sorun olursa toplu dışa aktarma ucuna geçilir. Canlı ölçüm U10'dadır.
- **Sayfalama parametresi:** Microsoft'un belgesinde bu uç için en büyük değer `$stop` olarak yazılmış; belge setinin geri kalanı `$top` kullanıyor. Kodda `$top` ve `$skip` var, `@odata.nextLink` de izleniyor. Canlı kabulde doğrulanacak.
- **Kademe kuralı:** Kuralın kurumun risk diliyle örtüşmesi güvenlik ekibinin onayına bağlıdır. Eşik ve süreler metadata'dadır; değişiklik değişiklik setiyle yayınlanır.

## Güvenlik ve uyum etkisi

- **ADR-0023 korunur:**
  - Yeni kısıtlı veri saklanmaz. Sayılar zaten var olan kısıtlı sütunlara yazılır.
  - Kademe görünümü yalnız iki servise açıktır.
  - Table API, CI listesi, CI ayrıntısının genel alanları, olay akışı, MCP, arama ve replika duruşu ve kademeyi görmez (testler: API, veritabanı rolleri, tarayıcı).
- **Görev kararı bütünlüğü:**
  - Görev çalışanı görevi işlev dışında kapatamaz (yetki testi).
  - İşlev, kural görevini kapatmaz.
  - İşlev, kademe hâlâ yüksekken görevi kapatmaz.
- **Denetim izi:** kısıtlı listenin her açılışı ve her reddi kaydedilir. Denetçi incelemesinde görünür.
- **ISO/IEC 27001:** A.8.8 (teknik zafiyet yönetimi) için iş bağlamlı önceliklendirme ve kanıt. A.5.9 (varlık envanteri) bağı sahip ve hizmetle kurulur.
- **Tehdit modeli (docs/06):** yeni dış uç (`/api/v1/exposure`) ve yeni kaynak ucu (zafiyet okuma) için satırlar eklendi.

## Doğrulama

- **Çekirdek** (`test_exposure.py`, `test_connector_defender.py`):
  - kademe tablosu;
  - eşik;
  - gerekçe arındırma;
  - politika doğrulaması (ürün adı, CVE ve "risk puanı" ipucu, kanal adı reddedilir);
  - zafiyet toplama (CVE kaydı yok);
  - izin yok → sayılar bilinmiyor (günlükte sır yok);
  - değerlendirilmemiş makine sıfır sayılmaz;
  - aynı kökenli sayfalama.
- **Görev çalışanı** (`services/governance/tests/test_exposure_pg.py`, gerçek PostgreSQL, görev çalışanı rolüyle):
  - SQL görünümü ile Python aynı (270 birleşim);
  - görev genel metinli; sızıntı denetimi: düzey, sayı, "kuralın önemi", CVE;
  - kaynak sağlıksız veya çalışma yarım → açılmaz ve kapanmaz; bayat gözlem → açılmaz;
  - kademe düşünce kapanır; emekli CI'da iptal edilir;
  - kişi kapattıktan sonra yalnız yeni gözlemle yeniden açılır; reddeden sorumluya açılmaz;
  - tur sınırı en yüksek kademeden başlar; kanal seçimi;
  - görev çalışanı kısıtlı tabloyu okuyamaz, görevi işlev dışında kapatamaz;
  - CMDB-07 yalnız sayı verir, kısmi veride `inconclusive` olur; GRC gövdesinde ve kanıt dosyasında CI adı ve kimliği yoktur.
- **API** (`test_api_exposure.py`):
  - yetkisiz 403 ve ret kaydı;
  - Güvenlik okuyucu ve Denetçi sıralı listeyi görür (hizmet kritikliğiyle öncelik 1);
  - Table API, CI listesi, CI ayrıntısı ve kontrol sayfasında sızıntı yoktur;
  - okuyucu, MCP, dizinleyici, replika ve alım geçidi rolleri görünümü okuyamaz.
- **Veritabanı yetkileri** (`test_postgres.py`): görünüm ve işlev satırları.
- **Arayüz** (`test_web_api.py`):
  - Güvenlik okuyucu sekmeyi görür; satır Enter ile açılır, Esc kapatır; kademe süzgeci çalışır;
  - açılış denetim izinde görünür;
  - mobilde yatay taşma yok;
  - yetkisiz kullanıcıya sekme görünmez ve liste istenmez.
- Veriler sentetiktir. Defender ve GRC Platformu ile canlı kabul U10'dadır.
