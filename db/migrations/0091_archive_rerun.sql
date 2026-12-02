-- 0091 — Ham yük arşivinden yeniden işleme isteği (C1.9c)
--
-- Bağlayıcı yöneticisi geçmiş bir çalışmanın ham yük arşivini yeniden işletebilir (kaynağa bağlanmadan; ör. eşleme
-- dosyası düzeltildikten sonra). İstek arşivlenmiş çalışmanın kimliğini taşır; dizini çalıştırıcı kendi arşivinde
-- bulur (API dosya yolu vermez ve arşivi okumaz). Yeniden işleme her zaman tam listedir.
BEGIN;
ALTER TABLE ingest.connector_run_request ADD COLUMN IF NOT EXISTS from_archive_run uuid;
ALTER TABLE ingest.connector_run_request ADD CONSTRAINT connector_run_request_archive_snapshot
  CHECK (from_archive_run IS NULL OR (mode = 'snapshot' AND origin = 'manual'));
GRANT INSERT (from_archive_run) ON ingest.connector_run_request TO evren_app_api;

-- Yeniden işlenecek çalışma da isteğin içeriğidir: sonradan değişmez.
CREATE OR REPLACE FUNCTION ingest.tg_connector_request_transition() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  IF OLD.status NOT IN ('pending', 'running') THEN
    RAISE EXCEPTION 'sonuçlanmış çalıştırma isteği değiştirilemez' USING ERRCODE = '23514';
  END IF;
  IF (NEW.instance, NEW.data_source, NEW.mode, NEW.since, NEW.origin, NEW.scheduled_for, NEW.requested_by,
      NEW.requested_at, NEW.note, NEW.from_archive_run)
     IS DISTINCT FROM (OLD.instance, OLD.data_source, OLD.mode, OLD.since, OLD.origin, OLD.scheduled_for,
                       OLD.requested_by, OLD.requested_at, OLD.note, OLD.from_archive_run) THEN
    RAISE EXCEPTION 'çalıştırma isteğinin içeriği değiştirilemez' USING ERRCODE = '23514';
  END IF;
  IF OLD.cancel_requested_at IS NOT NULL AND (NEW.cancel_requested_at, NEW.cancel_requested_by)
     IS DISTINCT FROM (OLD.cancel_requested_at, OLD.cancel_requested_by) THEN
    RAISE EXCEPTION 'iptal isteği bir kez yazılır' USING ERRCODE = '23514';
  END IF;
  IF NOT ((OLD.status = NEW.status)
          OR (OLD.status = 'pending' AND NEW.status IN ('running', 'cancelled', 'rejected'))
          OR (OLD.status = 'running' AND NEW.status IN ('succeeded', 'failed', 'cancelled'))) THEN
    RAISE EXCEPTION 'geçersiz durum geçişi: % → %', OLD.status, NEW.status USING ERRCODE = '23514';
  END IF;
  IF OLD.status = 'running' AND (NEW.claimed_by, NEW.run_id, NEW.started_at)
     IS DISTINCT FROM (OLD.claimed_by, OLD.run_id, OLD.started_at) THEN
    RAISE EXCEPTION 'yürüyen isteğin çalıştırıcısı ve çalışması değiştirilemez' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
COMMIT;
