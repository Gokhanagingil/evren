# ADR-0087: Uygulama sahibinin dönemsel gözden geçirmesi ve teyit kanıtı

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.6; plan F1-37)

## Bağlam

Proje sahibinin isteği: "Uygulama sahiplerinin periyodik aralıklarla kendi uygulamalarını review etmelerini, CI
ilişkilerini, uygulama ile ilgili teknik detayları (versiyon, tür vb) düzenleyebilmeleri ve bu gözden geçirme işlemini
yaptığının kanıtını tutabilmeli ve bu kanıtları GRC uygulamasına gönderebilmeliyim. Bu gözden geçirme işlemi GRC
kontrollerinden biri. Herhangi bir değişiklik gerekmiyorsa bile uygulama sahibi, 'X, Y, Z konularını kontrol ettim ve
uygulamamdaki bilgilerin güncelliğini teyit ediyorum' gibi bir check box'ı tiklesin ya da bir pop-up ile bu işlemi
yaptığını teyit etsin."

Evren'de parçaların çoğu vardı:

- dönemsel kampanya (kapsam, sıklık, son tarih; ADR-0036);
- sahiplik onayı (ADR-0027);
- elle düzenleme ve ilişki (`Manual` kaynak kaydı → uzlaştırıcı);
- kampanya sonucunun GRC Platformu'na kontrol sonucu ve kanıt dosyası olarak gitmesi (ADR-0061).

Eksik olan üç şeydi:

1. Görev tek tıkla "doğrulandı" diye kapanıyordu. Neyin kontrol edildiği, kaydın o an nasıl olduğu ve kimin beyan ettiği
   saklanmıyordu. Bir denetçi "bu teyit neye dayanıyor?" diye sorsa yanıt yoktu.
2. Uygulama sahibi düzeltmeyi CI sayfasında, teyidi görevde yapıyordu. İki ayrı yer, gözden geçirmeyi bölüyordu.
3. GRC kanıt dosyasında yalnız sayılar vardı (açık, kapalı, süresi geçen). Tek tek teyitler yoktu.

## Karar

1. **Kontrol listesi kampanyanın bir özelliğidir** (`gov.campaign.checklist`, göç 0085): en çok 15 madde, her biri 5–300
   karakter, tekrarsız. Kural ürüne ya da sınıfa yazılmaz; her kampanya kendi maddelerini taşır. Panelde
   "Uygulama sahibi gözden geçirmesi" şablonu hazır gelir:
   - kapsam iş uygulaması (`cmdb_ci_business_app`);
   - üç ayda bir, 21 gün süre;
   - beş madde: sahip ve destek grubu, ilişkiler, sürüm ve tür, kritiklik ve iş hizmetleri, kullanılmayan bileşen.

   Maddeler değiştirilebilir. Liste boşsa kampanya eskisi gibi çalışır.
2. **Kontrol listeli görev yalnız gözden geçirme ekranından teyit edilir.** Görevin "Doğrulandı" ve "Düzeltildi" kapanışı,
   tek görev kapatma ucu (409 `gozden_gecirme_gerekli`) ve toplu kapatma bu görevlerde kapalıdır; toplu kapatma
   gerekçesiyle atlar. "Geçerli değil" ve "reddet" açık kalır (görev yanlış kişiye düştüyse beyan istenmez).
3. **Tek ekran** (`#/gozden-gecir/<görev>`):
   - kaydın bilgileri (değer ve kaynağı) ve "Bilgileri düzelt…" (elle düzenleme penceresi);
   - ilişkiler, "İlişki ekle…" ve elle ilişkiyi kaldırma (ilişki kuralları geçerli);
   - bu gözden geçirmede istenen değişiklikler ve durumları;
   - kontrol listesi, beyan kutusu ve isteğe bağlı not.

   "Teyit et" bütün maddeler ve beyan işaretlenince açılır. Onay penceresi ne kaydedileceğini söyler (ad, an, madde
   sayısı, kaydın özeti, değişiklikler, GRC'ye gideceği). Düzeltmeler uzlaştırıcıdan geçer (kural 1); bu ekran golden
   record'a yazmaz.
4. **Teyit değiştirilemez bir kanıttır** (`gov.task_review`, görev başına bir satır). Tetikleyici güncellemeyi ve silmeyi
   reddeder; API rolüne yalnız ekleme izni verilir. Satırda şunlar tutulur:
   - kişi (oturum kimliği ve `sys_user`) ve an;
   - her maddenin metni ve işareti, beyanın tam metni, not;
   - teyit anındaki kaydın **anlık görüntüsü** (kişinin görebildiği sözlük alanları ve ilişkiler) ve onun **SHA-256
     özeti**;
   - görev açıldıktan sonra istenen değişiklikler (alan düzenlemeleri ve ilişki ekleme/kaldırma, durumlarıyla).

   Anlık görüntü kararlı JSON'dan (anahtarlar sıralı, boşluksuz) özetlenir; aynı kayıt her yerde aynı özeti verir.
5. **Sonuç kendiliğinden çıkar:** değişiklik istendiyse "düzeltildi" (`corrected`), istenmediyse "doğrulandı"
   (`confirmed`). Kullanıcı seçmez; kanıt neye dayandığını taşır.
6. **Beyan kişiseldir.** Teyidi yalnız görevin sorumlusu verir: atanan kişi ya da atanan grubun üyesi. Konfigürasyon
   yöneticisi ve Denetçi ekranı görür ama teyit edemez (403 `kisisel_beyan`). Yönetici başkası adına beyan veremez.
7. **Sahiplik onayı yenilenir.** Teyit eden kişi CI'ın sahibiyse ve CI sahiplik onayı kapsamındaysa aynı işlemde onay
   isteği yazılır (uzlaştırıcı uygular; ADR-0027). Ayrı bir "sahipliği onayla" adımı gerekmez.
8. **GRC'ye kanıt:** kampanya sonucu (ADR-0061) kontrol listeli kampanyada teyit sayısını ve her teyidin kanıt özünü
   taşır. Kanıt dosyasına şunlar girer:
   - kişi, an ve sonuç;
   - işaretli madde sayısı (ör. "5/5");
   - değişiklik sayısı ve anlık görüntü özeti.

   Alan değerleri GRC'ye gitmez. Özet, denetçinin Evren'deki kanıtla karşılaştırmasına yeter. Kontrol sonucu bugünkü
   kampanya mantığıyla verilir (ADR-0061): çalışma son tarihine kadar beklenir, sonra doğrulanmayan her CI istisnadır ve
   istisna varsa kontrol başarısızdır.
9. **Denetim izi:** her teyit `task_review` güvenlik olayı olarak yazılır (kim, hangi görev, sonuç, özet).

## Sonuçlar

- Uygulama sahibi tek ekranda bakar, düzeltir ve teyit eder. Değişiklik gerekmiyorsa yalnız maddeleri işaretleyip beyanı
  onaylar.
- Denetçi bir teyidin neye dayandığını görür: kim, ne zaman, hangi maddeler, kaydın o anki hâli (özetle doğrulanır) ve
  hangi düzeltmeler. GRC Platformu'nda kontrol kanıtı tek tek teyitleri listeler.
- Bilinen sınırlar:
  - Anlık görüntü teyit anındaki golden record'dur. Uzlaştırıcının henüz uygulamadığı düzeltme görüntüde yoktur;
    değişiklik listesinde "uygulanmayı bekliyor" diye durur.
  - Grubun her üyesi grubun görevini teyit edebilir. Kurum yalnız sahibin teyit etmesini istiyorsa görevi kişiye atamalıdır
    (sorumlu seçimi zaten önce sahibi seçer; ADR-0035).
  - GRC'ye kanıtın özü gider, alanların kendisi gitmez. GRC tarafında kontrolün bu kampanyaya bağlanması kurumun ayarıdır
    (U10).
  - Kontrol listesi kampanya başınadır. Sınıfa göre farklı maddeler için ayrı kampanya açılır.
- Sınama: çekirdek (madde doğrulama, beyan, yanıtlar, kararlı özet), PostgreSQL (yetki: kanıt tablosu yalnız eklenir,
  tetikleyici güncellemeyi ve silmeyi reddeder), API (şablon, eksik madde, beyansız teyit, kişisel beyan, kapanışın
  engellenmesi, toplu kapatmada atlama, sahiplik onayı, düzeltildi sonucu, kampanya kontrolü ve GRC anlık görüntüsü),
  tarayıcı (klavyeyle gözden geçirme ve teyit).
