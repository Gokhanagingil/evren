-- 0071 — Anomali açıklamaları ve kök neden ipuçları (Z1.8, F3-04, ADR-0073)
--
-- * ai.proposal.kind 'anomaly_review': yapay zekânın anomali için görüşü öneri kaydı olur ("incelendi; olası neden
--   şu kurallı ipucu"). Kabul, Veri sorumlusunun anomali incelemesi yetkisiyle her zamanki inceleme ucundan geçer;
--   öneri yanlış alarm olamaz (yetkisiz bir değişikliği gizleyebilir; API ve bu kısıt reddeder).
-- * insight.anomaly: tür ve zamana göre dizin (Anomaliler ekranı ve kök neden ipuçlarının ilişkili kayıt sorguları).
BEGIN;

ALTER TABLE ai.proposal DROP CONSTRAINT IF EXISTS proposal_kind_check;
ALTER TABLE ai.proposal ADD CONSTRAINT proposal_kind_check
  CHECK (kind IN ('ci_update', 'match_decision', 'anomaly_review'));
ALTER TABLE ai.proposal DROP CONSTRAINT IF EXISTS proposal_anomaly_review_payload;
ALTER TABLE ai.proposal ADD CONSTRAINT proposal_anomaly_review_payload
  CHECK (kind <> 'anomaly_review' OR (payload->>'status' = 'acknowledged' AND payload ? 'hypothesis'));

CREATE INDEX IF NOT EXISTS anomaly_kind_detected ON insight.anomaly (kind, detected_at DESC);
CREATE INDEX IF NOT EXISTS anomaly_source_detected ON insight.anomaly (data_source, detected_at DESC)
  WHERE data_source IS NOT NULL;

COMMIT;
