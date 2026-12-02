# Referans verileri ve seçim listeleri

CI'lar iki tür sabit değere başvurur: **referans kayıtları** (destek grubu, konum, departman, maliyet merkezi, şirket) ve **seçim listeleri** (kategori, alt kategori, kullanım amacı gibi açılır listeler). İkisi de panelden yönetilir.

## Referans verileri

Kayıtlar çoğunlukla ServiceNow'dan gelir. [Yönetim → Referans verileri](#/referans-verileri) sayfasında tablo seçin, adla arayın, kaynağa göre süzün.

- **ServiceNow'dan gelen kayıt** burada değişmez. Değişikliği ServiceNow'da yapın; alımla gelir.
- **ServiceNow'da olmayan kaydı** Konfigürasyon yöneticisi **Yeni…** ile girer. Üst konum, yönetici, şirket adla yazılır (yönetici için kullanıcı adı). Gerekçe zorunludur; kaydı uzlaştırıcı birkaç saniye içinde yazar.
- **CSV ile yükle…** çok sayıda kaydı tek dosyayla girer. **Önizle** hiçbir şey yazmaz: yeni, güncellenecek, ServiceNow kaydı, tekrar ve hatalı satırları gösterir. **Uygula** dosyanın tamamını tek seferde gönderir.
- Aynı adla ikinci kayıt açılmaz. ServiceNow aynı adı sonradan gönderirse Evren kaydı **ServiceNow'da da var** olarak işaretlenir. Bağlı CI'ları ServiceNow kaydına taşıyın ([toplu güncelleme](#/ci)), sonra Evren kaydını bırakın.
- Kayıt silinmez. Destek grubu ve maliyet merkezi **Pasifleştir…** ile yeni seçimden çıkar.

Bir satıra tıklayın: alanlar, kaç CI'ın bu kayda bağlı olduğu ve gerekçeli geçmiş.

Kişiler bu sayfada değildir: eşitlemede olmayan kişiyi Yetki yöneticisi [Kullanıcılar ve Roller](#/kullanicilar) → **Kişi ekle** ile kaydeder.

## Seçim listeleri

[Veri modeli → Değerler](#/veri-modeli/degerler) sekmesinde her listenin yanında:

- **Değer ekle…**: kod, Türkçe etiket ve sıra. Alt kategori gibi bağımlı listede üst değer (kategori) de seçilir.
- **Düzenle**: etiketi ve sırayı değiştirin ya da değeri **kullanımdan kaldırın**. Kod değişmez; kaldırılan değer kayıtlarda kalır ama yeni seçimde sunulmaz.
- **Liste dışı değerler…**: kaynakların listede olmayan yazımları (ör. "Sunucu") ve kaç CI'da geçtikleri. Bir liste değerine eşleyin; dağıtımdan sonra o CI'lar yeniden uzlaştırılır ve değer listedekine çevrilir.

Her biri değişiklik seti olur: **Etkiyi gör** kaç CI'ın etkileneceğini söyler, başka biri onaylar.

## Teknik ayrıntı

- [Seçim listeleri ve referans verisi (karar kaydı)](belge:adr/0090-secim-listeleri-ve-referans-verisi)
- [ServiceNow referans verileri (karar kaydı)](belge:adr/0022-servicenow-referans-verileri)
