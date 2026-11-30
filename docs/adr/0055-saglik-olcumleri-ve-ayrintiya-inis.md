# ADR-0055: Sağlığın kalan ölçümleri — mükerrer adayı, kopuk referans, sahiplik onayı ve onaysız değişiklik; ayrıntıya iniş

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.7; plan F1-09'un kalanı)

## Bağlam

CMDB Sağlığı (ADR-0037) dört boyutu ölçüyordu, ama iki boyut eksikti:

- **Doğruluk:** yalnızca eskime ve kurallardan oluşuyordu. Doğruluğun iki temel sorusu ölçülmüyordu: aynı şey iki kez mi kayıtlı (mükerrer)? Kaydın gösterdiği sahip, grup veya CI gerçekten var mı (kopuk başvuru)?
- **Uyum:** üretim sunucusunda yönetişim alanlarına bakıyordu. GRC Platformu'na giden kontrollerden ikisi panoda yoktu: sahiplik onayı (CMDB-06) ve onaysız yapılandırma değişikliği (CMDB-05).

Panodaki bir sayı, arkasındaki CI'lara inilemiyorsa iş üretmez. Sayı ile liste ayrı yazılırsa ikisi zamanla ayrışır.

## Karar

1. **Ortak ölçüm SQL'leri `evren_core.health`'te.** Görev çalışanı (ölçüm) ve API (`/api/v1/ci?scope=`, ayrıntı listesi) aynı üreteçleri kullanır; sayı ile liste aynı kuraldan gelir.
   - Alanlar sözlükten çözülür (`metadata_field_resolver`), değerler parametredir.
   - Tablo adları sabit listedendir (`reference.REFERENCE_TABLES`).
2. **Mükerrer adayı (doğruluk).** Emekli olmayan ve mükerrer işaretlenmemiş CI şu iki durumdan birindeyse adaydır:
   - aynı sınıf ailesinde **güçlü** kimlik anahtarını (seri, UUID, FQDN, MAC, kaynak kimliği) başka bir CI ile paylaşıyor;
   - açık eşleştirme kaydında birden çok adaydan biri.

   Ad, kısa ad ve IP tek başına kimlik değildir (kural 7); sayılmaz. Aile ayrımı, VM nesnesi ile misafir sunucunun aynı UUID'yi taşımasını mükerrer saymaz.

   Görünüm `ingest.duplicate_candidate`'tir (göç 0055). Görev çalışanı kimlik anahtarlarını okumaz; yalnızca CI kimliğini, nedeni ve anahtar türünü görür, anahtarın değerini görmez.
3. **Kopuk referans (doğruluk).** Sözlükteki her başvuru alanı denetlenir: değer dolu ama hedef tabloda yoksa başvuru kopuktur.
   - Hedef ya referans tablosudur (kişi, grup, konum, şirket, maliyet merkezi, model) ya da CI tablosudur (ağ bağdaştırıcısının bağlı olduğu CI, küme…).
   - `duplicate_of` yabancı anahtarla korunduğu için ölçülmez.
   - Ölçüm, kopuk başvurusu olmayan CI oranıdır. Ayrıntıda alan başına sayı verilir.
   - **Yanlış alarm yerine "ölçülmedi":** Hedef tablosu boş olan alan ölçülmez, çünkü referans verisi henüz gelmemiştir; ölçülmeyen alanlar listelenir. Referans verisini yazan kaynağın son **biten** çalışması sağlıklı değilse (yarıda kaldı veya devre kesicide kaldı) ölçüm sonuçsuzdur, puana katılmaz ve nedeni yazar. Süren çalışma kararı değiştirmez; önizlemede süren bir çalışmanın ölçümü gereksiz yere düşürdüğü görüldü.
4. **Sahiplik onayı geçerliliği (uyum).** Onay politikası kapsamındaki CI'lardan onayı geçerli olanların oranı ölçülür: süresi içinde ve bugünkü sorumlusunca onaylanmış. Kural `attestation.AttestationPolicy.state` ile aynıdır.
5. **Onaysız yapılandırma değişikliği (uyum).** Açık veya incelenen yetkisiz değişiklik anomalisi olmayan CI oranı ölçülür. Böylece GRC kontrolleri (CMDB-01…06) panoda da ölçülür.
6. **Ayrıntıya iniş.** Her ölçüm satırında "… CI'ı göster" bağlantısı vardır; CI listesine yeni kapsamlarla gider: `mukerrer-adayi`, `kopuk-referans`, `onay-gecersiz`, `yetkisiz-degisiklik`.
   - Liste okuma yetkisine uyar: sınıf izni ve ABAC koşulu (ADR-0054).
   - Sağlık anlık görüntüsüne CI adı yazılmaz, yalnızca sayılar yazılır. Okuma yetkisi olmayan sınıfın CI'ı ayrıntıda da görünmez.
7. **Olumsuz senaryo testinde bulunan açık:** CI listesi, kök sınıf okunurken alt sınıfta reddedilen (`deny`) CI'ları da gösteriyordu. Ayrıntı ve Table API bunları zaten reddediyordu. Liste süzgeci (`Ctx.read_filter`) artık reddedilen alt sınıfları koşulsuz okumada da dışlar.

## Sonuçlar

- Doğruluk boyutu artık mükerrer ve kopuk başvuruyu da içerir; uyum boyutu GRC kontrolleriyle aynı şeyi ölçer.
- Demo verisinde kimse sahiplik onayı vermediği için uyum puanı düşer. Bu, ölçümün doğru çalıştığını gösterir; puanı yükseltmek için onay akışı işletilir (ADR-0027).
- Sınırlar:
  - Mükerrer adayı güçlü anahtar eşitliğine ve kuyruğa dayanır. Yazım farkı olan seri numaraları normalleştirmeden geçer (kimlik motoru); olasılıksal benzerlik (ör. aynı ad ve benzer donanım) sayılmaz.
  - Kopuk başvuru hedefte satır olup olmadığına bakar. Pasif kişi veya emekli CI'a başvuru kopuk sayılmaz.
  - Pano son ölçümü (saatte bir) gösterir, ayrıntı listesi anlıktır; arada oluşan veya giderilen kayıtlar yüzünden sayı ile liste uzunluğu farklı olabilir (önizlemede görüldü). Kural aynıdır; fark yalnız zamandır.
  - Görünüm her ölçümde baştan hesaplanır. Saatlik ölçüm için yeterlidir; çok büyük kimlik anahtarı tablosunda ayrıntı listesi yavaşlarsa özet tablo gerekir.
  - Mükerrer ve kopuk başvuru için kalite kuralı şablonu (bulgu ve görev üretmesi) yoktur; ölçüm ve liste vardır. GRC kontrollerinin GRC Platformu'na teslimi F2-08'dedir.
