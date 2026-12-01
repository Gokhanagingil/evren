# 11 · Yapay zekâ

## Kullanım alanları

| Alan | Ne yapar | Faz | Sınır |
| --- | --- | --- | --- |
| Eşleşme açıklama ve öneri | Kuyruk kaydı için kurallı açıklama ve önerilen karar (modelsiz, her zaman); isteğe bağlı yapay zekâdan ikinci görüş (ADR-0072, Z1.7) | F3 — yapıldı | Öneri kaydı; analist karar verir; model yanıtı yalnız adaylardan birini seçebilir |
| Doğal dil sorgu | Soru → sorgu planı (sınıf, kapsam, kaynak, ad, encoded query koşulları); önce kurallı ayrıştırma (modelsiz), anlaşılmayan soruda isteğe bağlı yapay zekâ (ADR-0074, Z1.9) | F3 — yapıldı | Plan önce kişiye gösterilir, kişi çalıştırır; model yalnız sözlükteki alan, değer ve kapsamları kullanabilir, SQL yazamaz |
| Anomali açıklama | Bütün anomali türleri için kurallı ve ilişkilendirmeli olası nedenler (toplu işlem, ortak altyapı, pencere dışı kayıt…; modelsiz, her zaman); isteğe bağlı yapay zekâ bu nedenlerden birini seçer (ADR-0073, Z1.8) | F3 — yapıldı | Öneri kaydı (incelendi); yanlış alarm önerilemez; Veri sorumlusu karar verir |
| Operasyon yardımcısı | Kurum asistanına MCP operasyon araçları (ne değişti, değişiklik riski, değişiklik planı taslağı, ya şöyle olursa, tek hata noktaları) ve iş akışı şablonları; plan taslağı kurallı, ekranda da var (ADR-0075, Z1.10) | F3 — yapıldı | Evren'de model çalışmaz; taslak uygulama ve geri dönüş adımı uydurmaz; ServiceNow'a yazılmaz; ek kapı `operasyon-yardimcisi` |
| Veri kalitesi önerileri | Yanlış sınıf, eksik ilişki, olası sahip/destek grubu | F3 | Öneri; `propose_ci_update` |
| Etki analizi özeti | Change için etkilenen servislerin sade özeti | F3 — yapıldı: değişiklik planı taslağının özeti, modelsiz (ADR-0075) | Kaynak ilişkiler ve senaryo gerekçesi gösterilir |

**Yapay zekâ olmadan da çalışan temel:** Eşleştirme ve anomali tespiti deterministik kurallar ve istatistikle (skor, MAD, OpenSearch RCF) çalışır. Yapay zekâ bunların üzerine açıklama ve öneri katmanıdır, yerine geçmez.

## Yönetişim (ISO/IEC 42001 ile uyumlu)

- **İnsan gözetimi:** Yapay zekâ çıktısı golden record'a doğrudan yazılmaz. Her öneri onay akışından geçer ve karar verenin kimliği kaydedilir.
- **İzlenebilirlik:** Her öneride şunlar saklanır:
  - model ve sürüm;
  - istem şablonu sürümü;
  - girdi özeti (hangi CI'lar ve alanlar);
  - çıktı ve gerekçe;
  - kabul/ret sonucu.
  Kayıt yeri: `ai.proposal` (kullanım, model kimliği, istem sürümü, girdi özeti ve isteyen kişi; ADR-0043, ADR-0070, ADR-0072). Reddedilen yapay zekâ yanıtının metni saklanmaz, nedeni denetim izinde (`ai_output_rejected`).
- **Performans izleme:** öneri kabul oranı, yanlış öneri oranı ve sapma zaman serisi olarak izlenir. Eşik aşılırsa özellik kapatılabilir (özellik bayrağı).
- **Veri koruma:**
  - Modele yalnızca görev için gereken alanlar gönderilir.
  - Kısıtlı alanlar (güvenlik duruşu) ve kişisel veriler varsayılan olarak gönderilmez.
  - Model kurum onaylı olmalı (kurum içi veya veri yerleşimi sözleşmeli).
- **Güvenlik:**
  - CMDB içeriği istem içinde veri olarak işaretlenir. İçerikteki talimatlar uygulanmaz (istem enjeksiyonu).
  - Araç yetkileri en az yetki ilkesine uyar; MCP sunucusunun yazma yetkisi yoktur.
- **Etki değerlendirmesi:** her yapay zekâ özelliği devreye alınmadan önce amaç, riskler, kontroller ve sorumlu kişi belgelenir (F3-05).

## Model bağlantısı (ADR-0072)

Evren modele bağlı değildir. `EVREN_AI_MODEL=openai` ile OpenAI uyumlu şirket içi uç bağlanır:
- `EVREN_AI_MODEL_URL` ve `EVREN_AI_MODEL_NAME` uç ve model adını verir.
- Anahtar `EVREN_AI_MODEL_KEY_FILE` dosyasından, her istekte okunur.
- Yalnız HTTPS kullanılır; yönlendirme izlenmez; sıcaklık 0.

`EVREN_AI_MODEL=simulate`, geliştirme ve önizleme için kurallı şablon simülatörüdür (`evren-sablon`; model değildir). Hangi kullanımın hangi modelle çalışacağını yapay zekâ kapısı belirler (ADR-0070).

## Açık karar

Hangi model ve hangi veri yerleşimi? Seçenekler: kurum içi barındırılan model ya da sözleşmeli bulut model. F3 öncesi bilgi güvenliği ve hukuk birimleriyle karara bağlanır.
