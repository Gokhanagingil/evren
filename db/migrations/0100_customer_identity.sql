-- 0100 — Kimlik müşteri kapsamında (T1.3, F1-47, ADR-0102)
--
-- * ref.customer_of(şirket): CI'ın müşterisi tek tanımla. Şirket ya da onun kanonik kaydı müşteri bayraklıysa kanonik
--   şirketin sys_id'si; değilse NULL (sağlayıcının CI'ı, paylaşılan altyapı). Kimlik dizini, mükerrer adayı, ad/IP
--   çakışma denetimi ve ağ üyeliği aynı tanımı kullanır.
-- * Mükerrer adayı görünümü: FQDN müşteri içinde benzersizdir (iki müşteride aynı iç alan adı olağandır); FQDN paylaşımı
--   yalnız aynı müşterinin (ya da iki sağlayıcı) CI'ları arasında mükerrer adayıdır. Seri, UUID, MAC ve dış kimlik
--   küreseldir: farklı müşterilerin CI'larında aynı seri hâlâ adaydır (insan karar verir; birleştirme engellenir).
BEGIN;

CREATE OR REPLACE FUNCTION ref.customer_of(p_company text) RETURNS text
LANGUAGE sql STABLE
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT coalesce(cc.canonical, cc.sys_id)::text
    FROM ref.core_company cc
    LEFT JOIN ref.core_company k ON k.sys_id = cc.canonical
   WHERE cc.sys_id::text = p_company AND coalesce(k.customer, cc.customer)
$$;
COMMENT ON FUNCTION ref.customer_of(text) IS
  'CI''ın müşterisi: şirket ya da kanonik kaydı müşteri bayraklıysa kanonik şirketin sys_id''si (T1.3, ADR-0102)';

CREATE OR REPLACE VIEW ingest.duplicate_candidate AS
SELECT s.ci_sys_id, 'shared_key'::text AS reason, s.key_type
  FROM (SELECT k.ci_sys_id, k.key_type,
               count(*) OVER (PARTITION BY k.key_type, k.family, k.value,
                                           CASE WHEN k.key_type = 'fqdn' THEN ref.customer_of(c.company::text) END)
                 AS holders
          FROM ingest.identity_key k
          JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id
         WHERE k.key_type IN ('serial', 'uuid', 'fqdn', 'mac', 'ext')
           AND c.duplicate_of IS NULL
           AND coalesce(c.life_cycle_stage, '') <> 'End of Life' AND coalesce(c.install_status, 0) <> 7) s
 WHERE s.holders > 1
UNION ALL
SELECT c.sys_id, 'review_queue'::text, NULL::text
  FROM ingest.match_candidate m
 CROSS JOIN LATERAL jsonb_array_elements(m.candidates) e
  JOIN cmdb.cmdb_ci c ON c.sys_id = (e->>'sys_id')::bpchar
 WHERE m.status = 'open' AND jsonb_typeof(m.candidates) = 'array' AND jsonb_array_length(m.candidates) >= 2
   AND c.duplicate_of IS NULL
   AND coalesce(c.life_cycle_stage, '') <> 'End of Life' AND coalesce(c.install_status, 0) <> 7;
COMMENT ON VIEW ingest.duplicate_candidate IS
  'Mükerrer adayı CI: güçlü anahtar paylaşımı (FQDN müşteri içinde) veya açık eşleştirme kaydında çoklu aday '
  '(ADR-0055; plan 0063; müşteri kapsamı 0100)';

COMMIT;
