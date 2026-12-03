# ADR-0099: Ana veride tek ad anahtarı ve kanonik eşleme

- Durum: Taslak — uygulama sürüyor (M1.2: çekirdek ve göç 0096 tamam; uzlaştırıcı, API ve ekran sırada)
- Tarih: 03.12.2026
- Karar verenler: Mimari (M1.2, F1-45; ADR-0095 §3 "takma ad ve kanonik eşleme" istisnasının uygulaması). Proje
  sahibinin ölçütü: "Bir yerde Arçelik olarak kaydedilen veri başka yerde Arcelik olarak kaydedilirse tekillik
  sağlanamaz."

## Bağlam

Referans verisinde aynı kaydın farklı yazımları üç yerde ayrı ayrı karşılaştırılıyordu:

1. **Panel** büyük/küçük harf duyarsız karşılaştırıyordu (`lower(name)`). "Arçelik A.Ş." ile "Arçelik" iki kayıt
   sayılıyordu; "İstanbul" ile "Istanbul" de.
2. **Uzlaştırıcı** üretici adını şirkete çözerken şirket anahtarını kullanıyordu (Türkçe katlama, tür ekleri). Panelden
   iki ayrı kayıt açılabildiği için üretici adı iki kayda uyuyor ve çözülemiyordu.
3. **Veritabanında** hiçbir tekillik yoktu. ServiceNow'daki mükerrerler ("Ağ Ekibi", "AG EKIBI") olduğu gibi
   kopyalanıyor, CI'lar ikisinden birine bağlanıyordu. Raporlar ve yetki koşulları bölünüyordu.

## Karar

### 1. Tek ad anahtarı, Python ve SQL'de aynı

`evren_core.master_key.name_key(ad, company=...)` ve veritabanında `meta.name_key(ad, şirket_mi)` aynı sonucu verir:

- Harf katlama açık bir eşleme tablosuyla yapılır: Türkçe harfler, yaygın aksanlı harfler ve A–Z. Kalan her karakter
  ayraçtır. Unicode ayrıştırması (NFKD) kullanılmaz; o, iki tarafta aynı kurala indirgenemezdi.
- Veritabanının yerel ayarına bağlı `lower()` kullanılmaz. Türkçe yerel ayarda `lower('I')` `ı` verir.
- Konum, grup, departman ve maliyet merkezinde sözcükler tek boşlukla birleşir: "İstanbul / DC1" = "ISTANBUL-dc1".
- Şirkette sondaki tür ekleri atılır ("A.Ş.", "Ltd. Şti.", "Inc.", "GmbH") ve sözcükler bitişik yazılır: "Türk Telekom
  A.Ş." = "TürkTelekom". Yalnız tür ekinden oluşan ad boş anahtar vermez.
- Eşdeğerlik testle kanıtlanır: Python ve veritabanı aynı ad kümesinde aynı anahtarı üretir.
- Üretici adının şirkete çözülmesi (`normalization.company_key`) aynı anahtarı kullanır.

Beş referans tablosunda `name_key` veritabanında üretilmiş sütundur ve dizinlidir. Panelin ad denetimi, CSV planı,
uzlaştırıcının ad denetimi ve "ServiceNow'da da var" işareti bu sütunla karşılaştırır.

### 2. Kaynaktaki mükerrer kanonik kayda eşlenir

Kaynaktan gelen mükerrer reddedilmez; reddedilseydi alım kırılırdı. Mükerrer Evren'de bir **kanonik kayda** eşlenir:

- Eşleme satırın `canonical` sütunundadır. Bu, ADR-0095 §3'ün izin verdiği Evren verisidir: kaynak satırı değişmez ve
  silinmez.
- **Dört göz:** eşleme ve eşlemenin kaldırılması `ingest.reference_edit`'te istektir (`alias`, `unalias`). İsteği açan
  karar veremez (ADR-0098'in işlevi). Uzlaştırıcı uygular.
- **Kurallar:**
  - Kanonik kayıt aynı tablodadır ve kendisi takma ad değildir.
  - Takma ada eşlenmiş başka kayıt varsa önce onlar taşınır; zincir oluşmaz.
  - Kayıt kendine eşlenmez.
- **CI'lar kanonik kayda çözülür.** Uzlaştırıcı, başvurusu takma ada düşen alanı kanonik kayıtla yazar. "Bu değer
  nereden geldi?" sorusunda kaynağın yazdığı takma ad görünür. Eşleme uygulanınca o alanda takma adı taşıyan CI'lar
  için yeniden uzlaştırma işi açılır (`meta.rule_rollout.value_match`). Eşleme kaldırılınca kanonik kaydı taşıyanlar
  yeniden uzlaştırılır.
- Üretici çözümünde takma ad satırları dışarıda kalır; anahtar kanonik kayda tek başına uyar.
- ServiceNow replikası kanonik kaydı gönderir.

### 3. Veritabanında tekillik yalnız Evren'in kaydında

Konumun yetkili kaynağı Evren'dir (ADR-0098). Kanonik Evren konumları arasında ad anahtarı tekildir; bunu tekil dizin
zorlar. Kaynaktan gelen tablolarda veritabanı tekilliği yoktur: kaynak mükerreri getirebilir, Evren onu eşler ve
raporlar.

### 4. Olası mükerrerler ekranı

Referans verileri sayfasında her tablo için aynı anahtarı taşıyan kanonik satırlar gruplanır. Her satırda ad, kaynak ve
kullanan CI sayısı görünür. Önerilen kanonik kayıt şöyle seçilir: konumda Evren satırı; öteki tablolarda kaynaktan
gelen ve en çok CI'ın kullandığı satır. İnsan seçer, başka biri onaylar. Liste, mükerreri kaynak sahibine bildirmek
için CSV olarak indirilir.

## Değerlendirilen seçenekler

1. **Mükerreri birleştirip silmek.** Kaynak satırı silinirse sonraki alım onu yeniden getirir. Kaynak verisinin sahibi
   Evren değildir. Reddedildi.
2. **Ad anahtarını yalnız Python'da tutmak.** Veritabanında gruplama, dizin ve tekillik yapılamazdı; SQL tarafı ayrı ve
   farklı bir kural yazardı. Reddedildi.
3. **Bütün tablolarda veritabanı tekilliği.** ServiceNow'dan gelen ikinci "Ağ Ekibi" alım hatası olurdu ve veri
   kaybolurdu. Reddedildi; tekillik yalnız Evren'in kaydında.
4. **Otomatik eşleme (aynı anahtar → kendiliğinden kanonik).** "Ankara DC" iki farklı kurumun iki farklı odası
   olabilir; ad tek başına kimlik değildir (kural 7). Evren önerir, insan karar verir.

## Sonuçlar

- "Arçelik A.Ş." ile "ARCELIK" panelde de, uzlaştırıcıda da aynı kayıttır.
- Kaynaktaki mükerrer görünür olur. Eşlenince CI'lar, raporlar ve yetki koşulları tek kayda bakar.
- Üretici adı, takma adı olan bir şirkete belirsizlik olmadan çözülür.

## Bilinen sınırlar

- Tabloda olmayan harfler (ör. Lehçe "ł") ayraç sayılır. Bu tür yazım farkları elle eşlenir.
- Kişi (`sys_user`) bu kapsamda değildir. Kişinin kimliği ad değil, dizindeki nesne kimliğidir (M1.4).
- Kaynak sahibine bildirim CSV iledir. Kaynakta (ServiceNow) mükerreri kapatmak kaynak sahibinin işidir.
- Eşlemenin CI'lara yansıması yeniden uzlaştırma işiyle birkaç dakika sürebilir. Kural merkezinde ilerleme görünür.
