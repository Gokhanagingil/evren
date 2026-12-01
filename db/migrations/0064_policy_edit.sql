-- 0064 — Kurum politikalarının panelden yönetimi (Z1.3, F3-10, ADR-0067)
--
-- * Değişiklik setine "set_policy" işlemi: politika belgesinin bir bölümü (dondurma takvimi, onay kuralları, risk
--   eşikleri). Durum geçişleri, görevler ayrılığı (hazırlayan onaylayamaz) ve silinmezlik 0011/0043'teki gibi kalır.
-- * Ayrı izin: politika hazırlama (policy_draft) ve politika onayı (policy_approve). Şema izinleri politika setini
--   açmaz; politika izinleri şema setini açmaz (değişiklik yöneticisi sınıf/alan değiştiremez).
-- * Politika yöneticisi rolü: hazırlar ve başkasının hazırladığını onaylar (aynı kişi ikisini birden yapamaz: 0011
--   kısıtı). Konfigürasyon yöneticisi de politika hazırlar ve onaylar (CMDB süreç sahibi).
BEGIN;

ALTER TABLE meta.schema_change DROP CONSTRAINT schema_change_operation_check;
ALTER TABLE meta.schema_change ADD CONSTRAINT schema_change_operation_check CHECK (operation IN (
  'add_class', 'modify_class', 'deactivate_class', 'add_field', 'modify_field', 'deprecate_field', 'drop_field',
  'promote_field_to_column', 'add_choice', 'modify_choice', 'add_relationship_type', 'modify_relationship_type',
  'add_relation_rule', 'remove_relation_rule',
  'add_data_source', 'set_source_lifecycle',
  'set_reconciliation_rule', 'set_refresh_rule', 'set_staleness_rule', 'set_identification_rule',
  'set_policy'));

ALTER TABLE iam.permission DROP CONSTRAINT IF EXISTS permission_operation_check;
ALTER TABLE iam.permission ADD CONSTRAINT permission_operation_check CHECK (operation IN (
  'read', 'create', 'write', 'delete', 'merge', 'split', 'review_match', 'ingest', 'schema_draft', 'schema_approve',
  'rules_admin', 'iam_admin', 'audit_read', 'connector_read', 'connector_admin', 'anomaly_review', 'attest', 'retire',
  'task_admin', 'audit_review', 'ops_admin', 'replica_admin', 'policy_draft', 'policy_approve'));

INSERT INTO iam.role (name, label_tr, description, elevated, machine) VALUES
  ('evren_policy_manager', 'Politika yöneticisi',
   'Kurum politikalarını (değişiklik dondurma takvimi, risk eşikleri, onay kuralları) değişiklik setiyle hazırlar ve '
   'başkasının hazırladığını onaylar', false, false)
ON CONFLICT (name) DO NOTHING;

INSERT INTO iam.role_contains (role, contains)
SELECT 'evren_policy_manager', 'evren_reader'
 WHERE NOT EXISTS (SELECT 1 FROM iam.role_contains WHERE role = 'evren_policy_manager' AND contains = 'evren_reader');

INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, 'policy', op, NULL, 'internal', NULL, d
  FROM (VALUES ('policy_draft', 'Politika değişikliğini taslak olarak hazırlar'),
               ('policy_approve', 'Politika değişikliğini onaylar ve yayınlar; kendi hazırladığını onaylayamaz')) AS v(op, d)
 CROSS JOIN unnest(ARRAY['evren_policy_manager', 'evren_config_manager']) AS r
 WHERE NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = r AND p.resource = 'policy' AND p.operation = v.op);

COMMIT;
