-- 0087 — Bağımlı tanımlama kuralının panelden değişmesi: yerel anahtarların yeniden yazılması (C1.8, F1-38, ADR-0089)
--
-- Bağımlı CI'ın (ağ adaptörü, dosya sistemi, uygulama…) yerel anahtarı kural girdisinin imzasıyla saklanır
-- (ingest.dependent_key, ADR-0029). Girdi değişince yeni gelen kayıt yeni imzayla arar; var olan bağımlı CI'ın o imzada
-- anahtarı olmadığı için başka kaynaktan gelen kayıt mükerrer CI açardı. Uzlaştırıcı başlarken bağımlı kuralların izini
-- ("ident:<sınıf>") karşılaştırır; izi değişen kuralın sınıflarındaki bağımlı CI'ların anahtarlarını bağlı kaynak
-- kayıtlarından yeni girdilerle yazar (yeniden uzlaştırma işiyle aynı tablo, ayrı kapsam). Eski anahtarlar silinmez
-- (kural 3); aynı ana CI içinde iki CI aynı yeni anahtarı alırsa ilki tutulur, öteki çakışma olarak sayılır.
BEGIN;

ALTER TABLE meta.reconcile_fingerprint DROP CONSTRAINT reconcile_fingerprint_scope_check;
ALTER TABLE meta.reconcile_fingerprint ADD CONSTRAINT reconcile_fingerprint_scope_check
  CHECK (scope ~ '^(class|source|norm|ident):[A-Za-z0-9_.-]{1,100}$');

ALTER TABLE meta.rule_rollout ADD COLUMN rekey_classes text[] NOT NULL DEFAULT '{}';
COMMENT ON COLUMN meta.rule_rollout.rekey_classes IS
  'Bağımlı tanımlama kuralı değişen sınıflar: CI''ların yerel anahtarı yeni girdilerle yazılır (ADR-0089)';
ALTER TABLE meta.rule_rollout ADD COLUMN conflicts integer NOT NULL DEFAULT 0 CHECK (conflicts >= 0);
COMMENT ON COLUMN meta.rule_rollout.conflicts IS
  'Yeni anahtarı aynı ana CI içinde başka bir bağımlı CI''da olan CI sayısı (yeni kural ikisini ayırt edemiyor)';
ALTER TABLE meta.rule_rollout DROP CONSTRAINT rule_rollout_scope_check;
ALTER TABLE meta.rule_rollout ADD CONSTRAINT rule_rollout_scope_check
  CHECK (cardinality(classes) + cardinality(sources) + cardinality(rekey_classes) > 0 OR dropped_attr IS NOT NULL);

-- En az yetki: uzlaştırıcı yeni sayacı yazar (sütun düzeyinde, öteki sütunlar gibi)
GRANT UPDATE (conflicts) ON meta.rule_rollout TO evren_app_reconciler;

COMMIT;
