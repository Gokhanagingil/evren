# ADR-0095: Evren'in kapsamı — yalnız CMDB; ITSM ve GRC ile yakın çalışma; ana veri yalnız yetkili kaynaktan

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Proje sahibi (03.12.2026 değerlendirmesi ve yorumları), mimari. ADR-0090'ın elle referans girişi
  bölümünün yerini alır (uygulama: izlek M1).

## Bağlam

Proje sahibi hedefi 03.12.2026'da netleştirdi. ESM platformu tek bir dev uygulama olmayacak. Evren CMDB, ITSM, GRC
ve ileride PPM ile CRM, sahipleri ayrı uygulamalar olarak tek arayüzde birleşecek. Proje sahibinin sözleri: "ITSM
dünyasını yönetmeyi değil, ITSM uygulaması ile çok yakın ilişki halinde çalışmayı hedefliyorum. Aynı şekilde GRC
süreçlerini yönetmeyi değil… Evren CMDB uygulamasını sadece ana görevini üstlenir hale dönüştürmeliyiz. Başka
uygulamalardan rol çalmamalıyız."

Yapılan genel değerlendirme şu kapsam kaymasını gösterdi. Kaymanın nedeni ikili: proje sahibinin istekleri sorgusuz
uygulandı, bazı özellikler de mimarinin önerisiyle eklendi.

- **ITSM süreç motoru (E1):** Evren'in içinde süreç kayıtları (olay, problem, değişiklik, talep), formlar, onay
  akışı, iş süreleri, süreç tanımı düzenleyici ve süreç kaydı geçmişi. Değişiklik riski, onay kuralları, dondurma
  takvimi ve değişiklik planı taslağı da değişiklik yönetiminin (ITSM) işi.
- **GRC'nin karar mantığı:** kontrol değerlendirme, istisna talebi, yapay zekâ etki değerlendirmesi kaydı ve
  ISO/IEC 42001 eşlemesi, maruziyet önceliklendirmesi ve görevleri.
- **Ne ITSM'in ne GRC'nin olan ürün sınıfları:** lisans uyumu (SAM), hizmete maliyet dağıtımı (ITFM).
- **Referans verisinin panelden girilmesi (C1.8b, ADR-0090):** şirket, grup, konum, departman ve maliyet merkezi
  Evren'de açılabiliyordu. Proje sahibi bunu karışıklık kaynağı olarak gördü: "Destek grupları, kullanıcılar,
  şirketler gibi verilerin kaynağı bu uygulama olmamalı… değiştirilememeli. Yeni veri eklenememeli."

## Karar

### 1. Evren'in görevi ve kapsam süzgeci

Evren'in görevi: **konfigürasyon ve varlık bilgisinin tek doğru kaynağı ve akıl katmanı.** Kaynaklardan gelen veriyi
anlamlandırır, kimliği çözer, uzlaştırır ve tekil, güvenilir CI kayıtları üretir. Bu kayıtları ve ilişkileri ITSM, GRC
ve öteki uygulamalara verir.

Her yeni talep ve öneri plana girmeden önce üç soruyla süzülür; sonuç gerekçesiyle yazılır:

1. Tekil ve güvenilir CMDB'ye ya da tüketicilere veri sağlamaya hizmet ediyor mu?
2. Hangi uygulamanın işi: Evren, ITSM, GRC, PPM, CRM ya da platform?
3. Evren'in işi değilse Evren ne sağlamalı: veri, olay, API?

### 2. Ana veri sahipliği

| Veri | Yetkili kaynak |
| --- | --- |
| Kişiler, gruplar ve grup üyelikleri | Entra ya da ServiceNow (kurum kararı, F1-42) |
| Şirketler ve müşteriler | Bugün ServiceNow; CRM kurulunca CRM (ADR-0009 deseniyle devir) |
| Konum, departman, maliyet merkezi | Kurumun yetkili sistemi (bugün ServiceNow) |
| Tedarikçi ve sözleşmeler | GRC Platformu |
| CI'lar, hizmetler ve ilişkileri | Evren |
| Olay, değişiklik ve talep kayıtları | ITSM |
| Risk, kontrol, politika ve istisna | GRC |

Uygulamalar birbirinin verisini kopyalayıp sahiplenmez. Kayda kimliğiyle başvurur, API'den okur, olayla haberdar
olur.

### 3. Referans verisi Evren'de oluşturulmaz ve değiştirilmez

Kişi, grup, üyelik, şirket, konum, departman ve maliyet merkezi yalnız yetkili kaynaktan gelir ve Evren'de salt
okunurdur. Panelden ve CSV ile ekleme ve düzenleme kapanır. Bu, ADR-0090'ın elle giriş bölümünün yerini alır. İstisnalar
veri yaratmaz:

- **Evren'in kendi yetkileri:** rol atamaları ve yetki koşulları Evren'de yönetilir.
- **Takma ad ve kanonik eşleme:** kaynaktaki mükerrerler ("Arçelik", "Arcelik A.Ş.") Evren'de tek kayda eşlenir.
  Kaynak değiştirilmez; mükerrer kaynak sahibine raporlanır.
- **Test ve kurulum ortamı:** kaynak bağlanamıyorsa bildirilmiş bir dosya kaynağı kullanılır; o da bir veri kaynağı
  gibi alımdan geçer. Üretimde ön denetim bunu reddeder.
- **Test sunucusundaki yerel giriş hesapları** kişi ana verisi değildir (ADR-0083).

Var olan Evren kaynaklı referans satırları kaynaktaki karşılığına bağlanır ya da emekliye ayrılır. Silinmez.

### 4. Var olan özelliklerin sınıflandırması

| Sınıf | Özellikler |
| --- | --- |
| Evren'de kalır | Kimlik ve uzlaştırma, mükerrer giderme, veri modeli ve sözlük, ilişkiler ve hizmet haritası, etki ve "ya şöyle olursa?", tek hata noktası, sağlık ve kalite kuralları, sahiplik onayı ve gözden geçirme kampanyaları, eskime ve emeklilik, yetkisiz değişiklik tespiti ve "ne değişti?", güven düzeyi, normalleştirme, yaşam sonu (CI özniteliğinden), lisans kullanım ölçümü (kurulum ve çekirdek sayısı), ServiceNow replikası, entegrasyon kapıları (Table API, IRE, MCP, webhook, Kafka olayları, REST), eşleşme ve anomali açıklamaları, doğal dille CI sorgusu |
| ITSM'e devredilir | Süreç kayıtları, onaylar, iş süreleri, süreç tanımı ve geçmişi (E1); değişiklik riski, onay kuralları, dondurma takvimi ve değişiklik planı taslağı; görevlerin işlendiği yer (Evren görev isteği üretir, işi ITSM yürütür) |
| GRC'ye devredilir (GRC sahibinin onayıyla) | Kontrol değerlendirme (Evren ölçümü ve kanıtı verir), istisna talebi, yapay zekâ etki değerlendirmesi kaydı ve ISO/IEC 42001 eşlemesi (Evren'deki kapı GRC'deki onayı okur), maruziyet önceliklendirmesi ve görevleri; lisans hakları ve uyum durumu (GRC'nin tedarik ve sözleşme modülü isterse) |
| Dondurulur, sahibi belirlenince taşınır | Hizmete maliyet dağıtımı (ileride PPM ya da finans); maliyet alanları CI özniteliği olarak kalır |

### 5. Devir yöntemi

- Önce sözleşme: alan uygulamanın Evren'den alacağı veri, olay ve API yazılır.
- Alan uygulama canlıya geçene kadar özellik Evren'de **dondurulur**: menüden kalkar, özellik bayrağıyla kapanır, yeni
  geliştirme yapılmaz. Kod, veri ve testler silinmez.
- Alan uygulama canlıya geçince Evren'den kaldırılır; veri gerekirse aktarılır.
- GRC deposundaki (tedarik) iş, GRC sahibinin onayı ve depo erişimiyle ayrı bir izlek olarak yürür.

### 6. Entegrasyon kapıları ve platform

- Proje sahibinin kararıyla entegrasyon kapıları kalır. Üretimde her kapı, adı konmuş bir tüketici bağlanınca açılır;
  bağlanmamış kapı kapalı kalır. Ayrıntısı D1.3 güvenlik gözden geçirmesinde.
- Tek arayüz kabuğu (uygulama değiştirici, ortak arama, ortak "İşlerim") platformun işidir, Evren'in değil. Evren
  platform sözleşmesine uyar: ortak oturum, ortak iş öğesi biçimi, olay sözleşmesi ve ortak denetim biçimi (F2-19).

## Değerlendirilen seçenekler

- **Evren'i ESM çekirdeği yapmak**, yani bütün süreçleri Evren'de koşturmak: reddedildi. Rol çalar, tek bir uygulamayı
  her şeyin darboğazı yapar ve proje sahibinin federasyon hedefiyle çelişir.
- **Devredilecekleri hemen silmek:** reddedildi. Alan uygulamalar hazır değil; kanıt, test ve tasarım birikimi kaybolur.
- **Dondurup sahibine taşımak:** seçildi.

## Sonuçlar

- Yeni izlekler: O1 kapsam sadeleştirmesi, M1 ana veri, T1 müşteri ayrımı, V1 CMDB'ye alma politikası, V2 kaynak
  gözlem katmanı, B1 taban çizgisi, X1 sade arayüz, G1 GRC devri, I1 ITSM devri. E1 izleği ve F4'ün ITSM maddeleri
  "Devredildi" durumuna geçer.
- Büyük resmin yüzdesi düşer: müşteri ayrımı, ana verinin tek kaynağı, alma politikası, gözlem katmanı ve taban çizgisi
  yeni gereksinimlerdir.
- CLAUDE.md'ye iki değişmez kural (kapsam ve ana veri) ve kapsam süzgeci çalışma kuralı eklendi.

## Bilinen sınırlar

- Devri alacak uygulamalar henüz yok. ITSM için depo açılmadı; GRC'deki iş GRC sahibinin onayına bağlı. Dondurma
  süresince bu özelliklerin testleri koşmaya devam eder; bu bir bakım yüküdür.
- Müşteri ayrımının biçimi, proje sahibinin yanıtlayacağı sorulara bağlı (T1).

## Ek (03.12.2026): proje sahibinin yanıtları ve GRC paylaşımı

### Ana veri kaynakları

- **Kişi, grup ve grup üyeliği:** Entra ID (F1-42). Müşteri personeli de Entra'dan gelir. ServiceNow kişi ve grup
  bilgisinin sahibi değildir. Replikada ServiceNow alanları ServiceNow'daki kişi ve grubu gösterdiği için Entra kaydı
  ServiceNow karşılığına eşlenir. Eşleşmezse alan gönderilmez ve bulgu açılır.
- **Şirket ve müşteri:** bugün ServiceNow'dan (müşteri bayrağıyla), CRM kurulunca CRM'den.
- **Konum: kuralın tek istisnası.** Proje sahibinin kararıyla konum Evren'de girilir ve konum tablosunun yetkili
  kaynağı Evren olur. Tekil ad, değişiklik geçmişi ve onay kuralları uygulanır; öteki uygulamalar konumu Evren'den okur.
  Gerekçe: veri merkezi, oda ve kabin konum zincirinin parçasıdır ve CMDB'ye yakındır. Risk: ServiceNow replika
  olduğu sürece konum iki yerde tutulur. Replikada Evren konumu ServiceNow karşılığına adla eşlenir; eşleşmezse alan
  gönderilmez ve bulgu açılır.

### Müşteri ayrımı (T1'in girdileri)

- ServiceNow'da domain separation yok. Ayrım Evren'de şirket alanı ve her okuma yolunda yetki süzgeciyle yapılır;
  replikaya yalnız şirket alanı gider.
- Müşteri personeli Evren'e Entra ile girer. Yalnız kendi şirketinin CI'larını görür. Rolü kısıtlıdır: görme ve
  teyit; yönetim işlevi yoktur. Süzgeç API'de, arama dizininde, Table API'de, MCP'de, dışa aktarmada, olay
  aboneliklerinde ve bildirimlerde aynıdır ve izolasyon testleriyle kanıtlanır.
  Genel müşteri portalı ITSM'in ya da CRM'in işidir.
- Paylaşılan altyapı var: sağlayıcının CI'ıdır. Müşteri onu yalnız kendi hizmet zincirinde ve sınırlı alanla görür.
- Ayrıntılı tasarım T1'in kendi ADR'sindedir. Açık soru: sözleşme ya da KVKK gereği fiziksel ayrım gerekiyor mu?

### GRC ile görev paylaşımı (proje sahibi kararı mimariye bıraktı)

İlke: **GRC karar verir, Evren veri ve kanıt verir.** Risk, kontrol sonucu, istisna ve uyum kararı GRC'nindir. CI'ın
kim olduğu, nerede durduğu, neye bağlı olduğu ve neyin kurulu olduğu Evren'indir.

| Konu | GRC | Evren |
| --- | --- | --- |
| CMDB tabanlı kontroller | Kontrolün tanımı, eşiği ve sonucu | Ölçüm, örneklem, kısmi veride "sonuçsuz", kanıt dosyası |
| İstisna | İstisna talebi, onayı ve süresi | Yansımayı okur; bulguyu istisnalı gösterir |
| Yapay zekâ yönetişimi | Etki değerlendirmesi kaydı, ISO/IEC 42001 eşlemesi, onaylı model listesi | Kendi kapısında GRC'deki onayı okur (GRC hazır olana kadar yerel politika) |
| Zafiyet ve maruziyet | Önceliklendirme, kademe, görev | CI, kritiklik, hizmet zinciri ve uç nokta kaydının CI eşlemesi; Defender'ı envanter ve kapsam kaynağı olarak kullanır |
| Lisans | Haklar, sözleşme, cihaza atama, uyum kararı (tedarik ve sözleşme modülü) | Ürün tanıma kataloğu ve kullanım ölçümü (kurulum, çekirdek, host) |
| Sahiplik onayı ve gözden geçirme | Kanıtı alır | Kampanyayı yürütür (CMDB verisinin doğrulanması) |
| Yaşam sonu | Kendi kurallarında kullanır | Destek bitişini hesaplar ve Table API'de verir |

Maliyet dağıtımı GRC'nin işi değildir; dondurulur (sahibi PPM ya da finans). GRC deposundaki iş proje sahibinin açık
onayı ve depo erişimiyle yapılır (G1).

### ITSM

ITSM uygulamasını başka bir ekip yazacak ve yakında başlıyor; o zamana kadar devir (I1) beklemededir. Ekip
başladığında Evren'in ITSM sözleşmesi hazır olur: CI tanıma, etki, "ne değişti?" ve görev isteği. E1 kodu başvuru
olarak verilebilir.
