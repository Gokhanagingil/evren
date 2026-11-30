-- 0051 — Kaynak kaydının bağlamı ve hazırlama rolü (S1.5, F1-31, ADR-0052)
--
-- Kaynak nesnesinin kimlik olmayan bağlamı (son güncelleyen, güncellenme zamanı, talep numarası ve durumu) artık
-- ayrı bir sütundadır. Önceden external_ids içindeydi; external_ids kimlik çözümlemesinde harici kimlik sayılır
-- (eşleşme ağırlığı 9) ve aynı kişinin güncellediği iki farklı CI'ı "aynı nesne" gösterebiliyordu. Göç, S1.4'ün
-- (ADR-0051) yazdığı ServiceNow bağlamını taşır ve kimlik dizininden temizler.
BEGIN;

ALTER TABLE ingest.source_record ADD COLUMN IF NOT EXISTS context jsonb NOT NULL DEFAULT '{}'::jsonb;

UPDATE ingest.source_record
   SET context = jsonb_strip_nulls(jsonb_build_object('sn_updated_on', external_ids->'sn_updated_on',
                                                      'sn_updated_by', external_ids->'sn_updated_by')),
       external_ids = external_ids - 'sn_updated_on' - 'sn_updated_by'
 WHERE external_ids ?| ARRAY['sn_updated_on', 'sn_updated_by'];

DELETE FROM ingest.identity_key WHERE key_type = 'ext' AND value ~ '^sn_updated_(on|by):';

UPDATE ingest.identity_profile p
   SET keys = (p.keys - 'external_ids') || (
         SELECT CASE WHEN count(*) > 0 THEN jsonb_build_object('external_ids', jsonb_agg(v ORDER BY v))
                     ELSE '{}'::jsonb END
           FROM jsonb_array_elements_text(p.keys->'external_ids') AS v
          WHERE v !~ '^sn_updated_(on|by):')
 WHERE jsonb_typeof(p.keys->'external_ids') = 'array'
   AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(p.keys->'external_ids') AS v WHERE v ~ '^sn_updated_(on|by):');

-- Hazırlama rolü (Provisioning): talep ve otomasyon kaynağı. Gözlemci değildir (CI'ı "canlı" tutmaz, ADR-0028);
-- niyet verisini (sahip, maliyet merkezi, ortam, kurulum durumu) yönetişim alanlarına yazabilir (kural 5, ADR-0052).
ALTER TABLE meta.source_role DROP CONSTRAINT source_role_kind_check;
ALTER TABLE meta.source_role ADD CONSTRAINT source_role_kind_check
  CHECK (kind IN ('discovery', 'monitoring', 'security', 'itsm', 'provisioning', 'manual', 'platform'));
ALTER TABLE ingest.data_source DROP CONSTRAINT data_source_kind_check;
ALTER TABLE ingest.data_source ADD CONSTRAINT data_source_kind_check
  CHECK (kind IN ('discovery', 'monitoring', 'security', 'itsm', 'provisioning', 'manual', 'platform'));

-- sn-sync yalnızca "önce çek, sonra yaz" için son çekilen ServiceNow zamanını okur (ADR-0051)
GRANT SELECT (context) ON ingest.source_record TO evren_app_sync;

COMMIT;
