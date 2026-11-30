-- 0055 — Mükerrer adayı görünümü: CMDB sağlığının doğruluk ölçümü ve ayrıntıdaki CI listesi (S1.7, F1-09, ADR-0055)
--
-- Mükerrer adayı, emekli olmayan ve mükerrer olarak işaretlenmemiş bir CI'dır ve şu ikisinden biridir:
--   shared_key   — aynı sınıf ailesinde güçlü kimlik anahtarını (seri, UUID, FQDN, MAC, kaynak kimliği) emekli olmayan
--                  başka bir CI ile paylaşıyor. Ad, kısa ad ve IP tek başına kimlik değildir (kural 7): sayılmaz.
--   review_queue — açık eşleştirme kaydında birden çok aday CI'dan biri.
-- Görev çalışanı kimlik anahtarlarını ve eşleştirme kaydının ayrıntısını doğrudan okumaz; yalnızca bu izdüşümü görür
-- (CI kimliği, neden, anahtar türü; anahtar değeri yok). Görünüm sahibinin yetkisiyle çalışır.
BEGIN;

CREATE OR REPLACE VIEW ingest.duplicate_candidate AS
SELECT k.ci_sys_id, 'shared_key'::text AS reason, k.key_type
  FROM ingest.identity_key k
  JOIN cmdb.cmdb_ci c ON c.sys_id = k.ci_sys_id
 WHERE k.key_type IN ('serial', 'uuid', 'fqdn', 'mac', 'ext')
   AND c.duplicate_of IS NULL
   AND coalesce(c.life_cycle_stage, '') <> 'End of Life' AND coalesce(c.install_status, 0) <> 7
   AND EXISTS (SELECT 1 FROM ingest.identity_key o JOIN cmdb.cmdb_ci c2 ON c2.sys_id = o.ci_sys_id
                WHERE o.key_type = k.key_type AND o.family = k.family AND o.value = k.value
                  AND o.ci_sys_id <> k.ci_sys_id AND c2.duplicate_of IS NULL
                  AND coalesce(c2.life_cycle_stage, '') <> 'End of Life' AND coalesce(c2.install_status, 0) <> 7)
UNION ALL
SELECT c.sys_id, 'review_queue'::text, NULL::text
  FROM ingest.match_candidate m
 CROSS JOIN LATERAL jsonb_array_elements(m.candidates) e
  JOIN cmdb.cmdb_ci c ON c.sys_id::text = e->>'sys_id'
 WHERE m.status = 'open' AND jsonb_typeof(m.candidates) = 'array' AND jsonb_array_length(m.candidates) >= 2
   AND c.duplicate_of IS NULL
   AND coalesce(c.life_cycle_stage, '') <> 'End of Life' AND coalesce(c.install_status, 0) <> 7;
COMMENT ON VIEW ingest.duplicate_candidate IS
  'Mükerrer adayı CI: güçlü anahtar paylaşımı veya açık eşleştirme kaydında çoklu aday (ADR-0055)';
REVOKE ALL ON ingest.duplicate_candidate FROM PUBLIC;
GRANT SELECT ON ingest.duplicate_candidate TO evren_app_governance, evren_app_api, evren_auditor_ro;

COMMIT;
