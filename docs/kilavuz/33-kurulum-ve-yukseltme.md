# Kurulum ve yükseltme

Bu konu Evren'i kurum sunucularına kuracak ve güncel tutacak altyapı ekibi ile Platform operatörü içindir. Komutların tamamı [kurulum ve yükseltme belgesindedir](belge:17-kurulum-ve-yukseltme).

## Kurulumdan önce

Evren tek bir imajdır; servisler aynı imajın farklı komutlarıdır. PostgreSQL, Kafka, OpenSearch, sertifikalar, Entra uygulama kaydı ve sır kasası kurumdan gelir. Kimin neyi vereceği tek listede: [Sizden beklenenler](belge:14-sizden-beklenenler).

Sırlar (parola, anahtar, belirteç) hiçbir zaman yapılandırma dosyasına, ortam değişkenine ya da sohbete yazılmaz. Her servis kendi sır klasöründen yalnız kendi dosyalarını okur.

## Beş adım

Kurulum ve her yükseltme aynı sırayla yapılır:

1. **Ön denetim:** ayarlar, sır dosyalarının izinleri ve veritabanı bağlantısı denetlenir. Yanlış bir ayar varsa (simülatör, düz HTTP, geliştirme girişi, ortam değişkeninde sır) kurulum burada durur.
2. **Yedek:** veritabanının yedeği alınır ve doğrulanır.
3. **Göç:** veritabanı şeması güncellenir. Göçler yalnız ileri yazılır ve var olan nesneyi aynı sürümde kaldırmaz.
4. **Servisler:** yeni imajla başlatılır.
5. **Duman testi:** salt okunur denetim. Adres, sertifika, güvenlik başlıkları, oturumsuz isteğin reddi ve [Sistem Durumu](#/sistem-durumu) sayfasının bütün bileşenleri.

Üretim kipinde her servis açılmadan önce kendi ayarlarını denetler; bir hata varsa açılmaz ve günlüğe nedenini yazar. Günlüğe sır yazılmaz.

## İlk yönetici

Entra bağlıysa ilk Yetki yöneticisi Entra'daki uygulama rolüyle girer ve öteki rolleri [Kullanıcılar ve Roller](#/kullanicilar) ekranından verir. Denetçi rolü ayrı kişiye verilir. Entra henüz bağlı değilse geçici olarak yerel giriş açılabilir; ilk yöneticinin geçici parolası bir kez gösterilir ve ilk girişte değiştirilir ([Kullanıcılar, roller ve yetkiler](kilavuz:kullanicilar)).

Kurulumdan sonra [Yönetim Paneli](#/yonetim)'ndeki **Teslim denetimi** Evren'i kullanıma almadan önce eksik tanımları gösterir ([Yönetim panelini kullanmak](kilavuz:yonetim-paneli)).

## Sorun çıkarsa geri dönmek

- **Olağan durum:** önceki imaja dönülür ve servisler yeniden başlatılır. Göç yalnız ekleme yaptığı için önceki sürüm çalışır; veri kaybı yoktur.
- **Sürüm notu "daraltma" diyorsa ya da veri bozulduysa:** yedekten belirli bir ana geri yüklenir, sonra önceki imaj. O andan sonraki değişiklikleri kaynaklar bir sonraki çalışmada yeniden getirir.

Daraltma içeren bir sürümden önce yedekten dönüş tatbikatı yapılmış olmalıdır. Son yedek ve son tatbikat Sistem Durumu'ndaki **Yedekleme ve kurtarma** kutusundadır ([Sistemin sağlığını izlemek](kilavuz:isletim)).

## Teknik ayrıntı

- [Kurulum, yükseltme ve geri dönüş](belge:17-kurulum-ve-yukseltme)
- [Üretim kurulum paketi (karar kaydı)](belge:adr/0093-uretim-kurulum-paketi)
- [Operasyon ve ölçek](belge:12-operasyon-ve-olcek)
- [Test sunucusunda yayın](belge:15-test-sunucusu)
