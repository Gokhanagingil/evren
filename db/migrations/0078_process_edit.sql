-- 0078 — Süreç tanımının panelden değiştirilmesi (E1.4b, F4-06, ADR-0081)
--
-- * Değişiklik setine "set_process" işlemi: süreç kaydı sınıfının formu, durum geçişleri ya da durum kuralları (duruma
--   girerken zorunlu alanlar, iş süresi etkisi). Süreç tanımı şema metadata'sıdır (kural 6): şema izinleriyle
--   hazırlanır ve onaylanır (hazırlayan onaylayamaz, 0011 kısıtı), yayında metadata/changes/ dosyası olur ve dağıtımla
--   yürürlüğe girer. Durum geçişleri, silinmezlik ve görevler ayrılığı 0011/0043'teki gibi kalır.
BEGIN;

ALTER TABLE meta.schema_change DROP CONSTRAINT schema_change_operation_check;
ALTER TABLE meta.schema_change ADD CONSTRAINT schema_change_operation_check CHECK (operation IN (
  'add_class', 'modify_class', 'deactivate_class', 'add_field', 'modify_field', 'deprecate_field', 'drop_field',
  'promote_field_to_column', 'add_choice', 'modify_choice', 'add_relationship_type', 'modify_relationship_type',
  'add_relation_rule', 'remove_relation_rule',
  'add_data_source', 'set_source_lifecycle',
  'set_reconciliation_rule', 'set_refresh_rule', 'set_staleness_rule', 'set_identification_rule',
  'set_policy', 'set_process'));

COMMIT;
