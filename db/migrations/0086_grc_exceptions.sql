-- 0086 — GRC ile sıkı bağ: bulgu istisnası ↔ GRC politika istisnası (C1.7, F2-16, ADR-0088)
--
-- * insight.finding.grc_exception: istisnanın GRC Platformu'ndaki politika istisnası kodu (ör. IST-2026-0012). GRC'ye
--   bağlı kuralda istisna bu kodla verilir; kanıt dosyası istisnayı kodla taşır. Kodsuz istisna GRC'nin bilmediği bir
--   istisnadır: bağlı kuralın kontrol sonucunda istisna (sapma) sayılır.
-- * insight.finding.exception_requested_*: sorumlunun "geçerli değil" kararı GRC'ye bağlı kuralda istisna değil
--   istisna talebidir. Bulgu açık kalır (kontrolde sapma), Konfigürasyon yöneticisi GRC koduyla istisna verir ya da
--   talebi reddeder. Talep varken yeni görev açılmaz.
-- * gov.grc_exception: GRC'deki politika istisnalarının salt okunur yansıması (yalnız görev çalışanı yazar; makine
--   anahtarı yalnız onda). GRC'nin makine anahtarı bu kaynağı okuyamıyorsa yansıma boş kalır, durum satırı nedenini
--   yazar; kod o zaman yalnız biçimce denetlenir ve kanıtta "doğrulanmadı" diye gider.
-- * gov.tg_task_decides_finding: GRC'ye bağlı (emekli olmayan bağ) kuralda "geçerli değil" → istisna talebi.
BEGIN;

ALTER TABLE insight.finding
  ADD COLUMN IF NOT EXISTS grc_exception text CHECK (grc_exception ~ '^[A-Za-z0-9._-]{2,40}$'),
  ADD COLUMN IF NOT EXISTS exception_requested_by text CHECK (length(exception_requested_by) <= 200),
  ADD COLUMN IF NOT EXISTS exception_requested_at timestamptz,
  ADD COLUMN IF NOT EXISTS exception_request_note text CHECK (length(exception_request_note) <= 2000);
ALTER TABLE insight.finding DROP CONSTRAINT IF EXISTS finding_request_complete;
ALTER TABLE insight.finding ADD CONSTRAINT finding_request_complete
  CHECK ((exception_requested_at IS NULL) = (exception_requested_by IS NULL));

CREATE TABLE IF NOT EXISTS gov.grc_exception (
  code        text PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9._-]{2,40}$'),
  title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
  control_id  integer CHECK (control_id > 0),
  risk_level  text CHECK (length(risk_level) <= 40),
  start_date  date,
  end_date    date,
  status      text NOT NULL CHECK (length(status) <= 40),
  synced_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS gov.grc_exception_sync (
  id         integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  synced_at  timestamptz,
  items      integer NOT NULL DEFAULT 0,
  error      text CHECK (length(error) <= 500),
  tried_at   timestamptz
);
INSERT INTO gov.grc_exception_sync (id) VALUES (1) ON CONFLICT DO NOTHING;

-- Görev kararı bulguya döner. GRC'ye bağlı kuralda "geçerli değil" istisna talebidir (C1.7); öteki kurallarda süreli
-- istisna (ADR-0037). "Reddedildi" (sorumlu ben değilim) → ayıklama.
CREATE OR REPLACE FUNCTION gov.tg_task_decides_finding() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  v_days integer;
  v_rule text;
BEGIN
  IF NEW.source <> 'rule' OR NEW.source_ref IS NULL OR OLD.state <> 'open' OR NEW.state <> 'done' THEN
    RETURN NEW;
  END IF;
  IF NEW.outcome = 'not_applicable' THEN
    SELECT q.exception_days, q.sys_id INTO v_days, v_rule FROM insight.finding f
      JOIN insight.quality_rule q ON q.sys_id = f.rule WHERE f.sys_id = NEW.source_ref;
    IF EXISTS (SELECT 1 FROM gov.grc_link l WHERE l.control = 'quality:' || v_rule AND l.state <> 'retired') THEN
      UPDATE insight.finding SET exception_requested_by = NEW.closed_by, exception_requested_at = now(),
                                 exception_request_note = left(NEW.outcome_note, 2000), triage = false
       WHERE sys_id = NEW.source_ref AND state = 'open';
    ELSE
      UPDATE insight.finding SET state = 'excepted', exception_until = now() + make_interval(days => coalesce(v_days, 180)),
                                 exception_by = NEW.closed_by, exception_note = NEW.outcome_note, triage = false
       WHERE sys_id = NEW.source_ref AND state = 'open';
    END IF;
  ELSIF NEW.outcome = 'rejected' THEN
    UPDATE insight.finding SET triage = true WHERE sys_id = NEW.source_ref AND state = 'open';
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION gov.tg_task_decides_finding() FROM PUBLIC;

-- ---------------------------------------------------------------- yetkiler
-- API: Konfigürasyon yöneticisi istisnayı GRC koduyla verir, talebi kapatır (istisna ya da yeniden açma)
GRANT UPDATE (grc_exception, exception_requested_by, exception_requested_at, exception_request_note)
  ON insight.finding TO evren_app_api;
GRANT SELECT ON gov.grc_exception, gov.grc_exception_sync TO evren_app_api, evren_app_governance, evren_auditor_ro;
-- Görev çalışanı: yansımayı yazar; GRC'de onayı kalkan (süresi dolan, geri alınan) istisnanın bulgusunu yeniden açar
GRANT INSERT, UPDATE, DELETE ON gov.grc_exception TO evren_app_governance;
GRANT UPDATE ON gov.grc_exception_sync TO evren_app_governance;

COMMIT;
