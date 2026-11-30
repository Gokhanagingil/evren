# ADR-0050: Bağımlı CI kapsamı — keşif yazılımı ve dosya sistemleri, Kubernetes'te sınıf başına anahtar, ayırmada bağımlıların taşınması

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.3; plan F1-23)

## Bağlam

ADR-0029 bağımlı CI kimliğini kurdu: bağımlı CI, ana CI ile yerel anahtarın birleşimidir ve küresel kimlik dizinine girmez. İlk kullanım NNMi ağ adaptörleriydi. Üç eksik kalmıştı:

1. **Keşif kaynağının yazılım ve dosya sistemi verisi alınmıyordu.** Keşif sunucuda çalışan yazılımı (Tomcat, Oracle örneği) ve dosya sistemlerini bilir. CMDB'de bunlar sunucunun bağımlı CI'larıdır. Etki analizi ("bu sunucu durursa hangi veritabanı durur?") bunlarla anlam kazanır.
2. **Kubernetes'te farklı türler çakışıyordu.** Kubernetes bileşeni kuralı "küme + ad alanı + ad"dır. Yerel anahtar ise kimlik ailesi içinde aranıyordu ve bütün Kubernetes sınıfları aynı ailededir. Sonuç olarak aynı ad alanında "web" adlı Deployment ile "web" adlı Service tek CI'a düşerdi. Ad alanı ve düğüm gibi küme kapsamlı nesnelerin ad alanı olmadığından anahtarları da kurulamıyordu. IRE alımında ana CI yalnızca bağımlı uç ilişkinin ebeveyni olduğunda (uygulama "Runs on" sunucu) bulunuyordu. Küme "Contains" bileşen yönünde bileşen kuyruğa düşüyordu.
3. **Ana CI ayrılınca bağımlı "yapışkan" kalıyordu** (ADR-0029'da bilinen sınır). Yanlış birleşmiş bir sunucu kaydı ayrılınca, o kaydın getirdiği yazılım ve dosya sistemleri eski sunucuda kalıyordu. Yeni sunucunun etki analizi boş, eskisininki yanlış oluyordu.

## Karar

### Keşif: çalışan yazılım ve dosya sistemi (F1-23)

1. **Keşif istemcisi sırayla üç sorgu çalıştırır.**
   - Host, SoftwareInstance ve FileSystem sorgulanır.
   - Her satıra düğüm türü (`_kind`) eklenir ve her sorgunun sayısı ayrı denetlenir.
   - Bağımlı satırlar ana Host'un anahtarını (`host_key`) ve türünü (`parent_type`) sorgudaki takma adlarla taşır. Eşleme yalnızca bu takma adları okur. Böylece kurum örneğinde doğrulanacak tek şey sorgu metnidir (`verify: true`, F1-01).
2. **Yazılım `cmdb_ci_appl` ve alt sınıflarına gider.**
   - Sınıf ürün tipinden belirlenir: Tomcat, JBoss, WebLogic, WebSphere, Apache, IIS, nginx, Oracle, SQL Server, PostgreSQL, MySQL, Db2.
   - Ad, ürün tipi ile örnek adının birleşimidir (ör. "Oracle Database Server ORCLPRD"). Bunun için eşleme motoruna `join` eklendi.
   - SI'ın kendi adı sürümü içerdiği için kimlikte kullanılmaz; sürüm yükseltmesi yeni CI açmaz, sürüm ayrı alana yazılır.
   - Ana CI ile "Runs on" ilişkisi uzlaştırıcıda kurulur (ADR-0029).
3. **Dosya sistemi `cmdb_ci_file_system` olur.**
   - Yalnızca yerel dosya sistemleri alınır; uzak bağlama paylaşımı sunan sistemin dosya sistemidir.
   - Kimlik bağlama noktasıdır. `computer` alanına ana CI yazılır ve değer uzlaştırmadan geçer.
4. **Masaüstündeki yazılım ve dosya sistemi kapsam dışıdır.** Host eşlemesiyle aynı süzgeç uygulanır; ana kaydı hiç gelmeyecek bir bağımlı kayıt beklemede kalmaz.
5. **Paket envanteri (kurulu yazılım listesi) alınmaz.** Paket CI değildir. ServiceNow'da da yazılım varlık yönetiminin tablosundadır (`cmdb_sam_sw_install`) ve bu ayrı bir karardır.

### Kubernetes: sınıf başına anahtar

6. **Tanımlama kuralına `class_scoped` eklendi (Evren uzantısı, yalnızca bağımlı kural).**
   - Bu işaretli kuralda yerel anahtar kimlik ailesinde değil, kaydın kendi sınıfında aranır.
   - Kubernetes kuralları böyledir: aynı ad alanında aynı adlı Deployment ve Service, aynı adlı düğüm ve ad alanı ayrı CI'dır.
   - Varsayılan aile başına aramadır. Böylece bir kaynağın "uygulama" dediği ile ötekinin "Tomcat" dediği aynı CI olabilir.
7. **Ad alanı ve düğüm için kural eklendi.** İkisi de küme kapsamlıdır ve küme bağlamında adla tanımlanır (doğrulama defterinde "Evren tanımı").
8. **IRE alımında bağımlı uç her iki yönde tanınır.** Kuraldaki ilişki tipi ve ana sınıfla eşleşen karşı uç kaydın ana kaydı olur; bağımlı uç ilişkinin ebeveyni de olabilir, çocuğu da. Kubernetes verisi bugün IRE uyumlu alımla gelebilir (ADR-0045). Ayrı bir Kubernetes kaynağı bu kararın konusu değildir (Sonuçlar).

### Ayırmada bağımlıların taşınması

9. **Ana kayıt başka bir CI'a ayrılınca (split) onu ana kaydı olarak bildiren bağımlı kayıtlar yeni ana CI'a taşınır.** Ayrılan kayıt başka bir makineyi anlatıyorsa onun yazılımı ve dosya sistemleri de o makineye aittir. Taşıma ayırmayla aynı işlemde ve isteyen kişinin adıyla yapılır.
   - **Bütün olarak taşıma.** Bağımlı CI'ı yalnızca bu kayıtlar destekliyorsa:
     - CI'ın sys_id'si korunur (replika ve görevler aynı kalır) ve yerel anahtarları yeni ana CI'a geçer.
     - Başvuru alanı (`computer`) zorla yeniden uzlaştırılır; denetimde neden `split` olarak görünür.
     - İlişki ("Runs on") yeni ana CI'a yazılır.
   - **Yalnızca kaydın taşınması.** Bağımlı CI'ı başka kayıtlar da destekliyorsa (ör. aynı Tomcat'i asıl sunucuda izleme aracı da görüyor) CI asıl ana CI'da kalır. Yalnızca bu kayıtlar yeni ana CI bağlamında yeniden çözülür: varsa oradaki bağımlıya bağlanır, yoksa yeni bağımlı CI açılır. Bağ `split` yöntemiyle kurulur ve eski bağın bitiş nedeni "ana CI ayrıldı" olur. Yeni ana CI'da aynı yerel anahtarlı bir bağımlı zaten varsa da bu yol izlenir.
   - **Zincir.** Yeniden çözülen kaydın kendi bağımlıları (veritabanı örneği → veritabanı) aynı yolla izler.
10. **Kaynağı kalmayan bağımlı CI silinmez** (kural 3). Son değerleriyle kalır, eskime kuralı onu emekliye önerir.
11. **Eski ilişki satırı ayırmada silinmez** (yıkıcı işlem, kural 4). Kaynağın sonraki tam çalışmasında bildirilmediği için biter (ADR-0031). Başka bir kaynak bildiriyorsa ilişki kalır.
12. **Bağımlı kayıtlar ana kayda göre dizinle bulunur** (göç 0049, kısmi ifade dizini). Ayırma tek sunucu için birkaç yüz bağımlıda da hızlıdır.

### Sıra ve ölçek

13. **Bağımlı kayıt Kafka'ya ana kaydının anahtarıyla gönderilir** (`messaging.partition_key`; ADR-0017'deki anahtarın tek istisnası).
    - Ana kaydıyla aynı bölüme düşer. Bağlayıcının gönderdiği sırayla işlenir: Keşif önce Host'ları, NNMi önce düğümleri gönderir.
    - Böylece bağımlı kayıt ana kaydından önce işlenip çalışma sonuna bekletilmez. Tüketici, yükseltme sırasında kuyrukta kalmış eski anahtarlı mesajı da kabul eder.
    - Yük testinde (10.000 sunucu × 8 bağımlı) kendi anahtarıyla 40.080 kayıt bekletildi ve çalışma kapanışında tek iş parçacığıyla 408 sn'de çözüldü. Ana kaydın anahtarıyla bekletme 0, birinci günün toplam süresi 542 → 284 sn.
14. ~~**Çalışma kapanışında ilişki yazımı ilişki başına kalır.**~~ S1.8'de küme tabanlı oldu (ADR-0056): aynı ortamda ilk gün kapanışı 68,7 → 10,5 sn, tekrar 21,3 → 4,3 sn.

## Sonuçlar

- Keşifin gördüğü yazılım ve dosya sistemleri CMDB'de sunucunun altında görünür. Etki analizi ve öncelik hesabı (P1.4) "Runs on" ilişkisiyle onlara da uzanır.
- ADR-0029'daki "bağımlı yapışkan" sınırı kalktı: ayırma bağımlıları da doğru makineye taşır.
- Kubernetes bileşenleri tür karışmadan tanımlanır.
- Sınırlar:
  - Ana kaydı başka bir kaynaktan gelen bağımlı kayıtta sıra güvencesi yoktur (bağlayıcılar ayrıdır); bekletme ve çalışma sonu çözümü yine çalışır.
  - Keşif sorgularındaki ilişki yolu, öznitelik adları ve birimler (`size` KB) kurum örneğinde doğrulanacak; belge sitesi bu ortamdan açılamadı (`verify: true`, F1-01, U10).
  - Kubernetes için ayrı bir kaynak bağlayıcısı yok. Veri IRE uyumlu alımla gelebilir; kurumun Keşif aracı Kubernetes keşfi yapıyorsa eşlemesi canlı kabulde eklenir.
  - Birleştirme (iki CI'ın tek CI'a toplanması) Evren'de yoktur. Mükerrer ayıklama yeni ana CI'a kayıt bağlayarak yapılır; bağımlılar bu durumda da aynı yolla izler.
  - S1.3 öncesinde arşivlenen Keşif yüklerinde yazılım ve dosya sistemi satırı yoktur; arşivden yeniden işlemede yalnızca sunucular gelir.
