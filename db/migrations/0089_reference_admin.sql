-- 0089 — Referans verilerinin panelden yönetimi (C1.8b, F1-41, ADR-0090)
--
-- Destek grubu, konum, departman, maliyet merkezi ve şirket bugün yalnız ServiceNow'dan (referans kaynağı rolü) gelir.
-- Konfigürasyon yöneticisi ServiceNow'da olmayan kayıtları Evren'de elle ya da CSV ile girer:
-- * API isteği ingest.reference_edit'e yazar (gerekçe zorunlu); satırı uzlaştırıcı ``source = 'evren'`` ile yazar.
--   Golden record'a tek yazan uzlaştırıcıdır (kural 1); istek tablosu kim, ne zaman, neden sorusunun cevabıdır.
-- * Evren satırını ServiceNow ezemez (``source`` koruması, ADR-0022); ServiceNow satırı Evren'de değiştirilmez
--   (değişiklik ServiceNow'da yapılır, alımla gelir). Aynı adla ikinci kayıt açılmaz; ServiceNow sonradan aynı adı
--   gönderirse ekranda işaretlenir.
-- * Kayıt silinmez; etkinlik sütunu olan tabloda (grup, maliyet merkezi) pasifleşir.
BEGIN;

-- Kaynak koruması öteki referans tablolarına da (bugüne kadarki satırlar ServiceNow'dan)
ALTER TABLE ref.cmn_location ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'servicenow'
  CHECK (source IN ('servicenow', 'entra', 'evren'));
ALTER TABLE ref.cmn_department ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'servicenow'
  CHECK (source IN ('servicenow', 'entra', 'evren'));
ALTER TABLE ref.core_company ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'servicenow'
  CHECK (source IN ('servicenow', 'entra', 'evren'));
CREATE INDEX IF NOT EXISTS cmn_location_name ON ref.cmn_location (lower(name));
CREATE INDEX IF NOT EXISTS cmn_department_name ON ref.cmn_department (lower(name));

CREATE TABLE ingest.reference_edit (
  sys_id        meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  table_name    text NOT NULL CHECK (table_name IN ('sys_user_group', 'cmn_location', 'cmn_department',
                                                    'cmn_cost_center', 'core_company')),
  ref_sys_id    meta.sysid NOT NULL,
  action        text NOT NULL CHECK (action IN ('create', 'update', 'deactivate', 'activate')),
  values        jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(values) = 'object'),
  reason        text NOT NULL CHECK (length(btrim(reason)) BETWEEN 10 AND 2000),
  batch_id      meta.sysid,
  requested_by  text NOT NULL,
  requested_at  timestamptz NOT NULL DEFAULT clock_timestamp(),  -- aynı işlemdeki istekler yazıldığı sırayla uygulanır
  status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'rejected')),
  result_note   text,
  applied_at    timestamptz,
  CHECK ((status = 'pending') = (applied_at IS NULL)),
  CHECK (action <> 'create' OR values ? 'name')
);
COMMENT ON TABLE ingest.reference_edit IS
  'Referans verisinin elle girişi (grup, konum, departman, maliyet merkezi, şirket): gerekçeli istek; uzlaştırıcı uygular';
CREATE INDEX reference_edit_queue ON ingest.reference_edit (requested_at) WHERE status = 'pending';
CREATE INDEX reference_edit_row ON ingest.reference_edit (table_name, ref_sys_id, requested_at DESC);
-- Yeni istek uzlaştırıcıyı hemen uyandırır (göç 0009 kanalı); bildirim kaçsa da düzenli tarama yakalar
CREATE TRIGGER reference_edit_notify AFTER INSERT ON ingest.reference_edit
  FOR EACH STATEMENT EXECUTE FUNCTION ingest.notify_work();

-- En az yetki: API isteği yazar (durumu değiştiremez); uzlaştırıcı uygular ve satırı Evren kaynağıyla yazar
GRANT SELECT, INSERT (table_name, ref_sys_id, action, values, reason, batch_id, requested_by)
  ON ingest.reference_edit TO evren_app_api;
GRANT SELECT ON ingest.reference_edit TO evren_app_reconciler, evren_auditor_ro;
GRANT UPDATE (status, result_note, applied_at) ON ingest.reference_edit TO evren_app_reconciler;
GRANT INSERT (source) ON ref.sys_user_group, ref.cmn_location, ref.cmn_department, ref.cmn_cost_center, ref.core_company
  TO evren_app_reconciler;
GRANT UPDATE (active) ON ref.cmn_cost_center TO evren_app_reconciler;

-- Yetki: Konfigürasyon yöneticisi referans verisi girer (okuma CI okuma iznine bağlı)
INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, 'reference', 'write', NULL, 'internal', NULL, d
  FROM (VALUES ('evren_config_manager', 'Destek grubu, konum, departman, maliyet merkezi ve şirketi elle ya da CSV ile girer')) AS v(r, d)
 WHERE EXISTS (SELECT 1 FROM iam.role WHERE name = v.r)
   AND NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = v.r AND p.resource = 'reference' AND p.operation = 'write');

COMMIT;
