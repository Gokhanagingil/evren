-- 0073 — Süreç kayıtlarının veri modeli (E1.1, F4-02, ADR-0077): ServiceNow task deseni
--
-- * itsm.task: task soyağacının bütün kayıtları (incident, problem, change_request, sc_request, sc_req_item, sc_task);
--   taban alanlar sütun, sınıf alanları class_attributes (metadata/task_model.yaml denetler). Kayıt silinmez; kapanır.
-- * itsm.task_ci: etkilenen CI'lar (ServiceNow task_ci: task, ci_item).
-- * itsm.sys_journal_field: iş notları ve yorumlar; yalnız eklenir (ServiceNow'daki gibi ayrı tablo).
-- * itsm.number_counter / itsm.next_number(önek): önek başına numara (INC0010001).
-- * Rol: Süreç uzmanı (evren_itsm_agent; Entra Evren.ItsmAgent) kayıt açar ve okur; Denetçi okur. Olay kaydı kişisel
--   veri taşıyabileceği için CMDB okuyucusu süreç kayıtlarını varsayılan olarak görmez.
-- * Yazan yalnız API (evren_app_api); golden record'a (cmdb) dokunulmaz.
BEGIN;

CREATE SCHEMA IF NOT EXISTS itsm;

CREATE TABLE IF NOT EXISTS itsm.number_counter (
  prefix  text PRIMARY KEY CHECK (prefix ~ '^[A-Z]{2,8}$'),
  next    bigint NOT NULL DEFAULT 10001 CHECK (next > 0)
);

CREATE OR REPLACE FUNCTION itsm.next_number(p_prefix text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, itsm AS $$
DECLARE n bigint;
BEGIN
  INSERT INTO itsm.number_counter (prefix) VALUES (p_prefix) ON CONFLICT (prefix) DO NOTHING;
  UPDATE itsm.number_counter SET next = next + 1 WHERE prefix = p_prefix RETURNING next - 1 INTO n;
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION itsm.next_number(text) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS itsm.task (
  sys_id            meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  sys_class_name    text NOT NULL CHECK (sys_class_name ~ '^[a-z][a-z0-9_]{1,79}$'),
  number            text NOT NULL UNIQUE CHECK (number ~ '^[A-Z]{2,8}[0-9]{5,10}$'),
  short_description text NOT NULL CHECK (length(short_description) BETWEEN 1 AND 160),
  description       text CHECK (length(description) <= 4000),
  state             integer NOT NULL,
  active            boolean NOT NULL DEFAULT true,
  impact            smallint CHECK (impact BETWEEN 1 AND 3),
  urgency           smallint CHECK (urgency BETWEEN 1 AND 3),
  priority          smallint CHECK (priority BETWEEN 1 AND 5),
  assignment_group  meta.sysid REFERENCES ref.sys_user_group(sys_id),
  assigned_to       meta.sysid REFERENCES ref.sys_user(sys_id),
  cmdb_ci           meta.sysid REFERENCES cmdb.cmdb_ci(sys_id),
  parent            meta.sysid REFERENCES itsm.task(sys_id),
  contact_type      text CHECK (length(contact_type) <= 40),
  due_date          timestamptz,
  opened_by         text NOT NULL,
  opened_at         timestamptz NOT NULL DEFAULT now(),
  closed_by         text,
  closed_at         timestamptz,
  close_notes       text CHECK (length(close_notes) <= 4000),
  class_attributes  jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(class_attributes) = 'object'),
  sys_created_on    timestamptz NOT NULL DEFAULT now(),
  sys_created_by    text NOT NULL,
  sys_updated_on    timestamptz NOT NULL DEFAULT now(),
  sys_updated_by    text NOT NULL,
  sys_mod_count     integer NOT NULL DEFAULT 0,
  CHECK (active OR closed_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS task_class_active ON itsm.task (sys_class_name, active, opened_at DESC);
CREATE INDEX IF NOT EXISTS task_group_active ON itsm.task (assignment_group) WHERE active;
CREATE INDEX IF NOT EXISTS task_cmdb_ci ON itsm.task (cmdb_ci) WHERE cmdb_ci IS NOT NULL;

CREATE TABLE IF NOT EXISTS itsm.task_ci (
  sys_id          meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  task            meta.sysid NOT NULL REFERENCES itsm.task(sys_id),
  ci_item         meta.sysid NOT NULL REFERENCES cmdb.cmdb_ci(sys_id),
  sys_created_on  timestamptz NOT NULL DEFAULT now(),
  sys_created_by  text NOT NULL,
  UNIQUE (task, ci_item)
);
CREATE INDEX IF NOT EXISTS task_ci_item ON itsm.task_ci (ci_item);

CREATE TABLE IF NOT EXISTS itsm.sys_journal_field (
  sys_id          meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  name            text NOT NULL,
  element         text NOT NULL CHECK (element IN ('work_notes', 'comments')),
  element_id      meta.sysid NOT NULL REFERENCES itsm.task(sys_id),
  value           text NOT NULL CHECK (length(value) BETWEEN 1 AND 4000),
  sys_created_on  timestamptz NOT NULL DEFAULT now(),
  sys_created_by  text NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_element ON itsm.sys_journal_field (element_id, sys_created_on);

CREATE OR REPLACE FUNCTION itsm.tg_journal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'günlük kaydı değiştirilemez ve silinemez' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS journal_guard ON itsm.sys_journal_field;
CREATE TRIGGER journal_guard BEFORE UPDATE OR DELETE ON itsm.sys_journal_field
  FOR EACH ROW EXECUTE FUNCTION itsm.tg_journal_guard();

-- Kayıt silinmez (kapanır); sınıf ve numara değişmez
CREATE OR REPLACE FUNCTION itsm.tg_task_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'süreç kaydı silinemez; kapatılır' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.sys_class_name <> OLD.sys_class_name OR NEW.number <> OLD.number OR NEW.opened_by <> OLD.opened_by
     OR NEW.opened_at <> OLD.opened_at THEN
    RAISE EXCEPTION 'sınıf, numara ve açılış bilgisi değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  NEW.sys_mod_count := OLD.sys_mod_count + 1;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS task_guard ON itsm.task;
CREATE TRIGGER task_guard BEFORE UPDATE OR DELETE ON itsm.task
  FOR EACH ROW EXECUTE FUNCTION itsm.tg_task_guard();

-- ---------------------------------------------------------------- rol ve izinler
INSERT INTO iam.role (name, label_tr, description, elevated, machine) VALUES
  ('evren_itsm_agent', 'Süreç uzmanı',
   'Olay, problem, değişiklik ve talep kayıtlarını açar, okur, iş notu ve yorum ekler (ESM süreç kayıtları)', false, false)
ON CONFLICT (name) DO NOTHING;
INSERT INTO iam.role_contains (role, contains)
SELECT 'evren_itsm_agent', 'evren_reader'
 WHERE NOT EXISTS (SELECT 1 FROM iam.role_contains WHERE role = 'evren_itsm_agent' AND contains = 'evren_reader');
INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, 'task', op, NULL, 'confidential', NULL, d
  FROM (VALUES ('evren_itsm_agent', 'read', 'Süreç kayıtlarını, iş notlarını ve yorumları görür'),
               ('evren_itsm_agent', 'write', 'Süreç kaydı açar; iş notu ve yorum ekler'),
               ('evren_auditor', 'read', 'Süreç kayıtlarını görür (denetim)')) AS v(r, op, d)
 WHERE EXISTS (SELECT 1 FROM iam.role WHERE name = v.r)
   AND NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = v.r AND p.resource = 'task' AND p.operation = v.op);

GRANT USAGE ON SCHEMA itsm TO evren_app_api, evren_auditor_ro;
GRANT SELECT ON itsm.task, itsm.task_ci, itsm.sys_journal_field TO evren_app_api, evren_auditor_ro;
GRANT INSERT (sys_class_name, number, short_description, description, state, active, impact, urgency, priority,
              assignment_group, assigned_to, cmdb_ci, parent, contact_type, due_date, opened_by, opened_at,
              closed_by, closed_at, class_attributes, sys_created_by, sys_updated_by) ON itsm.task TO evren_app_api;
GRANT UPDATE (short_description, description, state, active, impact, urgency, priority, assignment_group, assigned_to,
              cmdb_ci, parent, contact_type, due_date, closed_by, closed_at, close_notes, class_attributes,
              sys_updated_on, sys_updated_by) ON itsm.task TO evren_app_api;
GRANT INSERT (task, ci_item, sys_created_by) ON itsm.task_ci TO evren_app_api;
GRANT DELETE ON itsm.task_ci TO evren_app_api;
GRANT INSERT (name, element, element_id, value, sys_created_by) ON itsm.sys_journal_field TO evren_app_api;
GRANT EXECUTE ON FUNCTION itsm.next_number(text) TO evren_app_api;

COMMIT;
