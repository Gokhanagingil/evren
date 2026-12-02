-- 0076 — Süreç kayıtlarında onay (E1.3, F4-06, ADR-0079): ServiceNow sysapproval_approver deseni
--
-- * itsm.sysapproval_approver: kaydın onay satırları. Onay isteyen duruma girişte (metadata: durumun approval tanımı)
--   onaylayan her grup için bir satır açılır; grubun bir üyesi karar verir. Grup boşsa satır Onaylayıcı rolündeki
--   herhangi birine açıktır. iteration: kaydın kaçıncı kez onaya gönderildiği.
-- * Satır silinmez; karara bağlanan (requested dışındaki) satır değişmez; kayıt, grup, tur, onaya gönderen ve istenme
--   gerekçesi hiç değişmez (tetikleyici sahibi de durdurur).
-- * Rol: Onaylayıcı (evren_approver; Entra Evren.Approver) süreç kayıtlarını ve CMDB'yi okur, onay satırlarında karar verir.
--   Dört göz ve grup üyeliğini API denetler (kaydı açan, onaya gönderen ve atanan onaylayamaz).
-- * Yazan yalnız API (evren_app_api); denetçi salt okunur kullanıcı okur.
BEGIN;

CREATE TABLE IF NOT EXISTS itsm.sysapproval_approver (
  sys_id          meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  sysapproval     meta.sysid NOT NULL REFERENCES itsm.task(sys_id),
  source_table    text NOT NULL CHECK (source_table ~ '^[a-z][a-z0-9_]{1,79}$'),
  "group"         meta.sysid REFERENCES ref.sys_user_group(sys_id),
  approver        meta.sysid REFERENCES ref.sys_user(sys_id),
  state           text NOT NULL DEFAULT 'requested'
                  CHECK (state IN ('requested', 'approved', 'rejected', 'not_required', 'cancelled')),
  iteration       integer NOT NULL DEFAULT 1 CHECK (iteration > 0),
  level           text CHECK (level IN ('low', 'medium', 'high')),
  reason          text CHECK (char_length(reason) <= 1000),
  requested_by    text NOT NULL,
  comments        text CHECK (char_length(comments) <= 4000),
  acted_by        text,
  acted_at        timestamptz,
  sys_created_on  timestamptz NOT NULL DEFAULT now(),
  sys_created_by  text NOT NULL,
  sys_updated_on  timestamptz NOT NULL DEFAULT now(),
  sys_updated_by  text NOT NULL,
  CHECK ((state IN ('approved', 'rejected')) = (acted_at IS NOT NULL AND acted_by IS NOT NULL)),
  CHECK (state <> 'rejected' OR char_length(btrim(coalesce(comments, ''))) >= 10)
);
CREATE INDEX IF NOT EXISTS sysapproval_approver_task ON itsm.sysapproval_approver (sysapproval, iteration);
CREATE INDEX IF NOT EXISTS sysapproval_approver_open ON itsm.sysapproval_approver ("group") WHERE state = 'requested';

CREATE OR REPLACE FUNCTION itsm.tg_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'onay kaydı silinemez' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.state <> 'requested' THEN
    RAISE EXCEPTION 'karara bağlanmış onay değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.sysapproval <> OLD.sysapproval OR NEW."group" IS DISTINCT FROM OLD."group" OR NEW.iteration <> OLD.iteration
     OR NEW.requested_by <> OLD.requested_by OR NEW.reason IS DISTINCT FROM OLD.reason
     OR NEW.level IS DISTINCT FROM OLD.level OR NEW.source_table <> OLD.source_table THEN
    RAISE EXCEPTION 'onayın kaydı, grubu, turu ve istenme bilgisi değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS approval_guard ON itsm.sysapproval_approver;
CREATE TRIGGER approval_guard BEFORE UPDATE OR DELETE ON itsm.sysapproval_approver
  FOR EACH ROW EXECUTE FUNCTION itsm.tg_approval_guard();

-- ---------------------------------------------------------------- rol ve izinler
INSERT INTO iam.role (name, label_tr, description, elevated, machine) VALUES
  ('evren_approver', 'Onaylayıcı',
   'Süreç kayıtlarını okur ve üyesi olduğu grubun onay satırlarında gerekçeli karar verir (değişiklik onayı; dört göz)',
   false, false)
ON CONFLICT (name) DO NOTHING;
-- Onaylayan, değişikliğin CI'larını ve etkilediği hizmetleri görebilmeli (CMDB okuma; ABAC koşulları geçerli)
INSERT INTO iam.role_contains (role, contains)
SELECT 'evren_approver', 'evren_reader'
 WHERE NOT EXISTS (SELECT 1 FROM iam.role_contains WHERE role = 'evren_approver' AND contains = 'evren_reader');
INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, res, op, NULL, 'confidential', NULL, d
  FROM (VALUES ('evren_approver', 'task', 'read', 'Süreç kayıtlarını ve onay satırlarını görür'),
               ('evren_approver', 'approval', 'write', 'Onay satırında gerekçeli karar verir (onay, ret)')) AS v(r, res, op, d)
 WHERE EXISTS (SELECT 1 FROM iam.role WHERE name = v.r)
   AND NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = v.r AND p.resource = v.res AND p.operation = v.op);

GRANT SELECT ON itsm.sysapproval_approver TO evren_app_api, evren_auditor_ro;
GRANT INSERT (sysapproval, source_table, "group", state, iteration, level, reason, requested_by, sys_created_by,
              sys_updated_by) ON itsm.sysapproval_approver TO evren_app_api;
GRANT UPDATE (state, approver, comments, acted_by, acted_at, sys_updated_on, sys_updated_by)
  ON itsm.sysapproval_approver TO evren_app_api;

COMMIT;
