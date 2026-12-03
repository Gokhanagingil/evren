# Veri kaynakları ve entegrasyonlar

Evren'e veri bağlayıcılarla gelir. Her kaynak bir **rolü** doldurur (keşif, sanallaştırma, ağ, izleme, güvenlik, ITSM). Kurallar ürüne değil role bağlıdır: araç değişse de kurallar değişmez.

## Yeni entegrasyon kurmak

[Yönetim Paneli](#/yonetim)'nde **Yeni entegrasyon kur** sihirbazı altı adımda ilerler:

1. **Kaynak türü:** vCenter, Zabbix, NNMi, keşif, Defender, ServiceNow…
2. **Bağlantı:** adres ve sırrın dosya yolu. Sır (parola, belirteç) hiçbir adımda yazılmaz; yalnızca sır kasasındaki değerin dosya yolu verilir. Örnek bir müşterinin ağını tarıyorsa **Müşteri** alanına müşteri şirketinin adını yazın (bkz. aşağıda).
3. **Zamanlama:** tam liste ve yalnız değişenler için ne sıklıkla çalışacağı.
4. **Geçit kimliği:** bağlayıcının Evren'e bağlanacağı belirteç.
5. **Kurulum paketi:** çalıştırıcının örnek dosyasına eklenecek blok.
6. **Doğrulama:** deneme çalışması. Hata varsa **Yeniden dene**.

## Müşterinin ağını tarayan örnek

Bir örnek (ör. müşteri A'nın vCenter'ı) yalnız bir müşterinin ağını tarıyorsa tanımına müşteriyi yazın: `customer: Anadolu Lojistik A.Ş.`

- Bulunan CI'ın şirketi boşsa bu müşteri yazılır. Elle, ServiceNow ya da talep kaynağının girdiği şirket her zaman önce gelir.
- Ad, şirket kaydındaki adla aynı olmak zorunda değil: büyük/küçük harf ve "A.Ş." gibi ekler fark etmez. Ama müşteri işaretli bir şirkete çözülmelidir; çözülmezse sihirbaz uyarır ve şirket yazılmaz.
- Müşteri alanı boş örnek kurumun kendi ve **paylaşılan altyapıyı** tarar; bu CI'ların şirketi yazılmaz.
- Kapsam ile CI'ın şirketi çelişirse değer kendiliğinden değişmez. [Kalite kurallarında](kilavuz:saglik) **Müşteri kapsamı ile şirket çelişiyor** şablonu bunu bulgu olarak açar.

## Bir kaynağı çalıştırmak

1. [Veri Kaynakları](#/kaynaklar) sayfasında kaynağı seçin.
2. **Şimdi çalıştır** ile tam liste veya yalnızca değişenler için çalışma başlatın.
3. Eşleme düzeltildiyse eski çalışmayı kaynağa bağlanmadan **Arşivden yeniden işle…** ile yeniden işletin.

Kaynağın panelinde son çalışmalar, kaç kaydın geldiği ve devre kesicinin durumu görünür.

## Bağlayıcıya kimlik vermek

Bağlayıcı Evren'e yalnızca kendi kaynağı adına yazabilen bir belirteçle bağlanır.

1. Kaynağın panelinde **Kimlik ver** deyin.
2. Belirteç bir kez gösterilir. Kurum sır kasasına koyun ve **Sır kasasına koydum, kapat** deyin.
3. Gerektiğinde **İptal et** ile hemen geçersiz kılın.

## Yeni bir kaynak bağlamak

Yeni kaynak, veri modeli gibi değişiklik setiyle eklenir: [Yönetim Paneli](#/yonetim)'nde **Yeni veri kaynağı ekle**. Yeni ürün önce **gölge** modda çalışır; verisi raporlanır ama kayıtlara yazılmaz. Sonuç tatmin edici olunca **etkin** yapılır. Bir ürün başka bir ürünle değişiyorsa eskisi **devir** ve sonra **emekli** olur; kurallar aynı kalır.

> **Devre kesici:** Bir çalışma eksik kalırsa veya kayıt sayısı birden düşerse Evren o çalışmada hiçbir şeyi emekliye ayırmaz ve hiçbir ilişkiyi kaldırmaz.

Hangi kaynağın hangi alanı yazdığı ve kayıtların nasıl tanındığı [Kural merkezi](kilavuz:kurallar)'ndedir.
Kaynağın gönderdiği ama Evren'in almadığı alanları ve eskisi kadar dolu gelmeyen alanları [Kaynak verisi](kilavuz:kaynak-verisi) gösterir.

## Self-service talepleri

Self-service'ten onaylanan yeni sunucu talebi, makine kurulmadan önce Evren'e gelir. CI **Kurulum bekliyor** durumunda doğar. Talepteki sahip, maliyet merkezi, ortam ve uygulama hizmeti CI'a yazılır. Keşif makineyi görünce aynı CI'a bağlanır ve gördüğü değerleri yazar. Talep bitince durum **Kurulu** olur.

Talep numarası, talep eden ve istenen boyut CI ayrıntısının **Talep** bölümündedir. Sahip yanlışsa CI'ı düzenleyin; elle değer önce gelir. Taslak, reddedilen ve iptal edilen talepler CI açmaz.

Self-service'ten onaylanan kaynak artırma talebi ve onu yapan otomasyon işi onaylı değişiklik sayılır; yetkisiz değişiklik alarmı üretmez. Talepsiz otomasyon işi onay değildir. CI ayrıntısının **Değişiklik denetimi** bölümünde hangi işin, hangi talebe bağlı olduğu görünür.

Self-service talep formunu da Evren'den doldurur (seçim listeleri, sunucular, etki, ad/IP çakışması). Kişi yalnız kendi CI'larını görür (**Talep eden** rolü, [karar kaydı](belge:adr/0064-self-service-evrenden-okur)).

Talep ile keşif arasındaki boşlukları [CMDB Sağlığı](#/saglik/kurallar) → **Kurallar** sekmesinde şablonla izleyin:

- hazırlandı ama keşifte görülmüyor;
- görülüyor ama talebi yok;
- istenen boyuttan sapma;
- talebi kalmayan kurulum bekliyor CI'ı.

## Öteki bağlantılar

- ServiceNow replikası, ServiceNow'da elle yapılan değişiklikler ve Table API: [ServiceNow ile birlikte çalışmak](kilavuz:servicenow).
- Dış sistemi CI değişikliklerine abone etmek: [Olay abonelikleri](kilavuz:olay-abonelikleri).
- Kurumun yapay zekâ ajanları (MCP): [Yapay zekâ](kilavuz:yapay-zeka).

## Teknik ayrıntı

- [Kaynaklar](belge:04-kaynaklar)
- [Kaynak rolleri (karar kaydı)](belge:adr/0009-kaynak-rolleri-urun-bagimsizligi)
- [API ve entegrasyon sözleşmesi](belge:08-api-ve-entegrasyon)
- [Yönetim sihirbazları (karar kaydı)](belge:adr/0038-yonetim-sihirbazlari)
