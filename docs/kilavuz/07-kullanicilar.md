# Kullanıcılar, roller ve yetkiler

Evren'e kurum hesabınızla (Entra ID) girersiniz. Entra bağlanmadan önceki kurulumlarda (test sunucusu) kullanıcı adı ve parolayla girersiniz. Ne yapabileceğinizi rolleriniz belirler. Rol verilmemiş bir kullanıcı hiçbir şey göremez.

## Roller ne yapar?

| Rol | Ne yapar |
| --- | --- |
| Okuyucu | CI'ları ve ilişkileri okur. |
| CI sahibi | Sorumlu olduğu CI'ları onaylar; destek grubunda olduğu CI'ların yönetişim alanlarını düzenler. |
| Konfigürasyon analisti | CI ekler, düzeltir, ilişki kurar. |
| Eşleştirme analisti | Eşleştirme kuyruğunu karara bağlar. |
| Veri sorumlusu | Kaynakları ve kural istisnalarını yönetir, eskime kararlarını verir. Kural değişikliğini Şema tasarımcısı hazırlar. |
| Şema tasarımcısı / onaylayıcı | Veri modeli değişikliğini hazırlar / onaylar. |
| Platform operatörü | Sistem durumunu izler. |
| Denetçi | Her şeyi ve denetim izini salt okunur görür. |
| Yetki yöneticisi | Rol atar. |

## Yetki nasıl verilir?

Yetki yöneticisi **Yönetim → Kullanıcılar ve Roller** ekranında kişiye veya Entra grubuna rol verir. Gerekçe zorunludur; yetkili roller süreli verilir. Rol hemen geçerli olur, geri alınan rol bir sonraki işlemde düşer.

ServiceNow'dan gelen grup üyelikleri kişi panelinde "ServiceNow üyeliği: iş yönlendirmesi için, rol vermez" diye görünür. Görev atamasında ve koşullu izinlerde kullanılır, ama rol vermez. Rol veren üyeliği burada ya da Entra'da verin. ServiceNow'da silinen grup ve kişi Evren'de pasifleşir.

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

## Teknik ayrıntı

- [Yetkilendirme ve rol matrisi](belge:07-yetkilendirme)
- [Güvenlik](belge:06-guvenlik)
