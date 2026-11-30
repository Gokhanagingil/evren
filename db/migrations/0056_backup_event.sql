-- 0056 — Yedekleme ve kurtarma kaydı (A1.1, F2-09, ADR-0057)
--
-- Temel yedek, doğrulama, geri yükleme tatbikatı, olay yeniden yayını ve eski yedek temizliği sonuçları burada
-- tutulur. Sistem durumu sayfası ve platform uyarıları (yedek eskidi, tatbikat gecikti/başarısız) buradan okur;
-- WAL arşivinin tazeliği PostgreSQL'in kendi istatistiğinden (pg_stat_archiver) okunur. Kayıt değiştirilemez
-- (ISO 22301 kanıtı): yalnızca eklenir.
--
-- evren_app_backup: yedek aracının grup rolü (NOLOGIN). Oturum açan hesabı DBA kurar; pg_basebackup için o hesap
-- REPLICATION özniteliği taşır. Bu rol yalnızca kayıt ekler ve tatbikat için gereken tabloları okur.
BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'evren_app_backup') THEN
    CREATE ROLE evren_app_backup NOLOGIN INHERIT NOCREATEDB NOCREATEROLE NOREPLICATION;
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS ops.backup_event (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind        text NOT NULL CHECK (kind IN ('base', 'verify', 'drill', 'replay', 'prune')),
  status      text NOT NULL CHECK (status IN ('ok', 'failed')),
  backup_id   text CHECK (backup_id IS NULL OR length(backup_id) BETWEEN 1 AND 120),
  started_at  timestamptz NOT NULL,
  finished_at timestamptz NOT NULL DEFAULT now(),
  actor       text NOT NULL CHECK (length(actor) BETWEEN 1 AND 120),
  size_bytes  bigint CHECK (size_bytes IS NULL OR size_bytes >= 0),
  details     jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object')
);
COMMENT ON TABLE ops.backup_event IS 'Yedek, doğrulama, geri yükleme tatbikatı sonuçları (ADR-0057); yalnızca eklenir';
CREATE INDEX IF NOT EXISTS backup_event_kind ON ops.backup_event (kind, finished_at DESC);

DROP TRIGGER IF EXISTS backup_event_append_only ON ops.backup_event;
CREATE TRIGGER backup_event_append_only BEFORE UPDATE OR DELETE ON ops.backup_event
  FOR EACH ROW EXECUTE FUNCTION audit.tg_append_only();
DROP TRIGGER IF EXISTS backup_event_no_truncate ON ops.backup_event;
CREATE TRIGGER backup_event_no_truncate BEFORE TRUNCATE ON ops.backup_event
  FOR EACH STATEMENT EXECUTE FUNCTION audit.tg_append_only();

REVOKE ALL ON ops.backup_event FROM PUBLIC;
GRANT USAGE ON SCHEMA ops TO evren_app_backup;
GRANT SELECT ON ops.backup_event TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT INSERT (kind, status, backup_id, started_at, finished_at, actor, size_bytes, details)
  ON ops.backup_event TO evren_app_backup;
-- Yedek anındaki durum ve tatbikat denetimleri için okuma (veri değeri değil, sayı ve zincir)
GRANT USAGE ON SCHEMA meta, cmdb, audit, events TO evren_app_backup;
GRANT SELECT ON meta.schema_migration, audit.seal TO evren_app_backup;
GRANT SELECT (sys_id) ON cmdb.cmdb_ci TO evren_app_backup;
-- Kafka kaybı sonrası olayların yeniden yayımı: yalnızca yayım işareti
GRANT SELECT (id, created_at, published_at), UPDATE (published_at) ON events.outbox TO evren_app_backup;

COMMIT;
