# ADR-0091: Dış girdisiz CMDB kalanları — vCenter ağacı, emeklilik bildirimi, arşivden yeniden işleme, grup üyeliği, adaptör adresleri

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.9; plan F0-08, F0-11, F1-03, F1-06, F1-14). Kaynak alan adlarının kurum sürümünde
  doğrulanması canlı kabulde (U10).

## Bağlam

C1.8'in teslim denetimi ve DURUM'daki "bilinen eksikler" listesi, kurumdan girdi beklemeden kapatılabilecek beş boşluk
gösterdi:

1. **vCenter yalnız ESX ve sanal makine veriyordu.** Veri merkezi, küme ve datastore yoktu. "Bu küme düşerse ne olur?"
   ve "bu datastore'u kim kullanıyor?" soruları cevapsızdı.
2. **Emekliye ayırma adayını kimse bilmiyordu.** Eskime önerisi Eskime sayfasında bekliyordu; Veri sorumlusu sayfaya
   bakmazsa aday günlerce görülmüyordu, CI'ın sahibine hiç haber gitmiyordu.
3. **Ham yük arşivinden yeniden işleme yalnız komut satırındaydı** (`connector_run.py --from-archive`, ADR-0024).
   Eşleme düzeltildikten sonra kaynağa yeniden bağlanmadan işletmek için sunucuya girmek gerekiyordu.
4. **ServiceNow grup üyeliği alınmıyordu.** "Grubumun görevleri", bildirimler ve ABAC `$user.groups` koşulu yalnız elle
   girilen üyelikle çalışıyordu. Ayrıca ServiceNow'da silinen grup, kişi ya da maliyet merkezi Evren'de etkin
   kalıyordu (tam listede görülmeyen referans satırı pasifleşmiyordu).
5. **CI'ın ağı yalnız `ip_address` alanından bulunuyordu** (ADR-0086'nın bilinen sınırı). NNMi arayüzleri ağ adaptörü
   CI'ı oluyordu, ama IP adresleri alınmıyordu; çok adresli CI'ların öteki ağları görünmüyordu. Ad/IP çakışma denetimi
   (ADR-0064) bir sunucunun ikinci kartındaki adresi "boş" diyebiliyordu.

## Karar

### 1. vCenter veri merkezi, küme ve datastore (C1.9a)

- İstemci vCenter örneğini, veri merkezlerini, kümeleri ve datastore'ları da okur. Nesnenin veri merkezi klasör
  zincirinden, host'un kümesi üst nesnesinden bulunur; kümesiz host veri merkezine bağlanır. Kayıtlar ağaç sırasıyla
  gelir.
- Sınıflar ServiceNow'dakidir: `cmdb_ci_vcenter`, `cmdb_ci_vcenter_datacenter`, `cmdb_ci_vcenter_cluster`,
  `cmdb_ci_vcenter_datastore`. Küme ve datastore veri merkezi bağlamında moId ile tanınır (bağımlı kimlik; Evren tanımı,
  ServiceNow kuralı belgede görülmedi).
- İlişkiler ServiceNow deseniyle: veri merkezi `Contains` küme, datastore ve kümesiz ESX; ESX `Members::Member of` küme.
- **Evren uzantısı:** ServiceNow datastore bağını CI ilişkisi olarak değil `vcenter_datastore_hostmount` tablosunda
  tutar. Evren etki analizi için ESX ve sanal makineden datastore'a `Uses::Used by` yazar. Bu ilişki replikaya gitmez.
- Küme kapasite ve datastore kapasite/boş alan/tür alanları sözlükte `verify: true` ile durur (kanıt defterinde).

### 2. Emekliye ayırma adayı bildirimi (C1.9b)

- Görev çalışanı her turda eskime önerilerine bakar. Son bir günde aday olan CI varsa Veri sorumlusu rolüne **günde bir
  özet** gider ("N CI emekliye ayırma adayı oldu"; Eskime sayfasını açar).
- Adayın etkin sahibine **öneri başına bir kez** bilgi gider: kaynaklar CI'ı görmüyor; hâlâ kullanılıyorsa Veri
  sorumlusuna bildirsin.
- Bildirim hiçbir CI'ı değiştirmez; karar Veri sorumlusundadır (ADR-0028). Göç 0090 görev çalışanına yalnız önerinin
  aşamasını ve zamanını okuma izni verir; gözlemleri okuyamaz, öneriyi değiştiremez.

### 3. Ham yük arşivinden panelden yeniden işleme (C1.9c)

- Çalışma geçmişi arşivin içeriksiz özetini gösterir: kayıt sayısı, parça sayısı, arşiv tam mı.
- Bağlayıcı yöneticisi arşivli çalışmayı **kaynağa bağlanmadan, bugünkü eşlemeyle** yeniden işletir ("Arşivden yeniden
  işle…").
- İstek yalnız çalışma kimliğini taşır (`from_archive_run`). Dizini çalıştırıcı kendi arşivinde bulur: API dosya yolu
  vermez, arşivi okumaz (ADR-0024'ün sır sınırı korunur).
- Göç 0091: istek yalnız elle ve tam liste olabilir; içeriği sonradan değişmez (tetikleyici). Aynı kaynağın arşivli,
  tamamlanmış çalışması değilse 422 `arsiv_yok`.

### 4. ServiceNow grup üyeliği ve görülmeyen referans (C1.9d)

- ServiceNow bağlayıcısı `sys_user_grmember`'ı da çeker (`group`, `user`; sys_id). Uzlaştırıcı aynı sys_id ile yazar.
  Kaynak türü: topluluk ve üçüncü taraf belgeler (alan adları ve ikisinin de zorunlu olmadığı).
- **ServiceNow üyeliği Evren rolü vermez.** İş yönlendirmesi ve ABAC `$user.groups` içindir. Rol veren üyelik kimlik
  sağlayıcıdan (Entra; dizin eşitlemesi F1-42) ya da Evren'den gelir. Gerekçe: yerel girişte bir ServiceNow
  yöneticisinin, kişiyi bir gruba ekleyerek Evren'de yetki yükseltmesi engellenir. Rol çözümü
  (`deps.effective_roles`) ve Kullanıcılar ve Roller ekranı yalnız Evren/kimlik sağlayıcı üyeliğini sayar; ekran
  ServiceNow üyeliğini "iş yönlendirmesi için, rol vermez" diye gösterir.
- Grubu ya da kişisi henüz gelmemiş üyelik **bekletilir** ve çalışma kapanırken yeniden denenir (bağımlı CI'daki
  desen, ADR-0029).
- **Görülmeyen referans:** tam ve devre kesicisi OK çalışmada görülmeyen ServiceNow grubu, kişisi ve maliyet merkezi
  pasifleşir; üyeliği kalkar. O çalışmada hiç çekilmeyen tablo ile Evren ve Entra satırı dokunulmaz. Kayıt geri
  gelince aynı içerikle de yeniden yazılır.
- Göç 0092: üyelikte kaynak sütunu (göçten önceki üyelikler Evren üyeliği sayılır); uzlaştırıcı yalnız ServiceNow
  satırını değiştirir ya da kaldırır, tetikleyici Evren ve Entra satırını korur.

### 5. Ağ adaptörünün adresleri (C1.9e)

- NNMi istemcisi `IPAddressBeanService.getIPAddresses`'i de çağırır (aynı süzgeç ve sıralama güvencesi). Adaptör
  arayüzün birincil adresini (`ip_address`; önce IPv4, sonra küçük adres) ve maskesini (`netmask`; IPv4'te noktalı,
  IPv6'da önek uzunluğu) taşır. Döngü, bağlantı yerel ve geçersiz adres alınmaz; MAC'siz arayüzün (VLAN arayüzü)
  adresi adaptöre gitmez.
- Adaptörün adresi **kimlik anahtarı değildir** (bağımlı CI; küresel dizine girmez, ADR-0029).
- **CI'ın ağı adaptör adresleriyle de bulunur:** CI ayrıntısındaki ağ satırı önce VLAN üyeliğini, sonra CI'ın kendi
  adresinin ağını, sonra her adaptör adresinin en dar ağını yazar ("ağ adaptörü eth1 (10.20.40.7) bu alt ağda"). Aynı
  ağ bir kez yazılır; emekli adaptör sayılmaz.
- **Kural (`network_mismatch`) adaptör adreslerini sayar, ağ cihazınınkini saymaz.** Switch, router ve güvenlik
  duvarının arayüzleri birçok ağdadır; ağlar arasında yönlendirmek işleridir, bulgu olmaz. Sunucunun test ağındaki
  ikinci kartı ise bulgudur: üretim ile test arasında köprü.
- **Ad/IP çakışma denetimi** IP'yi adaptörlerde de arar; eşleşme adaptörün bağlı olduğu CI olarak döner.
- Alan adları: uç ve `ipValue` belgeden doğrulandı; `inInterfaceId` ve `prefixLength` doğrulanmadı (eşleme
  `verify: true`).

## Sonuçlar

- vCenter ağacı etki analizinde ve "ya şöyle olursa?" senaryosunda kullanılır: küme ve datastore artık CI.
- Emeklilik adayı kendiliğinden duyurulur; karar yine insanda.
- Eşleme düzeltmesinden sonra arşivden yeniden işleme panelden yapılır; kaynağa ek yük binmez.
- ServiceNow'daki grup üyeliği Evren'de iş yönlendirmesine yansır, ama yetki vermez. ServiceNow'da silinen referans
  Evren'de etkin kalmaz.
- Çok kartlı sunucunun bütün ağları görünür; ağ kuralı ve çakışma denetimi ikinci karttaki adresi kaçırmaz.

## Bilinen sınırlar

- vCenter sütun adları (küme ve datastore kapasitesi) ve NNMi IP adresi alanları kurum sürümünde doğrulanmadı (U10).
- Datastore ↔ host bağı ServiceNow replikasına gitmez (ServiceNow'da ayrı tablo; `vcenter_datastore_hostmount`
  replikası yok).
- Adaptörün yalnız birincil adresi saklanır; aynı arayüzdeki ikincil adresler adaptöre yazılmaz (`cmdb_ci_ip_address`
  CI'ı açılmaz). Ağ üyeliği bu yüzden ikincil adresleri saymaz.
- NNMi yalnız ağ cihazlarının arayüzlerini adaptör yapar (kapsam süzgeci). Sunucu adaptörleri IRE uyumlu alımla
  (ServiceNow Discovery deseni) ya da ileride bir keşif kaynağıyla gelir.
- Emeklilik bildirimi Veri sorumlusu rolüne ve sahibe gider; destek grubuna gitmez.
- ServiceNow üyeliğiyle rol vermenin kurumca istenmesi durumunda bu karar yeniden açılmalıdır; bugün rol veren üyelik
  için kurum dizini (F1-42) beklenir.

## Kaynaklar

- NNMi WS-I `IPAddressBean` (uç, `getIPAddresses`, `ipValue`): docs.microfocus.com "NNMi WS-I API" (24.3), Axonius
  NNMi bağdaştırıcı belgesi, NNMi 10.30 IPv4 Address Form yardımı, NNMi 10.30 Developer Toolkit (resmî ve üçüncü taraf
  belgeler).
- ServiceNow `sys_user_grmember` alanları: Steampipe ServiceNow eklentisi tablo belgesi, ServiceNow Community iki
  başlık (topluluk ve üçüncü taraf; resmî belge değil).
