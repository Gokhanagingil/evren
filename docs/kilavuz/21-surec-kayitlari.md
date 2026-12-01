# Süreç kayıtları

[Süreç kayıtları](#/kayitlar) sekmesi (İşlerim) olay, problem, değişiklik ve talep kayıtlarını gösterir. Kayıtlar ServiceNow'un görev (task) deseniyle tutulur:

- aynı tablo ve alan adları (ör. kısa açıklama, atama grubu, konfigürasyon öğesi);
- türe göre durumlar (olayda Yeni → Çözüldü → Kapandı, değişiklikte Yeni → Planlandı → Uygulama → Kapandı);
- önekli numara: INC, CHG, PRB, REQ, RITM, SCTASK.

## Kaydı okumak

Üstteki sekmeden türü seçin, gerekirse numara ya da açıklamayla arayın. Bir satıra tıklayın ya da Enter'a basın:

- kaydın alanları (atama grubu, kategori, öncelik adıyla);
- türe özgü alanlar (ör. olayda bildiren ve çözüm kodu);
- etkilenen CI'lar;
- günlük: iş notları ve yorumlar, yeniden eskiye.

Öncelik etki ve aciliyetten hesaplanır; elle girilmez.

## Not eklemek

**İş notu** yalnız ekibe, **yorum** kayıttaki herkese açıktır. Notlar yalnız eklenir; değiştirilemez ve silinemez. Kayıt da silinmez; kapanır.

## Kim görür

Süreç uzmanı rolü kayıtları görür ve not ekler; Denetçi yalnız okur. CMDB okuyucusu süreç kayıtlarını görmez, çünkü olay kayıtları kişisel bilgi taşıyabilir.

Kayıt açma formu ve durum değişikliği bir sonraki adımda gelecek.

## Teknik ayrıntı

- [Süreç kayıtlarının veri modeli (karar kaydı)](belge:adr/0077-surec-kayitlari-veri-modeli)
