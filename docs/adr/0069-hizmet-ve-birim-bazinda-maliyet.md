# ADR-0069: Hizmet ve birim bazında maliyet — alan, toplu güncelleme ve eşit paylı dağıtım

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.4b; plan F3-07 kalanı)

## Bağlam

F3-07'nin son parçası hizmet ve birim bazında maliyettir. Yaşam sonu radarı (ADR-0068) bunu ayırmıştı, çünkü üç şey eksikti:

- Metadata'da maliyet alanı yoktu.
- Evren'in hiçbir keşif kaynağı maliyet vermiyor. Değer ServiceNow'da, finans tablolarında ya da kişilerin elinde.
- Ortak altyapının (sanallaştırma sunucusu, depolama) hizmetlere nasıl dağıtılacağı bir karar ister.

ServiceNow `cmdb_ci` tablosunda bu iş için iki standart alan vardır: **Cost** (`cost`, yerel para biriminde değer) ve **Cost currency** (`cost_cc`). Alanların varlığı ServiceNow'un tablo alanı açıklamalarından doğrulandı (`metadata/verification.yaml`, kaynak `sn_cmdb_ci_class`; karar `partial`). Sözlükteki türleri belgede yazılmıyor; kurum örneğinde U10'da denetlenir.

## Karar

### 1. Alanlar: `cost` ve `cost_cc` (göç 0067)

İki alan `cmdb_ci` kök alanı olarak eklendi. ServiceNow adlarıyla, değiştirilmeden kullanılır. Kök sınıfın alanları fiziksel kolondur (kural 6; göç 0016 ve 0017 emsal):

- `cost numeric(18,2) CHECK (cost >= 0)`
- `cost_cc text CHECK (cost_cc ~ '^[A-Z]{3}$')`

Bu alanlar yönetişim alanıdır (`reconciliation_rules.yaml`, "Yönetişim öznitelikleri"). Yetkili kaynaklar öncelik sırasıyla şunlardır:

- elle giriş (Manual, 10);
- ITSM rolü (50; ServiceNow ilk yüklemesi ve ServiceNow'da elle yapılan değişiklikler);
- hazırlama rolü (60).

Keşif araçları maliyeti ezemez (kural 5). ServiceNow bağlayıcısının eşleme dosyası iki alanı da okur.

Metadata'ya iki genel alan niteliği eklendi. Elle düzenleme, CSV içe aktarma ve toplu güncelleme ikisini de uygular:

- `min` (sayı alanında en küçük değer): `cost` için 0.
- `format: currency` (üç harfli ISO 4217 kodu; girilen değer büyük harfe çevrilir).

Ondalık alanlar sonsuz değeri ve "NaN"ı reddeder. Türkçe ondalık virgülü kabul edilir ("1250,50").

### 2. Veri girişi: genel toplu güncelleme

Var olan CI'ların alanları `sys_id` sütunlu bir CSV ile değiştirilir: `POST /api/v1/bulk-edits/preview` ve `POST /api/v1/bulk-edits`. Bu genel bir araçtır; maliyete özgü değildir. Sahip, destek grubu ya da başka elle düzenlenebilen alan için de kullanılır.

- **Önizleme hiçbir şey yazmaz.** Satır başına CI, değişen alanlar (önce → sonra; başvuru ve seçim değerleri adlarıyla) ve hatalar gösterilir. Boş hücre değişiklik değildir. Değeri aynı olan alan değişikliğe girmez. Sınıf toplu güncellemeyle değişmez. Tanınmayan sütunlar yok sayılır ve gösterilir.
- **Satır başına yetki** tek CI düzenlemesiyle aynıdır. Koşullu yazmada (ABAC, ADR-0054) koşul değişiklikten sonraki hâlde de sağlanmalıdır.
- **Satır başına doğrulama** da tek CI düzenlemesiyle aynıdır (`EditPolicy`).
- **Onayda dosya yeniden doğrulanır.** Önizlemeye güvenilmez. Değişen her CI için bir elle düzenleme isteği yazılır (`ingest.manual_edit`, Manual kaynak kaydı). Uzlaştırıcı uygular (kural 1). Denetim izine tek olay yazılır (`ci_bulk_edit`: dosya adı, satır, atlanan, alanlar).
- **Sınırlar:** en çok 2000 satır ve 2 MB. Aynı CI dosyada iki kez geçemez. Formül olabilecek hücreler reddedilir. İşlem anahtarı zorunludur (yinelenen istek ikinci kez yazılmaz).

Maliyet sayfası maliyeti eksik CI'ların dosyasını verir (`GET /api/v1/cost/template`). Dosya aynı biçimdedir: `sys_id`, bilgi sütunları ("Ad (bilgi)", "Sınıf (bilgi)"; yüklemede yok sayılır), `cost` ve `cost_cc`. Hücreler formül olarak yorumlanmaz. Kullanıcı dosyayı doldurup "Toplu güncelle…" ile yükler.

### 3. Dağıtım: eşit pay, en yakın hizmet (`evren_core.cost`)

Dağıtım okuma anında yapılır, saklanmaz. Kurallar:

1. **Aşağı iniş.** Her hizmetten etki zinciri boyunca aşağı inilir. P1.4'ün ilişki yönleri ve en çok adım sayısı kullanılır.
2. **Başka hizmette durulur.** O hizmetin altyapısı onundur. İş hizmeti → uygulama hizmeti zincirinde maliyet en yakın hizmette kalır.
3. **Eşit pay.** Maliyeti olan her CI'ın maliyeti, zincirinde bulunduğu hizmetlere eşit paylaştırılır.
4. **Hizmetin kendi maliyeti** kendisinde kalır.
5. **Dağıtılmayan maliyet.** Hiçbir hizmetin zincirinde olmayan maliyet ayrı gösterilir ve CI listesine inilir.
6. **Para birimi.** Para birimi boş ya da kurumun para birimi olan değer sayılır. Başka para birimindeki değer toplamlara girmez. Çevrim kuru Evren'de tutulmaz; bu değerlerin sayısı gösterilir.
7. **Kapsama.** Hizmet zincirlerinde, maliyeti beklenen sınıflardaki CI'ların kaçında maliyet olduğu hesaplanır. Kapsama düşükse özet cümlesi "toplamlar eksik olabilir" der. Eksik CI'lar hizmete göre CI listesine iner (`maliyet-eksik.<hizmet>`).

`GET /api/v1/cost` şunları döner:

- toplam, dağıtılan ve dağıtılmayan maliyet;
- hizmetler: kendi maliyeti, altyapı payı, toplam, en büyük kalemler, kapsama;
- birimler (hizmetin departmanı);
- maliyet merkezleri (CI'ın maliyet merkezi, doğrudan maliyet);
- başka para birimindeki CI sayısı.

Maliyetler kişinin okuyabildiği CI'lardan hesaplanır. Görülemeyen hizmetin adı yazılmaz; sayısı ve payının toplamı söylenir.

### 4. Politika: para birimi ve anlamı (`metadata/cost.yaml`, onuncu politika)

Maliyet politikasının üç bölümü vardır:

- **Para birimi.** Kurumun para birimi.
- **Maliyetin anlamı.** Aylık işletim maliyeti ya da yıllık maliyet. Değer değişmez; anlamı ve ekrandaki etiket değişir.
- **Maliyeti beklenen sınıflar.** Kapsama oranının paydasıdır: sunucu, sanal makine, depolama aygıtı, veritabanı örneği; isteğe bağlı olarak uygulama sunucusu, ağ cihazı, Kubernetes kümesi ve uygulama.

Panelden değişiklik setiyle düzenlenir (ADR-0067). Prova, para birimi değişince toplamlara giren CI sayısının nasıl değişeceğini söyler.

## Değerlendirilen ve reddedilen seçenekler

- **Ağırlıklı dağıtım (çekirdek, bellek, depolama payına göre).** Daha doğru, ama her kaynak türü için ayrı ölçü ve bu ölçülerin güvenilir verisi gerekir. Kaynaklarda kapasite verisi var, kullanım verisi yok. Eşit pay açıklanabilir ve denetlenebilir. Ağırlık ileride politikaya bir dağıtım yöntemi olarak eklenebilir.
- **Hizmetten hizmete dağıtım (iş hizmetinin toplamına uygulama hizmetini katmak).** Toplamlar iki kez sayılır, döngülü bağımlılıkta belirsizleşir. Maliyet en yakın hizmette kalır; üst hizmet görünümü ayrı karardır.
- **Maliyeti ayrı bir tabloda tutmak (dönem başına).** ServiceNow'da alan CI'dadır; replika ve Table API aynı alanı bekler. Dönemsel geçmiş zaten değişim geçmişinden okunur (ADR-0031).
- **Para birimi çevirisi.** Kur kaynağı, tarih ve yuvarlama kurumun finans kararıdır. Evren yanlış toplam göstermek yerine çevrilmeyen değerleri sayar.
- **Toplu güncellemeyi yalnız maliyet için yapmak.** Aynı yetki, doğrulama ve uzlaştırma yolu her elle düzenlenebilen alan için geçerli. Genel araç ikinci bir yazma yolu açmaz.
- **Lisans hakkı.** Hâlâ SAM verisi gerektirir (ADR-0068); bu adımda yok.

## Sonuçlar

- Hizmetin aylık maliyeti, ortak altyapı payıyla birlikte tek ekranda görünür. Birim ve maliyet merkezi toplamları da aynı ekrandadır. Toplamın ne kadar eksik olduğu da söylenir.
- Eksik maliyet dosyası indirilip doldurulur ve geri yüklenir. Değer uzlaştırmadan geçer, denetim izinde kalır.
- Kurumun para birimi ve maliyetin anlamı panelden, dört gözle değişir.

## Sınırlar

- Maliyet verisi sentetiktir. Gerçek değerler ServiceNow ilk yüklemesiyle ya da kurumun finans dosyasıyla U10'da gelir.
- Eşit pay basit bir modeldir. Ortak sunucuyu yoğun kullanan hizmet de az kullanan hizmet de aynı payı alır.
- Sanallaştırma sunucusuna ve onun sanal makinelerine birlikte maliyet girilirse ikisi de sayılır. Kurum hangisine gireceğine karar vermelidir.
- Çevrim kuru yok. Başka para birimindeki değerler toplamlara girmez.
- Lisans hakkı ve SAM verisi yok.
