# ADR-0090: Seçim listelerinin ve referans verisinin panelden yönetimi

- Durum: Kabul edildi; referans verisinin elle girilmesi bölümü ADR-0095 ile kalktı (referans verisi yalnız yetkili kaynaktan, Evren'de salt okunur; uygulama izlek M1). Seçim listesi yönetimi geçerli.
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.8b; plan F1-41). Kişi ve grubun kurum dizininden gelmesi (F1-42) kurumun kararını bekler.

## Bağlam

Proje sahibinin isteği (C1.8 sonrası, plana alınması istendi): metadata ve referans verisi panelden yönetilsin.

C1.8'deki teslim denetimi üç boşluk gösterdi:

1. **Seçim listesine yalnız değer eklenebiliyordu.** Konfigürasyon yöneticisi şunları yapamıyordu:
   - Türkçe etiketi ve sırayı değiştirmek;
   - eskiyen değeri kullanımdan kaldırmak;
   - kaynakların listede olmayan yazımlarını ("Sunucu", "SERVER ") bir liste değerine eşlemek.
2. **Kategori ve alt kategori serbest metindi.** ServiceNow'da da öyledir: değer CI oluşturulurken sınıfa göre
   `cmdb_categories` tablosundan gelir (Linux sunucu → Hardware / Computer; topluluk kaynağı). Kaynaklar farklı
   yazınca aynı şey üç ayrı değer olur, listeler ve raporlar bölünür.
3. **Referans verisi yalnız ServiceNow'dan geliyordu.** ServiceNow'da olmayan bir destek grubu, konum, departman,
   maliyet merkezi ya da şirket Evren'e girilemiyordu. Teslim denetiminin "Referans verisi" sorusu yalnız "kaynağı
   çalıştırın" diyebiliyordu.

## Karar

### Seçim listeleri

- Değişiklik setine **`modify_choice`** işlemi eklenir. Değiştirilebilenler:
  - Türkçe ve İngilizce etiket;
  - sıra (varsayılan sıra 10, 20, 30…; araya değer girer);
  - kullanımdan kaldırma (`inactive`);
  - eşlenen eski yazımlar (`aliases`, en çok 100).
- **Kod ve üst değer değişmez.** Kod ServiceNow'da saklanan değerdir; değişirse kayıtların anlamı değişir. Doğrulayıcı
  reddeder ("kod ve üst değer değiştirilemez").
- **Kullanımdan kaldırılan değer** ServiceNow'daki gibi davranır (resmî belge):
  - kayıtta kalır ve görünür;
  - yeni elle seçimde sunulmaz; API yazmayı reddeder;
  - kaynak göndermeye devam ederse yazılır, çünkü kaynak gerçeği bildirir.
- **Eşleme** uzlaştırıcıdadır. Kaynağın yazımı büyük/küçük harf ve boşluk duyarsız olarak liste değerine çevrilir.
  "Bu değer nereden geldi?" sorusunda kaynağın yazımı `normalized_from` olarak görünür.
- **Eşlemenin geriye dönük uygulanması:** yayımlanan eşleme dağıtılınca kural izine `norm:choice.<tablo>.<alan>` girer.
  Uzlaştırıcı, o eski yazımı taşıyan CI'lar için yeniden uzlaştırma işi açar (göç 0088: `rule_rollout.value_match`).
  K1.5'in sınıf bazlı işine eklenir; ayrı bir mekanizma değildir.
- **Etki provası** değişiklik setinde gösterilir:
  - değeri kullanan CI sayısı;
  - bağlı alt değerler;
  - eşlenince değişecek CI'lar (100'ü aşan değişiklik "yüksek etki" sayılır).
- **Liste dışı değerler** ayrı bir uçla listelenir: `GET /api/v1/choices/{tablo}/{alan}/unlisted`. Her yazım için
  CI sayısı, bağımlı listede üst değeri ve yazım farkıysa önerilen liste değeri döner.

### Kategori ve alt kategori

- İkisi de **Evren uzantısı seçim listesidir**. Tür ServiceNow'daki gibi metin kalır, replikaya değer olduğu gibi gider.
- Alt kategori kategoriye bağlıdır. Bu, ServiceNow'un Dependent Value desenidir (resmî belge).
- İlk değerler ServiceNow'un `cmdb_categories` desenindendir:
  - kategoriler: Hardware, Software, Network, Service, Cloud;
  - alt kategoriler: 14 değer.

  Kurumun kendi değerleri panelden eklenir.
- ServiceNow ilk yükleme eşlemesi iki alanı da taşır (`connectors/servicenow_cmdb/server.mapping.yaml`).

### Referans verisi

- Panelden yönetilen tablolar:
  - `sys_user_group` (destek grubu);
  - `cmn_location` (konum);
  - `cmn_department` (departman);
  - `cmn_cost_center` (maliyet merkezi);
  - `core_company` (şirket).

  Sütunlar alımın yazdığı sütunların alt kümesidir (`evren_core.refdata`); iki yol aynı sütunları yazar.
- **Yazma bir istektir.** API `ingest.reference_edit`'e gerekçeli istek yazar; satırı uzlaştırıcı yazar (kural 1).
  - Kim, ne zaman, neden ve sonuç bu tablodadır.
  - API isteğin sonucunu değiştiremez; uzlaştırıcı isteğin içeriğini değiştiremez.
  - İstek silinmez.
  - İstek zamanı `clock_timestamp()`'tır: aynı işlemdeki istekler (CSV, değişiklik + pasifleştirme) yazıldığı sırayla
    uygulanır.
- **ServiceNow ile çakışma kuralı:**
  - ServiceNow'dan gelen satır Evren'de değişmez (409 `servicenow_kaydi`). Değişiklik ServiceNow'da yapılır, alımla gelir.
  - Evren satırını ServiceNow alımı ezmez. Göç 0089 kaynak sütununu konum, departman ve şirkete de ekler; kaynak
    koruması (ADR-0022) beş tabloda da geçerlidir.
  - Aynı adla (büyük/küçük harf duyarsız, etkin satırlar arasında) ikinci kayıt açılmaz (409 `ayni_ad`). API önceden
    denetler, uzlaştırıcı yeniden denetler.
  - ServiceNow aynı adı sonradan gönderirse Evren satırı **"ServiceNow'da da var"** olarak işaretlenir. Önerilen yol:
    bağlı CI'ları ServiceNow kaydına taşımak (toplu güncelleme), sonra Evren satırını bırakmak. Evren kendiliğinden
    birleştirmez; CI'ların hangi kayda bağlanacağı insan kararıdır.
- **Satır silinmez.** Etkinlik sütunu olan tablolarda (destek grubu, maliyet merkezi) satır pasifleşir. Konum,
  departman ve şirkette etkinlik sütunu yoktur; ServiceNow'da da böyledir.
- **Başvurular adla girilir:** üst konum, yönetici (kişinin kullanıcı adıyla), şirket. API bunları sys_id'ye çözer;
  bulunamayan ya da birden çok eşleşen ad reddedilir.
- **CSV:**
  - Önce önizleme: yeni, güncellenecek, ServiceNow kaydı, değişmeyen, tekrar, hatalı.
  - Sonra uygulama: tek işlem, ortak `batch_id`; yarım dosya kalmaz.
  - Aynı dosyada önce gelen yeni kayıt, sonrakinin üst kaydı olabilir.
  - Başlık alan adı ya da Türkçe etiket olabilir; ayraç virgül ya da noktalı virgül; en çok 2000 satır.
- **Yetki:**
  - Okuma CI okuma iznine bağlıdır.
  - Yazma `reference/write` iznidir; Konfigürasyon yöneticisine verilir.
  - Arayüz yeteneği `reference`; yönetim panelinde kart vardır.
  - Teslim denetiminin "Referans verisi" sorusu bu sayfayı açar.
- **Kişi (`sys_user`) bu sayfada yok.** Kişiler ServiceNow ya da Entra eşitlemesinden gelir; eşitlemede henüz olmayan
  kişiyi Yetki yöneticisi Kullanıcılar ve Roller → **Kişi ekle** ile kaydeder (U8.3; kişi yetkiyle birlikte yönetilir).
  Kalıcı kaynak kurum dizinidir: Entra ID ya da LDAP (F1-42). Hangi dizinin kaynak olacağı kurumun kararıdır.

## Sonuçlar

- Konfigürasyon yöneticisi teslimden sonra sınıf, alan, seçim değeri, kural ve referans verisinin tamamını panelden
  yönetir. Kişi kaydı Kullanıcılar ve Roller'de, yetkiyle birlikte yönetilir.
- Kaynaklar kategori ve alt kategoriyi farklı yazsa da listeler ve raporlar tek değerde birleşir.
- Yalnız `modify_choice` işlemlerinden oluşan set geri alınabilir (K1.4 deseni): tersi yayında saklanır, Şema → set →
  **Geri al** taslak açar, geri alma yine dört gözdür. Değer eklemenin tersi yoktur (değer silinmez).
- Liste dışı değer reddedilmez, olduğu gibi saklanır (ServiceNow da saklar). Kaybolmaz; ekranda sayılır ve eşlenmeyi
  bekler.

## Bilinen sınırlar

- Kişi ve grup üyeliği kurum dizininden gelir (F1-42, ADR-0101; dizin bağlanana kadar ServiceNow'dan).
- "ServiceNow'da da var" işaretinde Evren satırına bağlı CI'ların taşınması elle yapılır (toplu güncelleme). Otomatik
  taşıma bilinçli olarak yok.
- Eşleme kaldırılınca liste değerine çevrilmiş CI'lar kendiliğinden eski yazıma dönmez. Kaynak kaydı değişip yeniden
  uzlaştırılınca kaynağın yazımı yeniden görünür.
- Seçim değeri tamamen silinemez, yalnız kullanımdan kaldırılır. Kod değiştirmek için yeni değer ekleyip eskisini
  eşlemek gerekir.
- Referans tablolarının denetim izi `ingest.reference_edit`'tedir. ServiceNow'dan gelen değişikliklerin geçmişi kaynak
  kaydındadır (`ingest.source_record`); iki geçmiş tek ekranda birleşmez.

## Ek: seçim listesi yönetiminin tamamlanması (M1.5, F1-48, 03.12.2026)

- **Değeri olmayan seçim listesi görünür.** Seçim listeli işaretlenip henüz değeri girilmemiş alan Değer listeleri'nde
  boş liste olarak, uyarıyla durur; ilk değer oradan eklenir. Önceden listeye hiç girmiyordu.
- **Kısayol:** Değer listeleri'nde "Seçim listeli alan ekle…" alan sihirbazını seçim listesi işaretli açar.
- **Serbest metin → seçim listesi.** Yalnız Evren'in kendi metin alanı (`u_`, JSONB) çevrilir (`modify_field`
  `choice: true`). ServiceNow alanının tipi değişmez (kural 6 ve ServiceNow uyumu). Bugünkü yazımlar sayılarıyla
  gösterilir; aynı yazılanlar tek değer olur ve eski yazımları o değere eşlenir (`add_choice` + `modify_choice`
  `aliases`, aynı sette). Boş bırakılan yazım silinmez, liste dışı kalır. Seçim listesi sonradan kaldırılamaz: liste dışı
  yazım zaten saklandığı için geri dönüşe gerek yoktur. Prova kaç CI'da kaç farklı yazım olduğunu söyler; dağıtımdan
  sonra eşlenen yazımlar yeniden uzlaştırmayla değere çevrilir (`rule_rollout.value_match`).
- **Alan sihirbazında yön gösterme.** Etiket yazılırken benzer adlı devralınan alanlar gösterilir ("aynı bilgiyse var
  olanı kullanın"). Tür bildiren adlarda ("… tipi", "tür", "kategori") alt sınıf ya da Kategori ve Alt kategori seçim
  listesi önerilir. Genel sözcükler ("tipi", "numarası") benzerlikte sayılmaz. Uyarı engel değildir; karar insanındır.
- **Sınır:** Benzerlik sözcük ve köke dayanır, anlamı bilmez. Eşanlamlı ama farklı yazılan alanları ("Bulunduğu yer"
  ile "Konum") yakalamaz.
