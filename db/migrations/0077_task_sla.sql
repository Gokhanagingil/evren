-- 0077 — Süreç kayıtlarında iş süresi hedefi (E1.4, F4-06, ADR-0080): ServiceNow task_sla deseni
--
-- * itsm.task_sla: kayda bağlanan iş süresi. Tanım kurum politikasındadır (metadata/sla.yaml; contract_sla karşılığı);
--   satır bağlandığı anın adını, türünü, takvimini ve süresini taşır (politika sonra değişse de bağlanan süre korunur).
-- * Olayları (bağlama, duraklatma, sürdürme, tamamlama, iptal) API kaydın işlemi içinde yazar. business_elapsed son
--   duraklatmaya kadar biriken iş saniyesidir; işleyen bölümün başı resumed_at. İlerleme okuma anında hesaplanır.
-- * Görev çalışanı her turda işleyen süreleri sınar: uyarı ve ihlal işaretleri, hedef ve uyarı anının yenilenmesi
--   (takvim ve tatil politikası değişince), bildirim. Satır eklemez, aşamayı değiştirmez.
-- * Satır silinmez; tamamlanan ya da iptal edilen satır değişmez; kayıt, tanım, tür, başlangıç ve süre hiç değişmez.
-- * Görev çalışanı karar bekleyen onay satırlarını okur (hatırlatma bildirimi; E1.3'te ertelenmişti).
BEGIN;

CREATE TABLE IF NOT EXISTS itsm.task_sla (
  sys_id            meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  task              meta.sysid NOT NULL REFERENCES itsm.task(sys_id),
  sla               text NOT NULL CHECK (sla ~ '^[a-z0-9][a-z0-9-]{1,59}$'),      -- tanımın kimliği (contract_sla)
  sla_label         text NOT NULL CHECK (char_length(sla_label) BETWEEN 2 AND 80),
  kind              text NOT NULL CHECK (kind IN ('response', 'resolution')),
  schedule          text NOT NULL CHECK (schedule ~ '^[a-z0-9][a-z0-9-]{1,59}$'),
  duration_seconds  integer NOT NULL CHECK (duration_seconds > 0),
  stage             text NOT NULL DEFAULT 'in_progress'
                    CHECK (stage IN ('in_progress', 'paused', 'completed', 'cancelled')),
  start_time        timestamptz NOT NULL,
  end_time          timestamptz,
  business_elapsed  integer NOT NULL DEFAULT 0 CHECK (business_elapsed >= 0),
  resumed_at        timestamptz,
  pause_time        timestamptz,
  pause_seconds     integer NOT NULL DEFAULT 0 CHECK (pause_seconds >= 0),
  planned_end_time  timestamptz,
  warn_time         timestamptz,
  has_breached      boolean NOT NULL DEFAULT false,
  breached_at       timestamptz,
  warned_at         timestamptz,
  sys_created_on    timestamptz NOT NULL DEFAULT now(),
  sys_created_by    text NOT NULL,
  sys_updated_on    timestamptz NOT NULL DEFAULT now(),
  sys_updated_by    text NOT NULL,
  CHECK ((stage IN ('completed', 'cancelled')) = (end_time IS NOT NULL)),
  CHECK ((stage = 'in_progress') = (resumed_at IS NOT NULL)),
  CHECK ((stage = 'paused') = (pause_time IS NOT NULL)),
  CHECK (stage = 'in_progress' OR (planned_end_time IS NULL AND warn_time IS NULL)),
  CHECK (has_breached = (breached_at IS NOT NULL))
);
-- Bir tanım bir kayıtta aynı anda bir kez işler
CREATE UNIQUE INDEX IF NOT EXISTS task_sla_running ON itsm.task_sla (task, sla) WHERE stage IN ('in_progress', 'paused');
CREATE INDEX IF NOT EXISTS task_sla_task ON itsm.task_sla (task);
CREATE INDEX IF NOT EXISTS task_sla_due ON itsm.task_sla (planned_end_time) WHERE stage = 'in_progress';
CREATE INDEX IF NOT EXISTS sysapproval_approver_waiting ON itsm.sysapproval_approver (sys_created_on)
  WHERE state = 'requested';

CREATE OR REPLACE FUNCTION itsm.tg_task_sla_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'iş süresi kaydı silinemez' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.stage IN ('completed', 'cancelled') THEN
    RAISE EXCEPTION 'tamamlanan ya da iptal edilen iş süresi değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.task <> OLD.task OR NEW.sla <> OLD.sla OR NEW.kind <> OLD.kind OR NEW.start_time <> OLD.start_time
     OR NEW.duration_seconds <> OLD.duration_seconds OR NEW.schedule <> OLD.schedule OR NEW.sla_label <> OLD.sla_label THEN
    RAISE EXCEPTION 'iş süresinin kaydı, tanımı, başlangıcı ve süresi değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.has_breached AND NOT NEW.has_breached THEN
    RAISE EXCEPTION 'ihlal işareti kaldırılamaz' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS task_sla_guard ON itsm.task_sla;
CREATE TRIGGER task_sla_guard BEFORE UPDATE OR DELETE ON itsm.task_sla
  FOR EACH ROW EXECUTE FUNCTION itsm.tg_task_sla_guard();

-- ---------------------------------------------------------------- izinler
GRANT SELECT ON itsm.task_sla TO evren_app_api, evren_auditor_ro;
GRANT INSERT (task, sla, sla_label, kind, schedule, duration_seconds, stage, start_time, end_time, business_elapsed,
              resumed_at, pause_time, pause_seconds, planned_end_time, warn_time, has_breached, breached_at,
              sys_created_by, sys_updated_by)
  ON itsm.task_sla TO evren_app_api;
GRANT UPDATE (stage, end_time, business_elapsed, resumed_at, pause_time, pause_seconds, planned_end_time, warn_time,
              has_breached, breached_at, sys_updated_on, sys_updated_by)
  ON itsm.task_sla TO evren_app_api;

-- Görev çalışanı: süreleri ve onay satırlarını okur, yalnız işaretleri ve hedef anlarını yazar
GRANT USAGE ON SCHEMA itsm TO evren_app_governance;
GRANT SELECT ON itsm.task, itsm.task_sla, itsm.sysapproval_approver TO evren_app_governance;
GRANT UPDATE (planned_end_time, warn_time, has_breached, breached_at, warned_at, sys_updated_on, sys_updated_by)
  ON itsm.task_sla TO evren_app_governance;

COMMIT;
