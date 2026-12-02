-- 0085 — Uygulama sahibinin dönemsel gözden geçirmesi (C1.6, F1-37, ADR-0087)
--
-- * gov.campaign.checklist: kampanyanın kontrol listesi maddeleri (panelden; en çok 15 madde). Kontrol listesi olan
--   kampanyanın görevi yalnız gözden geçirme ekranından teyit edilir: maddeler tek tek işaretlenir, beyan onaylanır.
-- * gov.task_review: gözden geçirme kanıtı — kim (oturum kimliği ve sys_user), ne zaman, hangi maddeler, beyan metni,
--   teyit anındaki kaydın anlık görüntüsü ve SHA-256 özeti, gözden geçirme süresince yapılan değişiklikler. Görev başına
--   tek kanıt; yalnız eklenir (değiştirilemez, silinemez). Kanıt kampanya sonucuyla GRC Platformu'na gider.
BEGIN;

ALTER TABLE gov.campaign ADD COLUMN IF NOT EXISTS checklist jsonb NOT NULL DEFAULT '[]'::jsonb
  CHECK (jsonb_typeof(checklist) = 'array' AND jsonb_array_length(checklist) <= 15);
COMMENT ON COLUMN gov.campaign.checklist IS
  'Kontrol listesi maddeleri (metin dizisi); doluysa görev gözden geçirme ekranından teyit edilir (ADR-0087)';
GRANT INSERT (checklist), UPDATE (checklist) ON gov.campaign TO evren_app_api;

CREATE TABLE IF NOT EXISTS gov.task_review (
  sys_id          meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  task            meta.sysid NOT NULL UNIQUE REFERENCES gov.task (sys_id),
  campaign        meta.sysid REFERENCES gov.campaign (sys_id),
  ci_sys_id       meta.sysid NOT NULL REFERENCES cmdb.cmdb_ci (sys_id),
  reviewer        text NOT NULL,
  reviewer_user   meta.sysid REFERENCES ref.sys_user (sys_id),
  reviewed_at     timestamptz NOT NULL DEFAULT now(),
  outcome         text NOT NULL CHECK (outcome IN ('confirmed', 'corrected')),
  checklist       jsonb NOT NULL CHECK (jsonb_typeof(checklist) = 'array'),
  statement       text NOT NULL CHECK (length(statement) BETWEEN 10 AND 1000),
  snapshot        jsonb NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
  snapshot_sha256 text NOT NULL CHECK (snapshot_sha256 ~ '^[0-9a-f]{64}$'),
  changes         jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(changes) = 'array'),
  note            text CHECK (note IS NULL OR length(note) <= 2000),
  attestation     meta.sysid REFERENCES ingest.attestation_request (sys_id)
);
CREATE INDEX IF NOT EXISTS task_review_campaign ON gov.task_review (campaign, reviewed_at);
CREATE INDEX IF NOT EXISTS task_review_ci ON gov.task_review (ci_sys_id, reviewed_at DESC);
COMMENT ON TABLE gov.task_review IS
  'Gözden geçirme kanıtı: maddeler, beyan, kaydın anlık görüntüsü ve özeti, yapılan değişiklikler (ADR-0087). Yalnız eklenir.';

CREATE OR REPLACE FUNCTION gov.tg_task_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'gözden geçirme kanıtı değiştirilemez' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS task_review_guard ON gov.task_review;
CREATE TRIGGER task_review_guard BEFORE UPDATE OR DELETE ON gov.task_review
  FOR EACH ROW EXECUTE FUNCTION gov.tg_task_review_guard();

GRANT SELECT ON gov.task_review TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT INSERT (task, campaign, ci_sys_id, reviewer, reviewer_user, outcome, checklist, statement, snapshot,
              snapshot_sha256, changes, note, attestation) ON gov.task_review TO evren_app_api;

COMMIT;
