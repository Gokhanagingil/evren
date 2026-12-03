-- 0099 — Müşteri kapsamı (T1.2, F1-47, ADR-0102)
--
-- * Müşterinin ağını tarayan bağlayıcı örneği tanımında müşteriyi bildirir; çalıştırıcı bunu kaynak kaydının bağlamına
--   koyar (context.customer_scope). Bağlam kimlik değildir (ADR-0052). Uzlaştırıcı şirketi boş CI'a kapsamın
--   çözüldüğü müşteri şirketini Platform rolüyle en düşük öncelikte yazar (reconciliation_rules.yaml).
-- * Dar görünüm ingest.customer_scope_record: görev çalışanı kaynak kaydının değerlerini ve bütün bağlamını değil,
--   yalnız kapsamı ve çözüldüğü müşteri şirketini okur (provisioning_record deseni, göç 0052).
-- * Kalite kuralına yeni tür customer_scope_conflict: kapsam ile CI'ın şirketi çelişiyor, kapsam müşteri bayraklı tek
--   bir şirkete çözülmüyor ya da iki müşterinin kapsamı tek CI'da. Değer sessizce değişmez; insan karar verir.
BEGIN;

ALTER TABLE insight.quality_rule DROP CONSTRAINT IF EXISTS quality_rule_check_kind_check;
ALTER TABLE insight.quality_rule ADD CONSTRAINT quality_rule_check_kind_check
  CHECK (check_kind IN ('no_relation', 'missing_fields', 'not_seen_by_role', 'matches_condition',
                        'relation_not_allowed', 'coverage_gap', 'provisioning_gap', 'lifecycle_risk',
                        'network_mismatch', 'certificate_expiry', 'customer_scope_conflict'));

CREATE INDEX IF NOT EXISTS source_record_customer_scope ON ingest.source_record ((context->>'customer_scope'))
  WHERE context ? 'customer_scope';

-- Kapsamın müşterisi: tek ad anahtarıyla müşteri bayraklı kanonik şirket; yoksa ya da birden çoksa NULL
-- (uzlaştırıcının _customer_company'siyle aynı kural).
CREATE OR REPLACE VIEW ingest.customer_scope_record AS
SELECT sr.data_source, sr.source_key, sr.context->>'customer_scope' AS customer_scope,
       meta.name_key(sr.context->>'customer_scope', true) AS scope_key,
       (SELECT CASE WHEN count(*) = 1 THEN min(cc.sys_id::text) END
          FROM ref.core_company cc
         WHERE cc.name_key = meta.name_key(sr.context->>'customer_scope', true)
           AND cc.canonical IS NULL AND cc.customer) AS company
  FROM ingest.source_record sr
 WHERE sr.status IN ('active', 'missing') AND sr.context ? 'customer_scope';
COMMENT ON VIEW ingest.customer_scope_record IS
  'Kaynak kaydının bildirdiği müşteri kapsamı ve çözüldüğü müşteri şirketi (T1.2, ADR-0102); değer ve bağlamın kalanı yok';
REVOKE ALL ON ingest.customer_scope_record FROM PUBLIC;
GRANT SELECT ON ingest.customer_scope_record TO evren_app_governance, evren_app_api;

COMMIT;
