# ADR-0098: Ana veri yetkisi — konum Evren'de dört gözle, öteki referans verisi salt okunur

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (M1.1, F1-44; ADR-0095 §3 ve 03.12.2026 ekinin uygulaması). Konumun istisna olması proje
  sahibinin kararıdır.

## Bağlam

ADR-0095 kural 13'ü koydu: ana veri Evren'de oluşturulmaz ve değiştirilmez. Kişi, grup ve üyelik Entra'dan; şirket bugün
ServiceNow'dan, ileride CRM'den; departman ve maliyet merkezi kurumun yetkili sisteminden gelir. Tek istisna konumdur:
konumun yetkili kaynağı Evren'dir, tekil ad, geçmiş ve onay kuralları uygulanır.

Kod bu kurala uymuyordu:

1. **Referans verileri sayfası (ADR-0090)** destek grubu, departman, maliyet merkezi ve şirketi elle ve CSV ile
   açtırıyordu. Konum da açılıyordu ama onaysızdı; ServiceNow'dan gelen konum Evren'de hiç değiştirilemiyordu.
2. **Kullanıcılar ve Roller → Kişi ekle** her kipte kişi açıyordu. API `ref.sys_user`'a uzlaştırıcıyı atlayarak doğrudan
   yazıyordu.
3. **ServiceNow replikası** konum, şirket ve departman başvurularını kaynağına bakmadan gönderiyordu. Evren'de girilmiş
   bir konum ServiceNow'a, orada karşılığı olmayan bir sys_id olarak gidebilirdi (ADR-0090'dan kalan açık).
4. **Replika rolü** (`evren_app_sync`) 0003'ten beri `ref` şemasının bütün tablolarına ekleme ve güncelleme yetkisi
   taşıyordu; hiç yazmıyordu.

## Karar

### 1. Tablo başına yetkili kaynak

`evren_core.reference.OWNED_BY_EVREN = {"cmn_location"}` yetkili kaynağı Evren olan tek tabloyu söyler.
`evren_core.refdata.TABLES` her tabloya ekranda gösterilen bir yetkili kaynak etiketi verir.

| Tablo | Yetkili kaynak | Evren'de |
| --- | --- | --- |
| Konum (`cmn_location`) | Evren | Girilir, düzenlenir, dört gözle onaylanır |
| Destek grubu (`sys_user_group`) | Entra ID (bugün ServiceNow'dan) | Salt okunur |
| Şirket (`core_company`) | ServiceNow (ileride CRM) | Salt okunur |
| Departman, maliyet merkezi | Kurumun yetkili sistemi (bugün ServiceNow'dan) | Salt okunur |
| Kişi (`sys_user`) | Entra ID | Entra kipinde açılmaz (§5) |

Kural üç katmanda uygulanır:

- **API:** yetkili kaynağı başka olan tabloda yeni kayıt, alan düzenlemesi ve CSV 409 `ana_veri_kaynakta` alır.
- **Veritabanı:** göç 0095'in `reference_edit_master_data` kısıtı konum dışındaki tabloda yalnız `deactivate` ve
  `activate` isteğine izin verir. Kısıt `NOT VALID` eklenir; ADR-0090'ın geçmiş istekleri kalır. Satırın güncellenmesini
  de denetlediği için uygulanmayı bekleyen eski oluşturma ve düzenleme isteği göçte gerekçesiyle kapatılır. Açık
  kalsaydı uzlaştırıcı onu ne uygulayabilir ne de reddedebilirdi.
- **Uzlaştırıcı:** aynı kuralı ayrıca uygular; kısıtın dışından gelmiş bir istek de yazılmaz.

ADR-0090 döneminden Evren'de kalmış grup ve maliyet merkezi satırları silinmez. Bu satırların yalnız etkinliği değişir:
pasifleşir ya da yeniden etkinleşir. Kaynaktaki karşılığa bağlanmaları M1.2'nin kanonik eşlemesindedir.

### 2. Konumda dört göz

- İstek `ingest.reference_edit`'e "onay bekliyor" (`proposed`) durumuyla yazılır; durum sütununa API yazamaz.
- Karar yalnız `ingest.decide_reference_edit(istek, kişi, onay, not)` işleviyle verilir. İşlev SECURITY DEFINER'dır ve
  yalnız API rolüne açıktır. İsteği açan karar veremez; tablo kısıtı da `decided_by <> requested_by` der. Ret en az 10
  karakterlik gerekçe ister.
- Onay isteği `pending` yapar ve uzlaştırıcıyı bildirimle uyandırır. Uzlaştırıcı yalnız `pending` isteği uygular; bu
  davranış değişmedi.
- Aynı adla ikinci kayıt açılmaz. Onay bekleyen istekteki ad da sayılır. Bir kayıtta karar ya da uygulama bekleyen
  istek varken ikincisi açılmaz (409 `acik_istek`).
- Onaylayan neyin neye değiştiğini görür: düzenleme isteğinde kaydın bugünkü değeri de listelenir.
- Eski Evren satırının pasifleştirilmesi de aynı onaydan geçer.

### 3. ServiceNow'dan gelen konumun devralınması

ServiceNow'dan ilk yüklemeyle gelen konum onaylı ilk düzenlemede Evren'e devralınır. Satırın kaynağı `evren` olur ve
sonraki ServiceNow alımı onu ezmez. Düzenlenmemiş ServiceNow konumu geçiş süresince alımla güncellenmeye devam eder. CSV
yüklemesi de aynı kuralla çalışır: önizlemede "Evren'e devralınır" olarak görünür.

### 4. Konumun etkinlik alanı yok

ServiceNow'un `cmn_location` tablosunda bir `active` alanı bulunamadı. Herkese açık alan listelerinde (ör.
[CData cmn_location](https://cdn.cdata.com/help/BNK/ado/pg_table-cmnlocation.htm)) yok. ServiceNow topluluğundaki
[alan açıklaması sorusu](https://www.servicenow.com/community/itsm-forum/cmn-location-where-is-the-field-descriptions-on-the-servicenow/td-p/2460847)
da resmi bir alan listesi göstermiyor. ServiceNow'da olmayan bir alanı onun adıyla eklemek kurala aykırıdır. Kapanan
konumun nasıl işaretleneceğine replika eşlemesiyle (M1.4) birlikte karar verilir. Konum bugün silinmez ve pasifleşmez.

### 5. Kişi

Kişinin yetkili kaynağı kurum dizinidir (Entra ID).

- **Entra kipinde (üretim):** "Kişi ekle" 409 `ana_veri_kaynakta` döner ve arayüzde görünmez. Kural değişmeden önce
  Evren'de açılmış kişinin adı ve e-postası değişmez. Bu kişiye Entra nesne kimliği bağlanabilir ya da kişi
  pasifleştirilebilir. Pasifleştirme Evren erişimini kapatır: doğrudan rolleri geri alınır.
- **Yerel giriş ve geliştirme kipinde (test ortamı, ADR-0083):** kurum dizini bağlanana kadar kişiyi Yetki yöneticisi
  açar. ADR-0095'in "test ortamı" istisnasıdır.

Kural tek yerdedir: `Settings.person_entry`.

### 6. ServiceNow replikası

Bir referans alanı yalnız ServiceNow'da karşılığı olan satırla gönderilir: kaynağı ServiceNow olan ya da ServiceNow'dan
gelip Evren'e devralınan satır. Devralınan satırın ServiceNow alım kaydı (`ingest.source_record`) etkin ya da
görülmeyen durumdadır. Bu kural konum, şirket ve departmana da uygulanır. Evren'de doğan konum gönderilmez ve CI'ın
atlanan alanlarında görünür. Adla eşleme ve bulgu M1.4'tedir.

Replika rolünün `ref` şemasındaki ekleme ve güncelleme yetkisi geri alınır. Rol alım kaydından yalnız sınıf ve durum
sütunlarını okur. Referans tablolarına tek yazan uzlaştırıcıdır.

### 7. Teslim denetimi

"Destek grupları ve kişiler" sorusunun düzeltecek rolü Veri sorumlusudur. Çözüm, referans verisi kaynağını çalıştırmaktır;
Evren'de giriş değildir.

## Değerlendirilen seçenekler

1. **Konumu tek kişinin girmesi.** ADR-0095'in eki konumda onay istiyor. Konum zinciri (veri merkezi, oda, kabin) yanlış
   girilirse etki analizi ve müşteri ayrımı yanlış olur. Reddedildi.
2. **Konumu değişiklik setiyle (taslak → onay → yayın) yönetmek.** Değişiklik seti şema ve kural içindir: dağıtım ve
   yeniden uzlaştırma ister. Konum satırı veridir. Dört göz aynı ilkeyle, daha hafif bir istek akışıyla sağlandı.
   Reddedildi.
3. **Bütün ServiceNow konumlarını bir seferde devralmak.** Geçiş süresince konumu ServiceNow'da güncelleyen ekipler
   varsa değişiklikleri sessizce kaybolurdu. Satır satır devralma seçildi. Toplu devralma, ServiceNow'da konum girişi
   kapandığında eklenebilir.
4. **"Kişi ekle"yi tümden kaldırmak.** Test sunucusu kurum dizini bağlanmadan kişi açamazdı. Reddedildi; kip başına
   açık ya da kapalı.
5. **Konuma `active` sütunu eklemek.** ServiceNow'da karşılığı yok; replikadaki karşılığı belli değil. Ertelendi (§4).

## Sonuçlar

- Referans verileri sayfası açılışta konum sekmesini gösterir. Öteki sekmelerde "salt okunur" notu ve yetkili kaynak
  yazılıdır.
- Onay bekleyen istekler sayfanın üstündeki tek listede toplanır: neyin neye değiştiği, gerekçe, isteyen; Onayla ve
  gerekçeli Onaylama.
- Geçmişte kararı veren, zamanı ve gerekçesi görünür.
- Bekleyen eski grup, şirket, departman ve maliyet merkezi istekleri göçte "Kapatıldı" notuyla reddedilir.

## Bilinen sınırlar

- **Ad tekilliği** bugün büyük/küçük harf duyarsız karşılaştırmadır. Türkçe katlama ve şirket ekleri ("A.Ş.") M1.2'de.
- **Evren'de doğan konum ServiceNow'a gitmez.** Adla eşleme ve bulgu M1.4'te. O zamana kadar bu konumdaki CI'ın
  replikasında konum alanı boştur.
- **Konum pasifleşmez** (§4).
- **Onaylayan bildirim almaz.** Bekleyen sayısı sayfada ve özet uçta (`awaiting_my_decision`) görünür. Bildirim merkezine
  bağlamak sonraki iş.
- **Karar ayrı bir denetim olayı değildir.** Kim, ne zaman, neden sorusunun yanıtı istek satırındadır. Satır silinmez,
  karar değişmez ve denetçi okur. Bu, öteki istek tablolarıyla aynıdır.
- ADR-0090'dan kalan Evren satırlarının kaynaktaki karşılığa bağlanması M1.2'de.

## Ek: test ortamı dosya kaynağı (M1.6, F1-44, 03.12.2026)

Test sunucusunda ServiceNow ve kurum dizini bağlanmadan grup, şirket, departman, maliyet merkezi, kişi ve üyelik
gerekir. Bunlar Evren'de oluşturulmaz; kurumun verdiği CSV listeleri "bildirilmiş dosya kaynağı" olarak yüklenir:

- `tools/testenv_reference.py` CSV'yi ServiceNow Table API biçimine çevirir (`--out`; bağlayıcı `--simulate` ile okur)
  ya da alım geçidi olmayan test sunucusunda aynı kayıtları ServiceNow bağlayıcısının eşlemesiyle doğrudan uzlaştırıcıya
  verir (`--apply`; `admin.sh reference`). Veri her kaynak gibi uzlaştırmadan geçer; satırlar "ServiceNow" kaynaklıdır,
  çünkü dosya ServiceNow'un yerine durur.
- Yükleme `delta` kipindedir: dosyada olmayan satır pasifleşmez, CI'lara dokunulmaz.
- Başvurular adla verilir ve tek ad anahtarıyla çözülür; sys_id verilmezse tablo + ad anahtarından kararlı üretilir.
- **Üretimde yasak:** araç ve `connector-run --simulate` `EVREN_ENV=production` iken reddeder; ön denetim simülatörlü
  bağlayıcı örneğini ve simülatör izni ayarını zaten reddeder (ADR-0093).
- **Sınır:** gerçek ServiceNow bağlanınca dosyadan gelen satırların sys_id'leri farklıdır; aynı ad anahtarı "Olası
  mükerrerler"de görünür ve insanla kanonik kayda eşlenir (ADR-0099).
