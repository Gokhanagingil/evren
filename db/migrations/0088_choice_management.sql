-- 0088 — Seçim listelerinin panelden yönetimi ve eşlenen eski değerler (C1.8b, F1-41, ADR-0090)
--
-- Seçim değerinin etiketi, sırası ve kullanımdan kaldırılması değişiklik setiyle (modify_choice) yönetilir; kod
-- değişmez. Liste dışı eski değerler (ör. kaynakta serbest metin "Linux Sunucu") bir liste değerine eşlenir; uzlaştırıcı
-- kaynak değerini liste değerine çevirir. Eşleme yayımlanınca o eski değeri taşıyan CI'lar yeniden uzlaştırılır:
-- yeniden uzlaştırma işi (meta.rule_rollout, K1.5) "değer eşleşmesi" kapsamını taşır ({alan, saklama, değerler}).
-- İz meta.reconcile_fingerprint'te "norm:choice.<tablo>.<alan>" anahtarıyla tutulur. Golden record'a yine yalnız
-- uzlaştırıcı yazar (kural 1).
BEGIN;

ALTER TABLE meta.rule_rollout ADD COLUMN value_match jsonb
  CHECK (value_match IS NULL OR (jsonb_typeof(value_match) = 'object' AND value_match ? 'field'
                                 AND value_match ? 'values' AND jsonb_typeof(value_match -> 'values') = 'array'));
COMMENT ON COLUMN meta.rule_rollout.value_match IS
  'Yalnız bu alanda bu değerlerden birini taşıyan CI''lar yeniden uzlaştırılır (eşlenen eski değer; ADR-0090)';
ALTER TABLE meta.rule_rollout DROP CONSTRAINT rule_rollout_scope_check;
ALTER TABLE meta.rule_rollout ADD CONSTRAINT rule_rollout_scope_check
  CHECK (cardinality(classes) + cardinality(sources) + cardinality(rekey_classes) > 0 OR dropped_attr IS NOT NULL
         OR value_match IS NOT NULL);

COMMIT;
