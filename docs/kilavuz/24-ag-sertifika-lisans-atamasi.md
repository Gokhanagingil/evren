# Ağ, sertifika ve lisans ataması

VLAN, IP ağı ve SSL sertifikası CMDB'de birer CI'dır. Onları kullanan sunucu, uygulama ve hizmetle ilişkilendirirsiniz. Lisans hakkını belirli sunuculara atarsınız. Kurallar tutarsızlığı bulur ve sorumluya görev açar.

## VLAN ve IP ağı kaydetmek

[Konfigürasyon Öğeleri](#/ci) → **Yeni CI…** → sınıf **VLAN** (ya da **IP ağı**). Çok kayıt için **CSV içe aktar…**.

- **Ad:** yerleşkeyi taşısın ("ANK-VLAN10-TEST"). VLAN numarası her binada tekrar eder; tek başına kimlik değildir.
- **VLAN numarası** ve **Alt ağ (CIDR):** ör. 10 ve 10.10.10.0/24.
- **Kullanım amacı:** Üretim, Test, Geliştirme… Kural bu alana bakar; boş ağ kuralda sayılmaz.

Sunucunun hangi ağda olduğu çoğu zaman IP adresinden kendiliğinden çıkar: IP'yi içeren en dar alt ağ. Sunucunun başka kartları (ağ adaptörü) varsa onların adresleri de sayılır; satır "ağ adaptörü eth1 (…) bu alt ağda" der. Kural switch, router ve güvenlik duvarının arayüzlerini saymaz: ağlar arasında yönlendirmek onların işidir. IP'den çıkmıyorsa VLAN'ın sayfasında **İlişki ekle → Members::Member of → sunucu** ile bağlayın.

CI panelinde **Ağ** satırı ağı, numarasını, alt ağını ve kullanım amacını gösterir. Amaç CI'ınkinden farklıysa söyler.

## Sertifika kaydetmek

Sınıf **Sertifika**. Kimlik **parmak izi**dir. İki nokta ya da boşluklu yazım fark etmez.

- **Konu ortak adı (CN)** ve **Geçerlilik bitişi** girilir.
- Sertifikayı kullanan sunucuya, yük dengeleyiciye ya da uygulamaya **Uses::Used by** ile bağlayın. İlişkinin yönü ters de olsa kullanan sayılır.

CI panelinde sertifikanın kalan günü görünür. Sunucunun panelinde de kullandığı sertifikalar listelenir, önce süresi dolanlar.

## Kurallar

[CMDB Sağlığı → Kurallar](#/saglik/kurallar) → **Yeni kural** → **Şablondan başla**:

- **Test ağındaki üretim sunucusu:** üretim sunucusu test, geliştirme ya da kalite güvence ağında. Tersi için **Üretim ağındaki test sunucusu**. İkisi de kullanım amaçlarını seçtirir.
- **Süresi dolan veya 30 gün içinde dolacak sertifika:** kapsam sınıfı Sertifika; gün sayısını değiştirebilirsiniz.

Bulgu ağı ya da kalan günü ve kullananları yazar. Sertifikanın sahibi boşsa görev onu kullanan sistemin sorumlusuna gider. Düzeltilince bulgu bir sonraki değerlendirmede kapanır.

## Lisansı sunucuya atamak

[Lisanslar](#/lisanslar) → hakkı açın → **CI'a ata…**. Adın bir kısmını yazıp Enter'a basın, sunucuyu seçin, **Ata**.

- Kurulum ve çekirdek ölçütünde hak bilgisayara atanır; host ölçütünde sanallaştırma sunucusuna.
- Çekirdek ölçütünde adet boşsa sunucunun çekirdek sayısı alınır.
- Toplam atama hakkı aşamaz. Hak adedi de atanandan aşağı indirilemez.
- Kaldırmak için **Kaldır** ve gerekçe. Atama silinmez; geçmişte kalır.

Ürünün ayrıntısı atamaları sayar:

- **Kullanıyor, ataması yok:** atanması gereken sunucular.
- **Atanmış, kullanmıyor:** hak geri alınabilir.

Her sayı süzülmüş listeyi açar. Bir üründe hiç atama yoksa bu sayılar gösterilmez; kurumunuz o ürünü cihaza atamıyor olabilir.
