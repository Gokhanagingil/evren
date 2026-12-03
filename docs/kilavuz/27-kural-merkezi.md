# Kural merkezi ve istisnalar

[Kural merkezi](#/kurallar) akıl katmanının bütün kurallarını tek yerde gösterir:

- **Tanımlama:** gelen kaydın hangi CI olduğuna hangi bilgilerle karar verildiği (seri numarası, UUID, FQDN…).
- **Uzlaştırma:** kaynaklar farklı değer bildirdiğinde hangi kaynağın hangi alanda geçerli olduğu.
- **Tazeleme ve eskime:** değerin ne zaman eski sayıldığı, CI'ın ne zaman emekliye ayırma adayı olduğu.
- **CMDB'ye alma:** kaynaktan gelen kaydın CI olup olmayacağı (aşağıda).

Her kural ailesinin kartı son 7 günde ne yaptığını söyler. **Uzlaştırma** sekmesindeki "Bu değer nereden geldi?" tablosu, bugünkü kayıtlarda her kuralın belirlediği değerleri ve kazanan kaynağı gösterir. Sarı uyarı, hiçbir kurala bağlı olmayan alanları listeler.

## Kural değiştirmek

Kuralı Şema tasarımcısı hazırlar, başka biri onaylar.

1. Kuralın yanındaki **Değiştir…** düğmesine basın. Kuralsız alanlar için uyarıdaki **Kural ekle…** düğmesini kullanın.
2. **Etkiyi gör** düğmesine basın. Evren değişikliği bugünkü kayıtlarda dener ve kaç değerin kaynağının değişeceğini gösterir.
3. **Taslak oluştur** düğmesine basın. Değişiklik seti açılır; onaya gönderin.

Tanımlama kuralında prova, son kayıtların bugün ilk kez gelseydi nasıl eşleşeceğini gösterir; var olan bağlar değişmez. Bağımlı CI kuralında (ağ adaptörü, uygulama) üst CI sabittir; prova ayırt edilemeyen CI'ları gösterir. Etki büyükse onaylayan gerekçe yazmalıdır. Keşif araçları sahiplik ve destek grubu gibi alanlara hiçbir kuralda yazamaz; bu kutular kilitlidir.

Yayımlanan kural etkilenen CI'lara (bağımlı kuralda kimlik anahtarlarına) kendiliğinden uygulanır; ilerleme Kural merkezinde görünür.

## Değişikliği geri almak

Kural merkezinin özetindeki **Son kural değişiklikleri** bölümünden yayımlanmış seti açın ve **Geri alma taslağı…** düğmesine basın. Evren kuralın önceki hâlini yeni bir taslak olarak hazırlar; onaya gönderin. Aynı kurala sonra başka bir değişiklik dokunduysa önce onu geri alın.

## İstisna açmak

Kural doğru ama tek bir kayıtta yanlış sonuç veriyorsa kuralı değiştirmeyin, istisna açın. İstisnayı Veri sorumlusu açar.

- **Öznitelik engeli:** CI panelinde değerin satırını açın, **İstisna aç…** düğmesine basın ve yok sayılacak kaynağı seçin. Sıradaki kaynağın değeri geçer.
- **Kaydı yok say** veya **Birleştirme yasağı:** [Eşleştirme kuyruğunda](#/kuyruk) kaydı açın ve ilgili düğmeye basın.

Gerekçe yazın ve en çok 365 günlük süre verin. İstisnayı başka bir Veri sorumlusu [İstisnalar](#/kurallar/istisnalar) sekmesinde onaylar. Süre dolunca istisna kendiliğinden kalkar; isterseniz daha önce **Geri al…** ile kaldırın. Aynı alanda istisnalar birikirse sayfa kuralı değiştirmenizi önerir. Bir CI'daki istisnalar CI panelinin **Kural istisnaları** bölümünde de görünür.

## CMDB'ye alınmayanlar

Kaynaklar gördükleri her şeyi bildirir; her şey CI olmamalıdır. Bir saat yaşayan konteyner, deneme sunucusu ya da sahipsiz uç cihaz CMDB'yi kirletir. Bunu **CMDB'ye alma** politikası belirler. Her kural bir sınıfa bakar; isteğe bağlı olarak kaynağın rolüne ve bir alana da (ör. ad "tmp-" ile başlar) bakar. Kuralın iki eylemi var:

- **Alınmaz:** kayıt saklanır, CI açılmaz.
- **Görülmeye devam ederse alınır:** kayıt belirtilen süre boyunca gelmeye devam ederse CI açılır. Daha önce kaybolan kayıt CMDB'ye hiç girmez.

[CMDB'ye alma](#/kurallar/alma) sekmesi her kuralın bugün kaç kaydı beklettiğini gösterir. Bağlayıcıları görebilen roller kayıtları da görür: kaynak, ad ve neden. Bir kuralın satırındaki **Kayıtları göster** düğmesi listeyi o kurala daraltır.

Politika yalnız **yeni** CI açılmasını durdurur. CMDB'de zaten olan bir CI kurala uysa da emekliye ayrılmaz; temizlemek ayrı bir karardır (eskime ya da elle emekliye ayırma). Kuralı değiştirmek için sekmedeki **Politikalar → CMDB'ye alma** bağlantısını kullanın ([Kurum politikaları](kilavuz:politikalar)). Etki provası, bekletilen kayıtlardan kaçının alınacağını ve yeni kurala uyup bugün CI'ı olan kayıt sayısını söyler. Kural kapanınca ya da kaldırılınca bekletilen kayıtlar en geç 10 dakika içinde alınır. Tek bir kaydın neden CI olmadığını [Kaynak verisi](kilavuz:kaynak-verisi) ekranındaki kayıt paneli de söyler.

## Öteki kurallar

- Kalite ve kapsam kuralları (bulgu ve görev açan kurallar): [CMDB sağlığı](kilavuz:saglik).
- Hangi sınıfların hangi ilişkiyle bağlanabileceği: [Veri modeli](kilavuz:veri-modeli).
- Kurumun karar verdiği eşik ve süreler: [Kurum politikaları](kilavuz:politikalar).

## Teknik ayrıntı

- [Kimlik çözümleme ve uzlaştırma](belge:03-kimlik-ve-uzlastirma)
- [Kural merkezi (karar kaydı)](belge:adr/0047-kural-merkezi)
- [Kaynak rolleri (karar kaydı)](belge:adr/0009-kaynak-rolleri-urun-bagimsizligi)
- [CMDB'ye alma politikası (karar kaydı)](belge:adr/0103-cmdbye-alma-politikasi)
