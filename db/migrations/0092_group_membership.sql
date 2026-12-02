-- 0092 — ServiceNow grup üyeliğinin alımı (C1.9d, ADR-0091)
--
-- * ServiceNow bağlayıcısı sys_user_grmember'ı da çeker; uzlaştırıcı ref.sys_user_grmember'a aynı sys_id ile yazar.
-- * Satırın kaynağı (source) diğer referans tablolarındaki gibidir. Bu göçten önce var olan üyelikler (demo, elle)
--   Evren üyeliği sayılır; yeni satırın varsayılanı ServiceNow'dur (alım yazar).
-- * ServiceNow üyeliği iş yönlendirmesi ve ABAC ($user.groups) içindir; Evren rolü vermez. Rol veren üyelik kimlik
--   sağlayıcıdan gelir (Entra; dizin eşitlemesi F1-42). Bu ayrım API'de uygulanır (deps.effective_roles).
-- * Üyeliğin etkinlik sütunu yoktur (ServiceNow'da da yok). ServiceNow'da silinen üyelik, tam ve devre kesicisi OK
--   çalışmada görülmeyince satırı kaldırılır. Yalnız ServiceNow satırı kaldırılır; tetikleyici Evren ve Entra
--   satırını uzlaştırıcıya karşı korur. Üyeliğin geçmişi kaynak kaydındadır (ingest.source_record).
BEGIN;
ALTER TABLE ref.sys_user_grmember ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'evren'
  CHECK (source IN ('servicenow', 'entra', 'evren'));
ALTER TABLE ref.sys_user_grmember ALTER COLUMN source SET DEFAULT 'servicenow';
ALTER TABLE ref.sys_user_grmember ADD COLUMN IF NOT EXISTS sys_updated_on timestamptz NOT NULL DEFAULT now();
CREATE INDEX IF NOT EXISTS sys_user_grmember_group ON ref.sys_user_grmember ("group");

GRANT INSERT (sys_id, "group", "user", sys_updated_on) ON ref.sys_user_grmember TO evren_app_reconciler;
GRANT UPDATE ("group", "user", sys_updated_on) ON ref.sys_user_grmember TO evren_app_reconciler;
GRANT DELETE ON ref.sys_user_grmember TO evren_app_reconciler;

-- Uzlaştırıcı yalnız ServiceNow üyeliğini değiştirir ya da kaldırır (kod da source = 'servicenow' koşulunu taşır).
CREATE OR REPLACE FUNCTION ref.tg_grmember_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  IF current_user = 'evren_app_reconciler' AND OLD.source <> 'servicenow' THEN
    RAISE EXCEPTION 'ServiceNow dışı üyelik alımla değiştirilemez' USING ERRCODE = '42501';
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION ref.tg_grmember_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS grmember_guard ON ref.sys_user_grmember;
CREATE TRIGGER grmember_guard BEFORE UPDATE OR DELETE ON ref.sys_user_grmember
  FOR EACH ROW EXECUTE FUNCTION ref.tg_grmember_guard();
COMMIT;
