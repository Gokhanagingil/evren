# ADR-0047: Kural merkezi

- Durum: Kabul edildi (K1.1); K1.2 ve K1.3 aşağıda planlı, her parça bu kayda eklenir
- Tarih: 29.11.2026
- Karar verenler: Proje sahibi (tespit: "Kaynaklar → Kurallar'da kural tanımları görüyorum ama kural ekleyemiyor ya da düzenleyemiyorum", 28.11.2026; sıra onayı 29.11.2026), mimari

## Bağlam

Akıl katmanının davranışı kurallarla belirlenir: tanımlama (IRE), uzlaştırma önceliği, veri tazeleme, eskime, ilişki kuralları, kalite ve kapsam kuralları, yetkisiz değişiklik. Bugünkü durum şuydu:

- Kurallar Kaynaklar → Kurallar sayfasında salt okunur görünüyordu. Sayfada bunun nedeni ve kuralın nasıl değiştirileceği yazmıyordu.
- Bir kuralın gerçekte ne yaptığı görünmüyordu. Örneğin hangi tanımlama girdisinin kaç kayıt eşleştirdiği veya bir alanın değerinin bugün hangi kaynak rolünden geldiği bilinmiyordu. CI başına "bu değer nereden geldi?" vardı; toplu görünüm yoktu (F1-05).
- Kural aileleri dağınıktı: ilişki kuralları Veri Modeli'nde, kalite ve kapsam kuralları CMDB Sağlığı'nda, yetkisiz değişiklik GRC Kontrolleri'ndeydi.
- İstisnalar da dağınıktı: kuyruk kararı, elle düzenleme ve kalite bulgusu istisnası.

## Karar

### K1.1 — Tek görünüm ve etki

**Kural merkezi** sayfası (`#/kurallar`) özetle açılır. Özette yedi kural ailesi kart olarak yer alır. Her kart dört şey söyler:

- tek cümlelik görevi;
- son 7 günde ne yaptığı;
- tanımının nerede durduğu;
- bugün panelden düzenlenip düzenlenemeyeceği. K1.2'ye kadar panelden yalnızca kalite ve kapsam kuralları düzenlenir.

Sekmeler şunlardır:

- **Tanımlama:** Her girdi sade dille yazılır ("Seri numarası ve seri tipi aynıysa aynı CI sayılır"). Girdi başına son 7 günde kaç eşleşme olduğu gösterilir. Kural başına eşleşme, yeni CI ve kuyruğa giden kayıt sayısı da verilir.
- **Uzlaştırma:** Rol öncelik ızgarası yerinde kalır. Altına **"Bu değer nereden geldi?"** tablosu eklenir (F1-05). Tablo her kural için bugünkü kayıtlardaki değer sayısını gösterir. Kazanan rolün dağılımı çubukla verilir. Ayrışma, kaynakların farklı değer verdiği ve kuralın karar verdiği değerlerdir. Engellenen, yetkisiz bir rolün yazma denemesidir; örneğin izleme aracı destek grubu yazmaya çalışmıştır.
- **Tazeleme ve eskime:** Her kural için bugün kaç değerde devrede olduğu gösterilir. Son 7 günde açılan, karar bekleyen ve emekliye ayrılan vaka sayıları da verilir.
- İlişki, kalite ve kapsam ile yetkisiz değişiklik ailelerinin kartları, kuralların bugün yönetildiği sayfaya bağlanır. Böylece aynı bilgi iki yerde tutulmaz.

**Kural boşluğu uyarısı:** Hiçbir uzlaştırma kuralına bağlı olmayan değerler sayılır; bu değerlerde en güncel gözlem kazanır. Sınıf ve alan bazında en çok görülenler listelenir. Demo verisinde örnek: VMware sanal makine örneğinin `vm_instance_uuid` alanı ile iş uygulaması ve servis adları. Bu, kural setindeki boşluğu görünür kılar.

**Teknik:**

- Görünümün tek kaynağı `evren_core.rule_center.rules_view` modülüdür. API ve demo üreticisi aynı modülü kullanır; önceden iki kopya vardı.
- Sayılar `GET /api/v1/rules/impact?days=7` ile alınır (1–90 gün). Yanıt yalnızca sayı içerir; kayıt içeriği yoktur. Yetki: `cmdb_ci` okuma.
- Hangi sayının hangi kurala düştüğünü çekirdek belirler ve bu birim testlerle doğrulanır. Eşleme kuralları:
  - Tanımlama bağının `rule_ref` değeri, girdinin etiketidir.
  - Kural, CI sınıfının en yakın atasındaki tanımlama kuralıdır.
  - Uzlaştırma değeri, sınıfın en yakın atasında o alanı kapsayan kural grubuna düşer.
  - Tazeleme için uzlaştırıcının gerekçesindeki eskiyen kaynak kullanılır.
  - Bu seçimler uzlaştırıcının kendi seçimiyle aynıdır.
- Yeni tablo, göç veya veritabanı yetkisi yoktur. API rolü bu tabloları zaten okuyordu. Sorgular bağlantının 5 saniyelik deyim zaman aşımı altında çalışır.

### Sonraki parçalar (planlandı)

- **K1.2 Panelden kural değişikliği:**
  - Değişiklik, değişiklik setiyle yapılır: taslak → onay → yayın; hazırlayan onaylayamaz (kural 6).
  - Yeni değişiklik türleri gelir: tanımlama girdisi, uzlaştırma önceliği, tazeleme ve eskime eşiği.
  - Doğrulayıcı ürün adını (kural 8) ve keşfin yönetişim alanına yazmasını (kural 5) reddeder.
  - Yayından önce **etki provası** yapılır. Kural son kaynak kayıtları üzerinde kuru çalıştırılır ve kaç CI'ın birleşeceği, ayrılacağı, kuyruğa düşeceği ve hangi alanların değişeceği gösterilir.
  - Eşik üstü etkide ek onay istenir; önceki sürüme dönülebilir.
- **K1.3 İstisna kayıtları:**
  - Türler: birleştirme yasağı, öznitelik kilidi veya rol engeli, kaynak kaydını yok sayma, kural muafiyeti.
  - Her istisna gerekçeli, süreli ve onaylıdır; denetim izine yazılır ve uzlaştırıcı tarafından uygulanır.
  - Süresi dolanın sahibine bildirim gider. Aynı kalıpta istisna birikirse kural değişikliği önerilir.

### Değişmeyenler

- Golden record'a tek yazan uzlaştırıcıdır (kural 1). Kural merkezi kayıt değiştirmez.
- Tanımlama kuralı doğrudan düzenlenmez. Tek hatalı kural yüzlerce CI'ı birleştirebilir; etki provası ve geri dönüş zorunludur (K1.2).

## Sonuçlar

- Proje sahibinin "akıl katmanı arkada mı çalışıyor?" sorusu ekranda yanıtlanır: her kuralın ne yaptığı sayıyla görünür.
- **Ölçek sınırı:** "Bu değer nereden geldi?" sayımı bütün uzlaştırma durumlarını tarar (`jsonb_each`). Sentetik veride milisaniyeler sürer. Milyonlarca CI'da bu sayım görev çalışanının periyodik özetine taşınmalıdır (sağlık ölçümüyle aynı yol). O zamana kadar 5 saniyelik zaman aşımı API'yi korur.
- **Sınırlar:**
  - Sayılar sentetik veriyle doğrulandı.
  - Tanımlama girdisi etiketi (`rule_ref`) geçmişte boş yazılmış bağlar "eşlenemeyen" sayılır.
  - Uzlaştırma ve tazeleme sayıları dönemlik değil, bugünkü kayıtlara göredir; ekranda böyle yazar.

## Değerlendirilen seçenekler

- **Kuralları doğrudan panelden düzenlenebilir yapmak:** En hızlı yol bu olurdu. Ama kural 6'yı (değişiklik seti) ve kural 1'i (tek yazar) aşındırır, tanımlama kuralında da yüksek risk taşır. Reddedildi; K1.2 değişiklik seti ve etki provasıyla gelir.
- **Etkiyi ayrı bir özet tablosunda tutmak:** Bugünkü hacimde gereksiz bir göç ve yazar olurdu. Ölçek sınırına gelince görev çalışanına taşınır.
