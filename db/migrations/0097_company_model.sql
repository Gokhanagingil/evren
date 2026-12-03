-- 0097 — Şirket modeli: müşteri bayrağı ve üst şirket (M1.3, F1-46, ADR-0100)
--
-- ServiceNow core_company'nin customer (evet/hayır) ve parent (aynı tabloya başvuru) alanları, adları değişmeden.
-- Şirketin yetkili kaynağı bugün ServiceNow'dur (ileride CRM; ADR-0095); Evren bu alanları alır, değiştirmez.
-- Müşteri ayrımı (T1) bu bayrağa ve üst şirket zincirine dayanır. Alanlar ServiceNow'dan alımla gelir; eski satırlarda
-- müşteri bayrağı "hayır"dır (ServiceNow'daki öntanımla aynı).
BEGIN;

ALTER TABLE ref.core_company
  ADD COLUMN IF NOT EXISTS customer boolean NOT NULL DEFAULT false,
  ADD COLUMN IF NOT EXISTS parent meta.sysid,
  ADD CONSTRAINT core_company_parent_not_self CHECK (parent IS NULL OR parent <> sys_id);
COMMENT ON COLUMN ref.core_company.customer IS 'ServiceNow core_company.customer: şirket müşteridir (ADR-0100)';
COMMENT ON COLUMN ref.core_company.parent IS 'ServiceNow core_company.parent: üst şirket (aynı tablo; ADR-0100)';
CREATE INDEX IF NOT EXISTS core_company_parent ON ref.core_company (parent) WHERE parent IS NOT NULL;
CREATE INDEX IF NOT EXISTS core_company_customer ON ref.core_company (sys_id) WHERE customer;

-- En az yetki: referans alımı yeni sütunları yazar (uzlaştırıcı; öteki sütunlar gibi sütun düzeyinde)
GRANT INSERT (customer, parent), UPDATE (customer, parent) ON ref.core_company TO evren_app_reconciler;

COMMIT;
