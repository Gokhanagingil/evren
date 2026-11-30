# ADR-0060: Görev kanalının ServiceNow'dan Evren'e devri

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (A1.4; plan F2-11). Devrin zamanı ve duyurusu süreç sahibinin kararıdır (U10).

## Bağlam

ADR-0035 görevin doğruluk kaynağını Evren yaptı. Kanal yalnız teslim ve iş takibidir. Bugün görevler ServiceNow kanalıyla teslim ediliyor; karar her durumda Evren'de veriliyor. Plan, kanalın ürün değişimi deseniyle (ADR-0009) Evren'e devrini istiyordu.

Bugünkü durumda eksik olanlar:

- Kanal tablosunda yaşam döngüsü sütunu (`shadow`, `active`, `retiring`, `retired`) var ama davranışa bağlı değil. Yalnız varsayılan kanal değiştirilebiliyor; açık görevler eski kanalda kalıyor.
- ServiceNow'da açık kalan görevleri Evren'e taşımanın yolu yok.
- Emekli veya devredilen kanala görev açılmasını yalnız uygulama süzüyor; veritabanı engellemiyor.
- Sorumlu çok sayıda veri teyidi görevini tek tek kapatmak zorunda.

Görev ekranı ("Bana atanan", grup görevleri dahil) ile e-posta ve Teams bildirimleri (ADR-0040) zaten vardı. Bu yüzden yeniden yapılmadılar.

## Gölge dönem üzerine

Plan notunda gölge dönem şöyle tarif ediliyordu: "görev hem ServiceNow'a gider hem Evren'de görünür, karar karşılaştırılır". Bu biçim uygulanmadı, çünkü:

- **Karşılaştırılacak ikinci bir karar yok.** Karar zaten yalnız Evren'de verilir. ServiceNow'da kararsız kapatma bugün de "kanalda kararsız kapatıldı" diye işaretleniyor (ADR-0035).
- **İki kanala birden gönderim kullanıcıya çift bildirim ve çift iş üretir.** Hangisinde çalışacağı belirsiz kalır.

Gölge dönemin asıl sorusu şudur: Evren'e geçince sorumlular görevlerini görebilecek ve haber alabilecek mi? Bu soru **devir hazırlığı ölçümüyle** yanıtlanır.

## Karar

1. **Yaşam döngüsü davranışa bağlanır** (`evren_core.governance.channel_transition`):
   - **Etkin:** görev alır.
   - **Devrediliyor:** yeni görev almaz; açık görevleri eşitlenmeye ve kararla kapatılmaya devam eder.
   - **Emekli:** görev almaz ve eşitlenmez.
   - **Gölge:** görev almaz (hazırlanan kanal).
   - İzinli geçişler: gölge → etkin, etkin → devrediliyor, devrediliyor → etkin (geri alma), devrediliyor → emekli, emekli → etkin.
   - Varsayılan kanal devredilemez. Taşıma sürerken geri alınamaz.
   - Veritabanı iki kuralı zorlar:
     - Görev yalnız **etkin** kanala açılır veya taşınır.
     - Açık ya da taşınmayı bekleyen görevi olan kanal **emekliye ayrılamaz**.

2. **Devir üç adımdır.** Kanallar sekmesindeki devir kartında yalnız sıradaki adımın düğmesi etkindir. Her adım gerekçe ister ve güvenlik olayı yazar.
   1. **Yeni görevleri Evren'de aç** (`POST /task-channels/{ad}/handover`): Evren varsayılan kanal olur, ServiceNow kanalı "devrediliyor" olur. Bu adım geri alınabilir.
   2. **Açık görevleri taşı** (`POST /task-channels/{ad}/transfer`):
      - Görevlere hedef işaretlenir (`transfer_to`). Kanal "devrediliyor" olmadan istenemez; aksi hâlde taşınan görevlerin yerine yenileri eski kanala açılırdı.
      - Tekrar istemek zararsızdır. ServiceNow kaydı kapatılamadığı için bekleyen görevler yeniden denenir.
   3. **Emekliye ayır:** açık görev kalmayınca yapılabilir.

3. **Taşımayı görev çalışanı yapar** (tek etkin örnek, ADR-0057). Her görev için:
   - ServiceNow kaydı varsa, yalnız standart alanlarla (`state`, `close_notes`) **taşıma durumuna** kapatılır. Varsayılan durum `7`'dir (`sc_task`: Closed Skipped); panelden değiştirilebilir. Notta Evren bağlantısı bulunur.
   - Ardından görevin kanalı değişir. Kimlik, numara, karar ve geçmiş aynı görevde kalır. ServiceNow kayıt numarası tarihçe olarak durur.
   - ServiceNow kaydı olmayan görev bağlantısız taşınır; bunlar karşılığı olmayan ya da henüz teslim edilmemiş görevlerdir.
   - Taşınması istenen görev ServiceNow'a teslim edilmez.
   - Her görev ayrı işlemdedir. Yarıda kesilen taşıma sonraki turda kaldığı yerden sürer.
   - Kaydı kapatılmış ama kanalı değişmemiş görevde kapatma yeniden denenir; ServiceNow'da tekrar zararsızdır. Tek "taşındı" olayı yazılır.
   - ServiceNow hatasında deneme sayılır ve olay yazılır. En çok 10 deneme yapılır; sonrası devir kartında "yeniden dene" olarak görünür.
   - Taşıma beklerken Evren'de kapanan görev taşınmaz; ServiceNow kaydı kararla kapatılır (ADR-0035).

4. **Taşınan görevin sorumlusuna bildirim gider:** "Göreviniz Evren'e taşındı; kararınızı Evren'de verin". Görev artık Evren kanalında olduğu için e-posta engeli ("ServiceNow kendisi bildirir") kalkar.

5. **Devir hazırlığı ölçümü** (`transfer_readiness`). Devir kartında görünür; devri engellemez, Konfigürasyon yöneticisi bilerek karar verir. Ölçülenler:
   - **Görevi göremeyecek sorumlu:** Entra oturumunda kişi veya grup üyesi değişmez kimlikle eşlenmemiş. Geliştirme oturumunda etkin kullanıcı yeter.
   - **E-posta gidemeyen sorumlu:** kişi ve grup e-postası yok.
   - **Son 30 günde ServiceNow'da kararsız kapatılan görevler:** oranı yüksekse sorumlular ServiceNow'da çalışıyor demektir; devirden önce duyuru gerekir.
   - **ServiceNow kaydı kapatılamayan taşımalar.**

6. **Toplu karar** (`POST /tasks/bulk-complete`, en çok 200 görev):
   - Yalnız "Doğrulandı / yapıldı" kararı verilir; örneğin bir sahiplik teyidi kampanyasının görevleri.
   - Açıklama isteyen kararlar ve bulgu görevleri tek tek verilir.
   - Her görev ayrı denetlenir: kişinin veya grubunun görevi olmalı (Konfigürasyon yöneticisi hepsini kapatabilir).
   - Atlanan görevin nedeni döner. Görünmeyen görevin varlığı sızmaz.
   - Olay her görev için ayrı yazılır.

## Sonuçlar

- ServiceNow'da iş kuralı, ACL veya alan değişikliği gerekmez (kural 11). Kapatma da standart görev alanlarıyla yapılır.
- Devir geri alınabilir: ilk adımda kanal yeniden etkin yapılır. Taşınan görev geri taşınmaz, çünkü kararı zaten Evren'dedir. Gerekirse yeni görev ServiceNow kanalında açılır.
- Yetki: API yalnız taşıma isteğini yazar (`transfer_to`, deneme sayacı). Kanalı görev çalışanı değiştirir. Görev çalışanı ise kanalın yaşam döngüsünü ve kararı değiştiremez.

## Bilinen sınırlar

- Canlı ServiceNow, e-posta ve Teams yok (U10). Testler simülatörlerle yapıldı: görev tablosu, e-posta ve Teams.
- Kurumun görev tablosundaki "atlandı" durum kodu ve kapanış notu alanı canlı kabulde doğrulanır. Durum kodu panelden değiştirilebilir.
- Hazırlık ölçümü Entra eşlemesini (`entra_oid`) esas alır. Grup üyeliği ServiceNow'dan geliyorsa üyelerin Entra eşlemesi kullanıcı eşitlemesine bağlıdır (U10).
- Birden çok ServiceNow kanalı varsa her biri için ayrı devir kartı görünür. Hepsinin hedefi Evren kanalıdır.
