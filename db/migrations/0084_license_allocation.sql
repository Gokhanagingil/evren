-- 0084 — Lisansın CI'lara atanması (C1.5b, F1-36, ADR-0086)
--
-- * sam.alm_entitlement_asset: hakkın bir cihaza atanması (ServiceNow "Device Allocations" [alm_entitlement_asset]
--   deseni; ServiceNow adı korunan alanlar: licensed_by → hak, allocated_to → CI, quantity). Kurulum ve çekirdek
--   ölçütünde atama yazılımın çalıştığı bilgisayara, host ölçütlerinde sanallaştırma sunucusuna yapılır.
--   Fiziksel silme yok: atama kaldırılır (state = removed, gerekçeyle); bir hak bir CI'a bir kez etkin atanır.
-- * Atama ve kaldırma hakkın geçmişine yazılır (sam.alm_license_history: allocate, deallocate).
-- * Uyum saklanmaz: okuma anında hesaplanır (evren_core.licensing): ürünü kullanıp ataması olmayan cihaz, ataması olup
--   ürünü kullanmayan cihaz (geri alınabilir hak), hak sayısını aşan atama. Atamanın toplamı hakkı aşamaz (API denetler,
--   hak satırı kilitlenerek).
BEGIN;

CREATE TABLE IF NOT EXISTS sam.alm_entitlement_asset (
  sys_id        meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  licensed_by   meta.sysid NOT NULL REFERENCES sam.alm_license (sys_id),
  allocated_to  meta.sysid NOT NULL REFERENCES cmdb.cmdb_ci (sys_id),
  quantity      integer NOT NULL DEFAULT 1 CHECK (quantity BETWEEN 1 AND 1000000),
  note          text CHECK (note IS NULL OR length(note) <= 500),
  state         text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'removed')),
  created_by    text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now(),
  removed_by    text,
  removed_at    timestamptz,
  remove_reason text CHECK (remove_reason IS NULL OR length(remove_reason) BETWEEN 10 AND 1000),
  CHECK ((state = 'removed') = (removed_at IS NOT NULL)),
  CHECK (state <> 'removed' OR remove_reason IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS alm_entitlement_asset_once
  ON sam.alm_entitlement_asset (licensed_by, allocated_to) WHERE state = 'active';
CREATE INDEX IF NOT EXISTS alm_entitlement_asset_ci ON sam.alm_entitlement_asset (allocated_to) WHERE state = 'active';
COMMENT ON TABLE sam.alm_entitlement_asset IS
  'Lisans hakkının cihaza atanması (ServiceNow alm_entitlement_asset deseni; C1.5b, ADR-0086). Silinmez, kaldırılır.';

-- Kaldırılmış atama değişmez; etkin atamada yalnız kaldırma yapılabilir (hak ve CI değişmez: yeni atama açılır)
CREATE OR REPLACE FUNCTION sam.tg_allocation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.state = 'removed' THEN
    RAISE EXCEPTION 'kaldırılmış atama değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.licensed_by IS DISTINCT FROM OLD.licensed_by OR NEW.allocated_to IS DISTINCT FROM OLD.allocated_to
     OR NEW.created_by IS DISTINCT FROM OLD.created_by OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'atamanın hakkı ve CI''ı değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS alm_entitlement_asset_guard ON sam.alm_entitlement_asset;
CREATE TRIGGER alm_entitlement_asset_guard BEFORE UPDATE ON sam.alm_entitlement_asset
  FOR EACH ROW EXECUTE FUNCTION sam.tg_allocation_guard();

ALTER TABLE sam.alm_license_history DROP CONSTRAINT IF EXISTS alm_license_history_action_check;
ALTER TABLE sam.alm_license_history ADD CONSTRAINT alm_license_history_action_check
  CHECK (action IN ('create', 'update', 'retire', 'allocate', 'deallocate'));

GRANT SELECT ON sam.alm_entitlement_asset TO evren_app_api, evren_auditor_ro, evren_app_governance;
GRANT INSERT (licensed_by, allocated_to, quantity, note, created_by) ON sam.alm_entitlement_asset TO evren_app_api;
GRANT UPDATE (quantity, state, removed_by, removed_at, remove_reason) ON sam.alm_entitlement_asset TO evren_app_api;

COMMIT;
