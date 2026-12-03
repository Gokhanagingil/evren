# ADR-0101: Kurum dizininin alımı (kişi, grup, üyelik)

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (M1.4, F1-42). Kural 13'ün uygulaması: kişi, grup ve üyeliğin yetkili kaynağı kurum dizinidir.
  Proje sahibinin girdisi: "Kişi ve grupların kaynağı Entra. Müşteri personeli Evren'e girecek ama o da Entra'dan
  gelecek."

## Bağlam

- Kişi ve grup bugün ServiceNow'dan geliyordu (ADR-0022). ServiceNow bu bilginin sahibi değildir; kurumda o da dizinden
  doldurulur. Evren'in tek doğru kaynak olması için kişi, grup ve üyelik sahibinden alınmalı.
- Entra oturumu yalnız giriş yapan kişinin kimliğini taşır. Hiç giriş yapmamış sahip, grup üyeliği, işten ayrılan
  kişinin kapanan hesabı ve müşteri personelinin şirketi Evren'de görünmüyordu.
- CI'lar, görevler ve replika kişiye ve gruba **ServiceNow sys_id'si** ile bağlı. Dizinden gelen kayıt bu bağları
  koparmamalı.
- Ad tek başına kimlik değildir (kural 7). "Ağ Ekibi" adlı bir Entra grubu ile aynı adlı ServiceNow grubu aynı grup
  olmayabilir.

## Karar

### 1. Ürün değil rol: Dizin

`metadata/data_sources.yaml`'a **Directory** rolü (türü `directory`) eklenir. Bugünkü kaynak **EntraID**'dir
(Microsoft Graph v1.0, salt okunur). CI özniteliği yazmaz. Başka bir dizin ürünü aynı role yeni veri kaynağı olarak
girer: önce gölge, sonra etkin (ADR-0009). Gölgedeki dizin kaydı tutulur, yazılmaz.

### 2. Ne alınır (kişisel veri en az)

- **Kişi:** nesne kimliği, kullanıcı adı (UPN), ad, e-posta, hesap etkinliği, şirket adı.
- **Grup:** yalnız güvenlik grupları; dağıtım listeleri alınmaz.
- **Üyelik:** güvenlik grubunun kişi üyeleri.

Telefon, adres, unvan ve yönetici alınmaz. Dizin her çalışmada tam liste verir; delta yok.

Graph uygulama izinleri en dar olanlardır:

- `User.Read.All`: hesap etkinliği ve şirket adı temel profilde yok.
- `GroupMember.Read.All`: grupları ve üye kimliklerini okur. Microsoft'a göre üye listesinin en dar uygulama izni budur;
  ek izin yoksa yalnız kimlik döner, Evren de yalnız kimliği ister ([Graph izinleri](https://learn.microsoft.com/en-us/graph/permissions-overview)).

İstemci sırrı dosyadan okunur ve yalnız bağlayıcı çalıştırıcısındadır. Sonraki sayfa bağlantısı yalnız Graph'ın kendi
adresindeyse izlenir.

### 3. Bağlama: önce kimlik, sonra kullanıcı adı; grupta yalnız kimlik

**Kişi**

- Arama sırası:
  1. `entra_oid` ile.
  2. Yoksa kullanıcı adıyla, büyük/küçük harf duyarsız. Kullanıcı adı kişinin oturum kimliğidir; görünen ad değildir.
- Bulunan satır ServiceNow'dan ya da Evren'den gelmişse **devralınır**: sys_id korunur, kaynağı `entra` olur. CI'lar,
  görevler ve replika aynı kişiyi gösterir.
- Kullanıcı adı başka bir dizin kimliğine bağlıysa kayıt yazılmaz (`reference_conflict`). Kullanıcılar ekranında
  incelenir.
- Bulunamazsa dizin kimliğinden türetilen kararlı sys_id ile yeni satır açılır.

**Grup**

- Yalnız `entra_group_id` ile eşlenir. Bu kimlik Kullanıcılar ekranında bağlanır (ADR-0034).
- Eşleşmeyen grup yeni satırdır.
- Aynı ad anahtarını taşıyan ServiceNow grubu "Olası mükerrerler"de görünür. Önerilen kanonik kayıt dizin satırıdır.
  İnsan eşler, başkası onaylar (ADR-0099).
- Eşleme uygulanınca CI'ların grup alanı kanonik dizin grubuna çözülür.

**Üyelik**

- Dizin grubu ve kişisiyle çözülür. İkisinden biri henüz yazılmadıysa bekletilir; çalışma kapanışında yeniden denenir.
- Aynı üyeliğin ServiceNow satırı devralınır.
- Evren'de verilmiş üyelik korunur. Uzlaştırıcı Evren üyeliğini değiştiremez, kaldıramaz ve Evren üyeliği yazamaz;
  bunu tetikleyici zorlar. Böylece alım kendine yetki üretemez.

### 4. Yetkili kaynak korunur

- Kaynağı `entra` olan satırı ServiceNow alımı ezmez. ServiceNow'un görülmeyen satırı pasifleştirmesi de yalnız
  `servicenow` satırına dokunur.
- Dizin kişisi Evren'de düzenlenmez: kimlik, ad, e-posta ve durum dizinde değişir (API `409 dizin_kaydi`). Rolleri
  Evren'de yönetilir; Evren'in kendi verisi budur.
- Dizinde kapanan hesap pasif gelir. Tam listede görülmeyen dizin kişisi ve grubu pasifleşir, üyeliği kalkar. Bunlar
  yalnız tam çalışmada ve devre kesici OK iken yapılır (kural 4). Geri gelen kayıt yeniden etkinleşir.

### 5. Kişinin şirketi (müşteri personeli)

`ref.sys_user.company` sütunu eklenir. ServiceNow'da da kişinin şirketi `sys_user.company` alanıdır ve `core_company`'ye
başvurur ([ServiceNow topluluğu](https://www.servicenow.com/community/sysadmin-forum/normalizing-company-name-on-user-table/m-p/3277009),
[kişi ve şirket bağı](https://www.servicenow.com/community/developer-forum/how-to-populate-company-for-imported-user/td-p/2788549/page/2)).

- Dizinde şirket adı metin olarak gelir (`companyName`). Uzlaştırıcı onu tek ad anahtarıyla kanonik şirket kaydına
  çözer.
- Çözülemezse alan boş kalır. Kayıt sonraki çalışmada yeniden denenir; şirket kaydı ServiceNow'dan gelince dolar.
- ServiceNow alımı da kişinin şirketini getirir (dizin bağlanana kadar).
- Kullanıcılar ekranında kişinin şirketi ve "müşteri" işareti görünür. Bu, müşteri ayrımının (T1) girdisidir.

### 6. Replikanın karşılığı

Replika ServiceNow'a CI gönderirken kişi ve grup alanına ServiceNow sys_id'si koymalıdır.
`ref.sn_counterpart(tablo, sys_id)` işlevi karşılığı bulur:

- **Kişi:** dizinde doğduysa, ServiceNow'dan aynı kullanıcı adıyla gelen tek kayıt.
- **Eşlenmiş tablolar** (grup, konum, departman, maliyet merkezi, şirket): kanonik kayıt ServiceNow'da yoksa,
  ServiceNow'da karşılığı olan takma ad satırı.

İşlev salt okunurdur ve yalnız replikaya açıktır. Karşılık yoksa alan gönderilmez ve CI'ın atlanan alanlarında görünür.

## Değerlendirilen seçenekler

1. **Dizini oturumdan doldurmak (yalnız giriş yapanlar).** Giriş yapmamış sahip, üyelik ve kapanan hesap görünmez.
   Reddedildi.
2. **Grubu adla otomatik eşlemek.** "Ağ Ekibi" iki ayrı grubu adlandırabilir (kural 7). Reddedildi; Evren önerir,
   insan eşler.
3. **Dizin satırına yeni sys_id verip ServiceNow satırını bırakmak.** CI ve görev bağları ServiceNow sys_id'sindedir;
   kişi ikiye bölünürdü. Reddedildi; devralma sys_id'yi korur.
4. **ServiceNow'dan gelen kişinin sys_id'sini sonradan dizin satırına taşımak.** Birincil anahtar değişir, üyelik ve CI
   başvuruları kopar. Reddedildi; karşılık replika anında bulunur.

## Sonuçlar

- Kişi, grup ve üyelik sahibinden gelir. ServiceNow kişi ve grup kaynağı olmaktan çıkar; replika olarak kalır.
- İşten ayrılan kişinin hesabı bir sonraki çalışmada Evren'de de pasiftir.
- Yerel giriş ve geliştirme kipinde dizin üyeliği rol verir: dizin grubuna bağlanmış rol, dizinden gelen üyeye geçer.
  Entra kipinde rol oturumdaki grup bilgisinden gelir.
- Müşteri personeli şirketiyle tanınır.

## Bilinen sınırlar

- Dizinde doğan kişi ServiceNow'a sonradan gelirse ServiceNow alımı onu yazamaz (`reference_conflict`). Replika
  karşılığı kullanıcı adından bulur. Bu, ServiceNow'da `user_name` ile Entra UPN'inin aynı olmasına dayanır; kurumda
  doğrulanacak (açık soru).
- Bu kişiye ServiceNow'dan gelen üyelik, kişi Evren'de başka sys_id ile durduğu için bekler ve yazılmaz. Rol veren
  üyelik zaten dizindendir; ServiceNow üyeliği yalnız iş yönlendirmesi içindi.
- Kişinin departmanı dizinden alınmaz: departmanın yetkili kaynağı kurumun sistemidir. Devralınan kişinin ServiceNow'dan
  gelen departmanı kalır, sonra güncellenmez. Departman kaynağı bağlanınca ele alınacak.
- Grup sahipleri (Entra "owners") alınmaz; grubun yöneticisi ServiceNow'dan geldiği gibi kalır.
- Hangi grupların alınacağı (tümü ya da önekle süzülmüş) kurumda belirlenecek. Bugün bütün güvenlik grupları alınır.
- Sentetik dizin ve simülatörle sınandı; canlı Entra kabulü değildir.
