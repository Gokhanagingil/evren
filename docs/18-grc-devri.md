# GRC devri: Evren ile GRC Platformu arasındaki sözleşme (G1)

Bu belge, GRC'nin işi olan özelliklerin Evren'den GRC Platformu'na (tedarik deposu) nasıl devredileceğini ve devirden
sonra iki uygulamanın birbirine ne vereceğini yazar. Kapsam kararı [ADR-0095](adr/0095-evrenin-kapsami-ve-federasyon.md)
ekindedir; uygulama kararları [ADR-0107](adr/0107-grc-devri.md)'dedir. Bugünkü bağlantılar
[docs/16](16-grc-ile-sik-bag.md)'dadır.

İlke: **GRC karar verir, Evren veri ve kanıt verir.** Risk, kontrol sonucu, istisna ve uyum kararı GRC'nindir. CI'ın ne
olduğu, nerede durduğu, neye bağlı olduğu ve üzerinde ne kurulu olduğu Evren'indir.

GRC deposunda (tedarik) değişiklik proje sahibinin açık onayı ve depo erişimiyle yapılır. Bu belgedeki "GRC'den
istenenler" bu yüzden öneridir; Evren tarafı GRC'yi beklemeden çalışır ve GRC hazır olunca kendiliğinden geçer.

## Konu başına paylaşım

| Konu | GRC'nin işi | Evren'in işi | Bugün | Devir |
| --- | --- | --- | --- | --- |
| CMDB verisi | Okur (CMDB modülü) | Table API: CI, ilişki, sahip, kritiklik, yaşam sonu; FDW ile paylaşım şeması `share_v1` (ADR-0108, docs/19) | Çalışıyor (A1.5, C1.7); FDW Evren tarafı hazır (P2) | Devir yok; FDW'ye geçiş GRC sahibinin kararı |
| Kontroller | Kontrolün tanımı, otomatik mod, sıklık, önem; bulgu ve tekrar | Ölçüm (örnek, istisna sayısı), kısmi veride `inconclusive`, kanıt dosyası, otomatik kontrole sonuç | Çalışıyor (ADR-0061) | Devir gerekmiyor (aşağıda) |
| İstisna | Talep, onay, süre (politika istisnası) | Bulgu istisnasını GRC kodu bağlar, GRC yansımasını okur, kalkanı yeniden açar | Evren hazır (C1.7); GRC okumaya kapalı (G3) | GRC'de G3 |
| Yapay zekâ yönetişimi | Yapay zekâ sistemleri envanteri, AB Yapay Zekâ Tüzüğü risk sınıfı, yaşam döngüsü, gözden geçirme, insan gözetimi; ISO/IEC 42001 eşlemesi (standart kütüphanesi) | Kapı: kullanım GRC kaydına bağlanır, kaydı okur; model onayı ve veri hassasiyeti (hangi verinin hangi modele gittiği) | Evren hazır (G1.1); GRC okumaya kapalı (G6) | Aşağıdaki adımlar |
| Zafiyet ve maruziyet | Önceliklendirme, kademe, görev | CI, kritiklik, hizmet zinciri, uç nokta kaydının CI eşlemesi; Defender kapsam kaynağı | Evren'de donmuş (O1, ADR-0096) | GRC'nin zafiyet modülü canlıya geçince kaldırma |
| Lisans | — (GRC'de lisans hakkı kaynağı yok) | Hak, atama, uyum; ürün tanıma ve kullanım ölçümü | Evren'de çalışıyor (Z1.6) | **Devredilmez** (aşağıda) |
| Sahiplik onayı ve gözden geçirme | Kanıtı alır | Kampanyayı yürütür | Çalışıyor (C1.6) | Devir yok |
| Yaşam sonu | Kendi kurallarında kullanır | Destek bitişini hesaplar, Table API'de verir | Çalışıyor (C1.7) | Devir yok |
| Maliyet dağıtımı | — | — (dondu; sahibi PPM ya da finans) | Evren'de donmuş | Sahibi belirlenince |

### Kontroller: neden devir gerekmiyor

ADR-0095 "kontrolün eşiği ve sonucu GRC'nin" der. GRC'nin kontrol tanımında eşik alanı yoktur. GRC'nin kendi otomatik
kontrolleri de Evren de aynı kuralı uygular: bir istisna varsa sonuç başarısızdır, veri toplanamadıysa sonuç `inconclusive`'dir.
GRC, makine anahtarının yalnız **otomatik** kontrole sonuç yazmasına izin verir. Kontrolün otomatik olup olmadığına GRC
karar verir. Evren her sonuçla birlikte ölçümü de gönderir (`sample_size`, `exceptions`, kanıt dosyası, `provenance`).

GRC ileride eşik eklerse (ör. "%2'ye kadar istisna kabul") sonucu bu ölçümden kendisi hesaplayabilir; Evren'de
değişiklik gerekmez. Bu yüzden kontrol değerlendirmesinde Evren'den kaldırılacak bir parça yoktur.

### Lisans: neden devredilmiyor

GRC Platformu'nda tedarikçi ve sözleşme vardır; lisans hakkı, cihaza atama ve uyum kararı için bir kaynak yoktur.
ADR-0095 lisansı "GRC'nin tedarik ve sözleşme modülü isterse" koşuluna bağlamıştı. Bugün devredilirse hak ve atama
verisi sahipsiz kalır. Bu yüzden lisans hakları, atamalar ve uyum Evren'de kalır. Hak, GRC'deki tedarikçi ve sözleşme
koduna bağlanır (Z1.6b). GRC böyle bir modül isterse aktarılacak veri `sam.alm_license` (salt eklenir geçmişiyle) ve
`sam.alm_entitlement_asset`'tir; o gün ayrı karar ve ADR gerekir.

## Yapay zekâ yönetişimi: sözleşme

**GRC'den okunan kaynak:** `GET /api/tdr/ai_systems` (GRC makine anahtarıyla; sayfalı, `limit` ≤ 1000, `offset`).
Evren yalnız şu alanları alır:

| Alan | Anlamı | Kapıda |
| --- | --- | --- |
| `code` | Sistem kodu (ör. `YZS-0003`) | Kullanım bu kodla bağlanır |
| `name` | Sistemin adı | Gösterim |
| `risk_class` | `prohibited`, `high`, `limited`, `minimal`, `unassessed` | Yasaklı ya da belirlenmemişse kapalı |
| `lifecycle` | `idea`, `development`, `pilot`, `production`, `retired` | Yalnız pilot ve üretimde açık |
| `review_date` | Bir sonraki gözden geçirme | Geçmişse kapalı |
| `last_evaluated_on` | Son değerlendirme | Gösterim |
| `human_oversight` | İnsan gözetimi metni | Yüksek riskte boşsa kapalı; Evren metni değil yalnız tanımlı olup olmadığını saklar |

**Evren'de:**

- Politika (Politikalar → Yapay zekâ yönetişimi → Kullanımlar): kullanım başına `grc_system` kodu. Değişiklik seti ve
  dört gözle girilir.
- Görev çalışanı saatte bir okur ve salt okunur yansıtır (`gov.grc_ai_system`, durum `gov.grc_ai_sync`).
- Yansıma yoksa ya da yedi günden eskiyse kapı yerel etki değerlendirmesine bakar. Yapay zekâ sayfası bunu söyler.
- GRC boş liste dönerse önceki yansıma korunur (yanlışlıkla bütün kullanımlar kapanmasın).
- Kapının öteki koşulları Evren'de kalır: kullanımın durumu (açık, pilot, kapalı), onaylı model ve veri hassasiyeti.
  Bunlar hangi verinin hangi modele gittiğini belirleyen teknik ayardır.

**Geçiş adımları:**

1. GRC'de Evren'in yapay zekâ kullanımları sistem olarak kaydedilir (bugün beş kullanım). Her kullanım için ayrı kayıt
   önerilir: risk sınıfları farklı olabilir (ör. operasyon yardımcısı ile eşleşme açıklaması). Bu veri girişidir, kod
   değil.
2. GRC'de `ai_systems` kaynağı makine okumasına açılır (G6, tek sözcük: `machine="r"`).
3. Evren'de Yapay zekâ sayfası okumanın başarılı olduğunu ve son okuma zamanını gösterir.
4. Politikada kullanımlar GRC kodlarına bağlanır (değişiklik seti, dört göz). Provası hangi kullanımın kapanacağını
   söyler.
5. Bir hafta iki yol birlikte izlenir: kapı GRC kaydına bakar, yerel değerlendirmeler politikada durur. Yansıma okunamazsa
   yerel değerlendirmeye düşülür.
6. Yerel etki değerlendirmeleri politikadan kaldırılır. Bundan sonra GRC yedi günden uzun süre okunamazsa bağlı
   kullanımlar kapanır (bilinçli tercih: tek doğruluk kaynağı GRC).
7. GRC'nin standart kütüphanesinde ISO/IEC 42001 maddeleri kontrollere bağlanınca Yapay zekâ sayfasındaki eşleme tablosu
   kaldırılır; sayfa yalnız kapıyı ve kullanımları gösterir.

## GRC'den istenenler (tedarik deposunda, onayınızla)

| Kod | Değişiklik | Büyüklük | Etkisi |
| --- | --- | --- | --- |
| G1 | `cmdb.servicenow` eşleme ayarı: kritiklik ve yaşam sonu sütunları | Ayar | GRC riskin etkisini ve yaşam sonunu Evren'den alır |
| G2 | Haftalık tam senkron | Bir satır | Emekli CI GRC'de eskimiş görünür |
| G3 | `policy_exceptions` makine okuması (`machine="r"`) | Bir sözcük | Evren istisna kodunu doğrular, kalkanı yeniden açar |
| G6 | `ai_systems` makine okuması (`machine="r"`) ve Evren kullanımlarının kayıtları | Bir sözcük + veri girişi | Yapay zekâ kapısı GRC kaydına bakar |
| G4 | (İleride) bulgu, erişim gözden geçirmesi ve denetim evreninde CI bağı | GRC geliştirmesi | — |
| G5 | (İleride) makine anahtarının kapsamının daraltılması | GRC geliştirmesi | G3 ve G6 açıldıkça daha önemli |

G1–G3 [docs/16](16-grc-ile-sik-bag.md)'da ayrıntılıdır. G6 bu belgeyle eklendi.

## Kaldırma planı (GRC canlıya geçince)

Devir yöntemi ADR-0095 ve ADR-0096'dadır: alan uygulama canlıya geçene kadar özellik Evren'de donar ya da GRC'yi okur;
canlıya geçince Evren'den kaldırılır. Tablolar genişlet → daralt göçüyle kalkar (ADR-0093).

| Ne | Ne zaman | Evren'de kalkan |
| --- | --- | --- |
| Yerel yapay zekâ etki değerlendirmesi | Geçiş adımı 6 | Politikadaki `assessments` bölümü, panel formu, YZ-01'in yerel yolu |
| ISO/IEC 42001 eşleme tablosu | GRC standart kütüphanesi kontrollere bağlanınca | `ai_governance.ISO42001`, sayfadaki tablo |
| Maruziyet modülü | GRC'nin zafiyet modülü canlıya geçince | Rota, politika, kademe görünümü, maruziyet görevleri (O1 kataloğundaki `exposure`); `cmdb.ci_security_posture` kalır (Defender kapsam kaynağı) |
| Kodsuz bulgu istisnası (GRC'ye bağlı kurallarda) | G3 açıldıktan ve kurallar GRC kontrollerine bağlandıktan sonra | Yalnız kod ile istisna; kodsuz istisna seçeneği |

Kalanlar devredilmez: kontrol ölçümü ve kanıt, istisna yansıması, lisans, sahiplik onayı, yaşam sonu.

## Kabul ölçütleri

- GRC'de G3 ve G6 açıkken Yapay zekâ sayfası yansımanın son okumasını gösterir (bir saatten yeni); Sistem durumunda GRC
  aktarımı sağlıklıdır.
- Yapay zekâ sayfasında bağlı her kullanım "GRC kaydı YZS-…" satırını gösterir; yasaklı ya da sınıflandırılmamış kayıtta
  kullanım kapıda durur, öneri ucu ve MCP 403 `yz_kapisi` döner, YZ-01 başarısızdır.
- GRC'de süresi dolan politika istisnasına dayanan bulgu istisnası Evren'de kalkar (C1.7 davranışı).
- Kontrol sonuçları GRC'de `mcp` kaynaklı, kanıt dosyasının SHA-256'sı iki tarafta aynı.

Veriler bugün sentetiktir (GRC simülatörü). Kabul, gerçek GRC Platformu ile U10'dadır.
