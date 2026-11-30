-- 0059 — Görev kanalının ServiceNow'dan Evren'e devri (A1.4, F2-11, ADR-0060)
--
-- * Yaşam döngüsü davranışa bağlanır: yalnız etkin kanala görev açılır (veritabanı da zorlar); "devrediliyor" kanal
--   yeni görev almaz, açık görevleri eşitlenmeye devam eder; açık veya taşınmayı bekleyen görevi olan kanal emekliye
--   ayrılamaz.
-- * Taşıma: Konfigürasyon yöneticisi açık görevleri hedef kanala taşımayı ister (``transfer_to``); görev çalışanı
--   ServiceNow kaydını standart alanlarla kapatır, görevin kanalını değiştirir. Kimlik, numara, karar ve geçmiş aynı
--   görevde kalır; ServiceNow kayıt numarası tarihçe olarak durur. Yarıda kesilirse sonraki turda kaldığı yerden sürer.
BEGIN;

ALTER TABLE gov.task ADD COLUMN IF NOT EXISTS transfer_to text REFERENCES gov.task_channel (name);
ALTER TABLE gov.task ADD COLUMN IF NOT EXISTS transfer_attempts integer NOT NULL DEFAULT 0
  CHECK (transfer_attempts >= 0);
ALTER TABLE gov.task ADD COLUMN IF NOT EXISTS transfer_note text CHECK (transfer_note IS NULL OR length(transfer_note) <= 300);
ALTER TABLE gov.task DROP CONSTRAINT IF EXISTS task_transfer_target;
ALTER TABLE gov.task ADD CONSTRAINT task_transfer_target CHECK (transfer_to IS NULL OR transfer_to <> channel);
CREATE INDEX IF NOT EXISTS task_transfer_pending ON gov.task (channel) WHERE transfer_to IS NOT NULL;

ALTER TABLE gov.task_event DROP CONSTRAINT IF EXISTS task_event_action_check;
ALTER TABLE gov.task_event ADD CONSTRAINT task_event_action_check CHECK (action IN (
  'created', 'delivered', 'delivery_failed', 'kept_in_evren', 'synced', 'external_closed', 'completed', 'cancelled',
  'closed_sent', 'reassigned', 'reminded', 'overdue', 'priority_changed',
  'transfer_requested', 'transferred', 'transfer_failed'));

-- Görev yalnız etkin kanala açılır veya taşınır (emekli/devredilen kanala görev olmaz)
CREATE OR REPLACE FUNCTION gov.tg_task_channel_active() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (TG_OP = 'INSERT' OR NEW.channel IS DISTINCT FROM OLD.channel)
     AND NOT EXISTS (SELECT 1 FROM gov.task_channel WHERE name = NEW.channel AND lifecycle = 'active') THEN
    RAISE EXCEPTION 'Görev yalnız etkin kanala açılır veya taşınır (%)', NEW.channel USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.transfer_to IS NOT NULL AND NEW.transfer_to IS DISTINCT FROM OLD.transfer_to
     AND NOT EXISTS (SELECT 1 FROM gov.task_channel WHERE name = NEW.transfer_to AND lifecycle = 'active') THEN
    RAISE EXCEPTION 'Taşıma hedefi etkin kanal olmalı (%)', NEW.transfer_to USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS task_channel_active ON gov.task;
CREATE TRIGGER task_channel_active BEFORE INSERT OR UPDATE OF channel, transfer_to ON gov.task
  FOR EACH ROW EXECUTE FUNCTION gov.tg_task_channel_active();

-- Açık veya taşınmayı bekleyen görevi olan kanal emekliye ayrılamaz
CREATE OR REPLACE FUNCTION gov.tg_task_channel_retire() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  n integer;
BEGIN
  IF NEW.lifecycle = 'retired' AND OLD.lifecycle <> 'retired' THEN
    SELECT count(*) INTO n FROM gov.task WHERE channel = NEW.name AND (state = 'open' OR transfer_to IS NOT NULL);
    IF n > 0 THEN
      RAISE EXCEPTION 'Kanalda % açık görev var; önce taşıyın veya kapatın', n USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS task_channel_retire ON gov.task_channel;
CREATE TRIGGER task_channel_retire BEFORE UPDATE OF lifecycle ON gov.task_channel
  FOR EACH ROW EXECUTE FUNCTION gov.tg_task_channel_retire();

-- ---------------------------------------------------------------- yetkiler
-- API taşımayı ister (hedef ve yeniden deneme için sayaç); görev çalışanı kanalı değiştirir ve sonucu yazar
GRANT UPDATE (transfer_to, transfer_attempts) ON gov.task TO evren_app_api;
GRANT UPDATE (channel, transfer_to, transfer_attempts, transfer_note) ON gov.task TO evren_app_governance;

COMMIT;
