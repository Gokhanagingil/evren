# Kullanıcılar, roller ve yetkiler

Evren'e kurum hesabınızla (Entra ID) girersiniz. Entra bağlanmadan önceki kurulumlarda (test sunucusu) kullanıcı adı ve parolayla girersiniz. Ne yapabileceğinizi rolleriniz belirler. Rol verilmemiş bir kullanıcı hiçbir şey göremez.

## Roller ne yapar?

| Rol | Ne yapar |
| --- | --- |
| Okuyucu | CI'ları ve ilişkileri okur (gizli ve kısıtlı alanlar hariç). |
| Talep eden | Self-service gibi uygulamalarda kişinin kendi CI'larını, seçim listelerini ve ad/IP çakışmasını görür. |
| Müşteri görüntüleyici | Müşteri personeli: yalnız kendi şirketinin CI'larını, iç ve genel alanlarla görür. CI'larının üzerinde çalıştığı paylaşılan altyapıyı yalnız adı, sınıfı ve durumuyla görür. Yönetim, kural, kuyruk, kaynak ve denetim ekranlarına erişemez. |
| CI sahibi | Sorumlu olduğu CI'ları onaylar; destek grubunda olduğu CI'ların yönetişim alanlarını düzenler. |
| Konfigürasyon analisti | CI ekler, düzeltir, ilişki kurar. |
| Eşleştirme analisti | Eşleştirme kuyruğunu karara bağlar; birleştirir, ayırır. |
| Konfigürasyon yöneticisi | Kampanya, kalite kuralı, görev kanalı, referans verisi ve ServiceNow replikasını yönetir. |
| Veri sorumlusu | Kaynakları ve kural istisnalarını yönetir, eskime kararlarını verir. |
| Şema tasarımcısı / Şema onaylayıcı | Veri modeli, kural ve süreç tanımı değişikliğini hazırlar / onaylar ve yayınlar. |
| Politika yöneticisi | Kurum politikalarını hazırlar; başkasının hazırladığını onaylar. |
| Lisans yöneticisi | Lisans haklarını girer, değiştirir, emekliye ayırır. |
| Süreç uzmanı | Olay, problem, değişiklik ve talep kayıtlarını açar ve yürütür. |
| Onaylayıcı | Üyesi olduğu grubun değişiklik onaylarında karar verir. |
| Güvenlik okuyucu | Maruziyet ve zafiyet gibi kısıtlı güvenlik verisini görür. |
| Platform operatörü | Sistem durumunu, uyarıları, GRC gönderimini ve olay aboneliklerini yönetir; veri değiştirmez. |
| Denetçi | Her şeyi ve denetim izini salt okunur görür. |
| Yetki yöneticisi | Rol atar, yerel giriş hesaplarını yönetir. |
| Platform yöneticisi | Acil durum yetkisi; her kullanımı denetlenir. |

Entegrasyon hesabı ve ServiceNow eşleme hesabı kişilere verilmez; bağlayıcılar ve dış uygulamalar içindir.

## Yetki nasıl verilir?

Yetki yöneticisi **Yönetim → Kullanıcılar ve Roller** ekranında kişiye veya Entra grubuna rol verir. Gerekçe zorunludur; yetkili roller süreli verilir. Rol hemen geçerli olur, geri alınan rol bir sonraki işlemde düşer.

Kişiler kurum dizininden (Entra ID) gelir; Evren'de açılmaz, adı ve e-postası değişmez. Entra bağlanmadan önceki kurulumlarda (test sunucusu) Yetki yöneticisi **Kişi ekle** ile kişi açar. Kural değişmeden önce Evren'de açılmış kişiye Entra nesne kimliği bağlanır ya da kişi pasifleştirilir; pasifleşen kişinin doğrudan rolleri geri alınır.

ServiceNow'dan gelen grup üyelikleri kişi panelinde "ServiceNow üyeliği: iş yönlendirmesi için, rol vermez" diye görünür. Görev atamasında ve koşullu izinlerde kullanılır, ama rol vermez. Rol veren üyeliği burada ya da Entra'da verin. ServiceNow'da silinen grup ve kişi Evren'de pasifleşir.

## Kurum dizininden gelen kişi ve grup

Dizin bağlandığında kişi, güvenlik grubu ve üyelik her saat Entra ID'den gelir. Kişi panelinde kaynak "Entra" olur ve "Kurum dizininden eşitleniyor" yazar.

- ServiceNow'dan gelmiş kişi aynı kullanıcı adıyla dizine devralınır. Kişinin kimliği değişmez; CI'lar ve görevler aynı kişiyi gösterir.
- Dizin kişisinin adı, e-postası, şirketi ve durumu dizinde değişir. Evren'de **Düzenle** düğmesi yoktur; rolleri burada verirsiniz.
- Dizinde kapatılan hesap bir sonraki eşitlemede Evren'de de pasifleşir.
- Müşteri personelinin şirketi kişi panelinde "Şirket" satırında, "(müşteri)" işaretiyle görünür.
- Dizin grubu ServiceNow grubuyla ad üzerinden kendiliğinden birleşmez. Aynı adlı iki grup **CMDB → Ana veriler → Destek grupları → Olası mükerrerler**'de görünür; önerilen kanonik kayıt dizin grubudur. Siz eşlersiniz, başka biri onaylar.
- Kullanıcı adı başka bir dizin kimliğine bağlı kişi yazılmaz. **Kaynaklar** ekranında EntraID çalışmasının ayrıntısında görünür; kişiyi burada inceleyin.

## Parola ile giriş (Entra öncesi)

- **İlk giriş:** yetki yöneticisinin verdiği geçici parolayla girin; Evren sizden yeni parola ister. En az 12 karakter;
  adınızı ya da kullanıcı adınızı içermesin. Uzun bir cümle iyi bir paroladır.
- **Parola değiştirmek:** sol alttaki baş harfinize tıklayın → **Parolamı değiştir**. Başka cihazlardaki oturumlarınız
  kapanır.
- **Unuttum ya da kilitlendi:** art arda 5 hatalı denemede hesap 15 dakika kilitlenir. Yetki yöneticisinden
  sıfırlama isteyin.
- **Yetki yöneticisi için:** kişi panelinde **Giriş hesabı aç** ya da **Parolayı sıfırla** geçici parola üretir. Parola
  bir kez gösterilir; kişiye güvenli bir yoldan iletin, e-postayla göndermeyin. **Girişi kapat** gerekçe ister ve
  kişinin oturumlarını hemen kapatır. Kendi hesabınızı bu ekrandan yönetemezsiniz.

## Koşullu izinler

Bazı izinler yalnızca koşulu sağlayan CI'larda geçerlidir. Örneğin CI sahibi yalnızca destek grubunda olduğu CI'ları düzenler. Koşul listede, aramada, API'de ve MCP'de aynı uygulanır. Koşul dışındaki CI listede görünmez, açılmaz.

- Düzenlerken CI'ı koşulun dışına taşıyamazsınız; örneğin destek grubunu başka gruba çeviremezsiniz.
- Koşullar **Roller ve yetkiler** sekmesinde, "Koşullu izinler" bölümünde Türkçe cümleyle yazılıdır.
- Yetki yöneticisi koşulu düzenleyicide değiştirir. Kaydetmeden önce **Prova** ile bir kişinin hangi CI'larda yetkili olacağını görür. Gerekçe zorunludur, koşul kaldırılamaz, kimse kendi rolünün koşulunu değiştiremez.

## Görevler ayrılığı

Bazı roller aynı kişide birleşemez: şema değişikliğini hazırlayan onaylayamaz, denetçi denetlediği veriyi değiştiremez, kimse kendine rol veremez. Bu kurallar veritabanında zorlanır.

**Müşteri personeli ne görür?** Evren'i açınca yalnız CMDB bölümü görünür: başlangıç, şirketinin CI'ları ve ilişki haritası. CI panelinde öznitelikler, ilişkiler, bağımlı CI'lar ve etki vardır; değerin hangi kaynaktan geldiği, kimlik kararları, anomaliler ve bulgular kurum içidir, gösterilmez. CI'ının üzerinde çalıştığı paylaşılan altyapı yalnız adı, sınıfı ve durumuyla görünür, açılamaz. Ağ adaptörü ve disk gibi bağımlı CI'lar ana CI'ın şirketini taşır, bu yüzden müşteri kendi sunucusunun bağımlılarını da görür. Kurum içi bir ekranın bağlantısını açarsa "size açık değil" notu çıkar.

**Müşteri görüntüleyici** rolü kurum personeli rolleriyle aynı kişide birleşemez. Rol verilirken reddedilir; kişi başka yoldan (ör. bir grup) iki rolü de alırsa hiçbir sayfayı açamaz. Müşteri personelinin şirketi kurum dizininden gelir; şirket müşteri değilse hiçbir CI görünmez. Bu rolün izni panelden değiştirilemez.

## Teknik ayrıntı

- [Yetkilendirme ve rol matrisi](belge:07-yetkilendirme)
- [Güvenlik](belge:06-guvenlik)
