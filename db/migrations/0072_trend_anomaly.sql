-- 0072 — Eğilim anomalileri (Z1.11, F3-12, ADR-0076)
--
-- * insight.anomaly.kind: 'health_decline' (CMDB sağlık puanında ani düşüş ya da süregelen kötüleşme) ve
--   'source_decline' (veri kaynağının tam çalışmalarında süregelen azalma; devre kesicinin tek çalışmadaki ani düşüşü
--   'source_volume' olarak kalır).
-- * Görev çalışanı (evren_app_governance) bu iki türü açar: anomali ekleme (yalnız sütunları) ve aynı konuda açık anomali
--   olup olmadığını okuma; kaynak çalışmalarının kayıt sayısı ve kipini okuma. Durum değiştiremez (inceleme Veri
--   sorumlusunun; API).
BEGIN;

ALTER TABLE insight.anomaly DROP CONSTRAINT IF EXISTS anomaly_kind_check;
ALTER TABLE insight.anomaly ADD CONSTRAINT anomaly_kind_check CHECK (kind IN (
  'unauthorized_change', 'source_volume', 'mass_change', 'duplicate_spike', 'attribute_drift', 'coverage_gap',
  'stale_population', 'relationship_break', 'attestation_rejected', 'retired_ci_seen', 'health_decline',
  'source_decline', 'other'));

GRANT SELECT (sys_id, kind, status, data_source, details, detected_at) ON insight.anomaly TO evren_app_governance;
GRANT INSERT (kind, severity, data_source, details, explanation, window_start, window_end) ON insight.anomaly
  TO evren_app_governance;
GRANT SELECT (record_count, mode) ON ingest.source_run TO evren_app_governance;
GRANT SELECT (label_tr) ON ingest.data_source TO evren_app_governance;

COMMIT;
