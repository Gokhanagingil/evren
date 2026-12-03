# Uygulama sahibinin gözden geçirmesi

Uygulama sahibi, uygulamasının kaydını dönemsel olarak gözden geçirir. Yanlışı aynı ekranda düzeltir, sonra kontrol listesiyle teyit eder. Değişiklik gerekmese de teyit verilir. Her teyit bir kanıttır ve GRC Platformu'na kontrol kanıtı olarak gider.

## Kampanyayı tanımlamak

Konfigürasyon yöneticisi [Görevler → Kampanyalar](#/gorevler/kampanyalar) → **Yeni kampanya** → **Şablondan başla: Uygulama sahibi gözden geçirmesi** seçer. Şablon alanları doldurur:

- kapsam iş uygulamaları, üç ayda bir, 21 gün süre;
- beş maddelik **kontrol listesi** (sahip ve destek grubu, ilişkiler, sürüm ve tür, kritiklik, kullanılmayan bileşen).

Maddeleri değiştirebilirsiniz: her satır bir madde, en çok 15 madde. Kontrol listesi olan kampanyanın görevi yalnız gözden geçirme ekranından teyit edilir; tek tıkla ya da toplu kapatılamaz.

## Gözden geçirmek ve teyit etmek

Uygulama sahibi görevini [İşlerim](#/gorevler) listesinde açar ve **Gözden geçir ve teyit et** der. Ekranda dört bölüm vardır:

1. **Bilgiler:** sahip, destek grubu, sürüm, tür ve öteki alanlar; değerin kaynağıyla. Yanlışsa **Bilgileri düzelt…**
2. **İlişkiler:** çalıştığı sunucular, veritabanları, hizmetler. **İlişki ekle…** ya da elle eklenmiş ilişkide **Kaldır**.
3. **Bu gözden geçirmede yapılan değişiklikler:** istediğiniz düzeltmeler ve durumları.
4. **Kontrol listesi ve teyit:** her maddeyi işaretleyin, beyanı onaylayın, isterseniz not yazın.

**Teyit et…** bütün işaretler tamamlanınca açılır. Onay penceresi neyin kaydedileceğini söyler; **Evet, teyit ediyorum** ile görev kapanır.

Görev size ait değilse ya da uygulama artık yoksa ekrandaki **Geçerli değil ya da benim değil…** bağlantısıyla göreve dönüp gerekçe yazın.

## Kanıt

Teyit değiştirilemez ve silinmez. Kanıtta şunlar vardır:

- kim, ne zaman; işaretlenen maddeler, beyanın tam metni ve not;
- kaydın teyit anındaki bilgileri ve ilişkilerinin özeti (SHA-256);
- gözden geçirmede istenen değişiklikler.

Değişiklik istendiyse sonuç **düzeltildi**, istenmediyse **doğrulandı** olur. Teyit eden uygulamanın sahibiyse sahiplik onayı da aynı anda yenilenir.

Teyidi yalnız görevin sorumlusu verir: atanan kişi ya da atanan grubun üyesi. Yönetici ekranı görür ama başkası adına teyit edemez.

## GRC'ye giden

Kampanya süresi dolunca [Kontroller](#/kontroller) sayfasındaki kampanya kontrolü sonuçlanır ve GRC Platformu'na gider. Kanıt dosyasında her teyidin kişisi, anı, sonucu, işaretli madde sayısı ve kaydın özeti bulunur; alan değerleri gitmez.

## Teknik ayrıntı

- [Uygulama sahibinin gözden geçirmesi](belge:adr/0087-uygulama-sahibi-gozden-gecirmesi)
- [Zamanlanmış yönetişim kampanyaları](belge:adr/0036-zamanlanmis-yonetisim-kampanyalari)
- [GRC Platformu aktarımı](belge:adr/0061-grc-platformu-entegrasyonu)
