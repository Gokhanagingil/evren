-- 0104 CMDB taban çizgisi (B1, F1-49, ADR-0104)
--
-- Taban bir kapsamın (sınıf, hizmet zinciri ya da sorgu) bir andaki konfigürasyonudur. Az yer: yalnız an, kapsam,
-- üyeler (sys_id listesi) ve içeriğin SHA-256 özeti saklanır; içerik değişim geçmişinden (audit.ci_change) yeniden
-- kurulur ve özetle doğrulanır. Çevrimiçi geçmişin saklama sınırına yaklaşan tabanın sıkıştırılmış kopyasını görev
-- çalışanı alır (yalnız özet tutarsa).
--
-- Kurallar veritabanında:
-- * Taban silinmez; an, kapsam, üyeler ve özet değişmez (sütun yetkisi ve tetikleyici).
-- * Durum: taslak → onaylı → emekli (taslak da emekliye ayrılabilir); geri dönüş yok.
-- * Dört göz: tabanı oluşturan onaylayamaz.
-- * Kopya bir kez yazılır.
BEGIN;

CREATE TABLE IF NOT EXISTS gov.baseline (
  sys_id          meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  name            text NOT NULL CHECK (length(btrim(name)) BETWEEN 3 AND 120),
  description     text CHECK (description IS NULL OR length(description) <= 1000),
  scope           jsonb NOT NULL CHECK (scope ? 'kind' AND scope ? 'value'),
  scope_text      text NOT NULL CHECK (length(scope_text) BETWEEN 3 AND 2200),
  taken_at        timestamptz NOT NULL DEFAULT now(),
  members         text[] NOT NULL,
  member_count    integer NOT NULL CHECK (member_count BETWEEN 1 AND 10000),
  relation_count  integer NOT NULL CHECK (relation_count >= 0),
  digest          text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
  state           text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'approved', 'retired')),
  created_by      text NOT NULL,
  approved_by     text,
  approved_at     timestamptz,
  approval_note   text CHECK (approval_note IS NULL OR length(approval_note) <= 1000),
  retired_by      text,
  retired_at      timestamptz,
  retire_reason   text CHECK (retire_reason IS NULL OR length(retire_reason) BETWEEN 5 AND 1000),
  snapshot        bytea,
  snapshot_at     timestamptz,
  CHECK (cardinality(members) = member_count),
  CHECK (approved_by IS NULL OR approved_by <> created_by),                  -- dört göz
  CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
  CHECK (state <> 'approved' OR approved_by IS NOT NULL),
  CHECK ((state = 'retired') = (retired_at IS NOT NULL)),
  CHECK ((retired_at IS NULL) = (retired_by IS NULL)),
  CHECK ((snapshot IS NULL) = (snapshot_at IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS baseline_name_live ON gov.baseline (lower(btrim(name))) WHERE state <> 'retired';
CREATE INDEX IF NOT EXISTS baseline_taken ON gov.baseline (taken_at DESC);
CREATE INDEX IF NOT EXISTS baseline_members ON gov.baseline USING gin (members);
COMMENT ON TABLE gov.baseline IS
  'CMDB taban çizgisi (B1, ADR-0104): an, kapsam, üyeler ve içerik özeti; içerik değişim geçmişinden kurulur';

-- Değişmezlik ve durum geçişleri (sütun yetkisinin yanında: sahibi de değiştiremez)
CREATE OR REPLACE FUNCTION gov.tg_baseline_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'taban silinmez; emekliye ayrılır' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.name IS DISTINCT FROM OLD.name OR NEW.scope IS DISTINCT FROM OLD.scope
     OR NEW.taken_at IS DISTINCT FROM OLD.taken_at OR NEW.members IS DISTINCT FROM OLD.members
     OR NEW.digest IS DISTINCT FROM OLD.digest OR NEW.created_by IS DISTINCT FROM OLD.created_by
     OR NEW.member_count IS DISTINCT FROM OLD.member_count OR NEW.relation_count IS DISTINCT FROM OLD.relation_count THEN
    RAISE EXCEPTION 'tabanın anı, kapsamı, üyeleri ve özeti değişmez' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.snapshot IS NOT NULL AND NEW.snapshot IS DISTINCT FROM OLD.snapshot THEN
    RAISE EXCEPTION 'tabanın kopyası bir kez yazılır' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.approved_by IS NOT NULL AND (NEW.approved_by IS DISTINCT FROM OLD.approved_by
                                      OR NEW.approved_at IS DISTINCT FROM OLD.approved_at) THEN
    RAISE EXCEPTION 'onay değişmez' USING ERRCODE = 'check_violation';
  END IF;
  IF NOT (OLD.state = NEW.state OR (OLD.state = 'draft' AND NEW.state IN ('approved', 'retired'))
          OR (OLD.state = 'approved' AND NEW.state = 'retired')) THEN
    RAISE EXCEPTION 'taban durumu % → % olamaz', OLD.state, NEW.state USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS baseline_guard ON gov.baseline;
CREATE TRIGGER baseline_guard BEFORE UPDATE OR DELETE ON gov.baseline
  FOR EACH ROW EXECUTE FUNCTION gov.tg_baseline_guard();

REVOKE ALL ON gov.baseline FROM PUBLIC;
GRANT SELECT ON gov.baseline TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT INSERT (name, description, scope, scope_text, members, member_count, relation_count, digest, created_by)
  ON gov.baseline TO evren_app_api;
GRANT UPDATE (state, approved_by, approved_at, approval_note, retired_by, retired_at, retire_reason)
  ON gov.baseline TO evren_app_api;
GRANT UPDATE (snapshot, snapshot_at) ON gov.baseline TO evren_app_governance;

-- Yetki: okuma CMDB okuyan herkese; oluşturma Konfigürasyon yöneticisi ve Veri sorumlusu; onay yalnız Konfigürasyon
-- yöneticisi (dört göz yukarıda)
ALTER TABLE iam.permission DROP CONSTRAINT IF EXISTS permission_operation_check;
ALTER TABLE iam.permission ADD CONSTRAINT permission_operation_check CHECK (operation IN (
  'read', 'create', 'write', 'delete', 'merge', 'split', 'review_match', 'ingest', 'schema_draft', 'schema_approve',
  'rules_admin', 'iam_admin', 'audit_read', 'connector_read', 'connector_admin', 'anomaly_review', 'attest', 'retire',
  'task_admin', 'audit_review', 'ops_admin', 'replica_admin', 'policy_draft', 'policy_approve', 'baseline_approve'));

INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, 'baseline', op, NULL, 'internal', NULL, d
  FROM (VALUES ('evren_reader', 'read', 'Taban çizgileri ve karşılaştırmalar (CI içeriği okuma yetkisiyle)'),
               ('evren_config_manager', 'create', 'Taban çizgisi alır ve emekliye ayırır'),
               ('evren_data_steward', 'create', 'Taban çizgisi alır ve emekliye ayırır'),
               ('evren_config_manager', 'baseline_approve', 'Başkasının aldığı tabanı onaylar')) AS v(r, op, d)
 WHERE NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = v.r AND p.resource = 'baseline' AND p.operation = v.op);

COMMIT;
