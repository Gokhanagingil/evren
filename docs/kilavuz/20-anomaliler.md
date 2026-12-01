# Anomaliler

[Anomaliler](#/anomaliler) sekmesi Evren'in açtığı ve incelemenizi bekleyen bulguları gösterir:

- **Yetkisiz değişiklik:** keşif bir değişiklik gördü, onaylı kaydı yok.
- **Kaynak hacmi sapması:** bir kaynağın çalışması tabandan çok saptı; devre kesici yıkıcı işlemi durdurdu.
- **Emekli CI yeniden görüldü:** emekliye ayrılan CI'ı bir kaynak hâlâ raporluyor.
- **Sahiplik onayı reddedildi:** CI sahibi kaydı onaylamadı.
- **Sağlık puanı düşüşü:** CMDB sağlığının bir boyutu bir günde birden düştü ya da günlerdir hiç yükselmeden düşüyor.
- **Kaynak hacmi azalıyor:** bir kaynak her çalışmada biraz daha az kayıt getiriyor; devre kesici bunu yakalamaz.

Son iki türün eşikleri [Politikalar → Eğilim anomalileri](#/politikalar/trend) sayfasındadır.

## Olası nedenler

Bir anomaliye tıklayın. Önce ne olduğu, sonra **olası nedenler** güçlüden zayıfa yazar. Her birinde:
- güven düzeyi;
- dayandığı kanıt;
- **Ne yapmalı** adımı.

Örnek: aynı saatlerde başka CI'larda da aynı değişiklik varsa ilk neden **toplu işlem** olur (yama, otomasyon).
Sağlık düşüşünde aynı saatlerde bir kaynağın çalışması bozulduysa ilk neden **kaynak sorunu** olur; CI'lara dokunmayın, kaynak düzelince puan toparlanır.

Olası neden karar değildir; anomaliyi kapatmaz.

## Karar

- **İncelendi:** baktınız, gereğini yapıyorsunuz.
- **Yanlış alarm…:** gerekçe ister.
- **Yeniden aç:** kararı geri alır.

Onaylı değişiklik kaydı sonradan gelirse yetkisiz değişiklik kendiliğinden kapanır.

**Yapay zekâya sor**, onaylı bir model varsa görünür. Model yalnız listedeki nedenlerden birini seçer; seçimi **Öneriler**'e düşer. Kabul ederseniz anomali "incelendi" olur. Model yanlış alarm öneremez.

## Teknik ayrıntı

- [Anomali açıklamaları (karar kaydı)](belge:adr/0073-anomali-aciklamalari)
- [Eğilim anomalileri (karar kaydı)](belge:adr/0076-egilim-anomalileri)
- [Yetkisiz değişiklik tespiti (karar kaydı)](belge:adr/0025-yetkisiz-degisiklik-tespiti)
