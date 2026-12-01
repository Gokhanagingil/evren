-- 0067 — Maliyet kök alanları (Z1.4b, F3-07, ADR-0069)
--
-- * cmdb.cmdb_ci.cost: ServiceNow cmdb_ci "Cost" (yerel para biriminde finansal değer). Evren'deki anlamı kurum
--   politikasıdır (metadata/cost.yaml: aylık işletim maliyeti); negatif olamaz.
-- * cmdb.cmdb_ci.cost_cc: ServiceNow "Cost currency" (ISO 4217 üç harf, ör. TRY). Boşsa politikadaki para birimi.
-- Yönetişim alanıdır: keşif araçları yazamaz; ServiceNow ilk yüklemesi, elle düzenleme ve toplu güncelleme (Manual
-- kaynak kaydı → uzlaştırma) yazar (metadata/reconciliation_rules.yaml). Kolonlar metadata/classes.yaml'daki cmdb_ci
-- alanlarıyla ve evren_core.metadata.CORE_COLUMNS ile aynı sıradadır. Tablo düzeyindeki yetkiler değişmez.
BEGIN;

ALTER TABLE cmdb.cmdb_ci ADD COLUMN IF NOT EXISTS cost    numeric(18, 2) CHECK (cost >= 0);
ALTER TABLE cmdb.cmdb_ci ADD COLUMN IF NOT EXISTS cost_cc text CHECK (cost_cc ~ '^[A-Z]{3}$');
CREATE INDEX IF NOT EXISTS cmdb_ci_cost ON cmdb.cmdb_ci (sys_id) INCLUDE (cost, cost_cc) WHERE cost IS NOT NULL;

COMMIT;
