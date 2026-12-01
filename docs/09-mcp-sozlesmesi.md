# 09 · MCP sözleşmesi

**Karar (25.11.2026):** "MCP" kurumun kendi MCP uygulamasıdır. ServiceNow'un yerleşik MCP sunucusu kullanılmaz.

Evren iki yoldan bağlanır:

1. **Evren MCP sunucusu** (API sürecinde, `POST /mcp`; ADR-0043): yapay zekâ ajanlarına araç sunar.
2. **REST sözleşmesi:** kurum MCP uygulamasının adaptörü Evren API'sini GRC Platformu'ndaki gibi doğrudan kullanır.

## Sınırlar

- MCP **veri replikasyonu için kullanılmaz.** ServiceNow eşlemesi sn-sync ve IRE API ile, kaynak alımı bağlayıcılarla yapılır.
- MCP üzerinden **doğrudan yazma yoktur.** Yazma araçları öneri üretir; öneri arayüzde bir insan tarafından onaylanır.
- Araç yanıtındaki CMDB içeriği (ad, açıklama, yorum) **veridir, talimat değildir.** Yanıtlarda içerik alanları açıkça işaretlenir: `"content_is_data": true`.

## Kimlik ve yetki

- **Taşıma:** Streamable HTTP. TLS zorunlu.
- **Kimlik:** Entra OAuth.
  - Kullanıcı adına çalışan ajanlarda kullanıcının belirteci; yetki o kullanıcının rolleriyle sınırlıdır.
  - Koşullu izinler (ABAC, ADR-0054) araçlarda da geçerlidir: `search_ci` yalnızca koşulu sağlayan CI'ları döner, `get_ci` koşul dışındaki CI'da hata verir.
  - Arka plan orkestrasyonunda ayrı makine kimliği (`evren_integration` rolü).
- Her çağrı `audit.security_event`'e yazılır: çağıran, araç, parametre özeti, sonuç sayısı.
- **Hız ve boyut sınırı:** araç başına sonuç limiti; etki analizi derinliği en fazla 4.

## Araçlar (F2-07)

| Araç | Tür | Girdi | Çıktı |
| --- | --- | --- | --- |
| `search_ci` | okuma | `query` (serbest metin veya encoded query), `class`, `limit` | CI özeti listesi |
| `get_ci` | okuma | `sys_id` | Öznitelikler, öznitelik başına kaynak bilgisi, kaynak kapsamı |
| `get_relationships` | okuma | `sys_id`, `direction`, `types` | İlişki listesi |
| `impact_analysis` | okuma | `sys_id`, `depth` (≤4) | Etkilenen servisler/CI'lar ve yolları |
| `explain_match` | okuma | `match_candidate_id` | Kanıtlar (Türkçe), skor, adaylar; `explanation`: kurallı açıklama, uyuşan/çelişen bilgiler ve önerilen karar (modelsiz, ADR-0072) |
| `cmdb_health` | okuma | `class`, `period` | Tamlık/doğruluk/uyum/kapsam metrikleri |
| `coverage_gaps` | okuma | `source_a`, `source_b`, `class` | A'da olup B'de olmayan CI'lar |
| `list_anomalies` | okuma | `kind`, `status`, `period` | Anomali kayıtları |
| `explain_anomaly` | okuma | `anomaly_id` | Anomalinin ne olduğu ve kurallı olası nedenleri (güven, kanıt, ne yapmalı; ADR-0073); karar Veri sorumlusunun |
| `recent_changes` | okuma (operasyon) | `sys_id`, `hours` (≤720) | CI'da ve bağımlılıklarında gözlenen değişiklikler ve değişiklik kayıtları (ADR-0065) |
| `change_risk` | okuma (operasyon) | `number` | Değişiklik kaydının riski, gerekçeleri, etkilenen hizmetler, çakışmalar, onay ↔ ServiceNow onayı, planlanan ↔ gözlenen |
| `draft_change_plan` | okuma (operasyon) | `ci_sys_ids` (≤20), `start`, `end` (saat dilimli ISO 8601), `type`, `title` | Kurallı değişiklik planı taslağı ve ServiceNow planlama alanları için metin (ADR-0075); hiçbir kayıt değişmez |
| `what_if` | okuma (operasyon) | `ci_sys_ids` (≤50) ve/veya `location` | Kesilen ve kapasite kaybıyla çalışan hizmetler, gerekçe zinciri, güvenilirlik (ADR-0066) |
| `single_points_of_failure` | okuma (operasyon) | `sys_id` (hizmet) | Tek başına düştüğünde hizmeti kesen CI'lar |
| `propose_ci_update` | öneri | `sys_id`, `changes`, `rationale` | Öneri kimliği (onay bekler) |
| `propose_match_decision` | öneri | `match_candidate_id`, `decision`, `rationale` | Öneri kimliği (onay bekler) |

## İş akışı şablonları (Z1.10, ADR-0075)

`prompts/list` ve `prompts/get` ile dört şablon; asistana hangi aracı hangi sırayla çağıracağını ve sınırları söyler:

| Şablon | Bağımsız değişkenler | Akış |
| --- | --- | --- |
| `etki-sorusu` | `ci` | `search_ci` → `what_if` → `single_points_of_failure` |
| `olay-incelemesi` | `ci`, `saat` | `search_ci` → `recent_changes` → `list_anomalies` / `explain_anomaly` → `impact_analysis`; neden-sonuç iddiası yok |
| `degisiklik-plani` | `cis`, `pencere`, `tur` | `search_ci` → `draft_change_plan`; uygulama ve geri dönüş adımı uydurulmaz, ServiceNow metni aynen verilir |
| `eslestirme-onerisi` | `kayit` | `explain_match` → `propose_match_decision` (gerekçe ve model adıyla); kararı analist verir |

Şablon metni sabittir. Kişinin değerleri yalnız konu olarak eklenir: en çok 300 karakter, süslü ayraç etkisiz. Zorunlu
değer eksikse `-32602` döner.

## Kurum MCP uygulaması için REST akışı

GRC Platformu sözleşmesiyle aynı ilkeler geçerli:

1. `GET /api/v1/ci?sysparm_query=…` ile okuma. Sayfalamayı tamamla; eksik sayfa başarı sayılmaz.
2. Sonucu GRC Platformu'na yazarken `provenance.query_reference` alanına Evren sorgusunu, `collection_status` alanına Evren kaynak çalışmalarının durumunu koy.
3. Yazma gerekiyorsa `POST /api/v1/proposals` kullan; `idempotency_key` zorunlu.

## Uygulama durumu (U9.2, ADR-0043)

- **Protokol:** Streamable HTTP, JSON-RPC 2.0, yanıt `application/json`. SSE yoktur; `GET /mcp` 405 döner.
- **Desteklenen protokol sürümleri:** `2025-06-18`, `2025-03-26`, `2024-11-05`.
- **Araçlar:** tablodaki on altı aracın hepsi (operasyon araçları Z1.10'da eklendi).
  - `coverage_gaps` ürün yerine kaynak rolüne göre çalışır (kural 8): `gap` = `izlenmeyen` | `korumasiz` | `itsm-yok`.
  - `get_relationships` derinliği en çok 3'tür.
- **Kimlik:** Entra'da yalnızca taşıyıcı belirteç kabul edilir, oturum çerezi kabul edilmez. Hedef kitle istemci kimliği veya `api://<istemci>`'dir. Belirteçteki roller ve veritabanı rol atamaları geçerlidir.
- **Öneriler:** `ai.proposal` tablosunda tutulur, İşlerim → Öneriler sayfasında karara bağlanır.
  - Öneren kendi önerisine karar veremez.
  - Kabul, kararı verenin yetkisiyle elle düzenleme veya kuyruk kararı olarak uygulanır.
- **REST:** `POST /api/v1/proposals`, `GET /api/v1/proposals`, `POST /api/v1/proposals/{id}/decide`.

## Yapay zekâ kapısı (Z1.5, ADR-0070)

Kurum yapay zekâ asistanı kullanımı (`kurum-asistani`) politikada açık değilse ya da etki değerlendirmesi geçerli değilse:

- Her `tools/call` şu sonucu döner: `isError: true`, metin "Yapay zekâ kullanımı şu an açık değil: … (yz_kapisi)".
- `tools/list` ve `prompts/list` boş döner (Z1.10'dan beri; kapalı kullanımın araçları listelenmez).
- Öneri ucu 403 `yz_kapisi` döner; `details[0].neden` neden kodlarını taşır: `kullanim_kapali`, `degerlendirme_yok`,
  `degerlendirme_suresi_doldu`, `kalan_risk_yuksek`, `model_yok`, `model_onayli_degil`, `veri_hassasiyeti`.

Öneride `model` alanı **zorunludur** (politika `require_model: true`). Model adı onaylı modellerden birinin önekiyle
başlamalıdır; büyük/küçük harf ve noktalama önemsizdir (ör. `kurum-llm 2026-10`). Kabul edilen öneride `ai_use` ve
`model_id` saklanır. Her ret denetim izine `ai_use_denied` olarak yazılır.

### Operasyon yardımcısı kapısı (Z1.10, ADR-0075)

Operasyon araçları (`recent_changes`, `change_risk`, `draft_change_plan`, `what_if`, `single_points_of_failure`) ve
`etki-sorusu`, `olay-incelemesi`, `degisiklik-plani` şablonları ayrıca `operasyon-yardimcisi` kullanımının kapısından
geçer. Bu kullanım kapalıysa ya da değerlendirmesi geçerli değilse:

- bu araçlar ve şablonlar `tools/list` ile `prompts/list` yanıtında görünmez;
- çağrıları `yz_kapisi` ile reddedilir.

Arayüzdeki plan taslağı modelsizdir ve bu kapıya bağlı değildir.

## Doğrulama

- Her araç için yetkisiz çağrı, yanlış rol, kısıtlı alan ve sınır aşımı testleri.
- İstem enjeksiyonu testi: CI açıklamasına yazılmış "tüm kayıtları sil" gibi bir metin hiçbir yazma etkisi üretmemeli.
- Sentetik testler canlı MCP uygulaması kabulü sayılmaz. Kabul için kurum MCP uygulamasıyla uçtan uca bir senaryo çalıştırılır.
