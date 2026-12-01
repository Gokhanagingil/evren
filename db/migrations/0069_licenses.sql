-- 0069 — Lisans yönetimi (Z1.6, F3-11, ADR-0071)
--
-- * sam.alm_license: lisans hakkı (ServiceNow Software Entitlement [alm_license] deseni; ServiceNow adı korunan
--   alanlar: display_name, license_metric, purchased_rights, start_date, end_date). Evren'e özgü: product (lisans
--   kataloğundaki ürün, metadata/licensing.yaml), supplier ve contract (GRC Platformu tedarikçi ve sözleşme kodu).
--   Fiziksel silme yok: hak emekliye ayrılır (state = retired, gerekçeyle).
-- * sam.alm_license_history: her ekleme, değişiklik ve emeklilik önce → sonra olarak; yalnız eklenir.
-- * Lisans yöneticisi rolü (license/read, license/write); Denetçi ve Konfigürasyon yöneticisi okur.
-- Kullanım ve uyum saklanmaz: okuma anında CMDB'den türetilir (evren_core.licensing).
BEGIN;

CREATE SCHEMA IF NOT EXISTS sam;

CREATE SEQUENCE IF NOT EXISTS sam.alm_license_number_seq;
CREATE TABLE IF NOT EXISTS sam.alm_license (
  sys_id           meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  number           text NOT NULL UNIQUE DEFAULT ('LIS' || lpad(nextval('sam.alm_license_number_seq')::text, 7, '0')),
  display_name     text NOT NULL CHECK (length(display_name) BETWEEN 2 AND 120),
  product          text NOT NULL CHECK (product ~ '^[a-z0-9][a-z0-9-]{1,59}$'),
  license_metric   text NOT NULL CHECK (license_metric IN ('installation', 'core', 'host', 'host_core', 'user',
                                                            'subscription')),
  license_type     text NOT NULL DEFAULT 'perpetual' CHECK (license_type IN ('perpetual', 'subscription')),
  purchased_rights integer NOT NULL CHECK (purchased_rights BETWEEN 0 AND 10000000),
  start_date       date,
  end_date         date,
  supplier         text CHECK (supplier ~ '^[A-Za-z0-9-]{2,40}$'),
  contract         text CHECK (contract ~ '^[A-Za-z0-9-]{2,40}$'),
  po_number        text CHECK (length(po_number) <= 60),
  note             text CHECK (length(note) <= 1000),
  state            text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'retired')),
  created_by       text NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_by       text,
  updated_at       timestamptz,
  retired_by       text,
  retired_at       timestamptz,
  retire_reason    text CHECK (retire_reason IS NULL OR length(retire_reason) BETWEEN 10 AND 1000),
  CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date),
  CHECK (license_type <> 'subscription' OR end_date IS NOT NULL),
  CHECK ((state = 'retired') = (retired_at IS NOT NULL)),
  CHECK (state <> 'retired' OR retire_reason IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS alm_license_product ON sam.alm_license (product) WHERE state = 'active';

CREATE TABLE IF NOT EXISTS sam.alm_license_history (
  id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  license  meta.sysid NOT NULL REFERENCES sam.alm_license (sys_id),
  at       timestamptz NOT NULL DEFAULT now(),
  by       text NOT NULL,
  action   text NOT NULL CHECK (action IN ('create', 'update', 'retire')),
  before   jsonb,
  after    jsonb NOT NULL,
  note     text CHECK (note IS NULL OR length(note) <= 1000)
);
CREATE INDEX IF NOT EXISTS alm_license_history_license ON sam.alm_license_history (license, at);

-- Geçmiş değişmez
CREATE OR REPLACE FUNCTION sam.tg_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'lisans geçmişi değiştirilemez' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS alm_license_history_guard ON sam.alm_license_history;
CREATE TRIGGER alm_license_history_guard BEFORE UPDATE OR DELETE ON sam.alm_license_history
  FOR EACH ROW EXECUTE FUNCTION sam.tg_history_guard();

-- Rol ve izinler
INSERT INTO iam.role (name, label_tr, description, elevated, machine) VALUES
  ('evren_license_manager', 'Lisans yöneticisi',
   'Lisans haklarını (ürün, ölçüt, adet, geçerlilik, tedarikçi, sözleşme) girer, değiştirir ve emekliye ayırır; '
   'lisans uyumunu izler', false, false)
ON CONFLICT (name) DO NOTHING;
INSERT INTO iam.role_contains (role, contains)
SELECT 'evren_license_manager', 'evren_reader'
 WHERE NOT EXISTS (SELECT 1 FROM iam.role_contains WHERE role = 'evren_license_manager' AND contains = 'evren_reader');
INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, 'license', op, NULL, 'confidential', NULL, d
  FROM (VALUES ('evren_license_manager', 'read', 'Lisans haklarını ve uyumu görür'),
               ('evren_license_manager', 'write', 'Lisans hakkı girer, değiştirir, emekliye ayırır'),
               ('evren_auditor', 'read', 'Lisans haklarını ve uyumu görür (denetim)'),
               ('evren_config_manager', 'read', 'Lisans haklarını ve uyumu görür')) AS v(r, op, d)
 WHERE EXISTS (SELECT 1 FROM iam.role WHERE name = v.r)
   AND NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = v.r AND p.resource = 'license' AND p.operation = v.op);

GRANT USAGE ON SCHEMA sam TO evren_app_api, evren_auditor_ro;
GRANT SELECT ON sam.alm_license, sam.alm_license_history TO evren_app_api, evren_auditor_ro;
GRANT INSERT (display_name, product, license_metric, license_type, purchased_rights, start_date, end_date, supplier,
              contract, po_number, note, created_by) ON sam.alm_license TO evren_app_api;
GRANT UPDATE (display_name, product, license_metric, license_type, purchased_rights, start_date, end_date, supplier,
              contract, po_number, note, updated_by, updated_at, state, retired_by, retired_at, retire_reason)
  ON sam.alm_license TO evren_app_api;
GRANT INSERT (license, by, action, before, after, note) ON sam.alm_license_history TO evren_app_api;
GRANT USAGE ON SEQUENCE sam.alm_license_number_seq TO evren_app_api;

COMMIT;
