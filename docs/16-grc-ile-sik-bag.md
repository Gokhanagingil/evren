# GRC Platformu ile sıkı bağ: iki yönlü boşluk analizi

C1.7 (plan F2-16, ADR-0088). Proje sahibinin isteği: "GRC uygulaması ile sıkı bir ilişki içerisinde olması gereken
yerleri belirle ve burada bir eksiğimiz olup olmadığını kontrol et."

**Yöntem**

- GRC Platformu deposu (`Gokhanagingil/tedarik`) okundu: tek dal, son kayıt 26.11.2026.
  - CMDB modülü, senkron istemcileri, makine API'si.
  - Risk, istisna, bulgu, erişim gözden geçirme, iş sürekliliği, veri yönetişimi ve yapay zekâ envanteri.
  - Belgeler.
- Evren tarafı mevcut kararlarla karşılaştırıldı: ADR-0061, 0062, 0071 ve 0087.
- GRC deposunda değişiklik yapılmadı. GRC tarafında gerekenler aşağıda öneri olarak listelendi.

## Özet

Devrin tamamı (hangi işin GRC'ye geçtiği, hangisinin Evren'de kaldığı, kaldırma planı) [docs/18](18-grc-devri.md)'dedir.

Bağ iki yönlüdür:

- GRC Evren'i ServiceNow gibi okur (Table API).
- Evren GRC'ye kontrol sonucu ve kanıt yazar (makine API'si).

Temel yapı A1.5'ten beri vardı. Bu incelemede altı eksik bulundu:

- dördü Evren tarafındaydı ve bu adımda kapatıldı;
- ikisi GRC tarafında ayar ya da tek satırlık değişiklik istiyor.

Ayrıca GRC tarafında kurumun karar vereceği dört geliştirme önerisi var.

## Temas noktaları

| # | Konu | Yön | Durum | Not |
|---|---|---|---|---|
| 1 | CI envanteri ve ilişkiler | GRC ← Evren | Var (A1.5) | Görünen değer, `type.name` dot-walk, `sys_updated_on` filigranı; sözleşme sınaması GRC'nin isteğini birebir kopyalar |
| 2 | Emekli CI | GRC ← Evren | **GRC tarafında eksik** | GRC sorgusu `install_status!=7` ile süzer ve günlük iş yalnız artımlıdır; emekliye ayrılan CI GRC'de canlı kalır. Öneri: haftalık tam senkron (aşağıda G2) |
| 3 | Sahip ve destek grubu | GRC ← Evren | Var | GRC adı görünen değerden metin olarak saklar; `it_application_owner` eşlenmiyor (isteğe bağlı) |
| 4 | İş uygulamasının kritikliği | GRC ← Evren | **Evren'de eksikti, kapatıldı** | Alan Evren'de yoktu; oysa GRC riskin etkisini buradan alır ve C1.6 kontrol listesi kritikliğin teyidini istiyor. Eklendi: `business_criticality` (ServiceNow'daki doğru yazımla; hizmetteki `busines_criticality` ayrı alan). GRC eşlemesi dört tabloda da `busines_criticality` okuyor; iş uygulamasında bu ServiceNow'da da boş döner. Öneri G1 |
| 5 | Yaşam sonu (işletim sistemi ve ürün) | GRC ← Evren | **Evren'de eksikti, kapatıldı** | ADR-0061 "yaşam sonu radarıyla alan olarak gelecek" demişti, Z1.4'te Table API'ye konmamıştı. Eklendi: hesaplanan `evren_os_end_of_support` ve `evren_end_of_support` (yaşam sonu kataloğundan, ek sözleşme dahil). Öneri G1 |
| 6 | Yama, eksik kritik yama, son açılış | GRC ← Evren | Bilinçli olarak yok | Kısıtlı veri; Table API'ye açılmaz. GRC'nin yama kontrolü CMDB-07'ye (yalnız sayılar) bağlanır (ADR-0062) |
| 7 | Kontrol sonucu ve kanıt dosyası | Evren → GRC | Var | Hazır kontroller, kalite kuralları, kampanyalar, LIS-01, CMDB-07, gözden geçirme kanıtı (ADR-0061, 0062, 0071, 0087). İki sistemde SHA-256 karşılaştırması, işlem anahtarı, kısmi veride `inconclusive` |
| 8 | Bulgu istisnası ↔ politika istisnası | iki yön | **Evren'de eksikti, kapatıldı** | Bulgu istisnası GRC kontrolünü "geçti"ye çeviriyordu; GRC'ye yalnız sayısı gidiyordu. Sahibin "geçerli değil" kararı da 180 günlük istisna oluyordu. Bu, kendi bulgusunu kendisi istisna yapmak demekti. Ayrıntı aşağıda. GRC tarafında tek kelimelik açılım gerekiyor (G3) |
| 9 | Tedarikçi ve sözleşme kodları | GRC → Evren | Var (Z1.6b) | Salt okunur yansıma, saatte bir |
| 10 | GRC'nin otomatik kontrol listesi | GRC → Evren | Var | Panelde bağ kurulurken seçim listesi |
| 11 | Makine kimliği | iki yön | GRC tarafında geniş | GRC'nin makine anahtarı tek ve geniştir (ADR-0061 "bilinen sınırlar"); öneri G5 |
| 12 | Evren'e okuma kimliği | GRC → Evren | Entra bekliyor (U10) | GRC'nin Table API istemcisi taşıyıcı belirteç dosyası okur; Evren Entra belirteci ve `Evren.Reader` ister. Test sunucusunda (yerel giriş) Entra yok: GRC orada Evren'i okuyamaz. Karar sizde (aşağıda) |
| 13 | Şirket | GRC ← Evren | Var, veri kurumda | GRC şirketi olmayan CI'dan risk açmaz; Evren `company` alanını ITSM ve elle girişten yönetişim alanı olarak tutar. Şirket kayıtları ServiceNow'dan aynı `sys_id` ile gelir; GRC'deki `servicenow_ref` eşleşmesi bozulmaz |
| 14 | GRC bulgusunun CI'ı | Evren → GRC | GRC tarafında eksik | GRC'nin kontrol çalışmasında CI alanı yok; CI'lar yalnız kanıt dosyasında. Öneri G4 |
| 15 | Erişim gözden geçirme | GRC ← Evren | GRC tarafında eksik | `access_reviews.system` serbest metin; uygulama listesi ve sahibi CMDB'den gelmiyor. Öneri G4 |
| 16 | Denetim evreni | GRC ← Evren | GRC tarafında eksik | `entity_type=application` adla tutuluyor, CI bağı yok. Öneri G4 |
| 17 | İş sürekliliği (RTO, RPO) | GRC → Evren | İleride | RTO/RPO GRC'de (BIA); uygulamalar `ci_id` ile bağlı. Evren'in değişiklik riski ve "ya şöyle olursa?" analizi ileride bunu okuyabilir (GRC'de makine okuması gerekir) |
| 18 | Veri sınıflandırması, kişisel veri | GRC'de | Var (GRC'de) | GRC kendi tablolarında tutuyor; Evren'e taşımak gerekmiyor |

## Evren tarafında yapılanlar (C1.7)

1. **İş uygulamasının kritikliği.**
   - `cmdb_ci_business_app.business_criticality`: ServiceNow sütun adıyla, seçim listeli ("1 - most critical" … "4 - not critical").
   - Yönetişim alanıdır; keşif yazamaz. ServiceNow ilk yüklemesi taşır, Table API ve replika gönderir.
   - Gözden geçirme ekranında sahibi düzeltebilir.
   - Kanıt defterinde kısmi doğrulandı: resmi belgede etiket var; sütun adı topluluk ve sözlük dökümünden.
2. **Yaşam sonu sütunları** (Table API, salt okunur, Evren eki):
   - `evren_os_end_of_support`: işletim sisteminin geçerli destek bitişi.
   - `evren_end_of_support`: CI'ın kendi ürününün (yazılım ya da donanım modeli) bitişi.

   Yaşam sonu kataloğuyla aynı eşlemedir. Yalnız açıkça istenince hesaplanır ve sorguda kullanılamaz.
3. **Bulgu istisnası GRC'deki politika istisnasına bağlanır** (GRC kontrolüne bağlı kurallarda):
   - Sahibin "geçerli değil" kararı istisna değil, **istisna talebidir**. Bulgu açık kalır (kontrolde sapma) ve yeni görev açılmaz.
   - Konfigürasyon yöneticisi talebi GRC'deki politika istisnasının koduyla (`IST-2026-0004` gibi) istisnaya çevirir ya da reddeder.
   - Kod GRC'deki istisnaların salt okunur yansımasına karşı denetlenir. Kod GRC'de olmalı, onaylı olmalı, aynı kontrole bağlı olmalı ve süresi dolmamış olmalı.
   - Evren'deki istisna süresi GRC'dekini aşmaz.
   - GRC'de süresi dolan ya da geri alınan istisnanın Evren karşılığı kendiliğinden kalkar ve bulgu yeniden açılır.
   - Kodsuz istisna GRC'nin bilmediği bir sapmadır: kontrol sonucunda istisna sayılır.
   - Verilen istisnalar kanıt dosyasında kod, süre, veren ve gerekçeyle yer alır; doğrulandı / doğrulanmadı bilgisi de gider.
   - Yansıma yoksa (GRC bugün bu kaynağı makine anahtarına açmıyor) kod yalnız biçimce denetlenir ve kanıtta "doğrulanmadı" diye gider.

## GRC tarafında gerekenler (öneri; GRC deposunda, onayınızla)

| Kod | Değişiklik | Büyüklük |
|---|---|---|
| G1 | `cmdb.servicenow` eşleme politikası (arayüzden):<br>• iş uygulamasında kritiklik `business_criticality`;<br>• `os_eos_date` ← `evren_os_end_of_support`;<br>• `eos_date` ← `evren_end_of_support`.<br>Kurumun ServiceNow'undaki `u_` alanları Evren'de yoktur. | Ayar, kod yok |
| G2 | Haftalık tam senkron: `deploy/deploy.sh`'deki zamanlanmış işe ikinci bir satır (`python -m tedarik.cmdb_sync --full`, haftada bir). Emekli ve silinen CI'lar ancak böyle eskimiş işaretlenir. | Bir satır |
| G3 | `policy_exceptions` kaynağında `machine="r"` (`tedarik/modules/compliance.py`). Evren istisna kodunu doğrular ve süresi dolanı kaldırır. | Bir sözcük |
| G4 | (İleride) GRC bulgusu, erişim gözden geçirmesi ve denetim evreninde uygulamanın CI bağı (`ci_id`). Kontrol çalışmasında isteğe bağlı CI listesi. | GRC geliştirmesi |
| G5 | (İleride) Makine anahtarının kapsamının daraltılması: istemci başına anahtar ve kaynak izni. | GRC geliştirmesi |
| G6 | `ai_systems` kaynağında `machine="r"` (`tedarik/modules/ai_inventory.py`) ve Evren'in yapay zekâ kullanımlarının kayıtları. Evren'in yapay zekâ kapısı GRC kaydına bakar (G1, ADR-0107; [docs/18](18-grc-devri.md)). | Bir sözcük + veri girişi |

## Karar bekleyen

- **Test sunucusunda GRC'nin Evren'i okuması.** Test sunucusunda Entra yok; Evren yerel girişle çalışıyor.
  - Ya Entra kaydı beklenir (U10; önerim budur, ADR-0061'deki "yeni kimlik türü açılmaz" kararıyla uyumlu).
  - Ya da yalnız yerel kipte, salt okunur ve süreli bir makine belirteci eklenir (yeni bir kimlik türü; ayrı ADR ister).

  Siz isterseniz C1.8'de ikincisini yaparım.
