-- 0082 — Normalleştirme (C1.4, F1-35, ADR-0085): üretici adının şirket kaydına çözülmesi ve yeniden deneme
--
-- Keşif kaynakları üreticiyi metin olarak gönderir ("HPE", "VMware, Inc."); manufacturer alanı şirket tablosuna
-- (ref.core_company) başvurudur. Uzlaştırıcı metni normalleştirme kataloğuyla (metadata/normalization.yaml; takma ad,
-- şirket adının karşılaştırma anahtarı) çözer; çözülemeyen değer golden record'a yazılmaz, uzlaştırma durumunda
-- gerekçesiyle "_dropped" altında kalır.
--
-- Panelden yeni takma ad yayınlanınca (ya da katalog dağıtılınca) uzlaştırıcı yalnız üreticisi çözülemeyen CI'ları
-- yeniden uzlaştırır: yeniden uzlaştırma işi (meta.rule_rollout, K1.5) sınıf ve kaynak dışında "düşürülen alan"
-- kapsamını da taşır; izi meta.reconcile_fingerprint'te "norm:manufacturer" anahtarıyla tutulur. Golden record'a yine
-- yalnız uzlaştırıcı yazar (kural 1).
BEGIN;

ALTER TABLE meta.reconcile_fingerprint DROP CONSTRAINT reconcile_fingerprint_scope_check;
ALTER TABLE meta.reconcile_fingerprint ADD CONSTRAINT reconcile_fingerprint_scope_check
  CHECK (scope ~ '^(class|source|norm):[A-Za-z0-9_.-]{1,100}$');

ALTER TABLE meta.rule_rollout ADD COLUMN dropped_attr text CHECK (dropped_attr IN ('manufacturer'));
COMMENT ON COLUMN meta.rule_rollout.dropped_attr IS
  'Yalnız bu alanı uzlaştırmada düşürülmüş CI''lar yeniden uzlaştırılır (normalleştirme kataloğu değişti; ADR-0085)';
ALTER TABLE meta.rule_rollout DROP CONSTRAINT rule_rollout_check;
ALTER TABLE meta.rule_rollout ADD CONSTRAINT rule_rollout_scope_check
  CHECK (cardinality(classes) + cardinality(sources) > 0 OR dropped_attr IS NOT NULL);

-- Üreticisi çözülemeyen CI'ları bulmak için (uzlaştırma durumunda düşürülen alanlar)
CREATE INDEX IF NOT EXISTS ci_reconciliation_dropped ON cmdb.ci_reconciliation_state
  USING gin ((conflicts -> '_dropped'));

COMMIT;
