-- 0106 — Yapay zekâ kapısı GRC Platformu'ndaki kaydı okur (G1, F2-18, ADR-0107)
--
-- * gov.grc_ai_system: GRC Platformu'ndaki yapay zekâ sistemleri envanterinin (tedarik ``ai_systems``) kapının baktığı
--   alanlarının salt okunur yansıması. Risk sınıfı (AB Yapay Zekâ Tüzüğü) ve yaşam döngüsü GRC'nin kararıdır; Evren
--   yalnız okur. Yalnız görev çalışanı yazar (saatte bir; makine anahtarı yalnız onda).
-- * gov.grc_ai_sync: son okuma (zaman, sayı, hata). GRC bugün bu kaynağı makine anahtarına açmaz (403): neden buraya
--   yazılır, kapı yerel etki değerlendirmesine bakar.
-- Kişisel veri yok: yalnız sistem kodu, adı, risk sınıfı, yaşam döngüsü, tarihler ve insan gözetiminin tanımlı olup
-- olmadığı (metni değil).
BEGIN;

CREATE TABLE IF NOT EXISTS gov.grc_ai_system (
  code              text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9-]{2,40}$'),
  name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
  lifecycle         text NOT NULL CHECK (length(lifecycle) BETWEEN 1 AND 40),
  risk_class        text NOT NULL CHECK (length(risk_class) BETWEEN 1 AND 40),
  review_date       date,
  last_evaluated_on date,
  human_oversight   boolean NOT NULL DEFAULT false,
  synced_at         timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS gov.grc_ai_sync (
  id         integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  synced_at  timestamptz,
  items      integer NOT NULL DEFAULT 0,
  error      text CHECK (length(error) <= 500),
  tried_at   timestamptz
);
INSERT INTO gov.grc_ai_sync (id) VALUES (1) ON CONFLICT DO NOTHING;

GRANT SELECT ON gov.grc_ai_system, gov.grc_ai_sync TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT INSERT, UPDATE, DELETE ON gov.grc_ai_system TO evren_app_governance;
GRANT UPDATE ON gov.grc_ai_sync TO evren_app_governance;

COMMIT;
