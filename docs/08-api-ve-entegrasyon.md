# 08 · API ve entegrasyon

## Üç arayüz, tek kural seti

| Arayüz | Kim kullanır | Nerede |
| --- | --- | --- |
| Yerel REST `/api/v1` | Evren arayüzü, GRC Platformu (tedarik), otomasyonlar | `services/api` |
| ServiceNow uyumlu `/api/now/table/{table}` (okuma), `/api/now/identifyreconcile` (alım) | SN Table API'ye yazılmış eski betikler, SN IRE biçiminde veri üreten araçlar | Table API `services/api` (ADR-0044); IRE alımı `services/ingest-gateway` (ADR-0045) |
| Alım geçidi `/ingest/v1` | Bağlayıcılar (vCenter, Zabbix, keşif …) | `services/ingest-gateway` (ADR-0017) |
| Olay akışı (CloudEvents + imzalı webhook) | Değişikliğe tepki veren uygulamalar | Kafka `evren.cmdb.ci.changed.v1`, webhook (F2-06) |
| MCP | Kurumun kendi MCP uygulaması ve yapay zekâ ajanları | `services/mcp`, docs/09 |
| Paylaşım şeması `share_v1` (postgres_fdw, salt okuma) | ITSM, GRC ve sonraki uygulamalar (CI seçimi, destek sonu) | göç 0107, docs/19 (ADR-0108) |

Hepsi aynı yetki modelinden (docs/07) ve aynı golden record'dan geçer.

**Kimlik ve istek sınırı (ADR-0064):**

- `/api/v1` insan oturumuyla (çerez) okunur ve yazılır.
- Makine ve kişi adına çalışan uygulamalar Entra erişim belirteciyle (`Authorization: Bearer`) **yalnız okur** (GET, HEAD). Belirteçle yazma isteği 403 `belirtecle_yazma_yok` döner. Makine yazımları kendi yollarındadır: alım geçidi, IRE uyumlu alım ucu, MCP öneri araçları.
- **Adı konmuş tüketici (ADR-0097):** belirteçle girilen üç kapı (`/api/v1` okuma, `/api/now/table`, `/mcp`) yalnız
  tüketici kaydında (`EVREN_INTEGRATION_CONSUMERS_FILE`) o kapıya bağlı istemci uygulamasına açılır. Eşleşme
  belirtecin `azp` değeriyledir. Kayıtsız uygulamaya, belirteç geçerli olsa da 403 `kapi_kapali` döner; ret denetim
  izine `gate_denied` olarak yazılır. Kayıt yoksa üç kapı da kapalıdır. Kapı yetki vermez: roller belirteçten gelir.
- Belirteçli istemciye kimlik başına istek sınırı uygulanır (`/api/v1`, `/api/now`, `/mcp`): varsayılan dakikada 600 istek, en çok 120 birikim. Ad/IP çakışma denetiminin herkese ayrı, daha dar bir sınırı vardır: dakikada 30 denetlenen değer (beş IP'lik istek beş jeton harcar), en çok 10.
- Aşımda 429 ve `Retry-After` döner; Table API'de hata ServiceNow biçimindedir. Her aşımın ilk reddi denetim izine `rate_limited` olarak yazılır.
- Ayarlar: `EVREN_RATE_LIMIT_PER_MINUTE`, `EVREN_RATE_LIMIT_BURST`, `EVREN_NAME_CHECK_PER_MINUTE`, `EVREN_NAME_CHECK_BURST`; 0 kapatır. Sınır API sürecinin belleğindedir; birden çok örnekte çarpılır.

## Sözleşme ilkeleri (GRC Platformu ile ortak)

- **Tekrar güvenliği:** yazma isteklerinde `idempotency_key`.
  - Aynı anahtar + aynı içerik → `200` ve `replayed: true`.
  - Aynı anahtar + farklı içerik → `409`.
- **Kaynak bilgisi (`provenance`):** `source_system`, `query_reference`, `collection_status` (`complete`/`partial`/`error`).
  - GRC Platformu'na giden CMDB tabanlı kontrol sonuçları bu alanı taşır.
  - `partial` veya `error` verisi `inconclusive` dışında bir sonuç üretemez.
- **Zaman:** saat dilimli ISO 8601, UTC saklama.
- **Hata gövdesi:** `{"error": {"code", "message" (Türkçe), "details"}}`.
- **Devredilen modüller (ADR-0095, ADR-0096):** başka uygulamanın işi olan modüller öntanımlı olarak kapalıdır ve
  `410 devredildi` döner. İleti modülün nereye gittiğini ve Evren'de neyin kaldığını söyler.
  - Kapalı uçlar: süreç kayıtları, onaylar ve süreç tanımı (`/records`, `/record-forms`, `/approvals`, `/processes`;
    ITSM); değişiklik riski ve plan taslağı (`/changes`, `/change-risk`, `/change-plan`; ITSM); maruziyet
    (`/exposure`; GRC); maliyet dağıtımı (`/cost`, `/cost/template`; PPM ya da finans).
  - Kapalı politikalar (`sla`, `change_risk`, `exposure`, `cost`) listede yoktur; okuma ve `set_policy` 410 alır.
    `set_process` şema işlemi de 410 alır.
  - MCP'de `change_risk` ve `draft_change_plan` araçları ile `degisiklik-plani` şablonu listelenmez. CMDB-07
    kontrolü GRC kataloğunda yoktur.
  - `GET /api/v1/me` → `frozen`: `[{id, label, to, reason, routes}]`.
  - Açık kalanlar: `/ci/{id}/recent-changes` ("ne değişti?"), yetkisiz değişiklik (CMDB-05), lisans, yapay zekâ
    yönetişimi, kontroller.
  - `EVREN_ENABLE_HANDOVER` (`all` ya da modül kimlikleri) yalnız sınama içindir; üretimde verilemez.
- **Sayfalama:** imleç + `limit` (en fazla 1000).
- **Oturum:** tarayıcı için Entra ID OIDC + PKCE ve şifreli `__Host-` çerezi; durum değiştiren isteklerde `X-Evren-Request: 1` başlığı (ADR-0010). Entra bağlanmadan önceki kurulumlarda (test sunucusu) yerel kullanıcı girişi: `EVREN_AUTH_MODE=local`, giriş sayfası `/giris.html` (ADR-0083, aşağıda "Yerel giriş"). Makine hesapları (GRC Platformu, otomasyon) Entra istemci kimliği ve uygulama rolüyle gelir (ADR-0043, ADR-0061).
- **İstek kimliği:** her yanıtta `X-Request-Id` (32 onaltılık). Aynı istekte yazılan güvenlik olaylarına işlenir; destek ve denetimde olayları bağlar (ADR-0039).
- **Uygulanan uç noktalar** ve durumları: `services/api/README.md`. Makine tarafından okunur sözleşme: `GET /api/v1/openapi.json`.

### Eşleştirme kararı

`POST /api/v1/match-queue/{id}/decision`:

```json
{"decision": "merge", "ci_sys_id": "<32 hex>", "note": "Seri doğrulandı", "idempotency_key": "ui-…"}
```

- `decision`: `merge` (aday zorunlu), `new_ci`, `defer`, `fix_at_source`.
- Yanıt: `{"decision", "label", "ci_sys_id", "applied": false, "replayed", "message"}`. Karar `match_candidate`'e ve `evren.match.decided.v1` olayı olarak outbox'a yazılır; kimlik bağını ve CI'ı uzlaştırıcı kurar (`applied` sonradan `true` olur).
- `409`: kayıt zaten karar almış, aday kuyrukta değil veya aynı anahtar farklı içerikle kullanılmış. `403`: Eşleştirme analisti rolü yok.

### Eşleşme açıklaması ve yapay zekâdan ikinci görüş (ADR-0072)

- `GET /api/v1/match-queue/{id}/explain` (okur): kurallı açıklama, modelsiz.
  - `paragraph`: neden kuyrukta, tek paragraf.
  - `suggestion`: `decision`, `ci_sys_id`, `confidence`, `label`, `reasons`.
  - `candidates[]`: uyuşan, çelişen ve tek taraflı bilgiler.
  - `ai`: ikinci görüş kullanılabilir mi (`available`, `model`, `reason`, `can_request`) ve bekleyen öneri (`pending`).
- `POST /api/v1/match-queue/{id}/second-opinion` (Eşleştirme analisti): olgular onaylı modele gider (yapay zekâ kapısı, ADR-0070).
  - Yanıt adaylardan birini seçmeli; değilse `502 model_yaniti_gecersiz`, model hatasında `502 model_hatasi`.
  - Karar önerilirse `ai.proposal` kaydı (`proposal`) döner; kayıt başına tek bekleyen öneri olur, tekrar istek aynısını döndürür (`replayed`).
  - "Emin değilim" yanıtı öneri açmaz (`proposal: null`).
  - Model yoksa `409 model_yok`; kapı kapalıysa `403 yz_kapisi`.
- Ayar: `EVREN_AI_MODEL=simulate|openai`.
  - `openai` için `EVREN_AI_MODEL_URL` ve `EVREN_AI_MODEL_NAME` gerekir; isteğe bağlı `EVREN_AI_MODEL_KEY_FILE` ve `EVREN_AI_MODEL_CA_FILE`.
  - Yalnız HTTPS; `EVREN_AI_MODEL_ALLOW_HTTP=1` yalnız geliştirme içindir.

### Anomaliler ve kök neden ipuçları (ADR-0073)

- `GET /api/v1/anomalies?view=open|reviewed|all&kind=&limit=` (okur): bütün anomali türleri.
  - Her kayıtta `kind_label`, `severity_label`, `status_label`, `summary`; ayrıca açık anomalilerin türe göre sayısı (`open_by_kind`).
  - Kişinin okuyamadığı CI'ın anomalisi listelenmez.
- `GET /api/v1/anomalies/{id}/explain` (okur): kurallı açıklama, modelsiz.
  - `paragraph` ve `hypotheses[]`: `id`, `label`, `confidence`, `evidence[]`, `action`.
  - `next_step`, inceleme bilgisi ve `ai` (`available`, `can_request`, `pending`).
- `POST /api/v1/anomalies/{id}/second-opinion` (Veri sorumlusu, yalnız açık anomali): kapıdan geçer (kullanım "anomali-aciklama").
  - Model yalnız ipuçlarından birini seçebilir; seçim `ai.proposal` kaydı olur (tür `anomaly_review`, yük `{"status": "acknowledged", "hypothesis", "label"}`).
  - Kabul, inceleme ucundan geçer (`POST /api/v1/anomalies/{id}/review`). Yanlış alarm önerilemez.
  - Hatalar: `502 model_yaniti_gecersiz`, `409 model_yok`, `409 ipucu_yok`, `403 yz_kapisi`.

### Doğal dille CI sorgulama (ADR-0074)

- `GET /api/v1/query/interpret?text=` (okur): soruyu sorgu planına çevirir; **çalıştırmaz**.
  - Plan alanları: `parts`, `unknown`, `notes`, `list` (`class`, `scope`, `source`, `q`, `query`) ve `servicenow_query`.
  - Yapay zekânın kullanılabilirliği (`ai`) de döner.
- `POST /api/v1/query/interpret/ai` (`{"text"}`): onaylı modelle plan; yanıt sözlükle doğrulanır.
  - Hatalar: `502 model_yaniti_gecersiz`, `409 model_yok`, `403 yz_kapisi`.
- `GET /api/v1/ci?query=<encoded query>`: CI listesinde alan koşulları; Table API'nin derleyicisi ve görünürlüğüyle.
- `GET /api/v1/operating-systems` (C1.4, F1-35, ADR-0085): işletim sistemi kataloğunun özeti — `counts` (`total`, `matched`, `unmatched`, `empty`, `family_only`, `conflicts`; emekli CI'lar sayılmaz), `support` (destek durumuna göre makine; yaşam sonu kataloğundan), `families` (aile → sürüm: `count`, `editions`, `spellings`, `support`, `scope`), `unmatched` (kataloğa eşlenmeyen yazımlar, ilk 30), `manufacturers` (çözülen şirket kayıtları; çözülemeyen adlar, gerekçe ve en yakın kayıt önerisi). Koşullu okumada yalnız görülebilen makineler sayılır. CI listesinde ayrıntıya iniş: `scope=isletim-sistemi.<satır>`, `isletim-sistemi-eslenmemis`, `isletim-sistemi-celiskili`, `isletim-sistemi-bos`, `uretici-cozulemedi`; CI ayrıntısında `os_catalog` (katalog satırı, sürüm türü, destek, çelişki).
- Ağ, sertifika ve lisans ataması (C1.5, F1-36, ADR-0086):
  - CI ayrıntısında `networks`: VLAN üyeliği (`how: relation`), IP adresini içeren en dar ağ (`how: subnet`) ve ağ adaptörlerinin adreslerini içeren en dar ağlar (`how: adapter`, `adapter` adaptör adı, `ip`; C1.9e); ad, VLAN numarası, alt ağ, kullanım amacı (amacı boş IP ağı içeren VLAN'ınkini alır). Aynı ağ bir kez, en çok 8.
  - CI ayrıntısında `certificates`: sertifika CI'ında `self` (CN, yayımlayan, geçerlilik, kalan gün, durum, kullanan sayısı); başka CI'da `used` (kullandığı sertifikalar, önce süresi dolanlar). "Bitiyor" eşiği etkin sertifika kuralının gün sayısı (yoksa 30).
  - Kalite kuralı türleri `network_mismatch` (`network_used_for`, `ci_used_for`) ve `certificate_expiry` (`days`, kapsam sınıfı Sertifika); `GET /api/v1/quality/rules` `used_for` seçeneklerini ve şablonları döner.
  - `POST /api/v1/licenses/entitlements/{sys_id}/allocations` (`ci`, isteğe bağlı `quantity`, `note`, `idempotency_key`; Lisans yöneticisi): hakkı cihaza atar. Kurulum ve çekirdek ölçütünde bilgisayar, host ölçütlerinde sanallaştırma sunucusu; çekirdek ölçütünde adet boşsa cihazın çekirdeği. Hatalar: `cihaz_turu`, `zaten_atanmis`, `hak_yetersiz` (409), `hak_etkin_degil`, `adet_gerekli`.
  - `POST /api/v1/licenses/allocations/{sys_id}/remove` (`reason`, en az 10 karakter): atamayı kaldırır (silinmez).
  - Hak ayrıntısında `allocations`, `allocated`, `allocatable`; hak adedi atanandan aşağı indirilemez (422).
  - `GET /api/v1/licenses` ürün başına `allocation` (`tracked`, `allocated`, `devices`, `unallocated`, `not_using`, `stale`, `over`, `text`). CI listesinde `scope=lisans.<ürün>.atanmis|atamasiz|kullanmayan`; CI ayrıntısında `licenses` (yalnız lisans okuma yetkisiyle).
- `GET /api/v1/cmdb/overview` (C1.3b, F1-40): CMDB karşılama sayfasının özeti — `total`, `changed_24h`, `unowned` (emekli hariç), `families` (sınıf aileleri: `id`, `label`, `roots`, `count`, `classes`; `evren_core.cmdb_overview`), `used_for` ve `install_status` dağılımı (Türkçe etiket), `sources` (kaynağa göre CI sayısı), `queue_open` (yalnız bütün CI'ları koşulsuz okuyabilene), `health` (son ölçüm). Bütün sayımlar CI listesiyle aynı süzgeçten geçer (koşullu okuma).
- Liste araçları (C1.3, ADR-0084):
  - `GET /api/v1/ci/columns?class=`: sütun ve süzgeç alanı olabilecek, kişinin görebildiği alanlar (`name`, `label`, `type`, `reference`, Türkçe etiketli `choices`), öntanımlı sütunlar (`default`), `max_fields` (20).
  - `GET /api/v1/ci?fields=a,b&sort=-alan`: ek sütunlar her öğede `values: {alan: {value, display_value}}` olarak gelir. Görülemeyen ya da sözlükte olmayan alan atlanır (`skipped_fields`). `sort`: `alan` ya da `-alan`; öntanımlı ad sırasıdır. Başka alana göre sıralamada imleç `o:<n>` biçimindedir ve sayfalama ilk 10.000 kayıtla sınırlıdır; IP adresi adres sırasıyla sıralanır. Geçersiz sıralama `400 gecersiz_siralama`.
  - `GET /api/v1/ci/export?…`: listeyle aynı süzgeç, sütun ve sıra; CSV (`;`, UTF-8 BOM), en çok 10.000 satır (`X-Evren-Truncated`). Hücreler formül olarak yorumlanmaz; her dışa aktarma denetim izine `ci_export` olarak yazılır.
  - `GET /api/v1/ci?scope=benim` (X1, ADR-0105): oturumdaki kişinin sorumlusu olduğu CI'lar (sorumlu alanları sahiplik onayıyla aynı; varsayılan `owned_by`, `managed_by`; destek grubu sayılmaz). Okuma yetkisinin üstüne eklenir; kurum dizininde eşlenmemiş oturum boş liste alır. Dışa aktarma ve kayıtlı görünüm aynı süzgeci taşır.
  - `GET /api/v1/ci?customer=<sys_id>|saglayici` (T1.2, ADR-0102): müşteri süzgeci. CI'ın şirketi kanonik müşteri kaydına çözülür (takma ad dahil); `saglayici` şirketi boş ya da müşteri olmayan CI'lardır (paylaşılan altyapı). Dışa aktarma ve kayıtlı görünüm (`definition.customer`) aynı süzgeci taşır. Geçersiz değer `400 gecersiz_musteri`.
  - `GET /api/v1/ci/customers`: çağıranın görebildiği, emekli olmayan CI'ı olan müşteriler (`sys_id`, `name`, `count`) ve sağlayıcının CI sayısı (`provider`). Satır süzgeci uygulanır; görülemeyen CI'ın müşterisi çıkmaz.
  - `GET /api/v1/list-views?list=cmdb_ci`: kişinin görünümleri ve paylaşılanlar (`mine`, `shared`, `can_edit`, `definition`), `can_share`.
  - `POST /api/v1/list-views`: `{name, shared?, definition: {columns, query, class_name, scope, source, q, sort}}` → 201. Paylaşılan görünüm `list_view`/`write` ister (Konfigürasyon yöneticisi; yoksa `403 paylasim_yetkisi_yok`). Aynı ad `409 ad_var`; geçersiz süzgeç ya da sınıf 422.
  - `PATCH /api/v1/list-views/{sys_id}` (`name`, `definition`) ve `DELETE`: kişisel görünümü sahibi, paylaşılanı paylaşım yetkisi olan değiştirir. Başkasının kişisel görünümü 404. Paylaşılan görünüm işlemleri denetim izine `list_view_share` / `list_view_unshare` olarak yazılır.
  - Görülemeyen ya da sözlükte olmayan alan `400 gecersiz_sorgu` döner.
  - Planın `list` alanı doğrudan bu uca parametre olarak verilir.

### Değişiklik planı taslağı (ADR-0075)

> Devredildi, öntanımlı olarak kapalı: `410 devredildi` (ADR-0096). Aşağısı başvuru içindir.

`GET /api/v1/change-plan?ci=<sys_id>&ci=…&start=…&end=…&type=normal&title=…` okur ve hiçbir kaydı değiştirmez.

- Sınırlar: en çok 20 CI; pencere saat dilimli verilir, başlangıç ve bitiş birlikte.
- Yanıt:
  - `title`, `summary`;
  - `sections` (`kapsam`, `etki`, `risk`, `onay`, `zamanlama`, `sira`, `on-kontrol`, `bildirim`, `dogrulama`, `geri-donus`,
    `bilinmeyen`; her maddede `text`, `tone`, `check`);
  - `notify`, `suggested_window`;
  - `servicenow`: `justification`, `implementation_plan`, `risk_impact_analysis`, `backout_plan` ve `test_plan` için düz
    metin; Evren yazmaz;
  - `text` (bütün taslak), `risk`, `approval`, `collisions`.
- Hatalar: `400 ci_gerekli`, `400 gecersiz_sys_id`, `400 gecersiz_pencere`, `404 bulunamadi`.
- Kurum asistanı aynı taslağı MCP `draft_change_plan` aracıyla alır.

### Elle düzenleme

`PATCH /api/v1/ci/{sys_id}` (ADR-0012), yetki `cmdb_ci/write`:

```json
{"attributes": {"used_for": "Production", "support_group": "<sys_user_group sys_id>", "os": null},
 "note": "Sahiplik devri", "idempotency_key": "ui-…"}
```

- Alanlar sözlükten çözülür; `GET /api/v1/ci/{sys_id}` yanıtındaki `editable[]` düzenlenebilir alanları, tiplerini, seçimleri, referans tablosunu, `governed` (Manual en öncelikli mi) ve `authority` (rol öncelik sırası) bilgisini verir. `null` elle değeri kaldırır.
- Yanıt `202` + istek kimliği; olay `evren.ci.edit.requested.v1`. Uygulanınca `edits[].result` alan başına `applied` / `overridden` (+ kazanan kaynak) / `cleared`.
- `422 gecersiz_alan` (`details`: alan + Türkçe neden; geçersiz alan adı yansıtılmaz), `403 yetki_yok`, `403 alan_yetkisi_yok`.
- Koşullu yazma izninde (ABAC, ADR-0054) CI koşulu değişiklikten önce ve sonra sağlamalıdır; sağlamazsa `403 yetki_yok` ("Bu CI, yetkinizin koşulunu sağlamıyor." veya "Değişiklikten sonra CI, yetkinizin koşulunun dışında kalır."). İznin alan listesi dışındaki alan `403 alan_yetkisi_yok`.
- Referans seçenekleri: `GET /api/v1/ref/{tablo}?q=&limit=` (yalnızca `sys_user`, `sys_user_group`, `cmn_location`, `core_company`, `cmn_department`).

### Gölge mod raporu ve kanıt

- `GET /api/v1/reports/shadow` (ADR-0014): `status` (`conclusive`/`inconclusive`), `provenance` (`collection_status`, `depends_on`, `unhealthy_sources`, roller), `coverage` (toplamlar, sınıf × rol tablosu, keşfin görmediği ve CMDB'de olmayan CI listeleri), `duplicates` (gruplar: `verdict`, kanıt anahtarları, `advice`, CI'lar ve keşfin görüp görmediği), `drift` (öznitelik bazında gerçek/yazım farkı, örnekler), `shadow_sources`, `can_snapshot`.
- `POST /api/v1/reports/shadow/snapshots` (`note`, `idempotency_key`; yetki `shadow_report/create`) → `201` `{id, sha256, status, collection_status}`.
- `GET /api/v1/reports/shadow/snapshots` → liste; `GET /api/v1/reports/shadow/snapshots/{id}` → kayıttaki kararlı JSON (ek dosya), `X-Evren-Content-SHA256` başlığı. GRC Platformu indirilen baytların SHA-256'sını bu başlıkla ve listedeki özetle doğrular.

### Metadata değişiklik setleri

ADR-0015. `GET /api/v1/schema/catalog` (sınıflar ve kendi alanları, referans tabloları, roller, kaynaklar ve izinli geçişleri, yetenekler), `GET /api/v1/schema/change-sets`, `GET /api/v1/schema/change-sets/{id}`.

- `POST /api/v1/schema/change-sets` (`schema/schema_draft`; `name`, `description`, `changes[]` = `{op, table, element, payload}`, `idempotency_key`) → `201`; geçersizse `422 gecersiz_degisiklik` ve Türkçe nedenler.
- `POST …/{id}/submit` (yalnız hazırlayan), `…/approve` ve `…/reject` (`schema/schema_approve`, `{note}`), `…/publish` (`schema/schema_approve`). Hazırlayan onaylayamaz/reddedemez/yayınlayamaz: `403 hazirlayan_onaylayamaz`. Yanlış durum: `409 durum_uygun_degil`.
- `GET …/{id}/artifact` → `metadata/changes/` dosyası (YAML), `X-Evren-Content-SHA256`.

### Birleştirmeyi ayırma

`POST /api/v1/ci/{sys_id}/split` (ADR-0011):

```json
{"link_id": "<kimlik bağı sys_id>", "target_ci": null, "note": "Seri başka sunucuya ait", "idempotency_key": "ui-…"}
```

- `link_id`: `GET /api/v1/ci/{sys_id}` yanıtındaki `links[].id`. Her bağ `split: {allowed, pending, reason}` taşır; yanıtta `can_split` ve `splits` (istek geçmişi) bulunur.
- `target_ci` boşsa kayıt için yeni CI açılır; doluysa kayıt o CI'a taşınır (hedef sınıfta `merge` yetkisi ve sınıf uyumu gerekir).
- Yanıt `202`: `{"id", "status": "pending", …}`; olay `evren.ci.split.requested.v1`. Uygulandığında `evren.ci.split.v1`.
- `409 tek_kaynak` (elle giriş kaydı sayılmaz), `409 bekleyen_ayirma`, `422 elle_giris_bagi`, `422 ilk_yukleme_bagi`, `422 kaynak_ci_acamaz`, `422 bag_yok`, `422 hedef_yok`, `422 sinif_uyumsuz`, `403 yetki_yok`.

### Mükerrer CI giderme (ADR-0094)

- `GET /api/v1/ci/{sys_id}` yanıtında `dedup`: `duplicate_of` (mükerrerse ana CI), `candidates` (olası mükerrerler,
  gerekçeleriyle; mükerrer adayı görünümüyle aynı ölçüt, yalnız okunabilenler), `history` (birleştirme ve geri alma
  istekleri; `can_undo`), `can_merge`, `pending`.
- `GET /api/v1/ci/{sys_id}/merge-preview?other=<sys_id>[&main=<sys_id>]`: yazmaz. `recommended` (`sys_id`,
  `criterion`: `servicenow | relations | oldest | first`, `reason`), seçilen `main` ve `duplicate`, `sides`,
  `blockers` (`{code, message}`), `warnings`, `moves` (`links`, `relations`, `between`, `dependents`, `records`: ana
  CI'a taşınacak açık süreç kaydı sayısı, `carried`, `kept`: yalnız alan adları), `can_merge`, `allowed`. İki CI'ı da okuma izni gerekir.
- `POST /api/v1/ci/{ana_ci}/merge` (CSRF, `idempotency_key`): `{"duplicate_ci": "…", "note": "en az 10 karakter"}` →
  `202 {"id", "action": "merge", "status": "pending", …}`; olay `evren.ci.merge.requested.v1`, uygulanınca
  `evren.ci.merged.v1`. İki CI'ın sınıfında `merge` izni (koşullu izin kayda göre).
- `POST /api/v1/merges/{birleştirme isteği}/undo` (CSRF, `idempotency_key`): `{"note": "…"}` → `202`; olay
  `evren.ci.unmerge.requested.v1`, uygulanınca `evren.ci.unmerged.v1`.
- Hatalar: `409 ayni_ci`, `409 zaten_birlestirildi`, `409 ana_ci_mukerrer`, `409 ana_ci_emekli`, `409 tur_farkli`,
  `409 serial_celiski`, `409 uuid_celiski`, `409 birlestirme_yasagi`, `409 bekleyen_istek`, `409 uygulanmamis`,
  `409 birlestirme_degisti`, `422 gerekce_kisa`, `422 mukerrer_yok`, `422 ana_ci_gecersiz`, `403 yetki_yok`,
  `404 bulunamadi`. Uzlaştırıcı engelleri uygulama anında yeniden denetler; geçmezse istek `rejected` olur.

### Elle CI oluşturma (ADR-0026)

- `GET /api/v1/meta/creatable-classes`: kişinin CI açabileceği sınıflar (`create` izni, kök hariç). `GET /api/v1/me` → `can.create_ci`.
- `GET /api/v1/meta/classes/{sınıf}/form`: elle yazılabilen alanlar (elle düzenlemeyle aynı politika), `required: ["name"]`, `identity` (tanımlama kuralındaki öznitelikler; keşfin CI'ı sonradan tanıması için).
- `POST /api/v1/ci` (CSRF başlığı, `idempotency_key`): `{"sys_class_name": "cmdb_ci_linux_server", "attributes": {"name": "…", "serial_number": "…"}, "note": "…", "force_new": false}` → `202 {"id", "status": "pending"}`. `force_new` gerekçe (`note`) ister. Hatalar: `422 ad_zorunlu`, `422 gecersiz_alan`, `422 kok_sinif`, `422 sinif_yok`, `403 yetki_yok`.
- `GET /api/v1/ci-requests/{id}`: `status` = `pending | created | duplicate | needs_decision | rejected`, `result_ci` (açılan veya var olan CI), `candidates` (belirsiz eşleşmede; ad, sınıf, olasılık), `result_note`.
- Uzlaştırıcı isteği kimlik çözümlemesinden geçirir: kesin eşleşmede CI açılmaz (zorlanamaz), belirsiz eşleşmede veya kimlik anahtarı olmadan aynı ailede aynı adda karar istenir; açılan CI'ın kimlik anahtarları dizine girer.

### Elle ilişki (ADR-0026 §5)

- `GET /api/v1/ci/{sys_id}/relation-options`: bu CI için izinli ilişkiler (ilişki kuralları, sınıf kalıtımıyla; `direction`, `type`, Türkçe fiil, karşı sınıf) ve `can_add`/`can_remove`.
- `POST /api/v1/ci/{sys_id}/relations` (CSRF, `idempotency_key`): `{"action": "add" | "remove", "type": "Runs on::Runs", "direction": "parent" | "child", "target": "<sys_id>", "note": "…"}` → `202`. Hatalar: `422 iliski_kurali` (ters yön veya kural yok; ileti hangisi olduğunu söyler), `422 ayni_ci`, `422 iliski_tipi_yok`, `409 iliski_var`, `409 elle_iliski_degil` (keşfin ilişkisi elle kaldırılamaz), `409 bekleyen_istek`, `403`.
- `GET /api/v1/relation-requests/{id}`: `pending | applied | rejected` ve uzlaştırıcının notu.
- CI ayrıntısında her ilişki `source` (yazan kaynak) ve `manual` (elle girilmiş mi; iki uçtaki Manual kayıtlardan) taşır; `pending_relations`, `can_relate`, `can_unrelate`.

### CSV ile toplu içe aktarma (ADR-0026 §6)

- `POST /api/v1/imports/preview` (CSRF, `create` izni): `{"sys_class_name": "cmdb_ci_linux_server", "csv": "…", "file_name": "sunucular.csv"}` → `200`. Hiçbir şey yazmaz.
  - Yanıt: `delimiter` (virgül, noktalı virgül, sekme), `columns` (başlık → alan; `ok | class | unknown | duplicate`), `total`, `valid_count`, `invalid_count`, `rows` (hatalılar önce, en çok 500: `row_no`, `class`, `class_label`, `name`, `valid`, `errors`).
  - Başlık alan adı veya Türkçe etiket olabilir; `sys_class_name` sütunu satırın sınıfıdır. Seçim değeri Türkçe etiketiyle, referans adla, evet/hayır Türkçe yazılabilir.
- `POST /api/v1/imports` (CSRF, `idempotency_key` zorunlu, isteğe bağlı `note`): dosyayı yeniden doğrular, geçerli satırları toplu iş altında oluşturma isteği yapar → `202 {"id", "row_count", "skipped_count"}`. Aynı anahtar aynı işi döndürür.
- `GET /api/v1/imports/{id}` (isteğe bağlı `status` süzgeci): `counts` (`pending | created | duplicate | needs_decision | rejected`), `done`, satır sonuçları (`row_no`, `name`, `status`, `result_ci`, `result_ci_name`, `result_note`).
- Hatalar: `413 dosya_cok_buyuk` (2 MB), `413 istek_cok_buyuk` (gövde 5 MB), `422 bos_dosya`, `422 csv_bozuk`, `422 cok_satir` (5000), `422 satir_yok`, `422 ad_sutunu_yok`, `422 gecerli_satir_yok`, `422 sinif_yok` (varsayılan sınıf), `422 idempotency_key_yok`, `403 yetki_yok`.
- Var olan CI güncellenmez: kimliği var olan CI'a denk gelen satır `duplicate` olur ve o CI'ı gösterir. Aynı dosyada iki satır aynı CI'sa ilki açılır, ikincisi `duplicate` olur (satırlar sırayla işlenir).

### Sahiplik onayı (ADR-0027)

- `GET /api/v1/attestation/summary`: kapsamdaki CI sayıları duruma göre (`not_reviewed`, `valid`, `due_soon`, `expired`, `rejected`), sahipsiz sayısı, onay oranı, kişinin kendi CI'ları (`mine`), politikalar (`where_label` Türkçe), `user.mapped`, `can_attest`.
- `GET /api/v1/attestation/items?view=mine|invalid|rejected|orphan&q=&limit=&offset=`: aciliyet sırasıyla CI'lar (durum, geçerlilik sonu, son onay, sorumlu, bekleyen istek). Okuma izni olmayan sınıfın CI'ı listelenmez.
- `POST /api/v1/attestations` (CSRF, `idempotency_key`, `attest` izni): `{"items": ["<sys_id>", …] (1–200), "decision": "attested" | "rejected", "reason": "not_owner" | "not_exists" | "data_wrong", "note": "…"}` → `202 {"accepted": [{"ci", "request"}], "skipped": [{"ci", "reason"}]}`. Ret neden ve gerekçe ister. Uygun olmayan CI atlanır (kapsam dışı, sorumlu değil, bekleyen istek, bulunamadı); hiçbiri uygun değilse `409 onaylanacak_ci_yok` (ayrıntıda nedenler). Oturum `ref.sys_user`'a eşlenemezse `403 kullanici_kaydi_yok`.
- `GET /api/v1/attestation-requests?ids=a,b,…`: isteklerin durumu (`pending | applied | rejected`) ve uzlaştırıcının notu.
- CI ayrıntısında `attestation`: durum, politika, son onay (kişi adı, tarih), geçerlilik sonu, sorumlular, son istekler, açık ret anomalisi, `can_attest`, `blocker` ve `blocker_code`.

### Etki analizi (ADR-0030)

- `GET /api/v1/ci/{sys_id}/impact?depth=6` (1–10): `upstream` (bu CI düşerse etkilenenler) ve `downstream` (bağımlılıkları). Her biri `nodes` (sys_id, ad, sınıf, düzey, ilişki tipi, `phrase` (bağımlı ucun Türkçe fiili), `via`/`via_name` (aracı CI), `service`, `production`, `retired`, `criticality` (hizmette iş kritikliği; alan görülebiliyorsa)), `services`, `hidden` (okuma izni olmayan CI sayısı; adları sızmaz), `truncated` (500 düğüm sınırı).
- `summary`: etkilenen hizmet ve üretimdeki hizmet sayısı; `highest_criticality` (etkilenen hizmetlerin en yüksek iş kritikliği, etkisi ve hizmeti; P1.4 eşlemesi, ADR-0064) ve `text` (tek cümle özet). Kritiklik yalnız görülebilen hizmetlerden hesaplanır. Okunabilirlik koşullu okumayı da uygular: koşullu okuyucu kendi CI'ının etkisini görür.
- Yön `metadata/relationship_types.yaml` → `impact` (`parent` | `child` | `none`); yürüyüş döngüsüzdür.

### Sistem durumu (ADR-0032)

- `GET /api/v1/system/status` yalnızca `platform` okuma izniyle çağrılabilir (Platform operatörü, Veri sorumlusu, Denetçi); izni olmayan 403 alır. `/api/v1/me` → `can.system`.
- Yanıt:
  - `overall` ve `overall_label`: `off` dışındaki en kötü durum;
  - `counts`;
  - `components`: her biri `id`, `label`, `state` (`ok` | `warn` | `bad` | `off`), `state_label`, `summary`, `items` (`label`/`value`) ve `note`.
- Bileşenler:
  - `api`, `database`, `migrations`, `kafka`, `opensearch`;
  - servisler: `svc_requests`, `svc_ingest`, `svc_indexer`, `svc_connector`, `svc_gateway`;
  - `outbox`, `queues`, `sources`.
- Kafka'nın durumu onu kullanan servislerin nabzından okunur; API Kafka'ya bağlanmaz.

### Yönetim paneli ve teknik belgeler (ADR-0033)

- `GET /api/v1/admin/attention`: kişinin karar vermesi gereken bekleyen işler; yalnızca izni olduğu işler sayılır. Her öğe `id`, `label`, `count`, `href` (arayüz yolu), `hint` ve `tone` (`bad` | `warn` | `info`) taşır; önem ve sayı sırasıyla döner. Öğeler:
  - `queue` (eşleştirme kuyruğu), `schema_review` (onay bekleyen, hazırlayan kendisi değil), `schema_publish`, `schema_draft` (kendi taslağı);
  - `staleness` (emekliye ayırma adayı), `unauthorized` (yetkisiz değişiklik), `credentials` (14 gün içinde süresi dolacak bağlayıcı kimliği), `breaker` (devre kesicisi açık kaynak);
  - `attestation` (kişinin onayını bekleyen CI), `system` (sistem durumu `warn` veya `bad`).
- `GET /api/v1/admin/readiness` (C1.8, ADR-0089): teslim denetimi. Herhangi bir yönetim izni yeter (görev, şema, politika, yetki, platform okuma, denetim); okuyucu `403 yetki_yok`. Yanıt:
  - `items`: her öğe `id`, `group`, `title`, `status` (`ok` | `warn` | `todo` | `info`), `detail` (tek cümle, yalnız sayı), `role` (düzeltecek rol) ve `href` (düzeltmenin yapıldığı ekran) taşır.
  - Denetimler: `sources`, `source_health`, `credentials`, `identification`, `reference`, `roles`, `four_eyes`, `task_channel`, `notifications`, `quality`, `campaign`, `lifecycle`, `freeze`, `pending_sets`, `grc`, `backup`.
  - `summary`: `{ok, warn, todo, info, total}`; `total` bilgi satırlarını saymaz.
- `/api/v1/me` → `can`: arayüz görev kartlarını bununla açar veya kilitler (`create_ci`, `relate`, `review_match`, `retire`, `schema_draft`, `schema_approve`, `connector_read`, `connector_admin`, `anomaly_review`, `iam_admin`, `audit_read`, `system`, `rules_admin`, `license_write`, `list_view`, `reference` …). Asıl yetki denetimi her uç noktadadır.
- `GET /api/v1/docs`: teknik belgeler (`docs`) ve ADR'ler (`adrs`), her biri `name` ve `title`.
- `GET /api/v1/docs/{ad}`: `{"name", "title", "markdown", "base"}`. Ad `06-guvenlik`, `adr/0033-…` ya da `adr/README` biçimindedir; geçersiz ad `400 gecersiz_belge`, olmayan belge `404 bulunamadi`. Oturum gerekir.
- Kullanım kılavuzu API'den gelmez: `apps/web/content/guide.json` statik içeriktir (`docs/kilavuz` → `tools/build_guide.py`).

### Yönetişim görevleri (ADR-0035)

- `GET /api/v1/tasks?view=mine|all|unassigned|attention&state=open|closed|all&q=`: `mine` herkese (kişiye ve grubuna atanan); diğerleri Konfigürasyon yöneticisi ve Denetçi. Öğe: `number`, `kind`, `title`, `ci`, `assignee` (kişi, grup, dayanak), `due_at`, `overdue`, `channel`, `delivery_status`, `external_number`, `external_closed`, `state`, `outcome`; `counts`.
- `GET /api/v1/tasks/{sys_id}`: ayrıntı, `events`, `can_complete`, `can_cancel`, `outcomes`. Görme yetkisi yoksa 404.
- `POST /api/v1/tasks` (`task_admin`, `idempotency_key`): `{title, description?, ci_sys_id?, assignee: {mode: auto|user|group, sys_id?}, due_days (1–365), channel?}` → 201 `{sys_id, number, basis, channel, message}`. `auto` CI ister (sahip → yöneten → destek grubu; yoksa `unassigned`).
- `POST /api/v1/tasks/{sys_id}/complete`: `{outcome: confirmed|corrected|not_applicable|rejected, note}` (sorumlu, grubunun üyesi veya Konfigürasyon yöneticisi; `confirmed` dışında açıklama ≥ 10 karakter). `POST /api/v1/tasks/{sys_id}/cancel`: `{reason}` (yalnızca Konfigürasyon yöneticisi).
- `GET /api/v1/task-channels`: kanallar (tür, yaşam döngüsü, varsayılan, ayar, açık ve teslim edilemeyen sayısı) ve görev çalışanının durumu. `PATCH /api/v1/task-channels/{name}`: `{is_default?, lifecycle?, settings?: {table, close_state, cancel_state, closed_states, default_group}, reason}`; ayar doğrulanır, denetim izine yazılır.
- ServiceNow tarafı (görev çalışanı, Table API): `POST /api/now/table/<tablo>` yalnızca standart alanlarla, `GET …?sysparm_query=correlation_id=<görev>` (tekillik), `GET …/<sys_id>` (eşitleme), `PATCH …/<sys_id>` (`state`, `close_notes`).
- `POST /api/v1/tasks/bulk-complete` `{ids (≤200), note?}`: seçilen görevler "Doğrulandı / yapıldı" kararıyla kapanır (ADR-0060). Her görev ayrı denetlenir; dönen `{done, skipped: [{id, number?, reason}], message}`. Görünmeyen görev "bulunamadı"; kapalı ve bulgu görevi atlanır.
- Kanal devri (`task_admin`, gerekçe ≥ 10 karakter, ADR-0060): `GET /api/v1/task-channels` her ServiceNow kanalı için `handover: {step: start|move|moving|retire|done, state, findings, stats}` döner. `stats` alanları: açık, görevi göremeyecek sorumlu, e-postasız, taşınmayı bekleyen, taşınamayan, son 30 günde Evren'de karar ve ServiceNow'da kararsız kapatma.
  - `POST /api/v1/task-channels/{name}/handover` `{reason}`: Evren varsayılan olur, kanal devrediliyor olur.
  - `POST /api/v1/task-channels/{name}/transfer` `{reason}` → `{requested}`: açık görevler taşınmak üzere işaretlenir. Kanal devrediliyor değilse `409 devir_baslamadi`.
  - `PATCH …` `lifecycle` geçişi kurallıdır. İhlalde `409 gecis_yapilamaz` döner (açık görev varken emekli, taşıma sürerken geri alma). Ayarda `transfer_state` (varsayılan `7`).
  - ServiceNow tarafında taşıma: `PATCH …/<sys_id>` `{state: <transfer_state>, close_notes}`.

### Sihirbazlar (ADR-0038)

- `GET /api/v1/integrations` (`connector_admin`): bağlayıcı kataloğu (rol, kimlik türü ve alanları, seçenekler, adres örneği, varsayılan zamanlama, veri kaynağının yaşam döngüsü, mevcut örnekler) ve yarım kalan kurulumlar (kimliği verilmiş, çalıştırıcıda görünmeyen).
- `POST /api/v1/integrations/plan` (`connector_admin`): `{name, connector, url?, user?, token_file?, password_file?, tenant_id?, client_id?, client_secret_file?, scope?, ca_file?, gateway_token_file, schedule_choice: default|custom|manual, schedule?, schedule_mode, page_size?, api_release?, lookback_days?, max_runtime_minutes}` → `{yaml, secrets: [{key, path, what}], schedule, next_runs, warnings}`. Çalıştırıcının kurallarıyla doğrulanır (`yapilandirma_gecersiz` 422); sır değeri alanı yoktur; **saklanmaz**.
- `GET /api/v1/integrations/{name}` (`connector_admin`): `steps` (`data_source`, `credential`, `instance` — bildirildi mi, çalıştırıcı canlı mı —, `run`), `complete`, `started`.
- `POST /api/v1/schema/change-sets/validate` (`schema_draft`): `{changes}` → `{ok, errors, changes (açıklamalar), impact}`; kaydetmez.

### Bağlayıcı çalıştırma (ADR-0021, ADR-0091)

- `POST /api/v1/sources/{ad}/run-requests` (`connector_admin`): `{instance, mode: snapshot|delta, since?, note?, from_archive_run?, idempotency_key}` → 202 `{id, status: pending, …}`. Örnek başına tek etkin istek (409 `etkin_istek`); örnek yoksa, devre dışıysa ya da çalıştırıcısı görülmüyorsa 422.
- **Arşivden yeniden işleme (C1.9c):** `from_archive_run` aynı kaynağın, ham yük arşivi yazılmış çalışmasının kimliğidir; yalnız `snapshot` ile. Arşiv yoksa 422 `arsiv_yok`. Kaynağa bağlanılmaz; çalıştırıcı arşivi kendi kökünde bulur ve bugünkü eşlemeyle işler. API dosya yolu kabul etmez, arşivi okumaz.
- `GET /api/v1/sources` her kaynağın istek geçmişinde arşivin içeriksiz özetini (`summary.archive`: `records`, `segments`, `completed`) ve isteğin `from_archive_run` alanını verir.
- `POST /api/v1/run-requests/{id}/cancel`: bekleyen isteği iptal eder.

### Seçim listeleri ve referans verileri (ADR-0090)

- Seçim değeri değişiklik setiyle değişir: `add_choice` `{value, label_tr, label?, dependent_value?, sequence?}`,
  `modify_choice` `{value, label_tr?, label?, sequence?, inactive?, aliases?}`. Kod ve üst değer değişmez (422).
  Doğrulamada `impact[]` her işlem için `ci_count` (değeri kullanan CI), `mapped_ci_count` (eşlenince değişecek CI),
  `notes` (Türkçe) ve `high` (100'ü aşan değişiklik) taşır. Yalnız `modify_choice`'tan oluşan yayımlanmış set
  `POST …/{id}/revert` ile geri alınır.
- `GET /api/v1/choices/{tablo}/{alan}/unlisted` (CI okuma): listede olmayan değerler. Yanıt `{label, depends_on,
  values: [{value, count, parent, suggestion, suggestion_label}], total_values, unlisted_cis, inactive_in_use}`.
  Seçim listesi olmayan alan ya da bilinmeyen tablo `404`.
- `GET /api/v1/refdata` (CI okuma): tablo başına `{table, label, singular, total, evren, servicenow, inactive, conflicts,
  pending, can_deactivate, fields}`; `can_write`, `note`. Tablolar: `sys_user_group`, `cmn_location`,
  `cmn_department`, `cmn_cost_center`, `core_company`; başka tablo `404`.
- `GET /api/v1/refdata/{tablo}?q&source=evren|servicenow&limit&offset`: satırlar, başvuruların görünen adı
  (`<alan>_display`), `source_label`, `editable` (yalnız Evren satırı), `used_by` (bağlı, emekli olmayan CI), `conflict`
  (aynı ad ServiceNow'dan da geliyor), `pending` (bekleyen istek).
- `GET /api/v1/refdata/{tablo}/{sys_id}/history`: istekler; her biri `action`, `changes [{field, label, value}]`
  (başvuru adıyla), `reason`, `requested_by`, `requested_at`, `status` (`pending`/`applied`/`rejected`), `result_note`.
- `POST /api/v1/refdata/{tablo}` (`reference/write`, CSRF) `{values, reason (10–2000)}` → `202 {sys_id, request,
  message}`. Başvurular adla (kişi kullanıcı adıyla) verilir. Hatalar: `422 gecersiz_alan` (tanımsız alan, bulunamayan
  başvuru, geçersiz e-posta), `409 ayni_ad`.
- `PATCH /api/v1/refdata/{tablo}/{sys_id}` `{values?, active?, reason}` → `202`. ServiceNow satırı `409
  servicenow_kaydi`; etkinlik sütunu olmayan tabloda `active` `422 pasiflestirilemez`; boş istek `422 bos_istek`.
- `POST /api/v1/refdata/{tablo}/import` `{csv, reason, apply}`: `apply: false` önizleme (hiçbir şey yazmaz),
  `apply: true` yeni ve Evren satırı güncellemelerini tek işlemde, ortak `batch_id` ile istek yapar. Yanıt `{counts
  (create, update, unchanged, servicenow, duplicate, invalid), rows (ilk 500), total_rows, message}`; okunamayan dosya
  `422 gecersiz_csv`.
- `/api/v1/me` → `can.reference`: referans verisi girişi (Konfigürasyon yöneticisi).

### Denetim izi (ADR-0039)

Okuma `audit/audit_read`, doğrulama ve inceleme `audit/audit_review` ister (ikisi de Denetçi). Süzgeçler: `since`, `until` (en çok 366 gün; varsayılan son 7 gün), `source` (`security`/`ci`/`task`/`itsm`; `itsm` süreç kaydı geçmişi, ADR-0082), `category`, `action`, `actor`, `outcome` (`allow`/`deny`), `object`, `request_id`, `ip`, `q`.

- `GET /api/v1/audit/catalog`: akışlar, kategoriler, bilinen olay türleri (Türkçe ad ve kategori).
- `GET /api/v1/audit/events?…&cursor=&limit=` → `{items, next, total (ilk sayfada; 10.000 üstü "10.000+"), since, until}`. Olay: `key`, `source`, `id`, `at`, `actor`, `action`, `action_label`, `category`, `object`, `object_link`, `outcome`, `client_ip`, `request_id`, `detail`, `masked`.
- `GET /api/v1/audit/events/{source}/{id}`: olay + `seal` (dönem, son doğrulama) + `related` (aynı istekteki olaylar).
- `GET /api/v1/audit/summary?since&until`: akış ve kategori başına sayı, ret sayısı, en çok ret alan ve en etkin kişiler.
- `GET /api/v1/audit/export?…&format=csv|ndjson`: en çok 50.000 kayıt (`X-Evren-Truncated`); CSV `;` ayraçlı, UTF-8 BOM'lu, formül korumalı. Aktarmanın kendisi `audit_export` olayıdır.
- `GET /api/v1/audit/integrity`: akış başına son mühür, gecikme, son kendiliğinden/elle doğrulama, son 30 günün sorunlu doğrulamaları. `GET /api/v1/audit/seals?stream&limit`: son mühürler ve son doğrulama sonucu.
- `POST /api/v1/audit/seals/verify` `{since, until, stream?}` (en çok 92 gün) → `{checked, failed, ok, message, problems}`; her mühür için `audit.seal_check` kanıtı ve `audit_verify` olayı.
- `GET /api/v1/audit/reviews` → `{items, due, every_days, suggested}`. `POST /api/v1/audit/reviews` `{period_start, period_end, outcome: no_findings|findings, note (10–4000), idempotency_key}` → `201`; mühürler önce doğrulanır, mühür sorunu varken `no_findings` → `422 muhur_sorunu`.

### Bildirimler, platform uyarıları ve metrikler (ADR-0040)

- `GET /api/v1/notifications?unread_only&before&limit` → `{items, next, unread, critical_unread}`: bana, grubuma ve rollerime (son 90 gün). `GET /api/v1/notifications/count`. `POST /api/v1/notifications/read` `{ids}`, `POST /api/v1/notifications/read-all` (yalnızca görünen bildirimler).
- `GET /api/v1/notifications/routes` (`platform` okuma): yönlendirmeler, kanal durumu (Teams'in yalnızca hedef adları), roller, gruplar, teslim sorunları. `PUT /api/v1/notifications/routes` `{audience_kind: role|group, audience, channel: email|teams, target, min_severity, active}` ve `POST /api/v1/notifications/test` `{audience_kind, audience}` (`ops_admin`; denetim olayı).
- `GET /api/v1/ops/alerts?view=active|history` (`platform` okuma): uyarılar, öneri, onay, kural kataloğu. `POST /api/v1/ops/alerts/{sys_id}/ack` `{note (10–1000)}` (`ops_admin`; yalnızca ateşlenmiş ve bir kez; `409 onaylanamaz`).
- `GET /metrics` (Prometheus metin biçimi 0.0.4): yalnızca `EVREN_METRICS_TOKEN_FILE` tanımlıysa, `Authorization: Bearer`; yoksa 404, yanlışsa 401.

### Evren MCP sunucusu ve öneriler (ADR-0043)

- `POST /mcp`: MCP Streamable HTTP, JSON-RPC 2.0. Yöntemler `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`. Entra'da `Authorization: Bearer` (erişim belirteci) zorunludur; çerez kabul edilmez. Araçlar ve sınırlar `docs/09-mcp-sozlesmesi.md`'dedir.
- `POST /api/v1/proposals` `{kind: ci_update|match_decision, target, payload, rationale, model, prompt_version, input_summary, idempotency_key}` (kurum MCP uygulamasının REST adaptörü; `cmdb_ci` okuma). Aynı anahtar aynı öneriyi döner (`200 replayed`).
- `GET /api/v1/proposals?status=pending|decided`: öneriler, özet, gerekçe, model ve `can_decide`.
- `POST /api/v1/proposals/{id}/decide` `{decision: accept|reject, note (10–2000)}`. Kabul, kararı verenin yetkisiyle uygulanır. Kendi öneriniz için `409 kendi_oneriniz`, karar verilmiş öneri için `409 karar_verilmis` döner. Uygulanamazsa `409 uygulanamadi` döner ve öneri "uygulanamadı" olarak kaydedilir.

### ServiceNow replikası (ADR-0042)

- `GET /api/v1/replica` (`platform` okuma veya `replica_admin`): mod, tur sınırı, çalışanın canlılığı ve bağlantısı, durum sayıları (eşit, bekliyor, çelişki, hata, dışarıda), gölge sonuçları, ilişkiler, bekletilen/onaylı tur, son 10 çalışma, kapsam (sınıf, CI sayısı), `shadow_done`, `can_admin`.
- `GET /api/v1/replica/items?view=attention|conflict|error|shadow|excluded|in_sync&limit&offset`: CI, durum, gölge sonucu, ServiceNow'un bulduğu sys_id, neden, gönderilmeyen alanlar.
- `PUT /api/v1/replica/settings` `{mode: off|shadow|active, max_changes (1–100000), note (10–1000)}` (`replica_admin`; etkin moda geçiş tamamlanmış gölge turu ister, yoksa `409 golge_gerekli`).
- `PUT /api/v1/replica/scope/{sınıf}` `{enabled, note}` (`replica_admin`; listede olmayan sınıf `404`).
- `POST /api/v1/replica/runs/{id}/approve` `{note}` (`replica_admin`; yalnızca bekletilen tur, bir kez; `409 onaylanamaz`).
- `POST /api/v1/replica/items/{sys_id}/resolve` `{action: accept|exclude|retry, note}` (`replica_admin`; `accept` yalnızca ServiceNow'un bir kayıt bulduğu çelişkide ve kayıt başka bir Evren CI'ına eşli değilse — aksi `409 baska_ci_eslesik`).
- Hepsi denetim izine yazılır; değişiklikten sonra sn-sync `NOTIFY evren_replica` ile uyandırılır. ServiceNow'a API yazmaz.

### Kalite kuralları, bulgular ve CMDB sağlığı (ADR-0037)

Okuma: CI okuma izni (`cmdb_ci` / `read`); okunamayan sınıftaki CI'ın bulgusu listelenmez. Yazma: Konfigürasyon yöneticisi (`governance` / `task_admin`). Yazma uç noktaları CSRF başlığı ister.

- `GET /api/v1/quality/health`: son ölçüm (`overall`, `grade`, `dimensions` → `score`, `grade`, `metrics`: `label`, `good`, `total`, `pct`, kural ölçümünde `rule`, `open`, `excepted`), `measured_at`, `stale` (2 saatten eski), son 30 günün günlük `trend`'i, `findings` (açık, istisna, ayıklama). Ölçüm yoksa `measured: false`.
- `GET /api/v1/quality/rules`: kurallar (tür, kapsam, boyut, önem, sıklık, açık/istisna/ayıklama sayısı, son değerlendirme, durum) ve kataloglar: `kinds`, `dimensions`, `severities`, `intervals`, `roles`, `relationship_types`, `templates`, `classes`.
- `GET /api/v1/quality/rules/{sys_id}`: ayrıntı, son 20 değerlendirme (`status`: done, failed, inconclusive), izinli geçişler. `GET /api/v1/quality/fields?class=`: sınıfın sözlük alanları.
- `POST /api/v1/quality/rules/preview`: `{check_kind, params, scope_class, scope_query?, rule?}` → `{valid, in_scope, matched, by_basis, people, groups, sample (why ile), inconclusive, partial}`; geçersiz kural 200 `{valid: false, problem}`.
- `POST /api/v1/quality/rules` (`idempotency_key`): `{name, description?, check_kind, params, scope_class, scope_query?, dimension, severity, open_task, task_title, task_instructions?, due_days (1–180), channel?, exception_days (1–730), max_findings (1–50 000), interval_hours (1|6|24|168), activate}` → 201. Hatalar: `kural_gecersiz`, `kanal_yok` (422), `ad_var` (409).
- `PATCH /api/v1/quality/rules/{sys_id}`: düzenleme (yalnızca taslak/duraklatılmış) ve/veya `{state, reason (≥ 10)}`. `POST /api/v1/quality/rules/{sys_id}/run`: `{reason}` → 202.
- `GET /api/v1/quality/findings?rule=&ci=&state=current|open|excepted|resolved|all&triage=&dimension=&q=`: bulgular (CI, kural, neden `text`, son görev, istisna) ve sayılar. `GET /api/v1/quality/findings/{sys_id}`: ayrıntı ve bütün görevleri, `can_except`, `can_reopen`.
- `POST /api/v1/quality/findings/{sys_id}/exception`: `{reason (≥ 10), days (1–730)}`; açık görevi iptal edilir. `POST /api/v1/quality/findings/{sys_id}/reopen`: `{reason}`; istisnayı kaldırır veya ayıklamayı bitirir.
- GRC'ye bağlı kural (C1.7, ADR-0088):
  - Sorumlunun `not_applicable` kararı istisna değil istisna talebidir; bulguda `exception_request {by, at, note}` döner. Listede `requested=true` süzgeci ve `counts.requested` vardır. Talep varken kural yeni görev açmaz.
  - `exception` gövdesinde `grc_exception` (GRC politika istisnası kodu, `^[A-Za-z0-9._-]{2,40}$`) zorunludur; yoksa 422 `grc_istisna_gerekli`.
  - Kod GRC yansımasına karşı denetlenir; hatalar 422 ile döner: `grc_istisna_yok`, `grc_istisna_onayli_degil`, `grc_istisna_baska_kontrol`, `grc_istisna_suresi_doldu`.
  - Süre GRC'deki bitişi aşmaz. Yansıma hiç eşitlenmemişse kod yalnız biçimce denetlenir ve yanıt `grc_verified: null` döner.
  - Kodsuz eski istisnaya kod eklenebilir. `reopen` talebi reddeder.
  - Ayrıntıda şunlar döner: `grc {id, label}`, `grc_exceptions` (bu kontrole bağlı onaylı istisnalar), `grc_sync {synced_at, items, error}`.
- Kural görevinde (`kind: finding`) `GET /api/v1/tasks/{sys_id}` → `finding` (kural, neden, istisna süresi) ve kararlar: Düzeltildi, Geçerli değil (süreli istisna), Reddedildi (sorumlusu ben değilim). `GET /api/v1/ci/{sys_id}` → `findings`.

### Maruziyet (ADR-0062)

> Devredildi, öntanımlı olarak kapalı: `410 devredildi` (ADR-0096). Aşağısı başvuru içindir.

Yalnız kısıtlı veri okuyucuları (Güvenlik okuyucu, Denetçi; `restricted` hassasiyet). Yetkisiz istek `403 yetki_yok`; ret ve her gösterim `audit.security_event` `restricted_read` (`resource: exposure`). Satırlar CI okuma süzgecinden geçer (sınıf ve ABAC). Yazma yoktur.

- `GET /api/v1/exposure?band=medium&q=&limit=200`: `band` en düşük kademe (`critical`, `high`, `medium`, `low`, `none`; geçersiz → `400 gecersiz_kademe`). Yanıt:
  - `policy`: görev eşiği, gözlem tazeliği (gün), kademe süreleri, duruş kaynağı rolü;
  - `health`: duruş kaynağı rolünün son çalışmaları (`ok` / `kesin değil`);
  - `counts`: kademe başına CI sayısı, `stale` (bayat gözlem) ve `unknown` (veri yok);
  - `items`: kademe, duruş (düzey, puan, kritik/yüksek zafiyet sayısı, gözlem), öncelik (P1.4; taşıdığı hizmetin iş kritikliği × kademe), belirleyen hizmet, sahip, destek grubu, maruziyet görevi (numara, durum, son tarih, süresi geçti mi). Sıra: kademe, öncelik, ad.
- `GET /api/v1/me` → `can.exposure`: liste ve sekme görünürlüğü.
- Maruziyet görevi (`source: exposure`, `kind: finding`): başlık "Güvenlik bakımı gerekiyor — <CI>", metin genel; kararlar yalnız "Bakım yapıldı" (`corrected`; sonraki tarama doğrular, hâlâ gerekiyorsa yeni görev açılır) ve "Reddedildi" (`rejected`). Başka karar `422 gecersiz_karar`. Kademe düşünce görev çalışanı kapatır (`resolved`), CI emekliye ayrılınca iptal eder.
- Defender bağlayıcısı: zafiyet sayıları için uygulama izni `Vulnerability.Read.All` (yalnız okuma). İzin yoksa sayılar bilinmiyor kalır, makine envanteri yine gelir.

### Zamanlanmış kampanyalar (ADR-0036)

Okuma: Konfigürasyon yöneticisi (`task_admin`) veya Denetçi (`audit_read`); yazma yalnızca Konfigürasyon yöneticisi. Yazma uç noktaları CSRF başlığı ister.

- `POST /api/v1/campaigns/preview`: `{scope_class, scope_query?, campaign?}` → `{valid, in_scope, by_basis: {owned_by, managed_by, support_group, unassigned}, people, groups, already_open, sample}`. Geçersiz koşul 200 `{valid: false, problem}`.
- `GET /api/v1/campaigns`: kampanyalar (tür, kapsam, sıklık, `next_run_at`, açık/süresi geçen/kapanan görev sayısı, durum), `kinds`, `frequencies`, `classes` (kapsam seçimi için sınıf ağacı), `can_admin`.
- `GET /api/v1/campaigns/{sys_id}`: ayrıntı, son 20 çalışma (`trigger`, `status`, `in_scope`, `created`, `already_open`, `unassigned`, `note`), izinli geçişler (`transitions`).
- `POST /api/v1/campaigns` (`idempotency_key`): `{name, kind: attestation|access_review|checklist, title, instructions?, scope_class, scope_query?, frequency: monthly|quarterly|semiannual|annual | schedule (cron), due_days (1–180), channel?, max_tasks (1–20 000), activate}` → 201 `{sys_id, state, next_run_at, message}`. Hatalar: `kampanya_gecersiz`, `siklik_gerekli`, `kanal_yok` (422), `ad_var` (409).
- `PATCH /api/v1/campaigns/{sys_id}`: düzenleme (yalnızca taslak veya duraklatılmış; aksi 409 `duzenlenemez`) ve/veya `{state: active|paused|retired, reason (≥ 10)}`; izinsiz geçiş 409 `gecis_yok`.
- `POST /api/v1/campaigns/{sys_id}/run`: `{reason (≥ 10)}` → 202 `{run}`; yalnızca etkin kampanya (409 `etkin_degil`), bekleyen çalışma varken 409 `calisiyor`. Görev çalışanı bir sonraki turunda yürütür.
- `GET /api/v1/tasks?campaign=<sys_id>`: kampanyanın görevleri.
- Kontrol listesi (ADR-0087): `POST` ve `PATCH` gövdesinde `checklist` (en çok 15 madde, her biri 5–300 karakter, tekrarsız; hatalı ise 422 `kontrol_listesi`). Ayrıntı ve listede `checklist` ve `reviews` (verilen teyit sayısı). `GET /api/v1/campaigns` → `templates` (ör. `uygulama-gozden-gecirme`: tür, kapsam sınıfı, sıklık, süre, maddeler).

### Uygulama sahibinin gözden geçirmesi (ADR-0087)

Kontrol listeli kampanyanın görevi yalnız bu uçlarla teyit edilir. `POST /api/v1/tasks/{sys_id}/complete` bu görevde `confirmed` ve `corrected` için 409 `gozden_gecirme_gerekli` döner; `not_applicable` ve `rejected` açıktır. Toplu kapatma bu görevleri gerekçesiyle atlar. `GET /api/v1/tasks/{sys_id}` → `review: {required, items, can_review, done}`.

- `GET /api/v1/tasks/{sys_id}/review`: `task` (numara, durum, son tarih, açılış), `campaign` (başlık, yönerge), `ci`, `checklist`, `statement` (beyan metni), `changes` (görev açıldıktan sonra istenen alan düzenlemeleri ve ilişki ekleme/kaldırma, durumlarıyla; görülemeyen CI'ın adı gelmez), `review` (verilmişse kanıt), `can_review`, `blocker`. Görevi görebilen herkes okur. Kontrol listeli değilse 404 `gozden_gecirme_yok`.
- `POST /api/v1/tasks/{sys_id}/review` (CSRF, `idempotency_key`): `{checked: [madde sırası, 0'dan], acknowledged: true, note?}` → 201 `{sys_id, task, outcome, snapshot_sha256, reviewed_at, attestation, message}`. Yalnız görevin sorumlusu (kişi ya da grubun üyesi; aksi 403 `kisisel_beyan`). Hatalar: 422 `eksik_madde` (işaretlenmeyen maddeler), 422 `beyan_gerekli`, 409 `kapali`. Kanıt `gov.task_review` satırıdır (değiştirilemez): kişi, an, maddeler, beyan, kaydın anlık görüntüsü (görülebilen alanlar ve ilişkiler) ve SHA-256 özeti, değişiklikler. Sonuç değişiklik varsa `corrected`, yoksa `confirmed`. Teyit eden sahiplik onayı kapsamındaki sahipse onay isteği de yazılır. Denetim izinde `task_review`.
- Kampanya kontrolü (`GET /api/v1/controls`, GRC kanıt dosyası): kontrol listeli kampanyada `provenance.counts.reviews` ve kanıt dosyasında `reviews` (kişi, an, sonuç, `checklist` "5/5", değişiklik sayısı, `snapshot_sha256`; en çok 2000).

### Kullanıcılar ve roller (ADR-0034)

Okuma: Yetki yöneticisi (`iam_admin`) veya Denetçi (`audit_read`); yazma yalnızca Yetki yöneticisi. Yazma uç noktaları CSRF başlığı ister.

- `GET /api/v1/iam/roles`: rol–yetki matrisi. Her rol için `elevated`, `machine`, kalıtılan roller (`contains`), kalıtılanlar dahil izinler (`permissions`: `resource`, `operation`, Türkçe adları, `from`), birleşemediği roller (`sod`), atama sayıları (`holders`); `policy` (süre sınırları, en kısa gerekçe, kişi kimliği türü).
- `GET /api/v1/iam/people?q=&role=&status=active|inactive|all&expiring=true&limit=&offset=`: kişiler ve rolleri (doğrudan ve grup yoluyla; süre, veren, gerekçe), `can_sign_in` (Entra kimliği var mı).
- `GET /api/v1/iam/people/{sys_id}`: kişi, grupları (her grupta `source` ve `grants_roles`: ServiceNow üyeliği rol vermez, ADR-0091), yetki geçmişi; `is_me`.
- `POST /api/v1/iam/people` (`idempotency_key`): `{user_name, name, email?, entra_oid?}` → 201. Kişi Evren kaynaklı açılır; aynı kullanıcı adı veya Entra kimliği 409.
- `PATCH /api/v1/iam/people/{sys_id}`: `{name?, email?, entra_oid?, clear_entra_oid?, active?, reason?}`. ServiceNow/Entra kaynaklı kişide yalnızca Entra kimliği (422 `kaynak_kisi`). Entra kimliği değişikliği ve pasifleştirme gerekçe ister; eski kimliğe verilmiş doğrudan roller geri alınır (`revoked`). Kendi kaydı 403.
- `GET /api/v1/iam/groups?q=` ve `PATCH /api/v1/iam/groups/{sys_id}` (`{entra_group_id, reason}`): grup ve Entra grup kimliği; rolü olan grubun kimliği değiştirilemez (409).
- `POST /api/v1/iam/grants` (`idempotency_key`): `{principal_type: user|group, target: sys_id, role, expires_at?, justification}` → 201 (`renewed`: aynı rol yenilendi). Hatalar: `gerekce_gerekli`, `makine_rolu`, `sure_gerekli`, `sure_uzun`, `bitis_gecmiste`, `entra_kimligi_yok`, `grup_kimligi_yok`, `kisi_pasif`, `kendine_rol` (403), `gorevler_ayriligi` (409).
- **Müşteri personeli** (T1.4, ADR-0102): Müşteri görüntüleyici rolü (`iam.role.customer`) yalnız izin listesindeki uçlara erişir: `/api/v1/me`, `/api/v1/meta/classes`, `/api/v1/ci` (liste, ayrıntı, `columns`, `customers`, `export`), ilişki haritası ve etki (`/api/v1/ci/{id}/graph`, `/impact`; paylaşılan altyapı yalnız adı, sınıfı ve operasyonel durumuyla, `shared: true`), `/api/v1/search`, `/api/v1/cmdb/overview`, bildirimler (yalnız kişiye gönderilen ve okunabilen CI'la ilgili olanlar), kendi liste görünümleri ve Table API okuma. MCP müşteri personeline kapalıdır (T1.5). Başka her uç `403 musteri_kapsami_disi`. `/api/v1/me` yanıtında `customer: true` döner; CI ayrıntısı müşteriye yalnız CI'ın verisiyle döner (öznitelikler değer kaynağı olmadan, ilişkiler, bağımlılar, ağ, sertifika, yaşam sonu; `customer: true`), ilişki haritasında geçmiş an (`at`) 403'tür (T1.6). Okuma koşulu `company in $user.company`. Müşteri rolü personel rolüyle birleşmez: rol verilirken `409 gorevler_ayriligi`, her istekte `403 gorevler_ayriligi`.
- `POST /api/v1/iam/grants/revoke`: `{principal_type, target, role, reason}`; kendi rolü 403, olmayan atama 404.
- `GET /api/v1/iam/events?limit=`: rol verme, yenileme, geri alma ve kişi değişiklikleri (yapan, kime, rol, süre, gerekçe).
- `/api/v1/me` → `can.iam_read`, `can.task_admin`. Veritabanı rolleri her istekte okunur; verilen veya geri alınan rol bir sonraki istekte geçerlidir.

### Yerel giriş (ADR-0083)

Yalnız `EVREN_AUTH_MODE=local` iken açıktır; öteki kiplerde 404. Uçlar CSRF başlığı ister; yanıtlar önbelleğe alınmaz.

- `GET /auth/login` → `303 /giris.html`.
- `POST /auth/local/login`: `{username, password, new_password?}` → `200 {ok, name}` ve oturum çerezi. Kullanıcı adı büyük/küçük harf duyarsızdır. Bilinmeyen kullanıcı, yanlış parola, kilitli ya da kapalı hesap aynı `401 giris_basarisiz` iletisini alır. İlk girişte ve sıfırlamadan sonra `new_password` olmadan `409 parola_degisimi_gerekli`; kurala uymayan yeni parola `422 parola_kurali` (ayrıntıda `sorun`). Rolü yoksa `403 rol_yok`, görevler ayrılığı çatışmasında `403 gorevler_ayriligi`. IP başına sınır aşılırsa `429` ve `Retry-After`.
- `POST /auth/local/password`: `{current_password, new_password}` → `200 {ok, message}` ve yenilenmiş çerez; kişinin öteki oturumları kapanır. Yanlış parola `403 parola_hatali`.
- `POST /auth/logout`: çerezi siler.
- `POST /api/v1/iam/people/{sys_id}/login` (`iam_admin`): giriş hesabı açar ya da parolayı sıfırlar → `{username, temporary_password, reset, message}`. Geçici parola yalnız bu yanıtta; kilit ve sayaç temizlenir, açık oturumlar düşer. Kendi kaydı `403 kendi_kaydi`, pasif kişi `409 pasif_kisi`, yerel kipte değilse `409 yerel_giris_kapali`.
- `POST /api/v1/iam/people/{sys_id}/login/active` (`iam_admin`): `{active, reason (≥ 10)}`; hesap yoksa `404 giris_hesabi_yok`. Kapatma açık oturumları hemen düşürür.
- Kişi listesinde ve ayrıntıda yerel kipte `login`: `null` (hesap yok) ya da `{active, must_change, locked, last_login_at}`; `can_sign_in` etkin hesap demektir.

### İlişki haritası ve zaman içinde sorgu (ADR-0031)

- `GET /api/v1/ci/{sys_id}/as-of?at=<ISO 8601, saat dilimiyle>`: CI'ın o andaki hâli. Yanıtta şunlar bulunur:
  - `existed`, `created_on`, o andaki `class`;
  - `attributes` (`then`, `now`, `changed`) ve `changed_count`;
  - `relations` (`then`, `added_since`, `removed_since`; her biri `phrase`, `direction`, `other`, `other_name`);
  - `hidden_relations`.

  Saat dilimi yoksa 422 `saat_dilimi_yok`; gelecek an 422 `gelecek_zaman`; o andan bu yana 20 000'den fazla değişiklik varsa 422 `cok_eski_an`.
- `GET /api/v1/ci/{sys_id}/timeline?limit=200&before=<imleç>`: değişiklikler yeniden eskiye, anlara toplanmış. Aynı çalışmanın (`run_id`) veya aynı elle isteğin değişiklikleri tek andır. Her an şunları taşır: `at`, `source`, `actor`, `reason`/`reason_label`, `changes` (`label`, `old`, `new`) ve `relations` (`action`: added/removed, `phrase`, `other_name`, `no_effect`, `ended`). `next_cursor` bir anı ikiye bölmez.
- `GET /api/v1/ci/{sys_id}/graph?depth=2&at=` (derinlik 1–3, en çok 120 düğüm): CI'ın çevresi.
  - `nodes`: `level` (bağımlılar negatif/üstte, bağımlılıklar pozitif/altta, etkisiz bağlantılar aynı düzeyde), `depth`, `center`, `service`, `production`, `retired`.
  - `edges`: `parent_phrase`, `child_phrase`, `impact`, `dependent`, `sources` (bildiren kaynaklar).
  - Okunamayan sınıftaki CI haritaya girmez ve üzerinden genişlenmez; yalnızca `hidden` sayısı döner. `at` verilirse ilişkiler o ana geri sarılır, adlar bugünkü hâliyledir.
- CI ayrıntısındaki `relations[].sources`: ilişkiyi bugün bildiren kaynaklar. `source` ilk bildireni gösterir.

### Bağımlı CI (ADR-0029)

- Alım zarfında isteğe bağlı `parent: {"source_key": "…", "data_source": null}`: bağımlı sınıfın kaydı ana kaydını bildirir (ör. NNMi arayüzü → düğüm). Eşleme dosyasında `parent: {source_key: {from: …}}`. Bağımlı olmayan sınıfta yok sayılmaz ama kullanılmaz.
- CI ayrıntısında `dependents` (bu CI'a bağlı CI'lar ve yerel anahtarları) ve `depends_on` (bağımlı CI'ın ana CI'ı); CI'a başvuran alanlar adla gösterilir.

### Eskime (ADR-0028)

- `GET /api/v1/staleness/summary`: öneri sayıları (`candidate`, `stale`, `retired`, `dismissed`, `recovered`, `reappeared`), kurallar (sınıf ve süreler), gözlemci kaynakların son çalışma sağlığı (`ok`, `unhealthy`, `none`) ve `can_decide`.
- `GET /api/v1/staleness/cases?view=candidate|stale|retired|dismissed&q=`: öneriler (son görülme, gün, kaynak başına gözlem, karar). Okuma izni olmayan sınıfın CI'ı listelenmez.
- `POST /api/v1/staleness/{id}/decision` (CSRF, `idempotency_key`, `retire` izni): `{"action": "retire" | "dismiss", "note": "…"}` → `202`. Hatalar: `409 aday_degil` (eskimiş aşamada emekliye ayrılamaz), `409 oneri_kapali`, `409 bekleyen_istek`, `422` (gerekçe boş), `403`, `404`.
- `GET /api/v1/retirement-requests/{id}`: `pending | applied | rejected` ve uzlaştırıcının notu (ör. "CI yeniden görüldü", "devre kesici").
- CI ayrıntısında `staleness`: son öneri, kural, `can_decide`, `can_retire`.

### Değişiklik denetimi (ADR-0025)

- `GET /api/v1/ci/{sys_id}` yanıtında her öznitelikte `trust` (ADR-0063): `level` (`verified`, `single`, `weak`, `conflict`, `unknown`), `label`, `reasons` (Türkçe; değer içermez), `agreed` (aynı değeri bildiren kaynaklar), `conflicts` (farklı değer bildiren yetkili kaynaklar), `age_days`. `trust_summary` düzey başına sayıdır. Türetilmiş alanlarda (`discovery_source`, `first_discovered`, `last_discovered`) `trust` boştur.
- `GET /api/v1/ci/{sys_id}` yanıtındaki `change_control`:
  - `observations`: gözlenen değişiklikler (öznitelik, eski → yeni, kaynak, değişiklik aralığı, sonuç `pending | authorized | unauthorized | suppressed`, kapsayan değişiklik numarası, Türkçe açıklama, `late`). Alan hassasiyetine göre süzülür.
  - `changes`: CI'a `cmdb_ci` veya `task_ci` ile bağlı değişiklik kayıtları (Evren'de doğan CI için replika sys_id'si de aranır); durum, onay ve tür Türkçe etiketli.
  - `anomalies`, `open_unauthorized`, `can_review`.
- `GET /api/v1/ci?scope=yetkisiz-degisiklik`: açık veya incelenen yetkisiz değişikliği olan CI'lar. `GET /api/v1/summary` → `unauthorized_changes`.
- `POST /api/v1/anomalies/{sys_id}/review` (CSRF başlığı, `anomaly/anomaly_review`): gövde `{"status": "acknowledged" | "false_positive" | "open", "note": "…"}`; yanlış alarmda gerekçe zorunlu. `resolved` istenemez (sistemin işi); uygun olmayan geçiş 409. Aynı karar tekrar gönderilirse `changed: false` döner (doğal olarak tekrar güvenli). Karar `audit.security_event` `anomaly_review`.

### Değişiklik zekâsı (ADR-0065)

> `/changes` ve `/change-risk` devredildi, öntanımlı olarak kapalı: `410 devredildi` (ADR-0096). `/ci/{sys_id}/recent-changes` ("ne değişti?") CMDB'nin işidir ve açık kalır.

Yalnız okur; ServiceNow'daki kayıt değişmez. Yetki: CI okuma (koşullu da olur). Değişiklik listede ancak CI'larından biri okunabiliyorsa görünür; görülemeyen CI'ın, hizmetin ve çakışan kaydın adı yanıta girmez. Risk bütün etkilenen hizmetlerden hesaplanır.

- `GET /api/v1/changes?view=upcoming|recent&q=`: yaklaşan ve süren (`upcoming`) ya da son 30 günde kapanan (`recent`) değişiklikler, en çok 200.
  - Her kayıtta `risk` (`level`: `low` | `medium` | `high`, `level_tr`, `text`), `collisions` (sayı), `services`, `freeze`, kapananlarda `verification` (`status`, `status_tr`, `text`).
  - `counts`: düzey başına, çakışan, dondurma döneminde ve doğrulama durumu başına sayılar. `policy`: dondurma takvimi ve eşikler.
- `GET /api/v1/changes/{number}`:
  - `risk.factors`: her etken için `key` (`impact`, `type`, `collision`, `history`, `freeze`, `stale`, `window`, `unlinked`), `effect` (`base`, `up`, `down`, `floor`, `info`) ve Türkçe `text`.
  - `services` (görülebilen; iş kritikliği, düzey, üretim) ve `services_hidden`; `cis` (bayat, yakın geçmişte yetkisiz değişiklik, hizmet bağı) ve `cis_hidden`.
  - `collisions` (numara ya da "görme yetkiniz dışındaki bir değişiklik", neden `ci` | `service`, pencere).
  - `verification` (`as_planned`, `unplanned`, `not_observed`, `in_progress`, `not_started`, `no_window`; planlı ve değişen, planlı ve değişmeyen, planda olmayan CI'lar) ve penceredeki `observations`.
- `GET /api/v1/change-risk?ci=<sys_id>&ci=…&start=<ISO>&end=<ISO>&type=standard|normal|emergency`: kaydı olmayan (taslak) değişikliğin riski; her CI'da okuma yetkisi, en çok 20 CI; pencere saat dilimli, ikisi birlikte. Self-service ve kurum MCP uygulaması değişiklik açmadan önce sorar.
- `GET /api/v1/ci/{sys_id}/recent-changes?hours=72` (1–720): CI'da ve bağımlı olduğu CI'larda (3 düzey) gözlenen değişiklikler ve değişiklik kayıtları; `summary` tek cümle, `hidden` görülemeyen bağımlılık sayısı. Değişiklik–olay bağına hazırlık (olay verisi E1).
- Politika `metadata/change_risk.yaml`: temel düzey, tür kaydırması, çakışma (durumlar, tolerans), geçmiş eşiği, bayat gün, dondurma takvimi.

### "Ya şöyle olursa?" (ADR-0066)

Yalnız okur. Yetki: CI okuma (kök sınıfta ya da bir alt sınıfta, koşullu da olur). Sonuç bütün graftan hesaplanır; görülemeyen CI'ın, hizmetin ve yedekli grubun adı yanıta girmez, sayısı girer.

- `GET /api/v1/scenario?ci=<sys_id>&ci=…&location=<sys_id>`: seçilen CI'lar (en çok 50, her biri kayda göre okunabilir olmalı) ve/veya konumdaki bütün çalışan CI'lar düşerse.
  - `summary` tek cümle; `services` (görülebilen; `state`: `down` | `degraded`, `state_tr`, iş kritikliği, üretim, sahip, destek grubu, düzey) ve `services_hidden`.
  - `groups`: yedekli grupların durumu (`members_down`, `members_total`, `min_up`); `counts` (senaryodaki, etkilenen, kesilen ve kapasite kaybıyla çalışan hizmet, görülemeyen, hizmete bağsız).
  - `redundancy_known` (yayılımda yedekli grup var mı), `truncated` (sınıra ulaşıldı), `note` (kullanıcı sayısı tahmin edilmez).
  - Z1.2b: `scenario.by_class` (senaryodaki CI'ların sınıf dağılımı) ve `scenario.method` (yöntem cümlesi); her hizmette `reason` (kısa gerekçe) ve `path` (senaryodaki CI'dan hizmete zincir: `name`, `state`, `state_tr`, kümede `note`; görülemeyen halka `sys_id: null`); `confidence` (`level`: `high` | `medium` | `low`, `level_tr`, `reasons`, `text`); `recommendations`; `affected_other` ve `unlinked_cis` (görülebilen CI'lar, en çok 100); `counts.stale`, `counts.services_no_criticality`.
  - 400: boş senaryo (`senaryo_bos`), çok büyük senaryo (`senaryo_buyuk`), geçersiz sys_id; 404: CI ya da konum yok.
- `GET /api/v1/ci/{sys_id}/spof`: hizmetin ya da iş uygulamasının tek hata noktaları (`items`: her birinde `via` hizmetten tek hata noktasına ara halkalar; `hidden`, `dependencies`, `redundancy_known`, `text`). Başka sınıfta `applicable: false`.
- Politika `metadata/redundancy.yaml`: yedekli grup sınıfları ve en az çalışan üye (`min_up`), senaryo, yayılım ve tek hata noktası sınırları, güvenilirlikte bayat veri eşiği (`stale_days`).

### Kurum politikaları (ADR-0067)

Politika değişikliği değişiklik seti akışıyla yapılır (`/api/v1/schema/change-sets`): işlem `set_policy`, `table` politika (`change_risk`, `priority`, `exposure`, `trust`, `redundancy`, `attestation`, `retention`, `lifecycle`, `normalization`, `admission`, `cost`, `ai_governance`, `licensing`, `trend`, `sla`, `alerts`; devredilen modüllerinkiler dondurulduğunda listede yok, ADR-0096), `element` bölüm (değişiklik riskinde `freeze`, `approval`, `base`, `unknown`, `no_window`, `type_shift`, `collision`, `history`, `stale_days`; ötekilerde `GET /api/v1/policies/{politika}` yanıtındaki `sections_view[].id`), `payload` `{"value": …}` ya da `{"remove": true}`. Politika seti başka işlem içeremez (422 `karisik_set`). Hazırlama `policy/policy_draft`, onay ve yayın `policy/policy_approve`; hazırlayan onaylayamaz. Yayın yanıtında `family: "policy"`; politika hemen yürürlüktedir (`deploy.state`: `in_force`).

- `POST /api/v1/schema/policy-preview` (`{"changes": [...]}`, yalnız `set_policy`): doğrulama ve etki provası. `dry_run`: `checked`, `changed`, `transitions` (düzeyden düzeye sayı), `approval_missing` (`before`, `after`), `samples` (görülebilen değişiklik numaraları), `diff` (öteki politikalarda değişen değerler: `policy`, `section`, `label`, `before`, `after`), `affected`, `policies` (değişen politikalar), `high`, `notes`.
- `GET /api/v1/policies`: düzenlenebilen politikalar (`label`, `effect`, `sections`, `open_sets` bekleyen set sayısı, `in_force_undeployed`: yürürlükteki değer dağıtılmış dosyadan farklı) ve yetki (`can.draft`, `can.approve`).
- `GET /api/v1/policies/{politika}` (değişiklik riski dışındakiler): `effect`, `sections_view` (bölüm başına `id`, `label`, `editable`, `default`, `form` (`kind`: `scalar` | `fields` | `rows`; satırlarda `per_row`, `removable`, `add` (`key_from`, `fields`); alanlar `path`, `label`, `type`: `int` | `choice` | `text` | `date`, `min`, `max`, `unit`, `options`, `optional`, `always`), `value` (ham değer; yeni değer bundan üretilir), `text` (tek satır özet), `items` (okunur değerler)), `open_sets`, `in_force_undeployed`, `can`.
- `GET /api/v1/policies/change_risk`: yürürlükteki değer. `freeze` (ad, saat dilimli başlangıç/bitiş, düzey, `state`: `active` | `upcoming` | `past`), `approval` (`levels`: düzey, `required`, `groups` adlarıyla; `preapproved_types`), `thresholds`, düzenleme için `raw`; `open_sets` (bekleyen politika setleri), `in_force_undeployed` (yayınlanmış, dosyası dağıtılmamış).
- Değişiklikler: liste ve ayrıntıda `approval` (`status`: `not_required` | `preapproved` | `approved` | `waiting` | `rejected` | `missing`, `status_tr`, `text`, `groups`, `sn_approval`); `counts.approval_missing`. `/change-risk` yanıtında `approval` (`required`, `groups`, `text`).

### CMDB'ye alma (ADR-0103)

Politika `admission` (`set_policy`, bölüm `rules`): kurallar sırayla denenir, ilk uyan karar verir. Kural alanları `id`, `label`, `class` (alt sınıfları dahil; kök `cmdb_ci` reddedilir), isteğe bağlı `role` (kaynak rolü), `attribute` + `op` (`equals` | `starts_with` | `contains` | `empty` | `not_empty`) + `value`, `action` (`exclude` alınmaz | `wait` görülmeye devam ederse alınır, `wait_hours` 1–720), `reason`, `enabled`. Etiket ve nedende ürün adı 422 ile reddedilir (kural 8). Politika yalnız yeni CI açılmasını durdurur; var olan CI'a dokunmaz.

- `GET /api/v1/admission?rule=<id>&limit=<1–500>` (`cmdb_ci/read`): `rules` (kural başına `id`, `label`, `enabled`, `action`, `action_label`, `wait_hours`, `reason`, `count` bugün bekletilen kayıt, `sentence` Türkçe cümle; kaldırılmış kuralın kalıntısı `removed: true` ve `count`), `total`, `items` (yalnız `data_source/connector_read` ile; yoksa `null`: `data_source`, `source_key`, `name`, `class`, `class_label`, `rule`, `rule_label`, `action`, `reason`, `until`, `first_held`, `last_checked`, `last_seen`, `missing` kaynakta kayboldu), `can_list`, `can_edit`. Müşteri görüntüleyici giremez (403 `musteri_kapsami_disi`).
- Etki provası (`POST /api/v1/schema/policy-preview`, `table: admission`): `notes` bekletilenden kaç kaydın alınacağını, yeni kurallara uyup bugün CI'ı olan kayıt sayısını (son 30 günde CI açanlar ayrıca; bu CI'lar emekliye ayrılmaz) ve yürürlüğe giriş süresini söyler. Prova en çok 50 000 kayda bakar.

### Taban çizgisi (ADR-0104)

Taban bir kapsamın alındığı andaki konfigürasyonudur. Saklanan: an, kapsam, üyeler ve içeriğin SHA-256 özeti; içerik değişim geçmişinden kurulur ve özetle doğrulanır. Yetki: okuma `baseline/read` (CMDB okuyan herkes), alma ve emekliye ayırma `baseline/create` (Konfigürasyon yöneticisi, Veri sorumlusu), onay `baseline/baseline_approve` (Konfigürasyon yöneticisi; alan kişi onaylayamaz). Müşteri görüntüleyici giremez.

- `GET /api/v1/baselines?state=live|draft|approved|retired`: `items` (`sys_id`, `name`, `description`, `scope`, `scope_text`, `taken_at`, `member_count`, `relation_count`, `digest`, `state`, `state_label`, `created_by`, `approved_by`, `approved_at`, `approval_note`, `retired_by`, `retired_at`, `retire_reason`, `snapshot`, `snapshot_at`), `counts`, `can` (`create`, `approve`), `max_members`.
- `POST /api/v1/baselines/preview` (`{"scope": {"kind": "class"|"service"|"query", "value": …, "class": …}}`): `valid`, `count`, `scope_text`; geçersiz ya da çok geniş kapsam 200 ile `valid: false`, `problem`, `code`.
- `POST /api/v1/baselines` (`name` 3–120, `description`, `scope`): 201 ve ayrıntı. Kök sınıf (`cmdb_ci`) ve 10.000'den çok CI 422 (`gecersiz_kapsam`, `kapsam_cok_genis`), boş kapsam 422 `kapsam_bos`, etkin tabanda aynı ad 409 `ad_kullaniliyor`. Üyeler ve içerik aynı anlık görüntüden; emekli CI'lar girmez.
- `GET /api/v1/baselines/{id}`: ayrıntı, `members_sample` (okunabilen ilk 20), `hidden_members`, `can` (`approve`, `approve_blocked` dört göz notu, `retire`).
- `GET /api/v1/baselines/{id}/compare?with=now|<taban sys_id>&format=json|csv`: `verified` (içerik özetle tutuyor mu), `origin` (`history` | `copy`), `from`, `to`, `counts` (`added`, `removed`, `changed`, `attributes`, `relations_added`, `relations_removed`), `explained` (`authorized`, `unauthorized`, `other`), `added`, `removed`, `changed` (CI başına `attributes`: `attribute`, `label`, `before`, `after`, `why` {`kind`: `authorized` | `unauthorized` | `pending` | `manual` | `recorded` | `unknown`, `text`}), `relations_added`, `relations_removed`, `hidden` (okunamayan CI, alan, ilişki sayısı), `same`. Arşivlenmiş an 422 `arsivde` (kopyası yoksa). CSV `;` ayraçlı, elektronik tabloya karşı korunmuş hücreler.
- `POST /api/v1/baselines/{id}/approve` (`note`): yalnız taslak; alan kişi 409 `dort_goz`; onaylı ya da emekli 409 `durum_uygun_degil`.
- `POST /api/v1/baselines/{id}/retire` (`reason` 5–1000): taban silinmez, listeden kalkar.

### Kaynak verisi (ADR-0106)

Kaynağın gönderdiği, doğrulanmamış veri; golden record değildir ve bu uçlardan hiçbir şey yazılmaz. Yetki
`observation/read` (gizli düzey): Konfigürasyon yöneticisi; denetçi ve Platform yöneticisi `*` okumasıyla. Her istek
denetim izine yazılır (`audit.security_event`, eylem `observation_read`, ayrıntıda görünüm). Müşteri görüntüleyici
giremez; MCP ve Table API'ye açık değildir. Alan kapsamı ve sapma çalışma profilinden (PostgreSQL, değer yok) gelir;
kayıtlar gözlem deposundan (OpenSearch `evren-observations`).

- `GET /api/v1/observations`: `sources` (son tam anlık görüntü çalışmasının profili olan her kaynak: `data_source`,
  `label`, `role`, `values` kayıt değerleri yazılıyor mu, `run` {`run_id`, `started_at`, `finished_at`}, `drift`,
  `types` [{`type`, `objects`, `mapped`, `unmapped`, `fields`, `unused`, `excluded`, `drift`, `classes`,
  `class_labels`}]), `store` {`available`, `total` | `note`}, `policy` (yürürlükteki gözlem politikası; temel ve ek
  dışlamalar), `note`.
- `GET /api/v1/observations/fields?data_source=&type=`: `objects`, `mapped`, `run`, `previous` (önceki tam çalışma ya
  da `null`), `counts` (`unused`, `used`, `excluded`), `drift`, `classes`, `rows` [{`path`, `count`, `pct`, `status`
  `unused` | `used` | `excluded`, `status_label`, `targets` (eşlemenin Evren hedefleri), `before_pct`, `drift`}];
  önceki çalışmada gelip bu çalışmada gelmeyen alan `count: 0`, `status_label: "Artık gelmiyor"`. Tanımsız kaynak 404
  `kaynak_yok`, profili olmayan tür 404 `profil_yok`.
- `GET /api/v1/observations/records?data_source=&type=&mapped=true|false&q=&limit=1–200&offset=0–10000`: `items`
  [{`id`, `type`, `key`, `name`, `mapped`, `classes`, `class_labels`, `field_count`, `first_seen`, `last_seen`}],
  `total`. `q` anahtar ve metin değerlerinde arar. Gözlem deposu yoksa ya da ulaşılamıyorsa 503 `gozlem_deposu_yok`.
- `GET /api/v1/observations/records/{id}` (32 onaltılık): `key`, `source_keys`, `mapped`, `classes`, `first_seen`,
  `last_seen`, `excluded` (değeri yazılmayan alan adları), `cis` (kimlik bağıyla okunabilen CI'lar: `sys_id`, `name`,
  `class`, `class_label`), `hidden_cis`, `why` [{`kind` `admission` | `queue` | `pending` | `unmapped`, `text`,
  `href`}], `fields` [{`path`, `value`, `targets`, `attribute`, `label`, `golden`}] (golden değer yalnız alanın
  hassasiyetini görebilene), `note`. Saklama süresi dolan gözlem 404 `gozlem_yok`.
- Politika `observation` (`set_policy`): `enabled` (kaynak değerleri yazılsın), `retention_days` (7–365), `drift`
  (`drop_points`, `min_objects`), `extra_exclude` [{`kind` `field` | `type` | `role`, `value`, `reason`}]. Ek dışlama
  yalnız ekler; temel dışlamalar kaldırılamaz.

### Yaşam sonu radarı (ADR-0068)

- `GET /api/v1/lifecycle` (CI okuma): `summary`, `counts` (`ended`, `ending`, `extended`, `supported`, `unknown`) ve `counts_tr`, `warn_months`, `products` (ürün: `id`, `label`, `kind`, `support_end`, `mainstream_end`, `extended_until`, `end` (geçerli bitiş), `state`, `state_tr`, `source`, `cis`, `scope`), `services` (risk taşıyan hizmetler: `sys_id`, `name`, `criticality`, `impact`, `cis`, `products`, `worst`, `end`; en kritik ve en erken bitiş önce, en çok 30), `services_total`, `services_hidden` (görme yetkisi dışındaki hizmet sayısı; adı yazılmaz), `risky_unlinked` (hiçbir hizmete bağlı olmayan riskli CI), `unmatched` (kataloğa eşlenmeyen değerler), `rule` (yaşam sonu kalite kuralı), `can.policy`. Sayılar kişinin okuyabildiği CI'lardan.
- CI ayrıntısında `lifecycle`: ürün ve durum (sınıf katalogda değilse `null`, eşleşmezse `state: "unknown"`).
- CI listesi kapsamları: `scope=yasam-sonu-bitti`, `scope=yasam-sonu-bitiyor`, `scope=yasam-sonu.<ürün kimliği>`.
- Kalite kuralı türü `lifecycle_risk`: `params` `states` (`ended`, `ending`, `extended`; varsayılan ilk ikisi), `kinds` (`os`, `software`, `hardware`). Bulgu ayrıntısı `product`, `label`, `kind`, `state`, `end`, `vendor_end`, `text`.
- Katalog politika olarak düzenlenir: `set_policy`, `table: "lifecycle"`, bölümler `warn_months`, `products` (ADR-0067).

### Hizmet ve birim bazında maliyet (ADR-0069)

> Devredildi, öntanımlı olarak kapalı: `410 devredildi` (ADR-0096). Aşağısı başvuru içindir.

- `GET /api/v1/cost` (CI okuma): `summary`, `currency`, `period` (`monthly` | `yearly`) ve `period_tr`, `totals` (`total`, `allocated`, `unallocated`, `unallocated_cis`, `hidden` (görme yetkisi dışındaki hizmetlere düşen), `costed_cis`), `coverage` (`pct`, `expected`, `costed`, `missing`, `classes`), `other_currency` (`currency`, `cis`; toplamlara girmeyen), `services` (`sys_id`, `name`, `class_label`, `criticality`, `impact`, `department`, `department_name`, `own`, `shared`, `total`, `cis`, `expected`, `costed`, `coverage`, `missing`, `top`; büyükten küçüğe, en çok 50), `services_total`, `services_hidden`, `departments` (`id`, `name`, `amount`, `services`), `cost_centers` (`id`, `name`, `amount`, `cis`), `can` (`policy`, `edit`). Maliyetler kişinin okuyabildiği CI'lardan.
- `GET /api/v1/cost/template?scope=maliyet-eksik[.<hizmet>]|maliyet-dagitilmayan`: toplu güncelleme biçiminde CSV (`;`, UTF-8 BOM, en çok 2000 satır): `sys_id`, `Ad (bilgi)`, `Sınıf (bilgi)`, `cost`, `cost_cc`. Denetim izine `cost_template`.
- CI listesi kapsamları: `scope=maliyet-eksik`, `scope=maliyet-eksik.<hizmet sys_id>`, `scope=maliyet-dagitilmayan`.
- CI alanları `cost` (sayı, ≥ 0) ve `cost_cc` (ISO 4217, ör. `TRY`); yönetişim alanıdır, keşif ezemez.
- Politika: `set_policy`, `table: "cost"`, bölümler `currency`, `period`, `expected` (ADR-0067).

### Toplu güncelleme (ADR-0069)

- `POST /api/v1/bulk-edits/preview` `{csv, file_name?}` (CSRF; `cmdb_ci` yazma ya da koşullu yazma): `delimiter`, `columns` (`header`, `field`, `label`, `status`: `ok` | `unknown` | `duplicate`; `sys_id` kimlik sütunu), `rows` (`row`, `sys_id`, `name`, `class`, `class_label`, `state`: `change` | `same` | `error`, `changes` (`field`, `label`, `before`, `after`), `errors`), `counts`, `total`, `max_rows` (2000). Yazmaz.
- `POST /api/v1/bulk-edits` `{csv, file_name?, note?, idempotency_key}` → `202` `{requests, skipped, fields, status: "pending", message}`. Dosya yeniden doğrulanır; değişen her CI için `ingest.manual_edit` isteği ve `evren.ci.edit.requested.v1` olayı; denetim izine tek `ci_bulk_edit`. Hatalar: `sys_id_sutunu_yok`, `alan_sutunu_yok`, `cok_satir`, `degisiklik_yok`, `idempotency_key_yok`, `403 yetki_yok`.
- Kural: boş hücre değişiklik değildir; sınıf değişmez; aynı CI iki kez geçemez; formül olabilecek hücre reddedilir; satır başına yetki ve doğrulama tek CI düzenlemesiyle aynı.

### Yapay zekâ yönetişimi (ADR-0070)

- `GET /api/v1/ai/governance` (CMDB okuma ya da politika yetkisi): `summary`, `uses` (`id`, `label`, `purpose`, `plan`,
  `state`, `state_tr`, `data_sensitivity`, `require_model`, `built`, `usable`, `reasons`, `assessment` (`assessed_on`,
  `next_review`, `days_left`, `inherent`, `residual`, `affected`, `harms`, `mitigations`), `proposals` (son 30 gün:
  `proposed_30d`, `accepted_30d`, `rejected_30d`, `pending`, `oldest_pending_days`), `denied_30d`), `models` (`id`,
  `label`, `deployment`, `max_sensitivity`, `supplier`), `iso42001` (`control`, `area`, `topic`, `evren`, `where`,
  `status`: `ok` | `gap` | `external`), `controls` (YZ-01, YZ-02), `denied_30d`, `max_residual`, `decision_days`,
  `can.policy`. G1 (ADR-0107): her kullanımda `grc_system` (bağlı GRC kodu ya da `null`), `assessment_source`
  (`grc` | `local` | `local_fallback`), `grc_record` (`code`, `name`, `lifecycle`, `risk_class`, Türkçe adları,
  `review_date`, `last_evaluated_on`, `human_oversight` evet/hayır); üst düzeyde `grc` (`available`, `records`, `note`,
  `synced_at`, `tried_at`, `linked`, `fallback`).
- Öneri listesinde `ai_use`, `ai_use_label`, `model_id`.
- Kontroller: `GET /api/v1/controls` `YZ-01` ve `YZ-02` içerir; GRC bağı (`gov.grc_link.control`) bunları kabul eder.
- Politika: `set_policy`, `table: "ai_governance"`, bölümler `uses`, `assessments`, `models`, `max_residual`,
  `decision_days` (ADR-0067). `uses.<kullanım>.grc_system`: GRC Platformu'ndaki yapay zekâ sistemi kodu (`^[A-Za-z0-9-]{2,40}$`,
  boş = yerel değerlendirme; G1).
- GRC'den okunan: `GET /api/tdr/ai_systems` (makine anahtarıyla, görev çalışanı saatte bir; sözleşme
  [docs/18](18-grc-devri.md)). Kapı nedenleri: `grc_kayit_yok`, `grc_yasakli`, `grc_siniflandirilmadi`,
  `grc_yasam_dongusu`, `grc_gozden_gecirme`, `grc_insan_gozetimi`.
- Kapı: öneri ve MCP çağrısında 403 / `isError` `yz_kapisi` (bkz. docs/09).

### Lisans yönetimi (ADR-0071)

- `GET /api/v1/licenses` (`license/read`: Lisans yöneticisi, Denetçi, Konfigürasyon yöneticisi): `summary`, `today`,
  `counts` (durum → ürün sayısı) ve `counts_tr`, `products` (`id`, `label`, `publisher`, `kind`, `kind_tr`, `metric`,
  `metric_tr`, `measurable`, `rights`, `used`, `delta` (hak − kullanım; eksi aşım), `status` (`over` | `unlicensed` |
  `inconclusive` | `ok` | `not_measurable` | `unused`), `status_tr`, `reasons`, `cis`, `hosts`, `unknown` (çekirdek
  bilgisi eksik bilgisayar ya da host), `entitlements` (etkin hak sayısı), `expiring`, `scope`; en büyük açık önce),
  `entitlements` (bütün haklar; `active`, `product_label`, `metric_tr`, `license_type_tr`), `uncataloged` (katalogda
  olmayan ürünün etkin hakları), `expiring`, `idle_products`, `expiry_warn_days`, `metrics`, `license_types`,
  `catalog`, `can` (`write`, `policy`), `note`.
- `POST /api/v1/licenses/entitlements` `{display_name, product, license_metric, license_type?, purchased_rights,
  start_date?, end_date?, supplier?, contract?, po_number?, note?, idempotency_key}` → `201` `{sys_id, number,
  message}`. `422 gecersiz_hak`: ürün katalogda yok, ölçüt kataloğunkiyle aynı değil, abonelikte bitiş yok, bitiş
  başlangıçtan önce. `supplier` ve `contract` GRC kodu biçiminde (`[A-Za-z0-9-]{2,40}`).
- `GET /api/v1/licenses/entitlements/{id}`: hak ve `history` (`at`, `by`, `action`: `create` | `update` | `retire`,
  `before`, `after`, `note`).
- `PATCH /api/v1/licenses/entitlements/{id}` `{…değişen alanlar, change_note}` (gerekçe 10–1000 karakter; ürün ve
  ölçüt değişmez; değişmeyen alan geçmişe yazılmaz). `409 emekli`, `422 degisiklik_yok`.
- `POST /api/v1/licenses/entitlements/{id}/retire` `{reason}`. Silme yoktur.
- `POST /api/v1/licenses/entitlements/import/preview` `{csv, file_name?}`: `rows` (`row`, `display_name`, `product`,
  `values`, `errors`), `valid`, `invalid`, `ignored_columns`, `max_rows` (2000). Yazmaz. Başlıklar alan adı ya da
  Türkçe (Ad, Ürün, Ölçüt, Tür, Adet, Başlangıç, Bitiş, Tedarikçi, Sözleşme, SiparişNo, Not); `eksik_sutun`.
- `POST /api/v1/licenses/entitlements/import` `{csv, file_name?, idempotency_key}` → `201` `{created, skipped, numbers,
  message}`; yalnız hatasız satırlar.
- CI listesi kapsamı: `scope=lisans.<ürün kimliği>` (ürünü kullanan CI'lar; okuma süzgeciyle).
- Politika: `set_policy`, `table: "licensing"`, bölümler `products`, `expiry_warn_days` (ADR-0067).
- Denetim izi: `license_create`, `license_update`, `license_retire`, `license_import`.
- GRC köprüsü (Z1.6b): yanıtta `grc` (`synced_at`, `suppliers`, `contracts`, `error`, `tried_at`; görev çalışanının
  son eşitlemesi), `supplier_options` (`code`, `name`), `contract_options` (`code`, `title`, `supplier`; süresi dolan ve
  feshedilen hariç), her hakta `supplier_name`, `contract_title`, `contract_end`, `grc_notes` (uyuşmazlık uyarıları) ve
  `task`; her üründe `task`; `tasks` (`open`, `enabled`, `group`). Yansıma varsa hak girişinde (CSV dahil) GRC'de olmayan
  tedarikçi ya da sözleşme kodu ve başka tedarikçinin sözleşmesi `422 gecersiz_hak`.
- Kontrol `LIS-01` (`GET /api/v1/controls`, GRC bağı): kanıtta ürün, ölçüt, hak, kullanım, açık; CI adı yok.
- Görevler: `gov.task.source = 'license'`, `source_ref` `product:<ürün>` ya da `expiring:<hak sys_id>`.
- Politika: `licensing` bölümü `tasks` (`enabled`, `group`, `due_days`).

### Süreç kayıtları (E1.1, ADR-0077)

> Devredildi, öntanımlı olarak kapalı: `410 devredildi` (ADR-0096). Aşağısı başvuru içindir.

Okumak için `task/read` gerekir (Süreç uzmanı, Denetçi); yazmak için `task/write` (Süreç uzmanı).

- `GET /api/v1/records?class=&view=active|all&q=&limit=`
  - `items`: `sys_id`, `number`, `class`, `class_label`, `short_description`, `state`, `state_label`, `active`,
    `priority`, `priority_label`, `assignment_group`, `assigned_to`, `cmdb_ci`, `opened_at`, `updated_at`.
    `cmdb_ci` şöyledir: `{sys_id, name}`; CI görülemiyorsa `{sys_id: null, name: "Görülemeyen CI"}`.
  - `classes`: `name`, `label`, `prefix`, `open`.
  - `can_write`.
  - `q`: numara ya da kısa açıklamada arar.
- `GET /api/v1/records/{numara}`
  - Kayıt ve `fields`: `name`, `label`, `value`, `display` (seçim etiketi ya da başvuru adı), `link`, `reference`,
    `inherited`, `multiline`.
  - `journal`: `element`, `label`, `value`, `by`, `at`; yeniden eskiye.
  - `affected_cis` ve `affected_hidden`, `children`, `mod_count`, `can_write`.
  - Hatalar: biçimsiz numara `400`, olmayan kayıt `404`.
- `POST /api/v1/records`
  - Gövde: `{class, values, cis?, work_note?}` → `201` ve ayrıntı.
  - `class` somut bir sınıf olmalıdır.
  - `values`: alan adları modelden (ServiceNow adları).
  - Numara, öncelik (etki × aciliyet), ilk durum, açan ve açılış Evren'indir. Kapalı durumla açılan kaydın kapanış anı
    yazılır.
  - `422 gecersiz_kayit`: `details` hata listesidir. Nedenler: bilinmeyen alan, salt okunur ya da günlük alanı, tip,
    uzunluk, seçim, durum, zorunlu alan, olmayan başvuru, yanlış sınıfta kayıt başvurusu, okunamayan CI.
- `POST /api/v1/records/{numara}/journal`
  - Gövde: `{element: "work_notes" | "comments", value}` → `201` ve ayrıntı.
  - Boş not `422` döner.
- `GET /api/v1/record-forms/{sınıf}` (E1.2, ADR-0078)
  - `sections`: `title`, `fields`. Alanlar şunları taşır: `name`, `label`, `type`, `mandatory`, `read_only`,
    `multiline`, `max_length`, `reference`, `choices` (`value`, `label`).
  - `states`: `value`, `label`, `inactive`, `requires`.
  - `initial_state` ve `create_states`: açılışta seçilebilen durumlar.
  - Soyut ya da bilinmeyen sınıf `404` döner.
- Kayıt ayrıntısında ayrıca `form` (bölüm başlıkları ve alan adları), `moves` ve `editable` bulunur.
  - `moves`: izinli sonraki durumlar. Her biri `state`, `label`, `inactive`, `approval`, `reopen`, `requires` taşır;
    yazma yetkisi yoksa boştur.
  - `editable`: kayıt açık ve yazma yetkisi var.
- `PATCH /api/v1/records/{numara}`
  - Gövde: `{values, mod_count, work_note?}` → `200` ve ayrıntı. Ek olarak `changed` (yazılan alanlar) ve `transition`
    (`state`, `label`, `reopen`) döner.
  - `values` alan adları modelden gelir. `state` durum geçişidir. Salt okunur, günlük ve bilinmeyen alan reddedilir.
  - Hatalar:
    - `409 kayit_degisti`: okunan sürüm (`mod_count`) güncel değil; `details[0].mod_count` güncel sürümdür.
    - `409 onay_gerekli`: geçiş onay akışıyla yapılır (E1.3).
    - `409 kapali_kayit`: kapalı kayıt yalnız yeniden açma geçişiyle değişir.
    - `422 gecersiz_kayit`: izinsiz geçiş (izinli olanlar mesajda), durumun zorunlu alanı eksik, zorunlu alan
      boşaltıldı, kayıt kendisini gösteriyor, başvuru bulunamadı.
    - `422 degisiklik_yok`: değişen alan yok.
  - Etki ya da aciliyet değişince öncelik yeniden hesaplanır. Ana CI değişince yeni CI etkilenen CI'lara eklenir.
- Kayıt açılışında (`POST`) durum yalnız `create_states`'ten seçilebilir. Seçilen durumun zorunlu alanları istenir ve
  damgaları yazılır.
- Onay (E1.3, ADR-0079)
  - Kayıt ayrıntısında `approvals`. Her satır şunları taşır: `sys_id`, `group`, `state` (`requested` | `approved` |
    `rejected` | `not_required` | `cancelled`), `state_tr`, `iteration`, `current`, `level`, `level_tr`, `reason`,
    `requested_by`, `requested_at`, `approver`, `comments`, `acted_at`, `can_decide`, `block`.
  - Onay isteyen duruma geçişte (değişiklikte Yetkilendirme) satırlar açılır ve `approval` "istendi" olur. Onay
    gerekmiyorsa kayıt aynı istekte Planlandı'ya geçer; `transition` son durumu verir.
  - `POST /api/v1/records/{numara}/approvals/{satır}`
    - Gövde: `{decision: "approve" | "reject", comments?}` → `200`, ayrıntı ve `decision` (`line`, `state`,
      `record_approval`).
    - `approval/write` gerekir.
    - Hatalar:
      - `403 onaylayamaz`: dört göz ya da grup üyesi değil; mesajda neden.
      - `422 gerekce_gerekli`: ret gerekçesi 10 karakterden kısa.
      - `409 karar_verilmis`, `409 eski_tur`.
      - `404`: satır bu kayda ait değil.
    - Hepsi onaylanınca kayıt Planlandı'ya geçer. Ret kaydı Yeni'ye döndürür; bekleyen öbür satırlar `not_required`
      olur.
  - `GET /api/v1/approvals?view=mine|open|decided`: onay kutusu. `items` satırlarına `number`, `class`,
    `class_label`, `short_description` ve `record_state_label` eklenir; ayrıca `can_decide` döner. `task/read`
    gerekir.
  - Yeni'ye dönüş ya da iptal bekleyen satırları `cancelled` yapar.
- İş süresi (E1.4, ADR-0080)
  - Kayıt ayrıntısında `slas`. Her süre şunları taşır: `sla`, `label`, `kind` (`response` | `resolution`),
    `kind_label`, `stage` (`in_progress` | `paused` | `completed` | `cancelled`), `stage_label`, `schedule`,
    `duration`, `elapsed`, `elapsed_seconds`, `left`, `left_seconds` (eksi: aşım), `pct`, `state` (`ok` | `warning` |
    `breached`), `has_breached`, `start_time`, `end_time`, `planned_end_time`, `breached_at`, `pause_seconds`.
    Süreler takvimde geçen iş süresidir ve okuma anında hesaplanır.
  - Kayıt açma (`POST`), güncelleme (`PATCH`) ve onay kararı yanıtında `sla_events`: bu istekte bağlanan,
    duraklatılan, süren, tamamlanan ya da iptal edilen süreler (Türkçe cümle).
  - `GET /api/v1/records?sla=breached|warning`: aşılmış ya da uyarı eşiğini geçmiş süresi olan kayıtlar. Her satırda
    `sla_mark` (`breached` | `warning` | boş).
  - Tanımlar `GET /api/v1/policies/sla`'dadır; değişiklik set akışıyla (`set_policy`, dört göz) yapılır.
- Süreç tanımı (E1.4b, ADR-0081)
  - `GET /api/v1/processes?class=<sınıf>`: kayıt türleri (açık kayıt sayısıyla) ve seçilen türün süreci.
    - `definition.states`: `value`, `label`, `initial`, `inactive`, `approval`, `open`, `requires`, `sla`,
      `sla_label`, `plain` (elle geçilebilen), `special` (onayla, türe göre, yeniden açma), `reachable`.
    - `definition.form`: bölümler ve alanlar (`mandatory`, `read_only`, `required_by`).
    - `definition.raw`: değişiklik içeriği için ham değer. `own` ve `inherits`: bölüm sınıfa özgü mü, kalıtılıyor mu.
    - Ayrıca `pending` (bu türe dokunan bekleyen setler) ve `undeployed` (yayınlanıp dağıtım bekleyenler; birbirini geri
      alan çiftler hariç).
    - `task/read` ya da şema hazırlama/onay izni gerekir.
  - `POST /api/v1/schema/process-preview`: `{changes: [{op: "set_process", table, element: form | transitions |
    states, payload: {value} | {remove: true}}]}` → doğrulama ve açık kayıtlara etki (`dry_run`: `classes`, `notes`,
    `affected`, `high`). Yazmaz; `schema_draft` gerekir.
  - Değişiklik `/api/v1/schema/change-sets` akışıyla yapılır; set onaya gönderilince etkide `process_dry_run` bulunur.
- Değişiklik geçmişi (E1.5, ADR-0082)
  - `GET /api/v1/records/{numara}/history?limit=200`: değişiklikler yeniden eskiye. Her değişiklik `at`, `user`,
    `checkpoint`, `title` ve `lines` taşır. Satır: `kind` (`field` | `approval` | `sla` | `ci` | `journal`), `field`,
    `label`, `old`, `new` (ham değer), `old_display`, `new_display` (seçim ve başvuru adıyla), `type` (`text` |
    `datetime` | `multiline`); notta `integrity` (`uyuşuyor` | `uyuşmuyor` | `bulunamadı`). Ayrıca `rows`,
    `truncated`, `after_approval`. `task/read` gerekir; kapalı kayıtta da okunur.
  - Kayıt ayrıntısında `after_approval`: kayıt onaylıysa son onaydan sonra onaylananın içeriğinde değişen alanlar
    (`field`, `label`, `at`, `by`; eklenen etkilenen CI `task_ci`).
  - Denetim izinde (`/api/v1/audit/events`) `source=itsm`, `category=process`; nesne `record:<numara>`.
  - Kayıt açma, güncelleme, not ve onay kararı tek veritabanı işlemidir: hata olursa hiçbir şey yazılmaz.
- Table API'de task tabloları henüz yoktur.

## ServiceNow uyumlu Table API (ADR-0044)

ServiceNow CMDB'sini Table API ile okuyan betik ve entegrasyonlar yalnızca adres ve kimlik değiştirerek Evren'i okur. Yeni entegrasyonlar `/api/v1`'i kullanmalıdır.

- **Uç noktalar:** `GET /api/now/table/{tablo}` ve `GET /api/now/table/{tablo}/{sys_id}`. `/api/now/v2/table/…` de aynıdır. Yazma yöntemleri 405 döner.
- **Tablolar:** CMDB sınıfları (`cmdb_ci` soyağacı; üst tablo alt sınıfların kayıtlarını da döner), `cmdb_rel_ci`, `cmdb_rel_type`, `alm_license` (lisans hakkı; lisans okuma izniyle, ADR-0071) ve referans tabloları (`sys_user`, `sys_user_group`, `cmn_location`, `core_company`, `cmn_department`, `cmn_cost_center`, `cmdb_model`).
- **Kimlik:** Entra erişim belirteci (`Authorization: Bearer`, MCP ile aynı doğrulama) veya oturum. Temel kimlik doğrulama yoktur. Belirteçli istemciye istek sınırı uygulanır (yukarıda).
- **Yetki:**
  - Tablo okuma izni gerekir. İlişki tabloları için `cmdb_rel_ci`, referans tabloları için `cmdb_ci` izni ya da tabloya özel okuma izni (ör. Talep eden rolünün `cmn_cost_center` izni, ADR-0064).
  - Reddedilen alt sınıf üst tabloda da görünmez. İlişki, iki ucu okunabiliyorsa görünür.
  - Hassasiyet sınırını aşan alan yanıtta yoktur ve süzgeçte kullanılamaz. Kişi e-postası yalnızca gizli düzeyde görünür.

Parametreler:

- `sysparm_query` — encoded query:
  - Mantık: `^`, `^OR`, `^NQ`, `ORDERBY`, `ORDERBYDESC`.
  - Operatörler: `=`, `!=`, `LIKE`, `NOT LIKE`, `STARTSWITH`, `ENDSWITH`, `IN`, `NOT IN`, `ISEMPTY`, `ISNOTEMPTY`, `>`, `>=`, `<`, `<=`, `BETWEEN`, `ANYTHING`, `INSTANCEOF`. Metin karşılaştırması büyük/küçük harf duyarsızdır.
  - Evren eki (ServiceNow'da yok; ADR-0084): `INSUBNET`, `NOTINSUBNET`. IP adresinin ağ bloğunda olup olmadığını sınar. Değer CIDR (`10.20.0.0/16`), tek adres ya da eksik oktetli önek (`10.20`) olabilir; birden çok blok virgülle verilir, en çok 50. Geçerli IP olmayan değer blokta sayılmaz. `NOTINSUBNET`, `!=` gibi boş değeri de kapsar.
- `sysparm_fields`: bilinmeyen veya görülmeyen alan atlanır. Tek düzey dot-walk alanı da istenebilir (`owned_by.user_name`); yanıtta anahtar aynı adla döner.
- `sysparm_limit` (varsayılan ve en çok 10000, ServiceNow'daki gibi), `sysparm_offset`. Sıralama `sys_id` ile tamamlanır; sayfalar kararlıdır.
- `sysparm_exclude_reference_link`.
- `sysparm_display_value` (ADR-0061): `false` (varsayılan), `true` veya `all`.
  - **Görünen değer:** referansın hedef kaydının adıdır (CI, kişi, grup, konum, şirket, model, ilişki türü). Seçim alanında etiket (`label`), `sys_class_name`'de sınıf etiketidir. Zaman ve sayı değerle aynıdır (UTC).
  - `true`: yalnız görünen değer döner; referans `{"link", "display_value"}` biçimindedir.
  - `all`: `{"display_value", "value"}` döner; referansta `link` de vardır.
  - Okunamayan CI'ın adı görünen değerde de görünmez (boş).
- `sysparm_evren_min_trust` (ADR-0063; Evren eki, ServiceNow'da yoktur): yalnız CI tablolarında, `verified` (yalnız doğrulanmış) veya `single` (doğrulanmış ya da tek kaynak).
- Hesaplanan yaşam sonu sütunları (C1.7, ADR-0088; Evren eki): CI tablolarında `sysparm_fields` içinde `evren_os_end_of_support` (işletim sistemi) ve `evren_end_of_support` (CI'ın kendi ürünü: yazılım ya da donanım modeli). Değer yaşam sonu kataloğundaki geçerli bitiştir (`YYYY-MM-DD`; eşlenmeyen CI'da `""`). Salt okunurdur, sorguda kullanılamaz (400); alan listesi verilmeyen istekte yoktur. GRC Platformu'nun `cmdb.servicenow` eşlemesinde `u_os_end_of_support` ve `u_end_of_support` yerine kullanılır (docs/16).
- İş uygulamasının kritikliği `cmdb_ci_business_app.business_criticality`dir (ServiceNow'daki doğru yazımla; hizmetteki `busines_criticality` ayrı alandır).
  - Güven düzeyi yetmeyen alanın değeri `""` döner; satır gizlenmez.
  - Boşaltılan değer sayısı `X-Evren-Trust-Masked` başlığındadır.
  - Sistem alanları (`sys_*`) ve Evren'in türettiği alanlar süzülmez. Nokta yürüyüşlü alan kök alanın düzeyini alır.
  - Başka değer veya CI dışı tablo 400 döner.
- **Dot-walk** (ADR-0061): tek düzeydir; sorguda ve alan listesinde kullanılır. Hedef ilişki türü (`type.name`) veya referans tablosunun sütunudur (`owned_by.user_name`, `location.city`). Gizli sütun (kişi e-postası) dot-walk ile de okunamaz ve süzgeçte kullanılamaz.

Yanıt:

- **Gövde:** `{"result": [...]}`. Sonuçsuz sorgu 200 ve boş dizi döner.
- **Değerler:** Metindir; boş değer `""`, mantıksal değer `"true"`/`"false"`, zaman UTC `YYYY-MM-DD hh:mm:ss`. Referans `{"link", "value"}` biçimindedir.
- **Başlıklar:** `X-Total-Count` ve `Link` (`first`, `prev`, `next`, `last`).
- **Hata:** `{"error": {"message", "detail"}, "status": "failure"}`. Tekil kayıt yoksa 404 `No Record found` döner.

Bilinçli farklar (güvenlik):

- `javascript:` değerleri reddedilir; sunucu tarafında betik çalışmaz.
- CI'a dot-walk (`parent.name`, `duplicate_of.name`) ve iki düzeyli dot-walk 400 döner: CI'ın görünürlüğü sınıf ve koşulla süzülür, alt sorgu bu süzgeci taşıyamaz.
- Koşul sayısı 200, IN listesi 1000 ile sınırlıdır.
- `sysparm_view` ve `sysparm_no_count` yoktur. Görünen değer kullanıcı profilinin dili ve saat dilimiyle biçimlenmez: etiket ServiceNow'un İngilizce etiketidir, zaman UTC'dir.

Örnek:

```
GET /api/now/table/cmdb_ci_server?sysparm_query=sys_class_nameINSTANCEOFcmdb_ci_linux_server^operational_status=1^ORDERBYname&sysparm_fields=sys_id,name,ip_address,owned_by&sysparm_limit=100
Authorization: Bearer <Entra erişim belirteci>
```

## Self-service için tarifler (F2-14, ADR-0064)

Self-service talep formu ihtiyacını Evren'den okur; Evren self-service'e veri itmez. Ayrı bir self-service API'si yoktur: bugün ServiceNow'u okuyan sözleşme (Table API) ve REST yeterlidir.

**Kimlik:** Self-service'in sunucu tarafı, Evren'i kişi adına çağırır (Entra "on-behalf-of" akışı; hedef kitle Evren API'si). Kişiye veya gruba (ör. bütün çalışanlar) `Evren.Requester` uygulama rolü verilir. Evren rolü `evren_requester` ("Talep eden") olur:

- Yalnız kişinin sahibi, yöneticisi, atananı olduğu ya da destek grubunda bulunduğu CI'lar görünür. Kapsamı Evren uygular; self-service süzmez.
- Seçim listeleri (hizmet, iş uygulaması, maliyet merkezi, destek grubu, konum) koşulsuz okunur. Kişi listesi ve kişi e-postası yoktur.
- Kişinin Evren'de kaydı yoksa (`ref.sys_user.entra_oid`) hiç CI görünmez.

| İhtiyaç | Çağrı |
| --- | --- |
| Hizmet / uygulama listesi | `GET /api/now/table/cmdb_ci_service?sysparm_query=operational_status=1^nameLIKE<yazılan>^ORDERBYname&sysparm_fields=sys_id,name,busines_criticality&sysparm_limit=20` (uygulama için `cmdb_ci_business_app`) |
| Maliyet merkezi | `GET /api/now/table/cmn_cost_center?sysparm_query=active=true^nameLIKE<yazılan>&sysparm_fields=sys_id,name` |
| Destek grubu | `GET /api/now/table/sys_user_group?sysparm_query=active=true^nameLIKE<yazılan>&sysparm_fields=sys_id,name` |
| Konum | `GET /api/now/table/cmn_location?sysparm_query=nameLIKE<yazılan>&sysparm_fields=sys_id,name,city` |
| Talep edenin CI'ları | `GET /api/now/table/cmdb_ci_server?sysparm_query=operational_status=1^ORDERBYname&sysparm_fields=sys_id,name,ip_address,used_for,support_group&sysparm_display_value=all` (koşul Evren'de uygulanır; `owned_by=` eklemek gerekmez) |
| Değişiklik öncesi etki ve kritiklik | `GET /api/v1/ci/{sys_id}/impact` → `summary.text`, `summary.highest_criticality` |
| Ad ve IP çakışması | `GET /api/v1/identity/check?name=<ad veya FQDN>&ip=<IP>` (aşağıda) |

**Ad ve IP çakışma denetimi** — `GET /api/v1/identity/check`:

- `name` ve `ip` tekrarlanabilir; tek istekte en çok 5 ad ve 5 IP.
- Ad kimlik motorunun normalleştirmesiyle aranır: `CORP\ANK_WEB_01`, `ank-web-01` ve `ANK-WEB-01.corp.local` aynı kısa addır; tam ad verilirse önce o aranır.
- Yanıt: `results[]`, her biri `kind`, `value` (normalleştirilmiş), `status`, `status_tr`, `conflict`, `text` (Türkçe cümle), `matches[]` (görülebilen CI'lar: sys_id, ad, sınıf, durum, eşleşme türü `fqdn` | `name` | `ip`), `hidden` (görülemeyen CI sayısı), `seen_by` (kuyrukta bekleyen kaydı gören kaynak rolleri). Üst düzeyde `conflict` (herhangi biri çakışıyor mu).
- IP, CI'ın ağ adaptörlerinde de aranır (C1.9e, ADR-0091): adaptörün adresi kimlik dizinine girmez; eşleşme adaptörün bağlı olduğu CI olarak döner. Emekli adaptörün adresi sayılmaz.
- Durumlar:
  - `in_use`: etkin CI;
  - `reserved`: sipariş edilmiş ya da kurulum bekleyen CI (onaylı başka talep);
  - `seen`: CMDB'de yok, eşleştirme kuyruğunda bekleyen kaynak kaydı;
  - `retired`: yalnız emekli CI'lar (çakışma sayılmaz, uyarıdır);
  - `free`.
- Görülemeyen CI'ın adı, sınıfı ve kimliği dönmez; yalnız durumu belirler.
- IP için `free`, adresin ağda boş olduğunu göstermez (Evren IP adres yönetimi değildir).
- `customer=<müşteri şirketinin sys_id'si>|saglayici` (T1.3, ADR-0102): ad ve IP müşteri içinde benzersizdir; verilirse
  yalnız o müşterinin (`saglayici`: müşterisiz CI'ların) CI'ları ve kaynak kayıtları sayılır, başka müşterideki aynı ad
  çakışma değildir. Verilmezse bütün kapsamlara bakılır (bugünkü tüketiciler). Yanıtta `customer` yinelenir.
- Geçersiz girdi 400 döner; ileti değeri yansıtmaz.
- Denetim bir andaki durumu söyler: self-service onay anında yeniden çağırmalıdır.
- Aynı denetim Evren'in "Yeni CI" penceresinde ad, tam ad ve IP alanından çıkınca çalışır.

## IRE uyumlu alım ucu (ADR-0045)

ServiceNow CMDB'ye bugün IRE API ile yazan araçlar aynı yükü Evren'in **alım geçidine** gönderir. Yük golden record'a yazılmaz. Her öğe, aracın veri kaynağı adına bir kaynak kaydı olur ve uzlaştırıcıdan geçer.

| İstek | Sonuç |
| --- | --- |
| `POST /api/now/identifyreconcile?sysparm_data_source=<kaynak>` | Yük tek bir delta çalışması olur, öğeler Kafka'ya gider. 200 ve IRE biçiminde yanıt: öğeler `QUEUED`, `sysId` `Unknown`; `result.evren` alanında `run_id`, `status_path` (`/ingest/v1/runs/{id}`) ve uyarılar |
| `POST /api/now/identifyreconcile/query?sysparm_data_source=<kaynak>` | Yalnızca doğrular (`VALIDATED`); hiçbir şey yazılmaz |

- **Kimlik:** bağlayıcı belirteci (`Authorization: Bearer evr_…`). `sysparm_data_source` belirtecin kaynağıyla aynı olmalıdır.
- **Zorunlu alan:** `sys_object_source_info.source_native_key`.
- **Ya hep ya hiç:** bir öğe hatalıysa hiçbiri alınmaz. Hata ServiceNow biçiminde döner; ayrıntı sorunun yerini söyler, girdiyi yansıtmaz.
- **Bağımlı sınıf:** Uygulama gibi bağımlı sınıfların ana CI'ı, kuraldaki ilişkiyle (`Runs on::Runs`) eşleşen öğedir.
- **İşlenmeyen veya atılan parçalar:**
  - `related`, `referenceItems` ve `settings` işlenmez.
  - Sözlükte olmayan alanlar ve `sys_*` alanları uyarıyla atılır.
  - Referans alanı sys_id bekler.

Dönüşüm tablosu ve bilinçli farklar: ADR-0045.

## Küresel arama (ADR-0018)

`GET /api/v1/search?q=<metin>&limit=<1-50>` → `{"engine": "opensearch" | "postgresql", "degraded": bool, "items": [{sys_id, name, class, class_label, ip_address, fqdn, os, sources}]}`

- **Eşleşme türleri:**
  - Ad, FQDN, IP, seri, MAC, varlık etiketi ve işletim sisteminde parça önekiyle (`ist-d`, `ist db`) eşleşir.
  - Ayırıcısız yazım bulunur (`istdb01`, `redhat`).
  - Yazım hatası toleransı vardır (`windws`, `ank-epr-01`).
  - Türkçe büyük/küçük harf duyarsızdır (`İST-DB-01`).
  - IP biçimindeki sorgu IP önekiyle aranır (`10.20.30` → `10.20.30.*`). Tam sys_id en üste gelir.
- **Yetki:** Yalnızca okuma izni olan sınıflar döner. Kullanıcının göremediği alanla aranamaz ve bu alan yanıtta `null` gelir. Yetki her zaman API'de uygulanır, arama motoruna bırakılmaz.
- **Yedek:** OpenSearch tanımlı değilse veya ulaşılamıyorsa PostgreSQL alt dize araması kullanılır; Türkçe katlama aynıdır. Yedeğe düşüldüğünde `degraded: true` döner ve arayüz bunu gösterir.

## Alım geçidi (bağlayıcı sözleşmesi, ADR-0017)

Bağlayıcı `Authorization: Bearer evr_…` ile gelir. Belirteci `tools/connector_credential.py issue` verir; arayüzden yönetim U5'te gelecek. Belirteç tek bir veri kaynağına bağlıdır.

| Adım | İstek | Yanıt |
| --- | --- | --- |
| 1. Çalışmayı aç | `POST /ingest/v1/runs` gövde: `evren.ingest.run.started.v1` (`run_id`, `mode`: `snapshot` \| `delta`) | 201; aynı `run_id` tekrar: 200 `replayed` |
| 2. Kayıtları gönder | `POST /ingest/v1/runs/{run_id}/records` gövde: `{"records": [evren.ingest.record.v1 …]}` (≤ 500) | 202 `accepted` — Kafka onayladıktan sonra |
| 2a. Gözlemleri gönder (isteğe bağlı, V2) | `POST /ingest/v1/runs/{run_id}/observations` gövde: `{"observations": [gözlem …]}` (≤ 500) | 202 `accepted` — gözlem konusuna (`evren.ingest.observation.v1`) |
| 2b. Profili gönder (isteğe bağlı, V2) | `POST /ingest/v1/runs/{run_id}/profile` gövde: `{"profile": {"version": 1, "values": …, "types": {…}}}` (≤ 2 MB) | 202; çalışma başına bir kez (tekrar 409 `profil_var`) |
| 3. Kapanış iste | `POST /ingest/v1/runs/{run_id}/complete` gövde: `evren.ingest.run.completed.v1` (`record_count`, `completed`, `error_count`) | 202 `closing`; aynı değerlerle tekrar: 200 |
| 4. Durumu izle | `GET /ingest/v1/runs/{run_id}` | `open` · `closing` · `finished` (+ `completed`, `breaker_state`) |

- Toplu gönderim **ya hep ya hiç** işlenir. Bir kayıt reddedilirse hiçbiri alınmaz; `details` reddedilen kaydın sırasını, alanını ve nedenini verir: `kaynak_uyumsuz`, `calisma_uyumsuz`, `gelecek_tarih`, `kayit_buyuk`.
- Gözlem ve profil (ADR-0106) kapanış istenmeden gönderilir; sonrasında 409 `calisma_kapali`. Gözlemler de ya hep ya hiç
  işlenir (`gecersiz_gozlem`: `kaynak_uyumsuz`, `calisma_uyumsuz`, `gozlem_gecersiz`). Profil yalnız alan adı ve sayı
  taşır (`gecersiz_profil`). Gözlemin reddi çalışmayı başarısız yapmaz; çalıştırıcı raporunda sayılır. Geçit gözlem
  değerini PostgreSQL'e yazmaz.
- `record_count` = çalışmada gönderilen **farklı** nesne sayısı. Aynı `source_key` bir çalışmada bir kez gönderilmelidir. `record_count` Kafka'ya teslim edilen sayıdan büyükse 409 döner.
- Çalışma, uzlaştırıcı bildirilen kayıtları işleyince kapanır. 15 dakikada tamamlanmazsa eksik kapanır ve devre kesici yıkıcı işlemleri durdurur. Kapanış hiç istenmezse çalışma 24 saat sonra terk edilmiş sayılır.
- Delta çalışmasında görülmeyen kayıt eksik sayılmaz. Hacim ve değişim oranı yalnızca tam (snapshot) çalışmada denetlenir.
- Hata kodları:

  | Kod | Anlam |
  | --- | --- |
  | 400 | Şema hatası (alan konumu döner, girdi yansıtılmaz) veya kayıt reddi |
  | 401 | Belirteç yok, geçersiz, süresi dolmuş veya iptal edilmiş |
  | 403 | Belirteç başka kaynağa bağlı veya kaynak emekli |
  | 404 | Çalışma yok veya başka kaynağa ait |
  | 409 | Çalışma kapalı veya sayı uyumsuz |
  | 411/413 | Gövde uzunluğu bildirilmemiş veya sınırı aşıyor |
  | 429 | Hız sınırı (`Retry-After`) |
  | 503 | Kafka'ya ulaşılamıyor; aynı toplu gönderimi yeniden deneyin, tekrar zararsızdır |

## Olaylar

Kafka `evren.cmdb.ci.changed.v1` (anahtar: `sys_id`, CloudEvents; outbox'tan yayınlanır, ADR-0017):

- `id` = `outbox-<n>`: tekrarlar bununla ayıklanır (en az bir kez teslim).
- `type`: `evren.cmdb.ci.created.v1`, `evren.cmdb.ci.changed.v1`. `subject` = sys_id.
- `data`: sınıf, değişen öznitelikler (eski → yeni), kaynak, çalışma. Hassasiyeti `confidential`/`restricted` olan alanın değeri konmaz (`redacted: true`).
- İnsan istekleri (elle düzenleme, ayırma …) `evren.cmdb.activity.v1` konusundadır.
- Platform uyarısının ateşlenmesi, çözülmesi ve onayı `evren.cmdb.activity.v1` konusundadır: `type` = `evren.ops.alert.fired|resolved|acked` (kural, konu, önem, başlık, ayrıntı, değer).
- Denetim izi `evren.audit.v1` konusundadır (1 yıl saklama, ADR-0039): `type` = `evren.audit.security_event` (kim, ne, nesne, izin/ret, kaynak IP, istek kimliği, ayrıntı), `evren.audit.seal` (akış, dönem, kayıt sayısı, özet, önceki zincir, zincir), `evren.audit.seal_check` (mühür, doğrulayan, sonuç, sorun). Kurum SIEM'i bu konuyu tüketir; mühür zincir değerleri veritabanı dışında tanık olur.
- Kaynak gözlemleri `evren.ingest.observation.v1` konusundadır (anahtar `<kaynak>:<gözlem kimliği>`, 3 gün; ADR-0106).
  İç konudur: geçit yazar, dizinleyici okur; dış tüketiciye açılmaz.
- Dış sistemler aynı olayları Kafka'ya bağlanmadan imzalı HTTPS isteğiyle alabilir: aşağıda "Olay abonelikleri".

## Olay abonelikleri (webhook, ADR-0059)

Dış sistem (ITSM, izleme, GRC Platformu) CI olaylarına HTTPS ile abone olur. Teslimi görev çalışanı yapar; kaynak olay kaydıdır, Kafka kapalıyken de çalışır.

**Yönetim** (`platform` okuma: Platform operatörü, Veri sorumlusu, Denetçi; değişiklik `platform/ops_admin`, CSRF başlığıyla):

- `GET /api/v1/webhooks` → `{items, event_types, roles, classes, configured, can_manage}`. Sır hiçbir yanıtta yoktur; `secret_fingerprint` (12 onaltılık) görünür. `items[].pending`: bekleyen teslim sayısı.
- `POST /api/v1/webhooks` `{name, url, event_types, classes?, role?}` → `201 {item, secret, message}`. **Sır yalnız bu yanıtta döner.** `role` makine rolüdür (varsayılan `evren_integration`). Hatalar:
  - `422 adres_gecersiz`: https değil, kullanıcı bilgisi var, yasak adres;
  - `422 olay_turu_gecersiz`;
  - `422 sinif_gecersiz`;
  - `422 rol_gecersiz`: makine rolü değil;
  - `409 ad_kullaniliyor`;
  - `409 webhook_anahtari_yok`: `EVREN_WEBHOOK_KEY_FILE` tanımlı değil.
- `PATCH /api/v1/webhooks/{sys_id}` `{name?, url?, event_types?, classes?, status?: active|paused}`. Askıdaki abonelik `active` ile sürdürülür: hata sayacı sıfırlanır, biriken teslimler hemen denenir.
- `POST /api/v1/webhooks/{sys_id}/secret` → `{item, secret}`. Eski sır hemen geçersiz olur.
- `POST /api/v1/webhooks/{sys_id}/ping` → `202`. Sınama olayı (`evren.webhook.ping.v1`) kuyruğa girer.
- `GET /api/v1/webhooks/{sys_id}/deliveries?limit` → son teslimler: tür, olay sayısı, durum (`pending`, `delivered`, `skipped`, `expired`), deneme, son durum kodu, hata, süre. Olay içeriği dönmez.
- `POST /api/v1/webhooks/{sys_id}/deliveries/{id}/resend` → `202`. Aynı olaylar aynı kimliklerle yeniden gider.

**Teslim** (`POST <alıcı adresi>`):

| Başlık | Değer |
| --- | --- |
| `content-type` | `application/cloudevents-batch+json` |
| `webhook-id` | Teslim kimliği (`dlv_<n>`); yeniden denemede aynı kalır, elle yeniden gönderimde yenidir |
| `webhook-timestamp` | Gönderim anı (Unix saniyesi) |
| `webhook-signature` | `v1,<Base64(HMAC-SHA256(anahtar, "<webhook-id>.<webhook-timestamp>.<gövde>"))>`; anahtar, `whsec_` önekinden sonraki Base64'ün çözülmüş baytlarıdır |
| `user-agent` | `Evren-Webhook/1` |

- **Gövde:** en çok 100 CloudEvents olayından oluşan dizi. Olaylar Kafka'daki olayla aynıdır: yukarıda "Olaylar". Abonelik bir makine rolüne bağlıdır; alıcı yalnız rolün koşulsuz okuyabildiği sınıfların olaylarını alır. Değişiklik listesinden rolün hassasiyet sınırını aşan alanlar çıkarılır.
- **Yanıt:** 2xx başarıdır. Gövde işlenmez. 3xx başarısızlıktır: yönlendirme izlenmez.
- **Yeniden deneme:** üstel aralıklarla yapılır (1 dakikadan 60 dakikaya). Üst üste 10 başarısızlıkta abonelik askıya alınır ve uyarı açılır. Askıdayken olaylar birikir.
- **Adres kuralları:** yalnız `https`. Döngü, bağlantı yerel, çoklu yayın ve ayrılmış adresler reddedilir. Özel ağ adresi yalnız `EVREN_WEBHOOK_ALLOWED_HOSTS` listesindeki ad için kabul edilir. Bağlantı denetlenen adrese sabitlenir.

**Alıcı tarafında doğrulama** (Python; yalnız standart kütüphane):

```python
import base64, hashlib, hmac, json, time

TOLERANCE = 300  # saniye: daha eski veya ileri tarihli istek reddedilir (yeniden oynatma)


def verify(secret: str, headers: dict[str, str], body: bytes) -> list[dict]:
    """Doğrulanmış olayları döner; imza veya zaman tutmazsa ValueError (alıcı 400 dönmeli)."""
    msg_id, ts = headers["webhook-id"], headers["webhook-timestamp"]
    if abs(time.time() - int(ts)) > TOLERANCE:
        raise ValueError("zaman damgası pencere dışında")
    key = base64.b64decode(secret.removeprefix("whsec_"))
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    if not any(hmac.compare_digest(expected, sig.removeprefix("v1,"))
               for sig in headers["webhook-signature"].split() if sig.startswith("v1,")):
        raise ValueError("imza geçersiz")
    return json.loads(body)

# Gövde ayrıştırılmadan önce, ham baytlarla doğrulanır. Her olay "id" ile tekilleştirilir (en az bir kez teslim):
# for event in verify(SECRET, request.headers, request.body):
#     if not seen(event["id"]): handle(event)
```

Bu örnek, Evren'in kendi testlerindeki doğrulamayla aynıdır (`evren_core.webhooks.verify`).

## GRC Platformu (tedarik) entegrasyonu (F2-08, ADR-0061)

İki yön de GRC Platformu'nun var olan sözleşmesini kullanır; GRC'de kod değişikliği gerekmez.

### 1. CMDB modülü Evren'i okur (Table API)

GRC'nin CMDB senkronu Evren'i ServiceNow gibi okur (`GET /api/now/table/{tablo}`). Yalnızca adres ve kimlik değişir:

- `TEDARIK_SN_INSTANCE=https://evren.kurum.local`
- `TEDARIK_SN_TOKEN_FILE=/opt/tedarik/secrets/evren_token`

Kimlik Entra istemci kimliğidir: GRC için uygulama kaydı ve Evren API'sinin `Evren.Reader` uygulama rolü.

Erişim belirteci yaklaşık bir saat geçerlidir. GRC belirteç dosyasını her senkronda yeniden okur. Bu yüzden dosyayı yenileyen zamanlanmış bir iş yeter (ör. 30 dakikada bir). Sır komut satırında görünmez, dosyadan okunur:

```bash
umask 077
curl -sS --fail https://login.microsoftonline.com/<kiracı>/oauth2/v2.0/token \
  -d grant_type=client_credentials -d client_id=<GRC uygulama kimliği> \
  --data-urlencode client_secret@/opt/tedarik/secrets/evren_client_secret \
  --data-urlencode "scope=api://<Evren uygulama kimliği>/.default" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])' > /opt/tedarik/secrets/evren_token.yeni \
  && mv /opt/tedarik/secrets/evren_token.yeni /opt/tedarik/secrets/evren_token
```

Evren, GRC'nin isteğini birebir karşılar. Sözleşme testi GRC istemcisinin isteğini ve okuma kurallarını kopyalar:

- `sysparm_display_value=all`: her alan `{"display_value", "value"}` biçimindedir.
  - Referansın görünen değeri hedef kaydın adıdır: sahip, destek grubu, konum, şirket, ilişki türü.
  - Seçim alanınınki etikettir (`operational_status` → `Operational`).
- `sysparm_exclude_reference_link=true`
- Artımlı sorgu: `install_status!=7^sys_updated_on>=<filigran>^ORDERBYsys_updated_on`. Sayfalama `sysparm_limit` ve `sysparm_offset` ile yapılır.
- İlişkiler: `cmdb_rel_ci` ve `type.nameINDepends on::Used by,Runs on::Runs,Hosted on::Hosts` (tek düzey dot-walk).

Sınırlar:

- Kurumun ServiceNow'daki `u_` alanları Evren'de yoktur: yaşam sonu, son yama, eksik kritik yama, son açılış. ServiceNow gibi, bilinmeyen alan sessizce atlanır. Bu yüzden GRC'nin yaşam sonu, yama ve açılış süresi kuralları Evren'den beslenmez:
  - Yaşam sonu Evren'e yaşam sonu radarıyla (Z1) gelecek.
  - Yama ve maruziyet kısıtlı veridir ve CI başına gitmez (ADR-0062). GRC'deki "eksik kritik yama" kontrolü `execution_mode=automatic` tanımlanıp Evren'in CMDB-07 kontrolüne bağlanır: GRC'ye kaç sunucunun eşikte olduğu ve toplamanın tam olup olmadığı gider. CMDB modülünün `u_` yama kuralı Evren kaynağında kapatılmalıdır (alan gelmez).
- CI'a dot-walk yoktur (ör. `parent.name`). CI ayrıca okunur.

### 2. Evren kontrol sonucunu ve kanıtını GRC'ye gönderir

Bağlar Kaynaklar → GRC kontrolleri sayfasında kurulur (Platform operatörü). Bir Evren kontrolü, GRC'deki bir **otomatik** kontrole bağlanır; iki yönde de tekildir. Bağlanabilecek Evren kontrolleri:

| Evren kontrolü | Örnek (`sample_size`) | İstisna (`exceptions`) | Ne zaman gider |
| --- | --- | --- | --- |
| CMDB-01 İzlenmeyen üretim sunucusu | emekli olmayan üretim sunucuları | izleme rolünde bağı olmayanlar | sıklığa göre |
| CMDB-02 Uç nokta koruması olmayan sunucu | emekli olmayan sunucular | uç nokta güvenliği rolünde bağı olmayanlar | sıklığa göre |
| CMDB-03 Sahibi olmayan üretim CI'ı | emekli olmayan üretim sunucuları | `owned_by` boş | sıklığa göre |
| CMDB-04 Mevcut CMDB'de kaydı olmayan sunucu | emekli olmayan sunucular | ITSM rolünde bağı olmayanlar | sıklığa göre |
| CMDB-05 Onaysız yapılandırma değişikliği (ADR-0025) | — | açık veya incelenen yetkisiz değişiklik anomalisi olan CI'lar | sıklığa göre |
| CMDB-06 Sahiplik onayı geçersiz (ADR-0027) | onay kapsamındaki CI'lar | onaylanmamış, süresi dolmuş, reddedilmiş | sıklığa göre |
| CMDB-07 Yüksek maruziyetli sunucu (ADR-0062) | taze duruş gözlemi olan canlı sunucular | kademesi görev eşiği ve üstünde olanlar; **kanıt listesi yok** (kısıtlı veri), yalnız sayılar ve açık/süresi geçen maruziyet görevi sayısı; duruş kaynağı sağlıksızsa `inconclusive` | sıklığa göre |
| Kalite ve uyum kuralı (ADR-0037) | kuralın son çalışmasındaki kapsam | açık bulgular (istisnalı bulgu sayılmaz, kanıtta ayrıca) | sıklığa göre |
| Kampanya (ADR-0036) | çalışmanın kapsamı | doğrulanmayan CI'lar (açık, reddedilen, sorumlusu olmayan) | çalışma sonuçlanınca bir kez |

Gönderimi görev çalışanı yapar:

1. **Kanıt sabitlenir:** sonuç değiştirilemez anlık görüntü olarak saklanır (`insight.evidence_snapshot`, tür `grc_control`, SHA-256).
2. **Kanıt dosyası yüklenir:** `POST /api/tdr/evidence/upload` (`X-API-Key`).

   ```json
   {"title": "Evren CMDB-03 · 2026-11-30", "file_name": "evren-CMDB-03-1a2b3c4d.json", "content_base64": "…",
    "controls": [103], "confidentiality": "internal",
    "reference_url": "https://evren.kurum.local/api/v1/grc/evidence/<kimlik>",
    "idempotency_key": "evren:ev:42:<özet>"}
   ```

   GRC'nin döndürdüğü `sha256` Evren'deki özetle aynı olmalıdır. Değilse sonuç gönderilmez.
3. **Sonuç gönderilir:** `POST /api/tdr/executions`.

   ```json
   {"control_id": 103, "status": "fail", "details": "Sahibi olmayan üretim CI'ı: 33 istisna / 111 incelenen. …",
    "executed_at": "2026-11-30T21:00:00+00:00", "sample_size": 111, "exceptions": 33, "evidence_ids": [905],
    "provenance": {"source_system": "Evren", "control": "CMDB-03", "collection_status": "complete",
                   "query_reference": "sys_class_nameINSTANCEOFcmdb_ci_server^used_for=Production^install_status!=7^owned_byISEMPTY",
                   "evaluated_at": "2026-11-30T21:00:00+00:00",
                   "evidence_snapshot": {"id": "<kimlik>", "sha256": "<özet>", "items": 33,
                                         "url": "https://evren.kurum.local/api/v1/grc/evidence/<kimlik>"}},
    "idempotency_key": "evren:ex:42:<özet>"}
   ```

Kurallar:

- **Kısmi veri:** bağımlı kaynak rolünün son çalışması sağlıklı değilse (devre kesici `OK` değil veya çalışma tamamlanmadı) `collection_status=partial` olur. Sonuç `inconclusive` gider; GRC de başka sonucu kabul etmez. Kesin olmayan sonuç bulgu açmaz. Kalite kuralı ve kampanya hatası `error` olarak gider.
- **Tekrar:** yanıtı kaybolan istek aynı `idempotency_key` ve aynı içerikle yeniden gönderilir. GRC aynı kaydı `replayed: true` ile döndürür; ikinci kayıt oluşmaz. Geçici hatada (429, 5xx, ağ) üstel geri çekilme uygulanır, en çok 10 deneme yapılır.
- **Kalıcı ret:** kontrol otomatik değil (403), içerik çakışması (409), geçersiz gövde (400), özet uyuşmazlığı. Kendiliğinden yeniden denenmez; panelde nedeniyle görünür.
- **Başarısız sonuç** GRC'de bulgu açar. Aynı kontrolde açık bulgu varsa yeni bulgu açılmaz, tekrar sayısı artar (GRC kuralı).

### Evren uçları (`/api/v1/grc`)

| Uç | Yetki | Ne yapar |
| --- | --- | --- |
| `GET /api/v1/grc` | platform veya CMDB okuma | Bağlar, bağlanabilecek kontroller, GRC'deki otomatik kontroller, son gönderimler, aktarımın kipi |
| `POST /api/v1/grc/links` | `platform/ops_admin` | Bağ kur: `control`, `grc_control_id`, `frequency`, `reason` (en az 10 karakter) |
| `PATCH /api/v1/grc/links/{sys_id}` | `platform/ops_admin` | GRC kontrolü, sıklık, durum (`active`, `paused`, `retired`); gerekçe |
| `POST /api/v1/grc/links/{sys_id}/send` | `platform/ops_admin` | Şimdi gönder isteği; görev çalışanı bir sonraki turda gönderir |
| `GET /api/v1/grc/links/{sys_id}` | platform veya CMDB okuma | Gönderim geçmişi: GRC kayıt ve bulgu numarası, iki sistemdeki kanıt özeti |
| `GET /api/v1/grc/evidence/{kimlik}` | CMDB okuma | Kanıtın kararlı JSON'u ve `X-Evren-Content-SHA256`. İçerik özetle uyuşmazsa 409 ve güvenlik olayı |

GRC Platformu Evren'i çağırmaz. Denetçi, GRC'deki sonucun `provenance.evidence_snapshot.url` bağlantısını Evren'de açar ve dosya özetini karşılaştırır.
