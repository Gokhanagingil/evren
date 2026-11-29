-- 0043 — Kural merkezi: önceki sürüme dönüş (K1.4, F1-32, ADR-0047)
--
-- Yalnız kural işlemlerinden oluşan set yayımlanırken tersi (``rollback``) setin uygulandığı metadata'ya göre hesaplanıp
-- saklanır. Panelden "geri alma taslağı" bu ters işlemlerden yeni bir değişiklik seti açar (``reverts``); o set de
-- prova, dört göz ve yayından geçer (kural 6). Bir set en çok bir kez geri alınır (reddedilen geri alma taslağı yeniden
-- açılabilir). Ters işlemler yalnız yayın anında yazılır ve sonra değişmez; geri alınan set ve geri alma bağı değişmez.
BEGIN;

ALTER TABLE meta.schema_change_set
  ADD COLUMN rollback jsonb CHECK (rollback IS NULL OR jsonb_typeof(rollback) = 'array'),
  ADD COLUMN reverts  meta.sysid REFERENCES meta.schema_change_set(sys_id),
  ADD CONSTRAINT schema_change_set_rollback_published CHECK (rollback IS NULL OR state = 'published'),
  ADD CONSTRAINT schema_change_set_no_self_revert CHECK (reverts IS DISTINCT FROM sys_id);
COMMENT ON COLUMN meta.schema_change_set.rollback IS 'Yayında hesaplanan ters işlemler (yalnız kural setleri; K1.4)';
COMMENT ON COLUMN meta.schema_change_set.reverts IS 'Bu setin önceki sürüme döndürdüğü yayımlanmış set (K1.4)';
CREATE UNIQUE INDEX schema_change_set_one_revert ON meta.schema_change_set (reverts)
  WHERE reverts IS NOT NULL AND state <> 'rejected';

CREATE OR REPLACE FUNCTION meta.tg_change_set_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'Değişiklik seti silinemez (denetim izi)' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_on IS DISTINCT FROM OLD.created_on THEN
    RAISE EXCEPTION 'Değişiklik setinin hazırlayanı değiştirilemez' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF OLD.state IN ('published', 'rejected') THEN
    RAISE EXCEPTION 'Yayınlanan veya reddedilen değişiklik seti değiştirilemez' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.state IS DISTINCT FROM OLD.state AND NOT (
       (OLD.state = 'draft' AND NEW.state IN ('in_review', 'rejected'))
    OR (OLD.state = 'in_review' AND NEW.state IN ('approved', 'rejected'))
    OR (OLD.state = 'approved' AND NEW.state IN ('published', 'rejected'))) THEN
    RAISE EXCEPTION 'İzinsiz durum geçişi: % → %', OLD.state, NEW.state USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.reverts IS DISTINCT FROM OLD.reverts THEN
    RAISE EXCEPTION 'Geri alma bağı değiştirilemez' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.rollback IS DISTINCT FROM OLD.rollback AND NOT (OLD.state = 'approved' AND NEW.state = 'published') THEN
    RAISE EXCEPTION 'Ters işlemler yalnızca yayında yazılır' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

GRANT UPDATE (rollback) ON meta.schema_change_set TO evren_app_api;

COMMIT;
