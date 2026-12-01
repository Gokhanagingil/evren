-- 0063 — Mükerrer adayı görünümünün planı istatistiğe bağımlı olmasın (S1.7 görünümü, ADR-0055; Z1.1'de yeniden görüldü)
--
-- Sağlık kapsamı testi GitHub CI'da dördüncü kez 5 sn ifade sınırına takıldı (d446538, 29aac66, 6393feb). Yerelde aynı
-- sorgu 3 ms; kilit beklemesi günlüğü boş. İptal edilen ifadenin planı günlüğe düşmediği için kesin kanıt yok; şüphe,
-- yeni doldurulmuş tablolarda bayat istatistikle seçilen kötü plan. Görünüm planı istatistiğe az bağımlı biçimde yazılır,
-- anlam aynıdır (pano ile liste eşitlik testleri):
--
-- * Güçlü anahtar paylaşımı: bağıntılı EXISTS (anahtar başına ikinci arama) yerine tek tarama ve pencere işlevi — aynı
--   (anahtar türü, aile, değer) etkin CI'lardan birden fazlasında varsa her biri adaydır.
-- * Kuyruktaki çoklu aday: sys_id metne çevrilerek karşılaştırılıyordu (birincil anahtar dizini kullanılamaz); artık
--   bpchar karşılaştırması, dizinle.
BEGIN;

CREATE OR REPLACE VIEW ingest.duplicate_candidate AS
SELECT s.ci_sys_id, 'shared_key'::text AS reason, s.key_type
  FROM (SELECT k.ci_sys_id, k.key_type,
               count(*) OVER (PARTITION BY k.key_type, k.family, k.value) AS holders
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
  'Mükerrer adayı CI: güçlü anahtar paylaşımı veya açık eşleştirme kaydında çoklu aday (ADR-0055; plan 0063)';

COMMIT;
