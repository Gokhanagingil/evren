# ADR-0102: Müşteri ayrımı (müşteri kapsamı)

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (T1, F1-47). Proje sahibinin yanıtları (03.12.2026): müşteriler dış müşteridir;
  ServiceNow'da domain separation yok; müşteri personeli Evren'e Entra ile girecek; paylaşılan altyapı var.

## Kapsam süzgeci (ADR-0095)

1. **Tekil ve güvenilir CMDB'ye hizmet ediyor mu?** Evet. Bugün iki müşterinin aynı özel IP'si ya da aynı adlı sunucusu
   tek CI'a bağlanabilir. Bu, golden record'un doğruluğunu doğrudan bozar.
2. **Hangi uygulamanın işi?** CI'ın kime ait olduğu ve kimin görebileceği CMDB'nin işidir. Müşteri kaydı (şirket)
   ana veridir ve ServiceNow'dan, ileride CRM'den gelir (kural 13). Müşteriyle sözleşme, faturalama ve talep ITSM'in ve
   CRM'in işidir; Evren yalnız CI'ın müşterisini bilir.
3. **Eleştiri.** Müşteri personelinin Evren'e girmesi saldırı yüzeyini büyütür. Bir müşterinin başka bir müşterinin
   tek bir CI adını görmesi bile ihlaldir. Bu yüzden süzgeç tek bir yerde değil, her okuma yolunda zorunlu ve testli
   olmalıdır. Tam çok kiracılılık (ayrı veritabanı ya da ServiceNow'daki gibi alan ayrımı) bu aşamada gerekmez ama
   açık soru olarak kalır (KVKK, fiziksel ayrım).

## Bağlam

- ServiceNow'da müşteri ayrımı için domain separation vardır: kayıtlara `sys_domain` eklenir. Hizmet sağlayıcılar (MSP)
  için düşünülmüştür ve eklentiyle açılır. ServiceNow, tam yalıtım için ayrı örnekleri önerir
  ([ServiceNow: hizmet sağlayıcı başvuru mimarisi](https://docs.servicenow.com/bundle/utah-platform-security/page/administer/company-and-domain-separation/reference/bp-sp-reference-arch-ds.html),
  [domain separation terimleri](https://www.servicenow.com/docs/r/washingtondc/platform-security/bp-terms-conditions.html)).
  Kurumda domain separation kullanılmıyor.
- ServiceNow'da CI'ın şirketi `cmdb_ci.company` alanıdır ve `core_company`'ye başvurur
  ([CMDB company alanı](https://www.servicenow.com/community/itom-forum/update-company-on-ci-table/m-p/3353142)).
  Task kayıtlarında şirket alanı çoğu zaman `customer=true` şirketlerle sınırlanır
  ([şirket alanında customer=true](https://www.servicenow.com/community/cmdb-forum/why-does-the-company-field-on-problem-ticket-use-a-reference/m-p/3520469)).
- Evren'de `cmdb_ci.company` çekirdek sütun olarak var. Şirketin müşteri bayrağı ve üst şirketi var (ADR-0100). Kişinin
  şirketi kurum dizininden gelir (ADR-0101). Yetkide nitelik koşulları var (ADR-0054). Yani yapı taşları hazır; eksik
  olan, müşterinin kimlikte ve okumada bağlayıcı bir sınır olması.

## Karar

### 1. CI'ın müşterisi: `cmdb_ci.company`

- Müşteri, müşteri bayraklı (`customer = true`) şirket kaydıdır. CI'ın müşterisi `cmdb_ci.company` alanıdır
  (ServiceNow adıyla).
- Şirketi boş ya da müşteri olmayan şirket olan CI, sağlayıcının CI'ıdır (kurumun kendi ya da paylaşılan altyapı).
- `company` yönetişim alanıdır (kural 5): keşif aracı yazamaz. Yazanlar ve öncelikleri:
  1. Elle giriş.
  2. ITSM (ServiceNow'daki CI şirketi).
  3. Hazırlama (self-service talebinin müşterisi).
  4. En düşük öncelikle veri kaynağı örneğinin bildirdiği müşteri kapsamı (madde 2).

### 2. Müşteri kapsamı veri kaynağı örneğinden gelir

- Müşterinin ağını tarayan bağlayıcı örneği (ör. müşteri A'nın vCenter'ı) tanımında müşteriyi bildirir:
  `customer: <şirket adı>`.
- Çalıştırıcı bunu kayıt zarfının bağlamına koyar (`context.customer_scope`). Bağlam kimlik değildir, ama kimliğin hangi
  kapsamda aranacağını söyler (ADR-0052 bağlam alanı).
- Kapsamı olmayan örnek sağlayıcının altyapısını tarar.
- Uzlaştırıcı, şirketi boş CI'a kapsamı Platform rolüyle en düşük öncelikte yazar. Böylece elle, ITSM ya da hazırlama
  kaynağının bildirdiği şirket her zaman kazanır.
- Kapsam ile CI'ın şirketi çelişirse kalite bulgusu açılır. Değer sessizce değişmez.

### 3. Kimlik müşteri kapsamında

- **Kapsamlı anahtarlar:** ad, kısa ad, FQDN ve IP müşteri içinde benzersizdir. İki müşteride aynı özel IP ya da aynı
  sunucu adı olağandır. Bu anahtarlar kapsamla birlikte aranır.
- **Küresel anahtarlar:** seri numarası, donanım UUID'si, MAC ve dış kimlikler küreseldir. Fiziksel cihaz iki müşteride
  birden olamaz.
- **Otomatik birleşme yok:** küresel bir anahtar başka müşterinin CI'ına uyarsa otomatik eşleşme olmaz. Kayıt eşleştirme
  kuyruğuna gider ve gerekçesi "farklı müşteri" olur (kural 7'nin genişletilmesi). İki müşterinin verisi hiçbir koşulda
  kendiliğinden tek kayda birleşmez.
- Kapsamsız (sağlayıcı) kayıt yalnız kapsamsız CI'larla ad ya da IP üzerinden eşleşir.
- Ad ve IP çakışma denetimi (ADR-0064) ile ağ üyeliği (VLAN ve en dar alt ağ, ADR-0086) müşteri içinde hesaplanır.

### 4. Müşteri personeli: kısıtlı rol, her okuma yolunda aynı süzgeç

- **Kimlik:** müşteri personeli kurum dizininden gelir. Kişinin şirketi müşteri bayraklı şirkettir (ADR-0101).
- **Rol:** yeni rol `evren_customer_viewer` (Müşteri görüntüleyici). Yetkileri:
  - Yalnız `company = $user.company` olan CI'ları okur. Bunun için ABAC'a yeni `$user.company` niteliği eklenir.
  - Yalnız iç ve genel hassasiyetteki alanları görür.
  - Kendisinin sahibi olduğu CI'larda sahiplik teyidi yapar.
  - Yönetim, kural, şema, kuyruk, kaynak ve denetim ekranlarına erişemez.
- **Görevler ayrılığı:** müşteri rolü kurum personeli rolleriyle aynı kişide birleşemez.
- **Aynı süzgeç her okuma yolunda:** liste, ayrıntı, ilişki haritası, etki ve senaryo, arama dizini (belgede şirket,
  sorguda süzgeç), Table API, MCP, CSV dışa aktarma, olay aboneliği (müşteri rolü abonelik açamaz) ve bildirimler.
- **Yalıtım testleri:** iki müşteri ve sağlayıcı CI'larıyla her yolda yalıtım sınanır. Görünmeyen CI sayı olarak bile
  sızmaz.

### 5. Paylaşılan altyapı

- Paylaşılan CI (ör. ortak küme, depolama, ağ cihazı) sağlayıcının CI'ıdır. Müşterinin şirketi yazılmaz.
- Müşteri personeli, kendi iş hizmetlerinin bağımlılık zincirindeki paylaşılan CI'ı sınırlı alanla görür: ad, sınıf,
  operasyonel durum.
- Zincirde öteki müşterilerin CI'ları görünmez. Sayıları da gösterilmez.
- Etki analizinde müşteri, paylaşılan bir CI'ın arızasının kendi hizmetlerini nasıl etkilediğini görür; kimleri daha
  etkilediğini görmez.

### 6. ServiceNow replikası

CI'ın şirketi ServiceNow'a `company` alanıyla gider. Şirketin ServiceNow karşılığı replika eşlemesiyle bulunur
(ADR-0101). ServiceNow'da domain separation kurulmaz (kural 11).

## Adım planı (izlek T1; ~18–22 saat)

1. **T1.1** bu karar ve plan.
2. **T1.2** müşteri kapsamı verisi:
   - örnek tanımında müşteri ve zarf bağlamı;
   - uzlaştırıcıda kapsamdan şirket (Platform, en düşük öncelik);
   - kapsam ile şirket çelişkisi için kalite kural türü;
   - CI listesinde müşteri sütunu ve süzgeci.
3. **T1.3** kimlik kapsamı:
   - kapsamlı anahtarlar, küresel anahtarda müşteri çelişkisi ve kuyruk gerekçesi;
   - ad/IP çakışma denetimi ve ağ üyeliğinde kapsam;
   - uzlaştırıcı ve kuru çalıştırma testleri.
4. **T1.4** müşteri rolü:
   - `$user.company`, `evren_customer_viewer`, alan sınırı, görevler ayrılığı;
   - API, Table API, MCP ve dışa aktarmada süzgeç;
   - iki müşterili yalıtım testleri.
5. **T1.5** arama dizini, olay aboneliği, bildirimler; paylaşılan altyapının hizmet zincirinde sınırlı alanla
   görünmesi.
6. **T1.6** arayüz (müşteri personelinin sade görünümü), tehdit modeli, kılavuz, belgeler, önizleme.

## Uygulama notu: T1.2 müşteri kapsamı verisi (03.12.2026)

- **Örnek tanımı:** `customer: <şirket adı>` (1–200 karakter, tek satır). Yalnız CI kaydı veren kaynakta geçerlidir;
  dizin kaynağı (EntraID) CI yazmadığı için reddedilir. Entegrasyon sihirbazı alanı gösterir ve ad müşteri işaretli bir
  şirkete çözülmezse uyarır. Çalıştırıcı `--customer` ile verir; arşivden yeniden işlemede de aynı kapsam gider.
- **Zarf:** kapsam her kaydın bağlamındadır (`context.customer_scope`), öznitelik değildir. Keşif aracının kendi
  `company` değeri hâlâ yetkisizdir (kural 5).
- **Uzlaştırıcı:** bağlı kaynak kayıtlarının bildirdiği kapsam **tek** ise ve tek ad anahtarıyla müşteri bayraklı tek bir
  kanonik şirkete çözülüyorsa, `company` adayı Platform rolüyle (öncelik 90) eklenir. Elle (10), ITSM (50) ve hazırlama
  (60) her zaman önce gelir. Kapsam çözülmezse ya da iki farklı kapsam varsa aday üretilmez ve var olan değer korunur
  (uzlaştırıcının genel kuralı: yetkili değer yoksa mevcut kalır). Kapsamın çözüldüğü şirket değişince CI yeniden
  uzlaştırılır (özet girdisinde).
- **Kalite kuralı `customer_scope_conflict`** (şablon "Müşteri kapsamı ile şirket çelişiyor"; doğruluk, yüksek). Üç
  neden:
  - `multiple`: iki müşterinin kapsamı tek CI'da;
  - `unresolved`: kapsam müşteri bayraklı tek bir şirkete çözülmüyor;
  - `differs`: CI'ın şirketi kapsamın müşterisinden farklı (takma ad kanonik kayda çözülür).

  Şirketi boş CI bulgu değildir; uzlaştırıcı yazar. Görev çalışanı kaynak kaydını değil, yalnız kapsamı ve çözüldüğü
  şirketi gösteren dar görünümü okur (`ingest.customer_scope_record`, göç 0099).
- **CI listesi:** "Müşteri" süzgeci (`customer=<sys_id>` ya da `saglayici`). Liste, dışa aktarma ve kayıtlı görünüm aynı
  süzgeci taşır; `#/ci/musteri=<sys_id>` bağlantısı da çalışır. `GET /api/v1/ci/customers` yalnız çağıranın görebildiği,
  emekli olmayan CI'ı olan müşterileri sayısıyla verir (satır süzgeci uygulanır). Şirket sütunu sütun seçicidedir.
- **Sınır:** iki müşterinin kapsamının tek CI'da buluşması bugün otomatik eşleşmeyle olabilir (seri ya da ad aynı). T1.3
  kimliği kapsamlı yapınca bu yalnız insan kararıyla (kuyruk, birleştirme) olabilecek; kural o durumda da yakalar.

## Uygulama notu: T1.3 kimlik müşteri kapsamında (03.12.2026)

- **Kaydın kapsamı** (uzlaştırıcı `_record_scope`): örneğin bildirdiği kapsamın müşteri şirketi; çözülmezse `?`
  önekli belirteç (hiçbir CI'ın müşterisine eşit değildir). Kapsam yoksa ve kaynak şirket yazmaya yetkiliyse (elle,
  ITSM, hazırlama) kaydın kendi şirketinin müşterisi. Yoksa kapsamsız.
- **CI'ın müşterisi**: `ref.customer_of(company)` (göç 0100). Şirket ya da kanonik kaydı müşteri bayraklıysa kanonik
  şirket; değilse yok. Kimlik profilinde saklanmaz, okuma anında türetilir; şirket elle düzeltilince kimlik de izler.
- **Çözümleyici** (`scope_relation`):
  - `same`: aynı kapsam, her anahtar geçerli;
  - `open`: biri kapsamsız ve küresel kimlik ortak. Aynı fiziksel nesnedir, eşleşir. Örnek: paylaşılan izleme aracının
    seriyle gördüğü müşteri sunucusu. Kapsamsız CI müşteri kaydıyla müşterinin olur;
  - `cross`: iki farklı müşteri ve küresel kimlik ortak. Kuyruk, gerekçesi "Farklı müşteri";
  - `out`: kapsamlar farklı, ortak küresel kimlik yok. Ad ya da IP kapsam dışına taşmaz; aday değildir.

  Kapsamlı anahtarlar: ad, kısa ad, FQDN, IP. Küresel anahtarlar: seri, UUID, MAC, dış kimlik, sınıf anahtarı.
- **Bağlı kayıt**: müşteri farkı kuyruk açmaz ve bağ değişmez. Çelişkiyi T1.2'nin kalite kuralı gösterir.
- **Elle CI açma**: girilen şirketin kapsamında mükerrer denetimi yapılır.
- **Tanımlama kuralı provası**: kayıtların kapsamıyla çözülür.
- **Mükerrer**:
  - FQDN paylaşımı yalnız aynı müşteride mükerrer adayıdır (göç 0100). Seri gibi küresel anahtar farklı müşteride de
    adaydır.
  - Birleştirmede yeni engel `musteri_farkli`. Sağlayıcının CI'ı müşterininkiyle birleştirilebilir.
- **Ad/IP çakışma denetimi**: `customer` parametresi; verilirse yalnız o müşterinin CI'ları ve kaynak kayıtları sayılır.
- **Ağ üyeliği** (CI ayrıntısı ve `network_mismatch` kuralı): CI'ın adresi yalnız kendi müşterisinin ya da sağlayıcının
  (paylaşılan) ağında aranır. VLAN üyeliği ilişkisi açık bildirimdir, kapsamdan bağımsızdır.
- **ITSM'in şirketi** başka müşteriyi söylüyorsa kayıt kuyruğa düşer; şirket sessizce değişmez. Müşteri olmayan şirket
  (sağlayıcının kendi kaydı) seriyle bağlanır ve öncelik kuralıyla şirketi yazar.
- **Bilinen sınır (paylaşılan araçlar)**: tek bir izleme ya da keşif örneği birden çok müşterinin sunucusunu kapsamsız
  görüyorsa ve seri, UUID ya da MAC vermiyorsa, ad ve IP ile müşteri CI'ına bağlanamaz; sağlayıcının CI'ı olarak ayrı
  açılır (mükerrer). Çözüm:
  - müşteri başına ayrı örnek;
  - ya da kapsamın eşleme dosyasından kayıt başına okunması (ör. Zabbix'te host grubu → müşteri). Bu ikincisi ayrı
    adımdır; proje sahibine soruldu.

## Uygulama notu: T1.4 müşteri görüntüleyici rolü (03.12.2026)

- **Rol:** `evren_customer_viewer` ("Müşteri görüntüleyici", göç 0101). Tek izni CI okuma, iç hassasiyete kadar,
  koşul `company in $user.company`.
- **`$user.company`** liste niteliğidir: kişinin şirketi (kurum dizininden) müşteri bayraklıysa kanonik kayıt ve takma
  adları. Değilse boştur, hiç CI görülmez.
- **`iam.role.customer`** işareti iki kuralı genel yapar:
  - görevler ayrılığı: müşteri rolü personel rolüyle birleşemez; rol verilirken 409, her istekte 403;
  - izin panelden değişmez (tetikleyici ve API).
- **İzin listesi:** müşteri rolü yalnız `CUSTOMER_PATHS`'teki uçlara erişir. Bunlar: kişinin kendisi, sınıf kataloğu,
  CI listesi, ayrıntı, sütunlar, müşteri listesi, dışa aktarma, arama, CMDB özeti, bildirimler, kendi liste görünümleri,
  Table API okuma ve MCP. Geri kalan her uç (sonradan eklenenler dahil) 403 `musteri_kapsami_disi`. Kurum içi paylaşılan
  liste görünümleri müşteriye gösterilmez.
- **Yalıtım testi:** iki müşteri, takma ad, sağlayıcı CI'ı ve sağlayıcı şirketin personeli ile kurulur. Bütün GET uçları
  müşteri A'nın personeliyle taranır; B'nin ve sağlayıcının CI'ı, adı, kimliği ve B'nin şirketi hiçbir yanıtta geçmez.
- **Bu adımda bilinçli olarak kapalı** (sonraki adımlar):
  - ilişki haritası, etki, senaryo ve zaman çizelgesi: paylaşılan altyapının sınırlı alanla görünmesiyle birlikte T1.5;
  - sahiplik teyidi: teyit listesi koşullu okumaya göre süzülünce, arayüzle T1.6;
  - müşteri personelinin arayüzü: bugünkü ekranlar kapalı uçları çağırır, sade görünüm T1.6. Bugün müşteri API, Table
    API ve MCP ile okuyabilir.

## Değerlendirilen seçenekler

1. **ServiceNow'daki gibi alan ayrımı (`sys_domain`).** Her tabloya alan sütunu ve hiyerarşi gerekirdi. ServiceNow'da
   kurulu değil, replika eşlemesi zorlaşırdı. Müşteri sayısı ve ihtiyaç bunu gerektirmiyor. Reddedildi; gerekirse
   ileride ayrı karar.
2. **Müşteri başına ayrı Evren kurulumu.** En güçlü yalıtımdır ama paylaşılan altyapı ve tek doğru kaynak bozulur.
   Reddedildi; KVKK fiziksel ayrım isterse yeniden değerlendirilir (açık soru).
3. **Yalnız okuma süzgeci, kimlikte kapsam yok.** İki müşterinin aynı IP'li sunucuları birleşir; süzgeç yanlış CI'ı
   doğru müşteriye gösterir. Reddedildi.
4. **Müşteriyi kaynaktan öznitelik olarak almak (keşif `company` yazar).** Kural 5'i bozar. Keşif aracının kurulumu
   hatalıysa CI sessizce başka müşteriye geçer. Reddedildi; kapsam operatörün bildirimidir ve en düşük önceliktedir.

## Sonuçlar

- İki müşterinin aynı adlı ya da aynı IP'li CI'ları ayrı kalır. Fiziksel olarak aynı cihaz kuyruğa düşer.
- Müşteri personeli yalnız kendi CI'larını ve hizmet zincirindeki paylaşılan altyapıyı görür.
- Raporlar, sahiplik ve kalite kuralları müşteri bazında süzülebilir.

## Bilinen sınırlar ve açık sorular

- Tek veritabanında mantıksal ayrımdır. KVKK açısından fiziksel ayrım gerekip gerekmediği kurumla netleşecek.
- Kapsamı bildirmeyen bağlayıcı örneğinin kayıtları sağlayıcı sayılır. Yanlış ya da eksik örnek tanımı CI'ı yanlış
  kapsama koyar. Ön denetim ve sistem durumu, müşteri ağında çalışıp kapsam bildirmeyen örneği yakalayamaz; bu kurulum
  sorumluluğudur.
- Müşteri personelinin göreceği alanlar (iç ve genel hassasiyet) kurumla gözden geçirilecek.
- Bir CI'ın iki müşteriye ait olması (ortak kullanım) modellenmez. Böyle CI paylaşılan altyapıdır.
