-- 0105 — Kaynak gözlem katmanı (V2, F1-51, F1-52, ADR-0106)
--
-- * ingest.source_run.observation_profile: çalışmanın gözlem profili (tür → nesne sayısı, eşlenen, alan → kaç nesnede
--   geldi, dışlanan alan adları). Değer taşımaz; gözlem değerleri PostgreSQL'e yazılmaz (OpenSearch'te, saklama süreli).
--   Yalnız alım geçidi, çalışma açıkken ve bir kez yazar; boyut sınırı veritabanında da var.
-- * Görev çalışanı iki tam çalışmanın profilini karşılaştırır: alan sapması anomalisi (insight.anomaly.kind
--   'field_drift'); profili ve çalışmanın kipini okur.
-- * İzin: kaynak verisi gezgini (observation/read) Konfigürasyon yöneticisinde. Denetçi ve break-glass Platform
--   yöneticisi '*' okumasıyla görür; her erişim denetim izine yazılır (API).
BEGIN;

ALTER TABLE ingest.source_run ADD COLUMN observation_profile jsonb;
ALTER TABLE ingest.source_run ADD CONSTRAINT source_run_profile_size
  CHECK (observation_profile IS NULL OR pg_column_size(observation_profile) <= 2000000);
ALTER TABLE ingest.source_run ADD CONSTRAINT source_run_profile_shape
  CHECK (observation_profile IS NULL OR (observation_profile ? 'types' AND observation_profile ? 'version'));

-- Profil bir kez yazılır, sonra değişmez (geçit yeniden yazamaz; geçmiş karşılaştırması bozulmasın)
CREATE FUNCTION ingest.source_run_profile_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.observation_profile IS NOT NULL AND NEW.observation_profile IS DISTINCT FROM OLD.observation_profile THEN
    RAISE EXCEPTION 'Çalışmanın gözlem profili bir kez yazılır'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER source_run_profile_once BEFORE UPDATE OF observation_profile ON ingest.source_run
  FOR EACH ROW EXECUTE FUNCTION ingest.source_run_profile_once();

GRANT UPDATE (observation_profile) ON ingest.source_run TO evren_app_ingest;
-- Dizinleyici gözlemi yürürlükteki politikayla yeniden süzer (panelden eklenen dışlama hemen geçerli)
GRANT USAGE ON SCHEMA meta TO evren_app_indexer;
GRANT SELECT ON meta.policy_in_force TO evren_app_indexer;
GRANT SELECT (run_id, observation_profile, finished_at) ON ingest.source_run TO evren_app_governance;

ALTER TABLE insight.anomaly DROP CONSTRAINT IF EXISTS anomaly_kind_check;
ALTER TABLE insight.anomaly ADD CONSTRAINT anomaly_kind_check CHECK (kind IN (
  'unauthorized_change', 'source_volume', 'mass_change', 'duplicate_spike', 'attribute_drift', 'coverage_gap',
  'stale_population', 'relationship_break', 'attestation_rejected', 'retired_ci_seen', 'health_decline',
  'source_decline', 'field_drift', 'other'));

INSERT INTO iam.permission (role, resource, operation, max_sensitivity, description)
VALUES ('evren_config_manager', 'observation', 'read', 'confidential',
        'Kaynak verisi gezgini: kaynağın gönderdiği doğrulanmamış veri, alan kapsamı ve sapma (V2)');

COMMIT;
