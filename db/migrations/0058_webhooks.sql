-- 0058 — Olay akışı ve imzalı webhook aboneliği (A1.3, F2-06, ADR-0059)
--
-- * events.webhook_subscription: dış alıcı (yalnız https), olay türleri, sınıf süzgeci, bağlı MAKİNE rolü (görünürlük
--   o rolün koşulsuz okuma izniyle sınırlı), şifreli sır (anahtar dosyada; veritabanı sırrı açık tutmaz), durum.
-- * events.webhook_delivery: teslim (toplu: en çok 100 olay), deneme sayısı, sonraki deneme, sonuç; elle yeniden gönderme.
-- * events.outbox.fanout_at: olay abonelere dağıtıldı mı. İmleç yerine satır işareti: geç kesinleşen işlemin olayı
--   atlanmaz. Göç anındaki olaylar dağıtılmış sayılır (abonelik geçmişi değil, oluşturulduğu andan sonrasını alır).
-- * Teslim geçmişi saklama kataloğunda türetilmiş veri (metadata/retention.yaml; ADR-0058).
BEGIN;

ALTER TABLE events.outbox ADD COLUMN IF NOT EXISTS fanout_at timestamptz;
UPDATE events.outbox SET fanout_at = coalesce(published_at, created_at) WHERE fanout_at IS NULL;
CREATE INDEX IF NOT EXISTS outbox_fanout_pending ON events.outbox (id) WHERE fanout_at IS NULL;

CREATE TABLE IF NOT EXISTS events.webhook_subscription (
  sys_id             meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
  url                text NOT NULL CHECK (url ~ '^https://[^/@[:space:]]+' AND length(url) <= 2000),
  event_types        text[] NOT NULL CHECK (cardinality(event_types) >= 1 AND event_types <@
                       ARRAY['cmdb.ci.created.v1', 'cmdb.ci.changed.v1', 'evren.ci.split.v1']::text[]),
  classes            text[] NOT NULL DEFAULT '{}',
  role               text NOT NULL REFERENCES iam.role (name),
  status             text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'suspended')),
  secret_enc         bytea NOT NULL,
  secret_fingerprint text NOT NULL CHECK (secret_fingerprint ~ '^[0-9a-f]{12}$'),
  failures           integer NOT NULL DEFAULT 0 CHECK (failures >= 0),
  next_try_at        timestamptz,
  last_success_at    timestamptz,
  last_failure_at    timestamptz,
  last_error         text CHECK (last_error IS NULL OR length(last_error) <= 300),
  suspended_at       timestamptz,
  created_by         text NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_by         text,
  updated_at         timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE events.webhook_subscription IS 'İmzalı webhook aboneliği (ADR-0059); sır anahtar dosyasıyla şifreli';
CREATE UNIQUE INDEX IF NOT EXISTS webhook_subscription_name ON events.webhook_subscription (lower(name));

-- Abonelik yalnız makine rolüne bağlanır: makine rolü kişiye verilemez ve izni panelden değişmez (göç 0054)
CREATE OR REPLACE FUNCTION events.tg_webhook_machine_role() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM iam.role WHERE name = NEW.role AND machine) THEN
    RAISE EXCEPTION 'Webhook aboneliği yalnız makine rolüne bağlanır (%)', NEW.role USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS webhook_machine_role ON events.webhook_subscription;
CREATE TRIGGER webhook_machine_role BEFORE INSERT OR UPDATE OF role ON events.webhook_subscription
  FOR EACH ROW EXECUTE FUNCTION events.tg_webhook_machine_role();

CREATE TABLE IF NOT EXISTS events.webhook_delivery (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  subscription  meta.sysid NOT NULL REFERENCES events.webhook_subscription (sys_id),
  kind          text NOT NULL DEFAULT 'events' CHECK (kind IN ('events', 'ping')),
  event_ids     bigint[] NOT NULL DEFAULT '{}',
  event_count   integer NOT NULL DEFAULT 0 CHECK (event_count BETWEEN 0 AND 100),
  status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'skipped', 'expired')),
  attempts      integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  next_try_at   timestamptz NOT NULL DEFAULT now(),
  last_status   integer,
  last_error    text CHECK (last_error IS NULL OR length(last_error) <= 300),
  duration_ms   integer,
  delivered_at  timestamptz,
  resent_from   bigint REFERENCES events.webhook_delivery (id),
  requested_by  text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (kind = 'ping' OR cardinality(event_ids) BETWEEN 1 AND 100)
);
COMMENT ON TABLE events.webhook_delivery IS 'Webhook teslimleri ve sonuçları (ADR-0059); süresi dolan teslim kaydı silinir';
CREATE INDEX IF NOT EXISTS webhook_delivery_due ON events.webhook_delivery (next_try_at) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS webhook_delivery_sub ON events.webhook_delivery (subscription, id DESC);

-- Saklama kataloğu (ADR-0058): teslim geçmişi türetilmiş veridir
ALTER TABLE meta.retention_policy DROP CONSTRAINT IF EXISTS retention_policy_tbl_check;
ALTER TABLE meta.retention_policy ADD CONSTRAINT retention_policy_tbl_check
  CHECK (tbl IN ('audit.ci_change', 'audit.security_event', 'gov.task_event', 'events.outbox', 'events.webhook_delivery'));

CREATE OR REPLACE FUNCTION events.webhook_prune(p_limit integer DEFAULT 50000)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  days integer;
  n    bigint;
BEGIN
  SELECT online_days INTO days FROM meta.retention_policy WHERE tbl = 'events.webhook_delivery';
  IF days IS NULL OR days < 7 THEN
    RETURN 0;
  END IF;
  -- Bekleyen teslim silinmez; yeniden gönderimin kaynağı olan teslim de (yeni kayıt ona başvurur) kalır
  DELETE FROM events.webhook_delivery d
   WHERE d.id IN (SELECT x.id FROM events.webhook_delivery x
                   WHERE x.status <> 'pending' AND x.created_at < now() - make_interval(days => days)
                     AND NOT EXISTS (SELECT 1 FROM events.webhook_delivery r WHERE r.resent_from = x.id)
                   ORDER BY x.id LIMIT least(greatest(coalesce(p_limit, 50000), 1), 500000));
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- ---------------------------------------------------------------- yetkiler
REVOKE ALL ON events.webhook_subscription, events.webhook_delivery FROM PUBLIC;
REVOKE ALL ON FUNCTION events.webhook_prune(integer) FROM PUBLIC;

-- API: yönetim (Platform operatörü); sırrı yazar ama okuyamaz
GRANT SELECT (sys_id, name, url, event_types, classes, role, status, secret_fingerprint, failures, next_try_at,
              last_success_at, last_failure_at, last_error, suspended_at, created_by, created_at, updated_by,
              updated_at) ON events.webhook_subscription TO evren_app_api, evren_auditor_ro;
GRANT INSERT (name, url, event_types, classes, role, secret_enc, secret_fingerprint, created_by)
  ON events.webhook_subscription TO evren_app_api;
GRANT UPDATE (name, url, event_types, classes, status, secret_enc, secret_fingerprint, failures, next_try_at,
              suspended_at, last_error, updated_by, updated_at) ON events.webhook_subscription TO evren_app_api;
GRANT SELECT ON events.webhook_delivery TO evren_app_api, evren_auditor_ro;
-- Denetçi abonelikleri ve teslimleri görür (sır sütunu hariç); olay kaydının kendisine yetki verilmez
GRANT USAGE ON SCHEMA events TO evren_auditor_ro;
GRANT INSERT (subscription, kind, event_ids, event_count, resent_from, requested_by)
  ON events.webhook_delivery TO evren_app_api;
-- Sürdürmede bekleyen teslimler beklemeden denensin (yalnız zamanlama sütunu)
GRANT UPDATE (next_try_at) ON events.webhook_delivery TO evren_app_api;

-- Görev çalışanı: dağıtım ve teslim (tek etkin örnek); aboneliğin tanımını değiştiremez
GRANT SELECT ON events.webhook_subscription, events.webhook_delivery TO evren_app_governance;
GRANT UPDATE (status, failures, next_try_at, last_success_at, last_failure_at, last_error, suspended_at)
  ON events.webhook_subscription TO evren_app_governance;
GRANT INSERT (subscription, kind, event_ids, event_count) ON events.webhook_delivery TO evren_app_governance;
GRANT UPDATE (status, attempts, next_try_at, last_status, last_error, duration_ms, delivered_at)
  ON events.webhook_delivery TO evren_app_governance;
GRANT SELECT (id, aggregate_type, aggregate_id, event_type, payload, created_at, fanout_at), UPDATE (fanout_at)
  ON events.outbox TO evren_app_governance;
GRANT EXECUTE ON FUNCTION events.webhook_prune(integer) TO evren_app_governance;
-- Rolün izinleri (görünürlük, evren_core.authz) ve CI sınıfı
GRANT USAGE ON SCHEMA iam TO evren_app_governance;
GRANT SELECT (role, resource, operation, max_sensitivity, effect, condition, fields) ON iam.permission
  TO evren_app_governance;
GRANT SELECT ON iam.role_contains TO evren_app_governance;
GRANT SELECT (name, machine) ON iam.role TO evren_app_governance;

COMMIT;
