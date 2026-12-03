# Ana veriler: referans verileri ve seçim listeleri

CI'lar iki tür sabit değere başvurur: **referans kayıtları** (destek grubu, konum, departman, maliyet merkezi, şirket) ve **seçim listeleri** (kategori, alt kategori, kullanım amacı gibi açılır listeler).

Hepsi tek yerdedir: [CMDB → Ana veriler](#/ana-veriler). **Özet** sekmesi her türün yetkili kaynağını ve bakımının nasıl yapıldığını söyler; işletim sistemi kataloğu da buradadır ([İşletim sistemleri](kilavuz:isletim-sistemleri)).

## Referans verileri

Ana veriler'de tablonun sekmesini seçin (Konumlar, Destek grupları…), adla arayın, kaynağa göre süzün. Bir satıra tıklayın: alanlar, kaç CI'ın bu kayda bağlı olduğu ve gerekçeli geçmiş.

**Ana veri Evren'de girilmez.** Her kaydın bir yetkili kaynağı vardır; değişiklik orada yapılır, alımla gelir:

| Kayıt | Yetkili kaynak |
| --- | --- |
| Destek grubu, kişi, grup üyeliği | Kurum dizini (Entra ID); dizin bağlanana kadar ServiceNow'dan |
| Şirket | ServiceNow; ileride CRM |
| Departman, maliyet merkezi | Kurumun yetkili sistemi; bugün ServiceNow'dan |
| **Konum** | **Evren** |

Bu sekmelerde **salt okunur** notu görünür. Kural değişmeden önce Evren'de girilmiş grup ve maliyet merkezi satırları **Eski Evren kaydı** olarak işaretlidir. Bağlı CI'ları kaynaktan gelen kayda taşıyın, sonra **Pasifleştir…** ile bırakın.

### Konum: Evren'de girilir, başka biri onaylar

- **Yeni konum…** ya da satırda **Düzenle…**: üst konum adla yazılır, gerekçe zorunludur. **Onaya gönder** isteği açar; kayıt henüz değişmez.
- İstek sayfanın üstündeki **Onay bekleyen istekler** listesine düşer. İsteği açan karar veremez; başka bir Konfigürasyon yöneticisi neyin neye değiştiğini görür ve **Onayla** ya da gerekçesiyle **Onaylama…** der. Onaylanan istek birkaç saniye içinde yazılır.
- ServiceNow'dan gelmiş bir konumu düzenleyebilirsiniz. Onaylanınca konum Evren'e **devralınır**: ServiceNow alımı artık onu ezmez.
- **CSV ile yükle…** çok sayıda konumu tek dosyayla onaya gönderir. **Önizle** hiçbir şey yazmaz: yeni, güncellenecek (devralınacak), tekrar ve hatalı satırları gösterir.
- Aynı adla ikinci konum açılmaz; onay bekleyen istekteki ad da sayılır. Bir konumda karar bekleyen istek varken ikincisi açılmaz.
- Konum silinmez ve pasifleşmez (ServiceNow'da da etkinlik alanı yok).
- Evren'de açılan konum bugün ServiceNow replikasına gitmez; o CI'ın ServiceNow kaydında konum boş kalır. ServiceNow karşılığıyla eşleme sonraki adımdadır.

**Şirketler** sekmesinde **Müşteri** ve **Üst şirket** sütunları ServiceNow'dan gelir. Müşteri ayrımı bunlara dayanır; değişiklik ServiceNow'da yapılır. **Destek grupları**nda bir gruba tıklayınca **Üyeler** listelenir. Üyeliğin kaynağı da görünür: ServiceNow üyeliği iş yönlendirmesi içindir, rol vermez.

### Olası mükerrerler: aynı kaydın farklı yazımları

"Arçelik A.Ş." ile "ARCELIK", "Ağ Ekibi" ile "AG EKIBI", "İstanbul / DC1" ile "Istanbul-DC1" Evren için aynı addır: büyük/küçük harf, Türkçe harfler, ayraçlar ve şirketlerde A.Ş., Ltd. Şti., Inc. gibi ekler fark yaratmaz. Aynı adla ikinci konum açılmaz.

Kaynaktan (ServiceNow) aynı kaydın iki yazımı gelirse sekmede **Olası mükerrerler** bölümü açılır:

- Her grupta satırların kaynağı ve kaç CI'ın kullandığı görünür. **Eşle…** kanonik kaydı seçtirir. Evren önerir: konumda Evren kaydını, destek grubunda dizin (Entra) grubunu, öteki tablolarda en çok kullanılan kaynak kaydını.
- Öteki satırlar kanonik kayda **takma ad** olarak eşlenir. Kaynakta hiçbir şey değişmez. CI'lar kanonik kayda çözülür; birkaç dakika içinde yansır. Eşlemeyi başka bir Konfigürasyon yöneticisi onaylar.
- Takma ad satırı listede **Takma ad → …** işaretiyle görünür. Yanlışsa satırda **Eşlemeyi kaldır…** ile geri alınır.
- **Kaynak sahibi için CSV indir** mükerrerleri listeler. Kaynakta düzeltmek kaynak sahibinin işidir.

Aynı ad aynı kayıt demek değildir. İki farklı kurumun "Ankara DC"si olabilir; karar sizindir.

Kişiler bu sayfada değildir. Üretimde (Entra girişi) kişi kurum dizininden gelir; [Kullanıcılar ve Roller](#/kullanicilar) yalnız rol verir. Test sunucusunda (yerel giriş) dizin bağlanana kadar Yetki yöneticisi **Kişi ekle** ile kişi açar.

## Seçim listeleri

[Ana veriler → Seçim listeleri](#/ana-veriler/secim-listeleri) sekmesinde her listenin yanında:

- **Değer ekle…**: kod, Türkçe etiket ve sıra. Alt kategori gibi bağımlı listede üst değer (kategori) de seçilir.
- **Düzenle**: etiketi ve sırayı değiştirin ya da değeri **kullanımdan kaldırın**. Kod değişmez; kaldırılan değer kayıtlarda kalır ama yeni seçimde sunulmaz.
- **Liste dışı değerler…**: kaynakların listede olmayan yazımları (ör. "Sunucu") ve kaç CI'da geçtikleri. Bir liste değerine eşleyin; dağıtımdan sonra o CI'lar yeniden uzlaştırılır ve değer listedekine çevrilir.

Her biri değişiklik seti olur: **Etkiyi gör** kaç CI'ın etkileneceğini söyler, başka biri onaylar.

Sekmenin başında iki düğme vardır:

- **Seçim listeli alan ekle…**: alan sihirbazını seçim listesi işaretli açar. Etiketi yazarken benzer adlı bir alan zaten varsa gösterilir; aynı bilgiyse yeni alan açmayın. "… tipi" gibi bir tür anlatıyorsanız alt sınıf ya da Kategori ve Alt kategori önerilir.
- **Metin alanını seçim listesine çevir…**: Evren'in kendi serbest metin alanı (adı `u_` ile başlar) açılır listeye çevrilir. Bugünkü yazımlar sayılarıyla listelenir. Aynı değeri yazdığınız yazımlar ("Lobi", "lobi") tek değer olur; boş bıraktığınız yazım silinmez, liste dışı kalır. ServiceNow'dan gelen alanlar çevrilmez; çevirme geri alınmaz.

Değeri henüz olmayan seçim listesi de sekmede görünür ve "henüz değeri yok" uyarısı taşır; ilk değeri **Değer ekle…** ile girin.

## Teknik ayrıntı

- [Ana veri yetkisi ve konumda dört göz (karar kaydı)](belge:adr/0098-ana-veri-yetkisi-ve-konumda-dort-goz)
- [Tek ad anahtarı ve kanonik eşleme (karar kaydı)](belge:adr/0099-ana-veride-tek-ad-anahtari-ve-kanonik-esleme)
- [Şirket modeli ve grup üyeliği (karar kaydı)](belge:adr/0100-sirket-modeli-ve-grup-uyeligi-gorunumu)
- [Kurum dizininin alımı (karar kaydı)](belge:adr/0101-kurum-dizininin-alimi)
- [Seçim listeleri ve referans verisi (karar kaydı)](belge:adr/0090-secim-listeleri-ve-referans-verisi)
- [ServiceNow referans verileri (karar kaydı)](belge:adr/0022-servicenow-referans-verileri)
