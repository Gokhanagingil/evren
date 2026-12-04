-- 0109 — İlişki kurallarının uygulama kipi panelden (C2.4)
--
-- * Değişiklik setine "set_relation_enforcement" işlemi: izinli ilişki kurallarının uygulama kipi (kapalı, uyar, zorla)
--   Veri modeli → İlişki kuralları'ndan değişir. Şema metadata'sıdır (kural 6): şema izinleriyle hazırlanır ve onaylanır
--   (hazırlayan onaylayamaz), yayında metadata/changes/ dosyası olur ve dağıtımla yürürlüğe girer; tersi taslak olur.
BEGIN;

ALTER TABLE meta.schema_change DROP CONSTRAINT schema_change_operation_check;
ALTER TABLE meta.schema_change ADD CONSTRAINT schema_change_operation_check CHECK (operation IN (
  'add_class', 'modify_class', 'deactivate_class', 'add_field', 'modify_field', 'deprecate_field', 'drop_field',
  'promote_field_to_column', 'add_choice', 'modify_choice', 'add_relationship_type', 'modify_relationship_type',
  'add_relation_rule', 'remove_relation_rule', 'set_relation_enforcement',
  'add_data_source', 'set_source_lifecycle',
  'set_reconciliation_rule', 'set_refresh_rule', 'set_staleness_rule', 'set_identification_rule',
  'set_policy', 'set_process'));

COMMIT;
