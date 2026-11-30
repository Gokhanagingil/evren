-- 0050 — ServiceNow'da elle yapılan değişiklikler (S1.4, F1-12, ADR-0051)
--
-- Geçiş döneminde ServiceNow replikasında insanlar CI'ları elle düzenlemeye devam edebilir. ServiceNow CMDB kaynağı
-- bu kayıtları çeker; uzlaştırıcı Evren'in kendi yazdığının yankısını (son güncelleyen entegrasyon kullanıcısı) ayırır
-- ve insanın değiştirdiği replika alanlarını burada kayda geçirir:
--   accepted — ServiceNow (ITSM rolü) bu alanda kazanır; değer Evren'e alındı.
--   reverted — alanı başka bir kaynak yönetir; Evren değeri replikaya yeniden yazılır (sn-sync, repushed_at).
-- Kayıt silinmez ve değişmez; yalnızca sn-sync yeniden yazdığı anı işler.
BEGIN;

CREATE TABLE IF NOT EXISTS sync.sn_edit (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  ci_sys_id    meta.sysid NOT NULL REFERENCES cmdb.cmdb_ci(sys_id),
  sn_sys_id    meta.sysid NOT NULL,
  attribute    text NOT NULL CHECK (attribute ~ '^[a-z][a-z0-9_]{0,79}$'),
  sn_value     text CHECK (sn_value IS NULL OR length(sn_value) <= 1000),
  evren_value  text CHECK (evren_value IS NULL OR length(evren_value) <= 1000),
  edited_by    text CHECK (edited_by IS NULL OR length(edited_by) <= 100),
  edited_on    timestamptz,
  outcome      text NOT NULL CHECK (outcome IN ('accepted', 'reverted')),
  winner       text CHECK (winner IS NULL OR length(winner) <= 100),
  run_id       uuid,
  detected_at  timestamptz NOT NULL DEFAULT now(),
  repushed_at  timestamptz,
  CHECK (outcome = 'reverted' OR repushed_at IS NULL)
);
CREATE INDEX IF NOT EXISTS sn_edit_ci ON sync.sn_edit (ci_sys_id, detected_at DESC);
CREATE INDEX IF NOT EXISTS sn_edit_open ON sync.sn_edit (ci_sys_id) WHERE outcome = 'reverted' AND repushed_at IS NULL;
CREATE INDEX IF NOT EXISTS sn_edit_recent ON sync.sn_edit (detected_at DESC);
COMMENT ON TABLE sync.sn_edit IS 'ServiceNow replikasında elle yapılan değişiklikler: Evren''e alındı veya geri yazıldı (ADR-0051)';

CREATE OR REPLACE FUNCTION sync.tg_sn_edit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'ServiceNow değişiklik kaydı silinemez' USING ERRCODE = 'check_violation';
  END IF;
  IF (to_jsonb(NEW) - 'repushed_at') IS DISTINCT FROM (to_jsonb(OLD) - 'repushed_at')
     OR (OLD.repushed_at IS NOT NULL AND NEW.repushed_at IS DISTINCT FROM OLD.repushed_at) THEN
    RAISE EXCEPTION 'ServiceNow değişiklik kaydı değişmez; yalnızca geri yazılma anı bir kez işlenir'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS sn_edit_guard ON sync.sn_edit;
CREATE TRIGGER sn_edit_guard BEFORE UPDATE OR DELETE ON sync.sn_edit FOR EACH ROW EXECUTE FUNCTION sync.tg_sn_edit_guard();

GRANT SELECT, INSERT ON sync.sn_edit TO evren_app_reconciler;
GRANT USAGE ON SEQUENCE sync.sn_edit_id_seq TO evren_app_reconciler;
GRANT SELECT, UPDATE (repushed_at) ON sync.sn_edit TO evren_app_sync;
GRANT USAGE ON SCHEMA sync TO evren_app_api;
GRANT SELECT ON sync.sn_edit TO evren_app_api, evren_auditor_ro;
-- sn-sync, itmeden önce ServiceNow'da çekilmemiş elle değişiklik var mı diye son çekilen kaydın ServiceNow zamanını okur.
-- 0003'ten kalan tablo düzeyindeki okuma kaldırılır (sn-sync kaynak değerlerini ve çalışmaları okumaz; en az yetki).
REVOKE SELECT ON ingest.source_record, ingest.source_run FROM evren_app_sync;
GRANT SELECT (data_source, source_key, external_ids) ON ingest.source_record TO evren_app_sync;

COMMIT;
