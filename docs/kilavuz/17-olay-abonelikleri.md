# Olay abonelikleri (webhook)

ITSM, izleme veya GRC gibi bir dış sistem, CI'lar değiştiğinde haber almak isteyebilir. [Olay Abonelikleri](#/olay-abonelikleri) sayfasında o sistemi abone edersiniz. Evren her değişikliği alıcının adresine imzalı bir HTTPS isteğiyle gönderir. Aboneliği Platform operatörü yönetir; Veri sorumlusu ve Denetçi görür.

## Abonelik oluşturmak

**Yeni abonelik** düğmesine basın ve şunları girin:

- **Ad:** ör. "ITSM olay bildirimi".
- **Alıcı adresi:** yalnız `https://`. Evren kendi makinesine, bulut meta-veri adresine veya izin listesinde olmayan iç ağ adresine istek göndermez. Yönlendirme de izlenmez.
- **Olay türleri:** CI oluşturuldu; CI değişti (öznitelik, ilişki, yaşam döngüsü); birleştirme ayrıldı.
- **Sınıflar:** boş bırakırsanız bütün sınıflar gider. Bir sınıf seçerseniz alt sınıfları da gider.
- **Makine rolü:** alıcının ne görebileceğini bu rol belirler. Alıcı yalnız bu rolün okuyabildiği sınıfları ve alanları alır. Kısıtlı güvenlik verisi hiçbir zaman gönderilmez.

Oluşturunca **imza sırrı bir kez gösterilir**. Sırrı alıcı sistemin sır kasasına koyun. Alıcı her isteğin imzasını bu sırla doğrular. Sırrı kaybederseniz **Sırrı yenile** deyin; eski sır hemen geçersiz olur.

## Sınamak

Aboneliğe tıklayın ve **Sına** deyin. Evren alıcıya içinde CI olmayan bir sınama olayı gönderir. Sonuç birkaç saniye içinde **Teslim geçmişi**nde görünür: HTTP kodu ve süre ya da hata.

## Alıcı hata verirse

Alıcı başarılı yanıt (2xx) dönmezse veya yanıt vermezse Evren aynı teslimi bekleyerek yeniden dener. Bekleme süresi her seferinde iki katına çıkar, en çok bir saat olur. Olay kimliği değişmez; alıcı aynı olayı iki kez işlemez.

Üst üste **10 başarısızlıktan** sonra abonelik **askıya** alınır ve Platform operatörüne uyarı gider. Askıdayken olaylar kaybolmaz, birikir. Alıcıyı düzeltip **Sürdür** deyin; bekleyen teslimler hemen gönderilir. Bakım için aboneliği kendiniz de **Duraklat**abilirsiniz.

## Yeniden göndermek

Alıcı bir olayı kaybettiyse teslim geçmişinde o teslimin satırındaki **Yeniden** düğmesine basın. Aynı olaylar aynı kimliklerle yeniden gider. Olaylar saklama süresince (varsayılan 30 gün) tutulur; daha eski bir teslim yeniden gönderilemez.

## Alıcı ekibine iletilecekler

- Her istekte `webhook-id`, `webhook-timestamp` ve `webhook-signature` başlıkları vardır.
- İmzayı sırla doğrulayın; 5 dakikadan eski zaman damgasını reddedin.
- Gövde CloudEvents toplu biçimindedir: bir istek en çok 100 olay taşır.
- Olayın `id` alanıyla tekrarı ayıklayın.

Doğrulama örneği API belgesindedir.

## Teknik ayrıntı

- [API ve entegrasyon sözleşmesi: webhook](belge:08-api-ve-entegrasyon)
- [İmzalı webhook (karar kaydı)](belge:adr/0059-imzali-webhook)
- [Güvenlik ve tehdit modeli](belge:06-guvenlik)
