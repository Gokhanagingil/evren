# Kural merkezi ve istisnalar

[Kural merkezi](#/kurallar) akıl katmanının bütün kurallarını tek yerde gösterir:

- **Tanımlama:** gelen kaydın hangi CI olduğuna hangi bilgilerle karar verildiği (seri numarası, UUID, FQDN…).
- **Uzlaştırma:** kaynaklar farklı değer bildirdiğinde hangi kaynağın hangi alanda geçerli olduğu.
- **Tazeleme ve eskime:** değerin ne zaman eski sayıldığı, CI'ın ne zaman emekliye ayırma adayı olduğu.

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

## Öteki kurallar

- Kalite ve kapsam kuralları (bulgu ve görev açan kurallar): [CMDB sağlığı](kilavuz:saglik).
- Hangi sınıfların hangi ilişkiyle bağlanabileceği: [Veri modeli](kilavuz:veri-modeli).
- Kurumun karar verdiği eşik ve süreler: [Kurum politikaları](kilavuz:politikalar).

## Teknik ayrıntı

- [Kimlik çözümleme ve uzlaştırma](belge:03-kimlik-ve-uzlastirma)
- [Kural merkezi (karar kaydı)](belge:adr/0047-kural-merkezi)
- [Kaynak rolleri (karar kaydı)](belge:adr/0009-kaynak-rolleri-urun-bagimsizligi)
