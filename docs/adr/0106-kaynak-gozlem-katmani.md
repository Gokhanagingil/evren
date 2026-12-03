# ADR-0106: Kaynak gözlem katmanı ve Kaynak verisi gezgini

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (V2, F1-51, F1-52). Proje sahibinin isteği üzerine: "Kaynağın gördüğü her şeyi görmek;
  CMDB'ye neyin neden girmediğini ve kaynağın neyi gönderip Evren'in neyi almadığını bilmek."

## Kapsam süzgeci (ADR-0095)

1. **Tekil ve güvenilir CMDB'ye hizmet ediyor mu?** Evet. CMDB'nin doğruluğu kaynak verisinin doğru anlaşılmasına
   bağlıdır. Bugün üç soru yanıtsız: kaynak hangi alanları gönderiyor ve Evren hangilerini almıyor; bir alan neden
   eskisi kadar dolu gelmiyor; bir kayıt neden CMDB'de yok ya da neden farklı. Bu sorular ara katmanın
   (anlamlandırma, kimlik, uzlaştırma) işidir.
2. **Hangi uygulamanın işi?** Kaynak verisini anlamlandıran katman Evren'dedir; bu görünüm de onun parçasıdır. Ama:
   - Evren **veri gölü** değildir. Değerler yalnız son hâliyle ve saklama süresiyle tutulur; geçmiş değerler ham yük
     arşivindedir (ADR-0024). Uzun dönem analiz ve raporlama kurumun veri platformunun işidir.
   - Evren **izleme ürünü** değildir. Zabbix'in metriği, NNMi'nin olayı gözleme alınmaz; yalnız envanter niteliği
     taşıyan nesne alanları alınır (bağlayıcının zaten çektiği veri).
   - Kısıtlı veri (zafiyet, maruziyet) yalnız `cmdb.ci_security_posture`'da kalır (güvenlik kuralı). Gözlem bu kuralı
     delemez.
3. **Eleştiri.**
   - **F1-52'nin çoğu zaten var.** Planda dört analiz yazıyordu. "Kaynakta görülüp CMDB'de olmayan" kaydın nedeni
     CMDB'ye alma politikası (ADR-0103), eşleştirme kuyruğu ve gölge mod raporunda; "kaynaklar arası çelişki"
     öznitelik güveninde (ADR-0063, çelişkili düzey); "nüfus değişimi" `source_volume` ve `source_decline`
     anomalilerinde (ADR-0076). Bunlar yinelenmedi. Gerçekten yeni olan iki şey yapıldı: **eşlenmemiş alan**
     ("kaynak gönderiyor, Evren almıyor") ve **alan doluluğunda sapma**. Gezginin kayıt paneli var olanları tek yerde
     gösterir ("neden CI değil").
   - **Gerçek hacim bilinmiyor.** 40.000 sunucu ve 100.000 ağ cihazında kaç alan geldiği, gözlem dizininin disk payı
     ve sapma eşiklerinin gürültüsü gerçek kaynak çıktısıyla ölçülecek (U10). Hacimden bağımsız kısımlar (hat,
     saklama, dışlama, yetki, gezgin) şimdi yapıldı; eşikler politikadadır, panelden değişir.
   - **Değerleri saklamak risktir.** Kaynak alanı beklenmedik kişisel veri taşıyabilir. Bu yüzden: alan adıyla ve
     değer biçimiyle dışlama, kişisel ve kısıtlı veri taşıyan kaynak rollerinin değerleri hiç yazılmaz, gizli
     düzeyinde izin, her erişim denetim izinde, saklama süresi. Ad tabanlı dışlama kesin değildir (bilinen sınır).

## Bağlam

Kaynak verisi bugün iki yerde: şifreli ham yük arşivi (çalışma başına, yeniden işleme için; aranamaz) ve kaynak
kaydı (`ingest.source_record`: yalnız eşleme dosyasının ürettiği Evren alanları). Kaynağın gönderip eşlemenin
okumadığı alan hiçbir yerde görünmez. Bir kaynak sürüm yükseltmesinde alan adını değiştirirse CI'larda değer sessizce
eskir; fark ancak kalite kuralı ya da eskime ile, geç anlaşılır.

## Karar

### Üç katman

| Katman | Ne | Nerede | Ne kadar |
|---|---|---|---|
| Ham yük arşivi | Kaynağın yanıtı olduğu gibi | Şifreli dosya (ADR-0024) | Arşiv politikası |
| **Kaynak gözlemi** | Nesne başına son hâl, düzleştirilmiş alanlar | OpenSearch `evren-observations` | Politika (öntanımlı 60 gün) |
| **Çalışma profili** | Tür → nesne, eşlenen, alan → kaç nesnede geldi; **değer yok** | `ingest.source_run.observation_profile` | Çalışma kaydıyla |
| Golden record | Uzlaştırılmış CI | `cmdb.*` | Kalıcı |

### Hat

1. **Bağlayıcı çalıştırıcı** her ham nesneyi eşlemeden önce gözlemciye verir (`evren_core.observation.Observer`):
   tür (`_type`, `_kind`, `_table`), düzleştirilmiş alanlar (dizi indeksleri `[*]` olur; eşleme dosyasının yol
   dilbilgisiyle aynı), nesnenin anahtarı ve ürettiği kaynak kayıtları (CI'a dönüştü mü, hangi sınıf). Sınırlar:
   nesne başına 300 alan, değer 256 karakter, liste 20 öğe.
2. Gözlemler **alım geçidine** gider (`POST /ingest/v1/runs/{id}/observations`): toplu doğrulama ya hep ya hiç,
   istek sınırı, kapalı çalışmaya 409. Geçit Kafka `evren.ingest.observation.v1` konusuna yazar (anahtar
   `<kaynak>:<kimlik>`, 3 gün). Gözlemin reddi çalışmayı **başarısız yapmaz**: CMDB verisi gözlemden önemlidir;
   rapor sayıyı ve notu taşır.
3. Çalışma tamamlanınca profil gönderilir (`POST /ingest/v1/runs/{id}/profile`): çalışma başına bir kez (veritabanı
   tetikleyicisi), 2 MB sınırı, biçim denetimi.
4. **Dizinleyici** gözlemi yürürlükteki politikayla **yeniden süzer** (panelden eklenen dışlama hemen geçerli; eski
   sürüm bağlayıcı süzmese bile) ve nesne başına tek belge olarak yukarı yazar (`first_seen` korunur). Saatte bir,
   saklama süresince görülmeyen belgeleri siler; gözlem kapalıysa hepsini siler. Değerler dizinde **aranmaz ve
   toplanmaz** (`fields` nesnesi `enabled: false`); arama yalnız anahtar ve metin değerlerinden kurulan `text`
   alanındadır.

### Dışlama (iki katman: bağlayıcı ve dizinleyici)

- **Temel ve kaldırılamaz:** adında sır (`password`, `token`, `secret`, `apikey`…), kişisel iletişim (`email`,
  `phone`) ya da kısıtlı güvenlik verisi (`vulnerab`, `exposure`, `cve`…) geçen alan; sır biçimli değer (PEM, Bearer,
  JWT); kişi ve üyelik türleri (`sys_user`, `sys_user_grmember`).
- **Rol yeteneğiyle:** güvenlik duruşu yazan rol (Defender) ve kurum dizini rolü (Entra) için **değer yazılmaz**;
  profil (alan adı ve sayı) yine üretilir. Kural ürüne değil role bağlıdır (ADR-0009).
- **Politikayla ek:** alan deseni, tür, kaynak rolü (`metadata/observation.yaml`, panelden **Kaynak gözlemi**
  politikası). Politika yalnız ekler.
- Dışlanan alanın adı belgede ve profilde kalır ("Dışlandı" durumu): kaynağın ne gönderdiği görünür, değeri görünmez.

### Alan kapsamı ve sapma

- **Kapsam:** profil ile eşleme dosyası karşılaştırılır (`mapping_paths`): her kaynak yolu için Evren hedefleri
  (öznitelik, ilişki, bağlam). Durum: alınıyor, alınmıyor, dışlandı; önceki çalışmada gelip bu çalışmada gelmeyen
  alan "artık gelmiyor".
- **Sapma:** son iki **tam anlık görüntü** çalışmasının profili; doluluk eşik kadar düşerse (öntanımlı 30 puan) ve tür
  yeterince büyükse (öntanımlı 20 nesne) sapan alan. Görev çalışanı kaynak başına ve çalışma başına **bir** anomali
  açar (`insight.anomaly.kind = 'field_drift'`, "Alan sapması"; alan 0'a düştüyse ya da düşüş 60 puanı aşarsa yüksek
  önem). Açıklama ipuçları: alan kaldırıldı/yeniden adlandırıldı, kısmi toplama (ADR-0073).

### Gezgin ve yetki

- `GET /api/v1/observations` (özet), `/observations/fields` (alan kapsamı ve sapma; PostgreSQL'den, depo gerekmez),
  `/observations/records` ve `/observations/records/{id}` (gözlem deposundan; yoksa 503 `gozlem_deposu_yok`).
- Kayıt ayrıntısı: CMDB karşılığı (kimlik bağı; yalnız okunabilen CI adıyla, öteki sayıyla), **neden CI değil**
  (alma politikası, eşleştirme kuyruğu, eşlenmemiş tür, henüz uzlaştırılmadı), alan karşılaştırması: kaynağın değeri,
  Evren alanı ve golden record'un değeri (alanın hassasiyetini görebilene; CI ayrıntısıyla aynı kural).
- İzin `observation/read` (gizli düzey), yalnız Konfigürasyon yöneticisinde; denetçi ve Platform yöneticisi `*`
  okumasıyla görür. Müşteri görüntüleyici giremez (izin listesi dışında). MCP ve Table API'ye açılmadı.
- Her erişim denetim izine yazılır (`audit.security_event`, eylem `observation_read`; görünüm ve kaynak).
- Arayüz: **Kaynaklar → Kaynak verisi** (`#/kaynak-verisi`): kaynaklar → türler → Alanlar/Kayıtlar; her ekranda
  "doğrulanmamış kaynak verisi; golden record değildir" notu.

## Sonuçlar

- Kaynak sürüm yükseltmesinde alan adı değişirse ertesi tam çalışmada anomali açılır; CI verisi eskimeden fark edilir.
- Yeni kaynak bağlanırken eşleme dosyasının neyi kaçırdığı ilk çalışmada görünür (gölge mod ile birlikte).
- "Bu sunucu neden CMDB'de yok?" sorusu tek ekrandan yanıtlanır.
- OpenSearch'e yeni bir dizin ve disk payı gelir; Kafka'ya bir konu. Değer yazımı politikadan kapatılabilir:
  kapatılınca dizin boşaltılır ve yeni değer yazılmaz; değersiz profil (alan kapsamı ve sapma) sürer. Bağlayıcı
  gözlemi tümden `connector_run.py --no-observe` ile atlanır.

## Bilinen sınırlar

- Veriler sentetiktir (bağlayıcı simülatörleri). Gerçek kaynak çıktısıyla hacim, disk, eşik ve dışlama kabulü U10'da.
- Ad tabanlı dışlama kesin değildir: kişisel veri beklenmedik adlı bir alanda gelebilir. Önlem: izin, denetim izi,
  saklama süresi ve politika ile ek dışlama. Gerçek veride ilk incelemede ek desenler politikaya eklenmeli.
- Eşlemenin nesne düzeyindeki koşulları (ör. şablon VM alınmaz) türün "alınıyor" sayımını değil, nesnenin "CI'a
  dönüştü mü" bilgisini etkiler; alan kapsamı tür düzeyindedir.
- Yalnız son hâl tutulur; bir alanın geçmiş değerleri gözlemde yok (ham yük arşivinde, şifreli ve çalışma başına).
- Sapma yalnız tam anlık görüntü çalışmalarında hesaplanır; artımlı çalışma profili karşılaştırılmaz.
- Gerçek OpenSearch ile uçtan uca akış geliştirme yığınının duman testindedir; birim ve PostgreSQL sınamaları taklit
  dizinle çalışır.

## Gözden geçirilen seçenekler

- **Değerleri PostgreSQL'de saklamak** (kaynak kaydının yanında jsonb): golden record veritabanını büyütür, kısıtlı ve
  kişisel verinin yayılma yüzeyini genişletir, saklama ve silme bölüm yönetimi ister. Reddedildi; PostgreSQL'de
  yalnız değersiz profil var.
- **Ham yük arşivini aramak:** arşiv şifreli ve çalışma başınadır; aramak için çözmek gerekir, anahtar yalnız
  çalıştırıcıdadır. Reddedildi.
- **Yalnız profil, değer yok:** kapsam ve sapma için yeterli; ama "bu kayıt neden CI değil, kaynak ne diyor"
  sorusu yanıtsız kalır. Gözlem deposu olmayan kurulumda Evren bu kipte çalışır (gezgin özet ve alanları gösterir).
- **Ayrı gözlem servisi:** yeni servis, yeni kimlik ve yetki yüzeyi. Var olan hat (çalıştırıcı → geçit → Kafka →
  dizinleyici) yeterli; reddedildi.
