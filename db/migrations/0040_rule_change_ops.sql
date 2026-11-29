-- 0040 — Kural merkezi: kurallar da değişiklik setiyle değişir (K1.2, F1-32, ADR-0047)
--
-- Uzlaştırma önceliği, veri tazeleme ve eskime kuralları metadata'dır (kural 6): panelden taslak hazırlanır, hazırlayan
-- dışında biri onaylar, yayın metadata/changes/ altına değişiklik dosyası üretir (ADR-0015). Bu göç yalnızca işlem
-- türü kısıtını genişletir; durum geçişleri, görevler ayrılığı ve silinmezlik 0011'deki tetikleyicilerle aynı kalır.
BEGIN;

ALTER TABLE meta.schema_change DROP CONSTRAINT schema_change_operation_check;
ALTER TABLE meta.schema_change ADD CONSTRAINT schema_change_operation_check CHECK (operation IN (
  'add_class', 'modify_class', 'deactivate_class', 'add_field', 'modify_field', 'deprecate_field', 'drop_field',
  'promote_field_to_column', 'add_choice', 'modify_choice', 'add_relationship_type',
  'add_data_source', 'set_source_lifecycle',
  'set_reconciliation_rule', 'set_refresh_rule', 'set_staleness_rule'));

COMMIT;
