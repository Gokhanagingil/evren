-- 0070 — Lisans uyumunun GRC köprüsü (Z1.6b, F3-11, ADR-0071 2. bölüm)
--
-- * sam.grc_supplier, sam.grc_contract: GRC Platformu'ndaki tedarikçi ve sözleşme kayıtlarının salt okunur yansıması.
--   İkinci bir tedarikçi kütüğü değildir: yalnız görev çalışanı (makine anahtarı yalnız onda) GRC'den çekip yazar;
--   API hak girişinde kodları buna karşı denetler ve ekranda adı gösterir. Evren'de elle düzenlenmez.
-- * sam.grc_sync: son eşitlemenin zamanı, sayıları ve hatası (tek satır).
-- * Görev çalışanı lisans uyumunu hesaplamak için hakları okur (geçmişi değil).
-- * gov.task.source 'license': aşım ya da hakkı olmayan ürün ve süresi yaklaşan hak için görev.
-- * gov.close_license_task: görev çalışanının lisans görevini kapatmasının tek yolu. Süresi yaklaşan hak görevinde
--   kararı işlev kendisi verir (hak emekliye ayrıldı → iptal; bitiş uyarı penceresinin dışına çıktı → yenilendi).
--   Ürün görevinde kullanım CMDB'den Python'da hesaplanır; işlev çalışanın "giderildi" kararını sabit notla uygular.
-- * GRC bağı LIS-01 kontrolünü kabul eder.
BEGIN;

CREATE TABLE IF NOT EXISTS sam.grc_supplier (
  code       text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9-]{2,40}$'),
  name       text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
  status     text CHECK (length(status) <= 40),
  tier       text CHECK (length(tier) <= 40),
  synced_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sam.grc_contract (
  code          text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9-]{2,40}$'),
  supplier      text CHECK (supplier ~ '^[A-Za-z0-9-]{2,40}$'),
  title         text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
  start_date    date,
  end_date      date,
  notice_days   integer CHECK (notice_days BETWEEN 0 AND 3650),
  status        text CHECK (length(status) <= 40),
  synced_at     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sam.grc_sync (
  id         integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  synced_at  timestamptz,
  suppliers  integer NOT NULL DEFAULT 0,
  contracts  integer NOT NULL DEFAULT 0,
  error      text CHECK (length(error) <= 500),
  tried_at   timestamptz
);
INSERT INTO sam.grc_sync (id) VALUES (1) ON CONFLICT DO NOTHING;

ALTER TABLE gov.task DROP CONSTRAINT IF EXISTS task_source_check;
ALTER TABLE gov.task ADD CONSTRAINT task_source_check
  CHECK (source IN ('manual', 'campaign', 'rule', 'exposure', 'license'));

-- Görev çalışanı lisans görevini yalnız bu işlevle kapatır. ``p_resolved`` yalnız ürün görevinde dikkate alınır.
-- Döner: 'resolved', 'cancelled' ya da NULL (koşul sağlanmadı: görev açık kalır).
CREATE OR REPLACE FUNCTION gov.close_license_task(p_task text, p_warn_days integer, p_resolved boolean)
  RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  v_id text;
  v_ref text;
  v_state text;
  v_end date;
  v_outcome text;
  v_note text;
BEGIN
  IF p_warn_days IS NULL OR p_warn_days NOT BETWEEN 7 AND 365 THEN
    RAISE EXCEPTION 'Geçersiz uyarı süresi' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  SELECT t.sys_id, t.source_ref INTO v_id, v_ref
    FROM gov.task t WHERE t.sys_id = p_task AND t.source = 'license' AND t.state = 'open' FOR UPDATE;
  IF v_id IS NULL THEN
    RETURN NULL;
  END IF;
  IF v_ref LIKE 'expiring:%' THEN
    SELECT l.state, l.end_date INTO v_state, v_end FROM sam.alm_license l WHERE l.sys_id = substr(v_ref, 10);
    IF v_state IS NULL OR v_state = 'retired' THEN
      v_outcome := 'cancelled';
      v_note := 'Lisans hakkı emekliye ayrıldı; yenileme görevi iptal edildi.';
    ELSIF v_end IS NULL OR v_end > current_date + p_warn_days THEN
      v_outcome := 'resolved';
      v_note := 'Hakkın bitişi uyarı süresinin dışına çıktı (yenilendi); görev kendiliğinden kapandı.';
    END IF;
  ELSIF v_ref LIKE 'product:%' AND p_resolved THEN
    v_outcome := 'resolved';
    v_note := 'Son hesapta ürünün hakkı kullanımı karşılıyor; görev kendiliğinden kapandı.';
  END IF;
  IF v_outcome IS NULL THEN
    RETURN NULL;
  END IF;
  UPDATE gov.task SET state = CASE WHEN v_outcome = 'cancelled' THEN 'cancelled' ELSE 'done' END,
                      outcome = v_outcome, outcome_note = v_note, closed_by = 'evren:lisans', closed_at = now()
   WHERE sys_id = v_id;
  INSERT INTO gov.task_event (task, actor, action, detail)
  VALUES (v_id, 'evren:lisans', CASE WHEN v_outcome = 'cancelled' THEN 'cancelled' ELSE 'completed' END,
          jsonb_build_object('outcome', v_outcome, 'via', 'license'));
  PERFORM pg_notify('evren_task', v_id);
  RETURN v_outcome;
END $$;
REVOKE ALL ON FUNCTION gov.close_license_task(text, integer, boolean) FROM PUBLIC;

-- GRC kontrolü LIS-01 (hakkı kullanımı karşılamayan lisanslı ürün)
ALTER TABLE gov.grc_link DROP CONSTRAINT IF EXISTS grc_link_control_check;
ALTER TABLE gov.grc_link ADD CONSTRAINT grc_link_control_check
  CHECK (control ~ '^(CMDB-0[1-7]|YZ-0[12]|LIS-01|quality:[0-9a-f]{32}|campaign:[0-9a-f]{32})$');

-- ---------------------------------------------------------------- yetkiler
GRANT USAGE ON SCHEMA sam TO evren_app_governance;
GRANT SELECT ON sam.alm_license TO evren_app_governance;
GRANT SELECT, INSERT, UPDATE, DELETE ON sam.grc_supplier, sam.grc_contract TO evren_app_governance;
GRANT SELECT, UPDATE ON sam.grc_sync TO evren_app_governance;
GRANT SELECT ON sam.grc_supplier, sam.grc_contract, sam.grc_sync TO evren_app_api, evren_auditor_ro;
GRANT EXECUTE ON FUNCTION gov.close_license_task(text, integer, boolean) TO evren_app_governance;

COMMIT;
