-- 0066 — Yaşam sonu radarı (Z1.4, F3-07, ADR-0068)
--
-- * Kalite kuralına yeni tür: lifecycle_risk (işletim sistemi, yazılım sürümü veya donanım modeli yaşam sonu
--   kataloğuna göre desteği bitmiş ya da bitmek üzere). Katalog metadata/lifecycle.yaml'dadır (kurum politikası,
--   panelden değişiklik setiyle); yeni tablo yok. Görev çalışanı kuralı her turda yürürlükteki katalogla derler.
BEGIN;

ALTER TABLE insight.quality_rule DROP CONSTRAINT IF EXISTS quality_rule_check_kind_check;
ALTER TABLE insight.quality_rule ADD CONSTRAINT quality_rule_check_kind_check
  CHECK (check_kind IN ('no_relation', 'missing_fields', 'not_seen_by_role', 'matches_condition',
                        'relation_not_allowed', 'coverage_gap', 'provisioning_gap', 'lifecycle_risk'));

COMMIT;
