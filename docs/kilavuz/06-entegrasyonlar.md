# Veri kaynakları ve entegrasyonlar

Evren'e veri bağlayıcılarla gelir. Her kaynak bir **rolü** doldurur (keşif, sanallaştırma, ağ, izleme, güvenlik, ITSM). Kurallar ürüne değil role bağlıdır: araç değişse de kurallar değişmez.

## Yeni entegrasyon kurmak

> Taslak. Ayrıntılar en sonda tamamlanacak (F1-27).

[Yönetim Paneli](#/yonetim)'nde **Yeni entegrasyon kur** sihirbazı adım adım ilerler: kaynak türü, bağlantı, zamanlama, geçit kimliği, kurulum paketi ve doğrulama. Sır (parola, belirteç) hiçbir adımda yazılmaz; yalnızca kurum sır kasasındaki değerin çalıştırıcıya bağlanacağı dosya yolu verilir. Sihirbazın ürettiği blok çalıştırıcının örnek dosyasına eklenir; çalıştırıcı örneği bildirince deneme çalışmasıyla doğrulanır.

## Bir kaynağı çalıştırmak

1. [Veri Kaynakları](#/kaynaklar) sayfasında kaynağı seçin.
2. **Şimdi çalıştır** ile tam liste veya yalnızca değişenler için çalışma başlatın. Zamanlanmış çalışmalar da burada görünür.

## Bağlayıcıya kimlik vermek

Bağlayıcı Evren'e yalnızca kendi kaynağı adına yazabilen bir belirteçle bağlanır.

1. Kaynağın panelinde **Kimlik ver** deyin.
2. Belirteç bir kez gösterilir. Kurum sır kasasına koyun ve **Sır kasasına koydum, kapat** deyin.
3. Gerektiğinde **İptal et** ile hemen geçersiz kılın.

## Yeni bir kaynak bağlamak

Yeni kaynak, veri modeli gibi değişiklik setiyle eklenir: [Yönetim Paneli](#/yonetim)'nde **Yeni veri kaynağı ekle**. Yeni ürün önce **gölge** modda çalışır; verisi raporlanır ama kayıtlara yazılmaz. Sonuç tatmin edici olunca **etkin** yapılır.

> **Devre kesici:** Bir çalışma eksik kalırsa veya kayıt sayısı birden düşerse Evren o çalışmada hiçbir şeyi emekliye ayırmaz ve hiçbir ilişkiyi kaldırmaz.

## Kural merkezi

[Kural merkezi](#/kurallar) akıl katmanının bütün kurallarını tek yerde gösterir: kayıtların nasıl tanındığını, hangi kaynağın hangi alanı yazdığını, verinin ne zaman eski sayıldığını. Her kural ailesinin kartı son 7 günde ne yaptığını söyler. **Uzlaştırma** sekmesindeki "Bu değer nereden geldi?" tablosu, bugünkü kayıtlarda her kuralın belirlediği değerleri ve kazanan kaynağı gösterir. Sarı uyarı, hiçbir kurala bağlı olmayan alanları listeler.

**Kural değiştirmek** (Şema tasarımcısı):

1. Kuralın yanındaki **Değiştir…** düğmesine basın. Kuralsız alanlar için uyarıdaki **Kural ekle…** düğmesini kullanın.
2. **Etkiyi gör** düğmesine basın. Evren değişikliği bugünkü kayıtlarda dener ve kaç değerin kaynağının değişeceğini gösterir.
3. **Taslak oluştur** düğmesine basın. Değişiklik seti açılır; onaya gönderin.

Tanımlama kuralında prova, son kayıtlar bugün ilk kez gelseydi nasıl eşleşeceklerini gösterir; var olan bağlar değişmez. Başka biri onaylar ve yayımlar. Etki büyükse onaylayan gerekçe yazmalıdır. Keşif araçları sahiplik ve destek grubu gibi alanlara hiçbir kuralda yazamaz; bu kutular kilitlidir.

Yayımlanan kural dağıtılınca Evren etkilenen CI'ları kendiliğinden yeniden uzlaştırır; ilerlemeyi setin sayfasında ve Kural merkezinde görürsünüz.

**Değişikliği geri almak:** Kural merkezinin özetindeki **Son kural değişiklikleri** bölümünden yayımlanmış seti açın ve **Geri alma taslağı…** düğmesine basın. Evren kuralın önceki hâlini yeni bir taslak olarak hazırlar; onaya gönderin. Aynı kurala sonra başka bir değişiklik dokunduysa önce onu geri alın.

Kalite ve kapsam kurallarını [CMDB Sağlığı → Kurallar](#/saglik/kurallar) sayfasından tanımlayabilirsiniz.

**İstisna açmak** (Veri sorumlusu): Kural doğru ama tek bir kayıtta yanlış sonuç veriyorsa kuralı değiştirmeyin, istisna açın.

- **Öznitelik engeli:** CI detayında değerin satırını açın, **İstisna aç…** düğmesine basın ve yok sayılacak kaynağı seçin. Sıradaki kaynağın değeri geçer.
- **Kaydı yok say** veya **Birleştirme yasağı:** [Eşleştirme kuyruğunda](#/kuyruk) kaydı açın ve ilgili düğmeye basın.

Gerekçe yazın ve en çok 365 günlük süre verin. İstisnayı başka bir Veri sorumlusu [İstisnalar](#/kurallar/istisnalar) sekmesinde onaylar. Süre dolunca istisna kendiliğinden kalkar; isterseniz daha önce **Geri al…** ile kaldırın. Aynı alanda istisnalar birikirse sayfa kuralı değiştirmenizi önerir.

## ServiceNow replikası

Evren ana kaynaktır; ServiceNow CMDB'si Evren'in kopyasıdır. [ServiceNow Replikası](#/replika) sayfasında replika önce **gölge** modda çalışır: ServiceNow'a yazılmaz, kayıtların nasıl tanınacağı denenir. Çelişki yoksa **etkin** moda geçilir. ServiceNow bir kaydı beklenenden başka bir kayıtla eşleştirirse yazılmaz; **Karar bekleyenler** listesinde kabul edin, dışarıda tutun veya yeniden deneyin. Çok sayıda değişiklik birden gidecekse Evren onayınızı bekler.

Geçiş döneminde ServiceNow'da CI'ları elle düzenlemeye devam edebilirsiniz. Evren bu değişiklikleri çeker. Alanı ServiceNow yönetiyorsa (ör. destek grubu) değer Evren'e alınır. Alanı başka bir kaynak yönetiyorsa (ör. keşfin bildirdiği işletim sistemi) Evren'in değeri ServiceNow'a yeniden yazılır. İkisi de CI ayrıntısında **ServiceNow'da elle değişiklikler** bölümünde ve replika sayfasında görünür. Evren, henüz çekmediği bir değişikliğin üzerine yazmaz.

## Self-service talepleri

Self-service'ten onaylanan yeni sunucu talebi, makine kurulmadan önce Evren'e gelir. CI **Kurulum bekliyor** durumunda doğar. Talepteki sahip, maliyet merkezi, ortam ve uygulama hizmeti CI'a yazılır. Keşif makineyi görünce aynı CI'a bağlanır ve gördüğü değerleri yazar. Talep bitince durum **Kurulu** olur.

Talep numarası, talep eden ve istenen boyut CI ayrıntısının **Talep** bölümündedir. Talepteki sahip yanlışsa CI'ı düzenleyin; elle değer önce gelir. Taslak, reddedilen ve iptal edilen talepler CI açmaz.

Self-service'ten onaylanan kaynak artırma talebi ve onu yapan otomasyon işi onaylı değişiklik sayılır. Bu yüzden yetkisiz değişiklik alarmı üretmez. Talepsiz otomasyon işi onay değildir. CI ayrıntısının **Değişiklik denetimi** bölümünde hangi işin, hangi talebe bağlı olduğu görünür.

Self-service talep formunu da Evren'den doldurur (seçim listeleri, sunucular, etki, ad/IP çakışması). Kişi yalnız kendi CI'larını görür (**Talep eden** rolü, [karar kaydı](belge:adr/0064-self-service-evrenden-okur)).

Talep ile keşif arasındaki boşlukları [CMDB Sağlığı](#/saglik/kurallar) → **Kurallar** sekmesinde şablonla izleyin. Dört şablon vardır:

- hazırlandı ama keşifte görülmüyor;
- görülüyor ama talebi yok;
- istenen boyuttan sapma;
- talebi kalmayan kurulum bekliyor CI'ı.

## Yapay zekâ ajanları (MCP)

Kurumun yapay zekâ ajanları Evren'i yalnızca sizin yetkinizle sorgular; Evren'e yazamaz. Bir düzeltme önerirse öneri [Öneriler](#/oneriler) sayfasına düşer. Gerekçesini okuyun, kabul edin veya reddedin. Kendi önerinize karar veremezsiniz.

## ServiceNow'u okuyan ve ServiceNow'a yazan eski araçlar

ServiceNow CMDB'sini Table API ile okuyan betikler Evren'i aynı biçimle okuyabilir. Betiğin adresi ve kimliği değişir; sorgu ve yanıt aynı kalır. Betik yalnızca kendi kimliğine verilen yetkiyle görür. ServiceNow'a IRE ile veri yazan araçlar da aynı yükü Evren'e gönderebilir; araç önce bir veri kaynağı olarak tanımlanır ve verisi diğer kaynaklar gibi uzlaştırmadan geçer.

## Teknik ayrıntı

- [Kaynaklar](belge:04-kaynaklar)
- [Kaynak rolleri (karar kaydı)](belge:adr/0009-kaynak-rolleri-urun-bagimsizligi)
- [API ve entegrasyon sözleşmesi](belge:08-api-ve-entegrasyon)
- [ServiceNow uyumlu Table API (karar kaydı)](belge:adr/0044-servicenow-uyumlu-table-api)
- [IRE uyumlu alım ucu (karar kaydı)](belge:adr/0045-ire-uyumlu-alim-ucu)
