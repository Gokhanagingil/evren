-- 0048 — Eşleştirme kuyruğunda toplu karar ve atama (F1-29) ile ilişki modelinin değişiklik setiyle yönetimi (F1-22)
-- (S1.2, ADR-0049)
--
-- Kuyruk: kayıt kişiye ve/veya gruba atanır; toplu kararın her kaydı aynı toplu karar kimliğini taşır (denetimde
-- birlikte görülür). API yine yalnızca karar ve atama sütunlarını günceller; kimlik bağını uzlaştırıcı kurar (kural 1).
-- Değişiklik seti: ilişki tipinin Türkçe adı ve etki yönü değişebilir, izinli ilişki kuralı eklenip kaldırılabilir.
-- Tip adı ServiceNow anahtarıdır, değişmez. Durum geçişleri, görevler ayrılığı ve silinmezlik 0011'deki gibi kalır.
BEGIN;

ALTER TABLE meta.schema_change DROP CONSTRAINT schema_change_operation_check;
ALTER TABLE meta.schema_change ADD CONSTRAINT schema_change_operation_check CHECK (operation IN (
  'add_class', 'modify_class', 'deactivate_class', 'add_field', 'modify_field', 'deprecate_field', 'drop_field',
  'promote_field_to_column', 'add_choice', 'modify_choice', 'add_relationship_type', 'modify_relationship_type',
  'add_relation_rule', 'remove_relation_rule',
  'add_data_source', 'set_source_lifecycle',
  'set_reconciliation_rule', 'set_refresh_rule', 'set_staleness_rule', 'set_identification_rule'));

ALTER TABLE ingest.match_candidate
  ADD COLUMN assigned_user  meta.sysid REFERENCES ref.sys_user(sys_id),
  ADD COLUMN assigned_group meta.sysid REFERENCES ref.sys_user_group(sys_id),
  ADD COLUMN assigned_by    text CHECK (assigned_by IS NULL OR length(assigned_by) <= 200),
  ADD COLUMN assigned_at    timestamptz,
  ADD COLUMN decision_batch uuid;
CREATE INDEX match_candidate_assigned_user ON ingest.match_candidate (assigned_user) WHERE status = 'open';
CREATE INDEX match_candidate_assigned_group ON ingest.match_candidate (assigned_group) WHERE status = 'open';
CREATE INDEX match_candidate_batch ON ingest.match_candidate (decision_batch) WHERE decision_batch IS NOT NULL;

GRANT UPDATE (assigned_user, assigned_group, assigned_by, assigned_at, decision_batch) ON ingest.match_candidate
  TO evren_app_api;

COMMENT ON COLUMN ingest.match_candidate.decision_batch IS
  'Toplu kararın kimliği (F1-29): aynı gerekçeyle birlikte karar verilen kayıtlar. Tek kararda boş.';

COMMIT;
