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
- **Onay:** Yetkilendirme → Planlandı geçişi onayla olur; düğmesi kilitlidir. Ayrıntı aşağıda.

**Düzenle** ile alanları değiştirebilirsiniz; yalnız değişen alanlar kaydedilir. Kaydı siz açtıktan sonra başkası değiştirdiyse kayıt yenilenir ve değişikliğinizi yeniden girmeniz istenir. Böylece kimse başkasının değişikliğini fark etmeden ezmez.

## Değişiklik onayı

Değişikliği Yetkilendirme'ye aldığınızda Evren riskine bakar ve onay ister. Hangi riskte onay gerektiği ve kimin onaylayacağı kurum politikasıdır (Yönetim → Politikalar → Değişiklik riski ve onay).

- **Kim onaylar:** onaylayan her grup için bir onay satırı açılır; grubun bir üyesi karar verir. Politikada grup yoksa Onaylayıcı rolündeki herhangi biri onaylar.
- **Dört göz:** kaydı açan, onaya gönderen ve kayda atanan kişi onaylayamaz.
- **Onay:** bütün gruplar onaylayınca değişiklik kendiliğinden Planlandı'ya geçer.
- **Ret:** gerekçe zorunludur (en az 10 karakter). Değişiklik Yeni'ye döner; bekleyen öbür onaylar artık gerekmez. Düzeltip yeniden gönderdiğinizde yeni bir onay turu açılır.
- **Onay gerekmiyorsa:** standart değişiklik ve politikanın onay istemediği riskte değişiklik Planlandı'ya kendiliğinden geçer.
- **Geri alma:** değişikliği Yeni'ye döndürür ya da iptal ederseniz bekleyen onaylar iptal olur.

Karar bekleyen onaylarınız **İşlerim → Onaylar** sekmesindedir. Satıra tıklayın; kayıt açılır, **Onaylar** bölümünde **Onayla** ya da **Reddet**. Onay kayıtları silinmez; kim, ne zaman ve gerekçe kayıtta kalır. Karar bekleyen onay, politikadaki süre dolunca (varsayılan 8 saat) onaylayan gruba bir kez hatırlatılır.

## İş süreleri

Olay ve talep kayıtlarının yanıt ve çözüm süreleri ölçülür (ServiceNow'daki SLA). Kayıt açılınca türüne ve önceliğine uyan süreler başlar. Kayıt panelindeki **İş süreleri** bölümünde her süre için şunlar görünür:

- bir çubuk: sürenin ne kadarı doldu;
- geçen ve kalan süre ile hedef anı;
- işaret: **Dolmak üzere** (varsayılan %75) ya da **Aşıldı**.

Süreler takvimde geçen iş süresidir. Mesai takviminde gece, hafta sonu ve resmî tatil sayılmaz; "5 iş günü" 5 mesai günüdür.

- **Yanıt:** kayıt ilk durumundan çıkınca (ör. Üzerinde çalışılıyor) tamamlanır.
- **Çözüm:** olay Beklemede ya da Çözüldü iken saat durur. Yeniden açılan olayın saati kaldığı yerden sürer; Kapandı'da tamamlanır. İptal edilen kaydın süresi iptal olur.
- **Öncelik değişirse:** eski süre iptal edilir, yeni önceliğin süresi kaydın açıldığı andan başlar.
- **Uyarı ve ihlal:** süre dolmak üzereyken atanana, aşılınca atanana ve gruba bildirim gider. Aşılan süre kayıt tamamlanana kadar işlemeye devam eder.

Kayıtlar listesinde **İş süresi** sütunu ve **Aşılan** / **Dolmak üzere** süzgeci vardır. Hedef süreler, takvimler ve resmî tatiller kurum politikasıdır: **Yönetim → Politikalar → İş süresi hedefleri** (değişikliği bir kişi hazırlar, başka biri onaylar).

## Süreç tanımını değiştirmek

[Süreç tanımı](#/surec-tanimi) sayfası (Yönetim) her kayıt türünün sürecini gösterir:

- **Durumlar ve kurallar:** her durumda kaç açık kayıt olduğu, duruma girerken hangi alanların zorunlu olduğu ve durumun iş süresine etkisi (saat işler, durur, tamamlanır, iptal olur);
- **Durum geçişleri:** her durumdan elle geçilebilen durumlar ve özel geçişler (onaylar tamamlanınca, türe göre, yeniden açma);
- **Form:** bölümler ve alanların sırası.

Şema tasarımcısı **Düzenle…** ile değiştirir. **Etkiyi gör** açık kayıtlara etkisini gösterir ve hiçbir şey kaydetmez. Prova şunları sayar: geçişi kalkan kayıtlar, yeni zorunlu alanı boş olan kayıtlar, iş süresi etkisi değişen kayıtlar. **Taslak oluştur** değişiklik seti açar. Seti başka biri onaylar ve yayınlar; değişiklik dağıtımla yürürlüğe girer ve her kaydın bir sonraki güncellemesinde uygulanır.

Güvenlik için bazı değişiklikler kabul edilmez:

- açık bir durumdan hiç geçiş bırakmamak (o durumdaki kayıtlar mahsur kalırdı);
- zorunlu alanı formdan çıkarmak;
- onay akışını bozmak.

Durum eklenip kaldırılamaz. Geri almak için Şema'da yayınlanmış seti açın ve **Geri al**'a basın; geri alma da taslak olarak açılır ve onaylanır.

## Not eklemek

**İş notu** yalnız ekibe, **yorum** kayıttaki herkese açıktır. Notlar yalnız eklenir; değiştirilemez ve silinemez. Kayıt da silinmez; kapanır.

## Kim görür

Süreç uzmanı rolü kayıtları görür, açar, günceller ve not ekler. Onaylayıcı kayıtları görür ve onaylarda karar verir; kaydı değiştiremez. Denetçi yalnız okur. CMDB okuyucusu süreç kayıtlarını görmez, çünkü olay kayıtları kişisel bilgi taşıyabilir.


## Teknik ayrıntı

- [Süreç kayıtlarının veri modeli (karar kaydı)](belge:adr/0077-surec-kayitlari-veri-modeli)
- [Süreç uygulaması: form ve durum geçişleri (karar kaydı)](belge:adr/0078-surec-uygulamasi-form-ve-gecisler)
- [Onay akışı (karar kaydı)](belge:adr/0079-onay-akisi)
- [İş süresi hedefleri (karar kaydı)](belge:adr/0080-is-suresi-hedefleri)
- [Süreç tanımının panelden düzenlenmesi (karar kaydı)](belge:adr/0081-surec-tanimi-panelden)
