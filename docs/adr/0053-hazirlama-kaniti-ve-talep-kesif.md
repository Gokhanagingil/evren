# ADR-0053: Hazırlama kanıtı ve talep–keşif karşılaştırması — otomasyon işi onaylı değişiklik kanıtı, dört kural denetimi

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.5b; plan F1-31'in kalanı)

## Bağlam

S1.5 (ADR-0052) self-service talebinden CI'ın niyetini aldı. F1-31'in iki parçası kalmıştı:

1. **Onaylı değişiklik kanıtı.** Yetkisiz değişiklik tespiti (ADR-0025) yalnızca ServiceNow değişiklik kayıtlarına bakıyordu. Kurumda kaynak artırma gibi değişikliklerin çoğu self-service talebiyle istenir, onaylanır ve Automic (eski adıyla UC4; kurumda "Atomic") iş akışıyla yapılır. ServiceNow'da değişiklik kaydı açılmadığında bu meşru değişiklikler "yetkisiz" görünür; yanlış alarm, gerçek alarmın değerini düşürür.
2. **Talep ile keşif arasındaki boşluklar.** Şu durumları kimse görmüyordu:
   - talep tamamlandı ama makine keşifte yok;
   - makine keşifte var ama talebi yok;
   - istenen boyut ile gözlenen boyut farklı;
   - onaydan sonra iptal edilen talebin "kurulum bekliyor" CI'ı ortada kaldı.

Kural 2 (bağlayıcı yalnızca okur), kural 8 (kurallar role yazılır) ve kural 10 (insan karar verir) geçerlidir.

## Karar

### Onaylı değişiklik kanıtı

1. **Genel kanıt tablosu: `ref.change_evidence` (göç 0052).**
   - ServiceNow dışındaki onaylı değişiklik kanıtının değerleri Evren'in değişiklik sözlüğündedir (tür, durum, onay; ADR-0025).
   - İki tür kanıt vardır: `request` (talep) ve `automation` (otomasyon işi).
   - Satırın kimliği veri kaynağı ile kaynak anahtarından türetilir. Kaynak anahtarı sys_id olmayabilir: talep numarası, iş numarası.
   - Hedef makine FQDN'iyle tutulur. CI, FQDN tek bir emekli olmayan CI'a uyuyorsa bağlanır; ad tek başına kimlik değildir (kural 7). Bağlanamayan kanıt değerlendirmede yine FQDN ile aranır.
   - Kanıt silinmez (tetikleyici). Yalnızca değişiklik kaynağı rolü yazar. Hazırlama ve Otomasyon rollerine bu yetenek verildi (`change_source`); keşif rolü yazamaz.
2. **Self-service'in kaynak artırma ve emekliye ayırma talebi `request` kanıtıdır** (`change_request.mapping.yaml`). Onay talepte durur.
   - Gerçekleşen pencere onaylandığı andan tamamlandığı ana uzanır; hazırlanıyorsa bugüne.
   - Onaylanmış ama başlamamış talep pencere vermez.
3. **Automic işi `automation` kanıtıdır.** Yeni veri kaynağı `Automic`, bağlayıcı `automic`. Rolü ayrı: **Otomasyon** (`Automation`). Türü hazırlamadır ama CI özniteliği yazmaz, yalnızca değişiklik kanıtı verir; ServiceNow değişiklik kayıtlarındaki desenin aynısıdır. Böylece Automic'in sağlığı talep–keşif kurallarını "sonuçsuz" bırakmaz (önizlemede bulundu).
   - Gerçekleşen pencere işin başlangıç ve bitişidir. Durum kodu kaba sınıfa çevrilir: biten iş "kapandı", süren "uygulamada", yarıda kalan "iptal".
   - **Onay işin kendisinde değil, bağlı olduğu talepte aranır** (işin `REQUEST_NO` değişkeni). Talep aynı makine (FQDN) için olmalıdır.
   - Talebi olmayan veya başka makinenin talebine bağlanan iş "onay istenmedi" sayılır ve tek başına yetki vermez. Değerlendirmede "bakılan kayıtlar" arasında nedeniyle görünür.
4. **Değerlendirme sırası.** Aynı gözlemi birden fazla kanıt kapsıyorsa önce ServiceNow kaydı, sonra kesin pencereli otomasyon işi, en son geniş pencereli talep seçilir. Onaylanan gözlemde kanıtın türü (`insight.config_change.change_kind`) kayda geçer.
5. **Automic istemcisi.**
   - Uç: AE REST `GET {temel}/executions`; temel adres istemci numarasını içerir.
   - Süzgeçler: iş akışı adı kalıbı (varsayılan `VM_*`), zaman aralığı ve biten işler (`include_deactivated`).
   - Sayfalama son çalışma numarasıyla yapılır; tekrar gelen numara atlanır, ilerlemeyen sayfa hata verir.
   - İşin değişkenleri ayrı uçtan okunur; hangi değişkenin kullanılacağı eşleme dosyasındadır.
   - Kimlik doğrulama Basic'tir ve parola dosyadan okunur.
   - Uç adları, sayfalama parametresi ve değişken adları kurumdaki AE sürümünde doğrulanacak (`verify: true`).

### Talep ile keşif karşılaştırması

6. **Yeni kalite kural türü `provisioning_gap`.** Dört denetim vardır; her biri panelden şablonla açılır, bulgu ve görev P1 altyapısıyla çalışır, kanıtlı kapanış (ADR-0046) aynıdır:
   - **Hazırlandı ama görülmüyor:** talep tamamlandı, belirli gün geçti, gözlemci roller CI'ı görmüyor.
   - **Görülüyor ama talebi yok:** belirli tarihten (self-service'in devreye alındığı gün) sonra keşfedilen ve gözlemcinin gördüğü CI'ın talebi yok. Eski makineler kapsam dışıdır.
   - **İstenen boyuttan sapma:** gözlenen CPU veya bellek, istenenden yüzdelik payı aşan ölçüde farklı. Açıklama yalnız payı aşan değeri yazar.
   - **Talebi kalmayan kurulum bekliyor CI'ı:** CI kurulum bekliyor, talebi kaynakta artık bildirilmiyor. CI kendiliğinden emekliye ayrılmaz; görev insana gider (kural 10).
7. **Kural rol türüne yazılır.** Hazırlama rolleri `provisioning` türünde olup CI kaydı verenlerdir (yalnız kanıt veren otomasyon rolü değil). Gözlemciler keşif, izleme ve güvenlik türlerinden seçilir. Ürün adı yoktur.
8. **Rol sağlığı.** Hazırlama veya seçilen gözlemci rolün kaynağı sağlıklı değilse kural sonuç vermez.
9. **Talebin tamamlandığı an.** Bu an, Evren'in talep kaydını "tamamlandı" olarak son gördüğü değişim anıdır. Kaynağın serbest metin tarihi SQL'de tarihe çevrilmez; bozuk bir değer kuralı düşürmez.
10. **En az yetki.**
    - Görev çalışanı kaynak kayıtlarının değerlerini ve bağlamını doğrudan okumaz. Dar bir görünüm okur (`ingest.provisioning_record`): talep numarası ve durumu, istenen CPU ve bellek, bildirilme durumu ve zamanlar.
    - Görünüm yalnızca CI kaydı veren hazırlama rollerindeki etkin veya devredilen kaynakları içerir.

## Sonuçlar

- Self-service ile istenip otomasyonla yapılan değişiklik yetkisiz alarmı üretmez; otomasyonun talep dışı işi alarm üretir ve nedeni görünür. Yanlış alarm azalır, gerçek alarm netleşir.
- Talebin ömrü uçtan uca izlenir: doğar (kurulum bekliyor), keşifle birleşir, sapmalar ve boşluklar görev olur.
- CI ayrıntısındaki "Değişiklik denetimi" bölümü kanıtın türünü (değişiklik kaydı, self-service talebi, otomasyon işi) ve işin bağlı talebini gösterir.
- Sınırlar:
  - Automic ve self-service arayüzleri, iş akışı ve değişken adları kurum ortamında doğrulanacak; simülatörle sınandı, gerçek kabul değildir (U10).
  - Talep penceresi onaydan tamamlanmaya kadar geniştir. O sürede o makinedeki izlenen her değişiklik onaylı sayılır; kesin pencere için otomasyon işi gerekir.
  - Otomasyon işinin hangi öznitelikleri değiştireceği (ör. yalnız CPU ve bellek) denetlenmez; iş penceresi o makinedeki bütün izlenen değişiklikleri kapsar.
  - "Görülüyor ama talebi yok" için başlangıç tarihi elle verilir; talep öncesi kurulumlar için geçmişe dönük talep aranmaz.
  - Automic iş akışlarının kataloğu ve hizmet kataloğundan tetiklenmesi ayrı plan maddesidir (F4-11).
