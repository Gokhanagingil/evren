-- 0041 — Kural merkezi: tanımlama (IRE) kuralı da değişiklik setiyle değişir (K1.2b, F1-32, ADR-0047)
--
-- Yalnızca bağımsız kuralların girdileri değişir (bağımlı kural üst CI bağlamıyla çözülür, ADR-0029). Var olan kimlik
-- bağları değişmez (kural 3); yeni kural yalnızca henüz bağlanmamış, yeni gelen kayıtlara uygulanır. Durum geçişleri,
-- görevler ayrılığı ve silinmezlik 0011'deki tetikleyicilerle aynı kalır.
BEGIN;

ALTER TABLE meta.schema_change DROP CONSTRAINT schema_change_operation_check;
ALTER TABLE meta.schema_change ADD CONSTRAINT schema_change_operation_check CHECK (operation IN (
  'add_class', 'modify_class', 'deactivate_class', 'add_field', 'modify_field', 'deprecate_field', 'drop_field',
  'promote_field_to_column', 'add_choice', 'modify_choice', 'add_relationship_type',
  'add_data_source', 'set_source_lifecycle',
  'set_reconciliation_rule', 'set_refresh_rule', 'set_staleness_rule', 'set_identification_rule'));

COMMIT;
