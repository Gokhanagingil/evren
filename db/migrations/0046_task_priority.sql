-- 0046 — Kapsam politikası: kritikliğe göre öncelik (P1.4, F1-30, ADR-0046)
--
-- Kural görevi, CI'ın etki zinciriyle taşıdığı hizmetlerin en yüksek iş kritikliği (etki) × kuralın önemi (aciliyet)
-- ile öncelik alır (ServiceNow'daki etki × aciliyet deseni; politika metadata/priority.yaml). Süre, önceliğin süresi
-- ile kuralın süresinden kısa olanıdır. Hizmetin kritikliği değişince açık görevin önceliği değişir; süresi yalnızca
-- kısalır. Öncelik ServiceNow'a standart `priority` alanıyla gider; değişince güncellenir.
BEGIN;

ALTER TABLE gov.task
  ADD COLUMN priority       smallint CHECK (priority BETWEEN 1 AND 5),
  ADD COLUMN priority_basis jsonb CHECK (priority_basis IS NULL OR (jsonb_typeof(priority_basis) = 'object'
                                                                     AND length(priority_basis::text) <= 2000)),
  ADD COLUMN priority_sent  smallint CHECK (priority_sent BETWEEN 1 AND 5),
  ADD CONSTRAINT task_priority_basis CHECK ((priority IS NULL) = (priority_basis IS NULL));
COMMENT ON COLUMN gov.task.priority IS 'Öncelik 1 Kritik … 5 Planlı (P1.4); NULL: öncelik hesaplanmayan görev';
COMMENT ON COLUMN gov.task.priority_sent IS 'ServiceNow kaydına en son yazılan öncelik';
CREATE INDEX task_open_priority ON gov.task (priority, due_at) WHERE state = 'open';

-- Kapanan görevin önceliği de değişmez (koruma tetikleyicisi yalnızca 0031'deki sütunları denetliyordu)
CREATE OR REPLACE FUNCTION gov.tg_task_priority_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.state <> 'open' AND (NEW.priority, NEW.priority_basis, NEW.due_at)
                             IS DISTINCT FROM (OLD.priority, OLD.priority_basis, OLD.due_at) THEN
    RAISE EXCEPTION 'Kapanan görevin önceliği ve süresi değişmez' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS task_priority_guard ON gov.task;
CREATE TRIGGER task_priority_guard BEFORE UPDATE ON gov.task FOR EACH ROW EXECUTE FUNCTION gov.tg_task_priority_guard();

-- Öncelik değişikliği görev olayıdır (denetim izine girer)
ALTER TABLE gov.task_event DROP CONSTRAINT IF EXISTS task_event_action_check;
ALTER TABLE gov.task_event ADD CONSTRAINT task_event_action_check CHECK (action IN (
  'created', 'delivered', 'delivery_failed', 'kept_in_evren', 'synced', 'external_closed', 'completed', 'cancelled',
  'closed_sent', 'reassigned', 'reminded', 'overdue', 'priority_changed'));

-- ---------------------------------------------------------------- yetkiler
-- Görev çalışanı önceliği açarken yazar, kritiklik değişince günceller ve ServiceNow'a gönderdiğini işaretler.
-- API önceliği yazamaz (öncelik hesaplanır; elle yükseltme ayrı bir karar olur).
GRANT INSERT (priority, priority_basis) ON gov.task TO evren_app_governance;
GRANT UPDATE (priority, priority_basis, due_at, priority_sent) ON gov.task TO evren_app_governance;

COMMIT;
