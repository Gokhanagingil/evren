# ADR-0111: Çelişen kimlik bağının askıya alınması ve kuyruk birleştirmesinde seri/UUID engeli (Q2)

- Durum: Kabul edildi
- Tarih: 05.12.2026
- Karar verenler: Proje sahibi (Q1 raporundaki iki öneriye "Evet, önerdiğin yolla devam et") ve mimari

## Bağlam

Q1 uçtan uca gözden geçirmesinde iki mantık açığı bulundu:

1. **Bağlı kaydın çelişkisi.** Bir kaynak kaydı bir CI'a bağlandıktan sonra o CI ile çelişen bir değerle gelirse
   (seri, UUID, FQDN, işletim sistemi, sınıf anahtarı) kimlik motoru kaydı incelemeye düşürüyordu. Ama bağ etkin
   kaldığı için kaydın yeni değerleri CI'a yazılmaya devam ediyordu. Örneğin yanlış bir eşleme dosyası bir sunucunun
   serisini başka bir sunucununkiyle değiştirirse, golden record kuyrukta karar beklenirken bozuluyordu.
2. **Kuyrukta "birleştir" kararı.** Analist, seri ya da UUID'si hedef CI'ın öteki kaynaklarıyla açıkça çelişen bir
   kaydı birleştirebiliyordu. Kural 7 ("ad tek başına kimlik değildir") otomatik eşleştirmede uygulanıyordu, insan
   kararında uygulanmıyordu. Mükerrer CI giderme (ADR-0094) aynı engeli zaten koyuyordu.

## Kapsam süzgeci (ADR-0095)

Her iki karar da tekil ve güvenilir CMDB'nin özüdür ve uzlaştırıcının işidir. Yeni ekran eklenmedi: CI panelinde tek
cümlelik bir uyarı ve kuyrukta var olan "Neden kuyrukta?" gerekçesi yeterlidir.

## Karar

### 1. Bağ askıya alınır, CI'ın son doğru hâli korunur (dondurma)

Bağlı kayıt bağlı CI'ıyla çelişince (çözümleyici sonucu REVIEW) uzlaştırıcı tek işlemde şunları yapar:

- Bağı etkisizleştirir ve askıya alır: `identity_link.active = false`, `suspended = true`, `ended_at`, `end_reason`
  ("askıya alındı: seri numarası çelişkisi").
- CI'ı `suspension` nedeniyle yeniden uzlaştırır. Askıdaki kaynağın değerleri **bırakılmaz**: CI'ın bugünkü değerleri
  ve o kaynağın bildirdiği ilişkiler olduğu gibi kalır. Kaynağın yeni değerleri ve ilişkileri akmaz; keşif tarihi de
  ilerlemez.
- Kaydı eşleştirme kuyruğuna koyar. Gerekçe "Bağ askıya alındı: …" ile başlar ve ne yapılacağını söyler.
- Kapanışta görülmeyen ilişkileri silen adım askıdaki kaydın ilişkilerine dokunmaz.

Kaynak düzelir ve kayıt yeniden kimlik kuralına uyarsa aynı CI'a yeniden bağlanır, askı işareti kalkar ve kuyruk kaydı
kapanır. Analist aynı CI'la birleştirirse, yeni CI açarsa ya da başka bir CI'a bağlarsa da işaret kalkar.

Veritabanı askıdaki bağın etkin olamayacağını ve kayıt başına en çok bir askıdaki bağ olacağını zorlar
(`0113_link_suspension.sql`). Askı, değişim geçmişinde kendi nedeniyle görünür ("Bağ askıya alındı").

### 2. Kuyruk birleştirmesinde seri/UUID engeli

Kayıttaki seri ve UUID'ler (kimlik motorunun normalleştirmesiyle) hedef CI'a etkin bağlı **öteki** kaynak kayıtlarının
seri ve UUID'leriyle karşılaştırılır. İki taraf da doluysa ve ortak değer yoksa birleştirme engellenir
(`dedup.link_blockers`):

- Tekli karar: API 422 `serial_celiski` / `uuid_celiski` döner; ileti hangi kaynağın hangi değeri bildirdiğini söyler.
- Toplu karar: kayıt gerekçesiyle atlanır.
- Uzlaştırıcı: karar uygulanırken aynı denetim yeniden yapılır. Arada öteki kaynak değiştiyse karar uygulanmaz ve
  gerekçesi kayda yazılır.

Hedef CI'ı bildiren başka kaynak yoksa birleştirme serbesttir. Örneğin anakart değişiminde askıdaki tek kaynak aynı
CI'a yeniden bağlanabilir.

## Değerlendirilen seçenekler

- **Değerleri bırakmak (askıdaki kaynak sanki hiç yokmuş gibi yeniden uzlaştırmak).** İlk tasarım buydu; reddedildi.
  CI'ın tek kaynağı askıya alınırsa adı ve öteki değerleri boşalır. ServiceNow replikasına da boş değer gider.
  Dondurmak daha güvenlidir: yanlış değer yazılmaz, doğru değer silinmez.
- **Askıyı çalışma sonunda, devre kesici `OK` ise uygulamak.** Reddedildi. Askı yıkıcı değildir: hiçbir değer, ilişki
  ya da CI silinmez. Beklemek ise çalışma boyunca yanlış değerin yazılmasına izin verir. Hatalı bir çalışma birçok bağı
  askıya alabilir; eşleme düzeltilince kayıtlar kendiliğinden geri bağlanır.
- **Birleştirmede yalnız uyarmak.** Reddedildi. Kural 7 insan kararında da geçerli olmalıdır. Gerçek donanım
  değişiminde öteki kaynak yeni değeri bildirince birleştirme yeniden denenebilir.

## Sonuçlar ve bilinen sınırlar

- Askıdaki kaynak CI'ı "görmüş" sayılmaz. CI'ı yalnız o kaynak görüyorsa karar uzun süre verilmezse eskime kuralı CI'ı
  emekliye ayırma adayı yapabilir. Kuyruk kaydı bu yüzden yüksek önceliklidir (2).
- Askıdaki kaydın bağımlı CI'ları (yazılım, dosya sistemi) eski CI'da kalır; karar verilince her zamanki yoldan taşınır.
- Uygulama anında engellenen karar kuyrukta `apply_error` ile kalır. Analist yeni karar vermelidir.
- FQDN, işletim sistemi ve ad numarası çelişkileri bağı askıya alır, ama birleştirmeyi engellemez. Bunlar meşru olarak
  değişebilir; kararı analist verir.
- Askı devre kesiciye bağlı değildir: yıkıcı olmayan bir işlemdir.
- CI panelindeki uyarı müşteri personeline gösterilmez (yalnız iç kullanıcılar).
