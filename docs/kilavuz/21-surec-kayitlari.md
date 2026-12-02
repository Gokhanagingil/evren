# Süreç kayıtları

[Süreç kayıtları](#/kayitlar) sekmesi (İşlerim) olay, problem, değişiklik ve talep kayıtlarını gösterir. Kayıtlar ServiceNow'un görev (task) deseniyle tutulur:

- aynı tablo ve alan adları (ör. kısa açıklama, atama grubu, konfigürasyon öğesi);
- türe göre durumlar (olayda Yeni → Çözüldü → Kapandı, değişiklikte Yeni → Planlandı → Uygulama → Kapandı);
- önekli numara: INC, CHG, PRB, REQ, RITM, SCTASK.

## Kaydı okumak

Üstteki sekmeden türü seçin, gerekirse numara ya da açıklamayla arayın. Bir satıra tıklayın ya da Enter'a basın:

- kaydın alanları, türün formundaki bölümlerle (ör. olayda Bildirim, Durum ve atama, Çözüm);
- etkilenen CI'lar;
- günlük: iş notları ve yorumlar, yeniden eskiye.

Öncelik etki ve aciliyetten hesaplanır; elle girilmez.

## Kayıt açmak

**Yeni kayıt** düğmesine basın ve türü seçin. Form türün tanımından gelir:

- zorunlu alanlar "(zorunlu)" diye işaretlidir;
- kişi ve grup listeden, CI ve bağlı kayıt aramayla seçilir;
- numarayı, önceliği ve açılış bilgisini Evren yazar.

Kayıt ilk durumunda ya da oradan doğrudan geçilebilen bir durumda açılır. Örneğin ilk aramada çözülen olay "Çözüldü" olarak açılabilir. Normal değişiklik "Planlandı" olarak açılamaz, çünkü onayı atlamak olur.

## Durumu değiştirmek

Kayıt panelindeki düğmeler yalnız izinli geçişleri gösterir.

- **Zorunlu alanlar:** bazı durumlar alan ister. Olayı çözmek için çözüm kodu ve kapanış notu, beklemeye almak için bekleme nedeni, problemi çözmek için çözüm kodu gerekir. Düğme bunları bir pencerede sorar.
- **Kapanış:** kapanan kaydın kapanış anı ve kapatan yazılır. Kapalı kayıt değiştirilemez.
- **Yeniden açma:** çözülmüş olay yeniden açılabilir. Çözülme bilgisi temizlenir, yeniden açılma sayısı artar. Kapanmış olay yeniden açılamaz. Kapanmış problem yeniden analize alınabilir.
- **Değişiklik türü:** değişikliğin yolu türüne bağlıdır. Normal değişiklik Değerlendirme'den, acil değişiklik doğrudan Yetkilendirme'den geçer. Standart değişiklik önceden onaylıdır.
- **Onay:** Yetkilendirme → Planlandı geçişi onayla olur. Düğme kilitlidir; onay akışı bir sonraki adımda gelecek.

**Düzenle** ile alanları değiştirebilirsiniz; yalnız değişen alanlar kaydedilir. Kaydı siz açtıktan sonra başkası değiştirdiyse kayıt yenilenir ve değişikliğinizi yeniden girmeniz istenir. Böylece kimse başkasının değişikliğini fark etmeden ezmez.

## Not eklemek

**İş notu** yalnız ekibe, **yorum** kayıttaki herkese açıktır. Notlar yalnız eklenir; değiştirilemez ve silinemez. Kayıt da silinmez; kapanır.

## Kim görür

Süreç uzmanı rolü kayıtları görür ve not ekler; Denetçi yalnız okur. CMDB okuyucusu süreç kayıtlarını görmez, çünkü olay kayıtları kişisel bilgi taşıyabilir.


## Teknik ayrıntı

- [Süreç kayıtlarının veri modeli (karar kaydı)](belge:adr/0077-surec-kayitlari-veri-modeli)
- [Süreç uygulaması: form ve durum geçişleri (karar kaydı)](belge:adr/0078-surec-uygulamasi-form-ve-gecisler)
