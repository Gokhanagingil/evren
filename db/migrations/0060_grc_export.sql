-- 0060 — GRC Platformu'na kontrol sonucu ve kanıt teslimi (A1.5, F2-08, ADR-0061)
--
-- * gov.grc_link: Evren kontrolü (hazır kontrol CMDB-0x, kalite kuralı, kampanya) → GRC Platformu'ndaki otomatik
--   kontrol. Bir Evren kontrolü tek GRC kontrolüne, bir GRC kontrolü tek Evren kontrolüne bağlanır (iki kaynak aynı
--   kontrole çelişen sonuç yazmasın). Platform yöneticisi panelden kurar; her değişiklik gerekçelidir.
-- * gov.grc_delivery: her gönderim; kanıt anlık görüntüsü (insight.evidence_snapshot, değiştirilemez) ve gövde
--   burada sabitlenir, yeniden denemede aynı içerik ve aynı işlem anahtarı gider. GRC'nin döndürdüğü kanıt kimliği ve
--   dosya özeti saklanır: iki sistemdeki özet karşılaştırılarak kurcalama görülür.
-- * gov.grc_control: GRC'deki etkin otomatik kontrollerin listesi (görev çalışanı okur; panelde seçim listesi).
--   Makine anahtarı yalnızca görev çalışanındadır; API GRC'ye bağlanmaz.
BEGIN;

ALTER TABLE insight.evidence_snapshot DROP CONSTRAINT IF EXISTS evidence_snapshot_kind_check;
ALTER TABLE insight.evidence_snapshot ADD CONSTRAINT evidence_snapshot_kind_check
  CHECK (kind IN ('shadow_report', 'grc_control'));
ALTER TABLE insight.evidence_snapshot DROP CONSTRAINT IF EXISTS evidence_snapshot_collection_status_check;
ALTER TABLE insight.evidence_snapshot ADD CONSTRAINT evidence_snapshot_collection_status_check
  CHECK (collection_status IN ('complete', 'partial', 'error'));

CREATE TABLE IF NOT EXISTS gov.grc_control (
  id          integer PRIMARY KEY CHECK (id > 0),
  code        text NOT NULL CHECK (length(code) <= 40),
  name        text NOT NULL CHECK (length(name) <= 200),
  frequency   text CHECK (length(frequency) <= 20),
  criticality text CHECK (length(criticality) <= 20),
  present     boolean NOT NULL DEFAULT true,      -- son listede yok: silinmiş, pasif veya elle kontrole çevrilmiş
  seen_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gov.grc_link (
  sys_id            meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  control           text NOT NULL CHECK (control ~ '^(CMDB-0[1-6]|quality:[0-9a-f]{32}|campaign:[0-9a-f]{32})$'),
  grc_control_id    integer NOT NULL CHECK (grc_control_id > 0),
  grc_control_label text CHECK (length(grc_control_label) <= 250),
  frequency         text NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly', 'per_run')),
  state             text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'paused', 'retired')),
  send_requested_at timestamptz,
  send_requested_by text,
  last_sent_at      timestamptz,
  last_period       text CHECK (length(last_period) <= 80),
  note              text NOT NULL CHECK (length(note) BETWEEN 10 AND 500),
  created_by        text NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_by        text,
  updated_at        timestamptz NOT NULL DEFAULT now(),
  -- kampanya sonucu çalışma başına bir kez gider; diğerleri dönemseldir
  CHECK ((control LIKE 'campaign:%') = (frequency = 'per_run'))
);
CREATE UNIQUE INDEX IF NOT EXISTS grc_link_control ON gov.grc_link (control) WHERE state <> 'retired';
CREATE UNIQUE INDEX IF NOT EXISTS grc_link_grc_control ON gov.grc_link (grc_control_id) WHERE state <> 'retired';

CREATE TABLE IF NOT EXISTS gov.grc_delivery (
  id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  link                meta.sysid NOT NULL REFERENCES gov.grc_link (sys_id),
  control             text NOT NULL,
  grc_control_id      integer NOT NULL,
  period              text CHECK (length(period) <= 80),
  trigger             text NOT NULL CHECK (trigger IN ('schedule', 'manual', 'run')),
  requested_by        text,
  snapshot            meta.sysid NOT NULL REFERENCES insight.evidence_snapshot (sys_id),
  sha256              text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  status              text NOT NULL CHECK (status IN ('pass', 'fail', 'inconclusive', 'not_applicable')),
  sample_size         integer CHECK (sample_size >= 0),
  exceptions          integer NOT NULL DEFAULT 0 CHECK (exceptions >= 0),
  body                jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object' AND length(body::text) <= 40000),
  state               text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sent', 'rejected')),
  attempts            integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  next_attempt_at     timestamptz NOT NULL DEFAULT now(),
  last_error          text CHECK (length(last_error) <= 300),
  grc_evidence_id     integer,
  grc_evidence_sha256 text CHECK (grc_evidence_sha256 ~ '^[0-9a-f]{64}$'),
  grc_execution_id    integer,
  grc_finding_id      integer,
  replayed            boolean NOT NULL DEFAULT false,
  created_at          timestamptz NOT NULL DEFAULT now(),
  sent_at             timestamptz,
  CHECK (state <> 'sent' OR (grc_execution_id IS NOT NULL AND sent_at IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS grc_delivery_period ON gov.grc_delivery (link, period) WHERE period IS NOT NULL;
CREATE INDEX IF NOT EXISTS grc_delivery_pending ON gov.grc_delivery (next_attempt_at) WHERE state = 'pending';
CREATE INDEX IF NOT EXISTS grc_delivery_link ON gov.grc_delivery (link, created_at DESC);

-- Gönderilen teslimin kimliği ve içeriği değişmez (yalnızca durum ilerler)
CREATE OR REPLACE FUNCTION gov.tg_grc_delivery_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.link <> OLD.link OR NEW.control <> OLD.control OR NEW.grc_control_id <> OLD.grc_control_id
     OR NEW.snapshot <> OLD.snapshot OR NEW.sha256 <> OLD.sha256 OR NEW.body <> OLD.body
     OR NEW.status <> OLD.status OR NEW.period IS DISTINCT FROM OLD.period THEN
    RAISE EXCEPTION 'GRC teslimi içeriği değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.state = 'sent' AND NEW.state <> 'sent' THEN
    RAISE EXCEPTION 'Gönderilmiş GRC teslimi geri alınamaz' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS grc_delivery_guard ON gov.grc_delivery;
CREATE TRIGGER grc_delivery_guard BEFORE UPDATE ON gov.grc_delivery
  FOR EACH ROW EXECUTE FUNCTION gov.tg_grc_delivery_guard();
DROP TRIGGER IF EXISTS grc_delivery_no_delete ON gov.grc_delivery;
CREATE TRIGGER grc_delivery_no_delete BEFORE DELETE OR TRUNCATE ON gov.grc_delivery
  FOR EACH STATEMENT EXECUTE FUNCTION audit.tg_append_only();

-- ---------------------------------------------------------------- yetkiler
GRANT SELECT ON gov.grc_control, gov.grc_link, gov.grc_delivery TO evren_app_api, evren_app_governance, evren_auditor_ro;
-- API: bağ kurar, değiştirir, şimdi gönder ister; GRC'ye bağlanmaz, teslim yazmaz
GRANT INSERT (control, grc_control_id, grc_control_label, frequency, note, created_by) ON gov.grc_link TO evren_app_api;
GRANT UPDATE (grc_control_id, grc_control_label, frequency, state, note, updated_by, updated_at, send_requested_at,
              send_requested_by) ON gov.grc_link TO evren_app_api;
-- Görev çalışanı: değerlendirir, kanıtı sabitler, gönderir; bağın tanımını değiştiremez
GRANT INSERT, UPDATE ON gov.grc_control TO evren_app_governance;
GRANT UPDATE (send_requested_at, send_requested_by, last_sent_at, last_period) ON gov.grc_link TO evren_app_governance;
GRANT INSERT (link, control, grc_control_id, period, trigger, requested_by, snapshot, sha256, status, sample_size,
              exceptions, body) ON gov.grc_delivery TO evren_app_governance;
GRANT UPDATE (state, attempts, next_attempt_at, last_error, grc_evidence_id, grc_evidence_sha256, grc_execution_id,
              grc_finding_id, replayed, sent_at) ON gov.grc_delivery TO evren_app_governance;
GRANT SELECT ON insight.evidence_snapshot TO evren_app_governance;
GRANT INSERT (kind, generated_by, collection_status, content, content_sha256, note) ON insight.evidence_snapshot
  TO evren_app_governance;
-- Hazır kontrollerin okuduğu tablolar (API ile aynı hesap; evren_core.controls)
GRANT SELECT (ci_sys_id, kind, status) ON insight.anomaly TO evren_app_governance;
GRANT SELECT ON meta.class_closure TO evren_app_governance;

COMMENT ON TABLE gov.grc_link IS 'Evren kontrolü → GRC Platformu otomatik kontrolü (ADR-0061).';
COMMENT ON TABLE gov.grc_delivery IS 'GRC Platformu''na kontrol sonucu ve kanıt teslimi; içerik sabit (ADR-0061).';

COMMIT;
