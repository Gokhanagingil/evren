-- 0065 — Yürürlükteki politikanın bütün servislerde okunması (Z1.3b, F3-10, ADR-0067)
--
-- * meta.policy_in_force: yayınlanmış politika setlerinin işlemleri (yalnız set_policy). API, görev çalışanı ve
--   uzlaştırıcı aynı görünümü okur ve dağıtılmamış politika setlerini aynı katmanda uygular
--   (evren_core.policy_layer). Taslak, onayda ve reddedilen setler görünmez.
-- * meta.apply_published_retention(dağıtılmış dosyalar): saklama süreleri veritabanı işlevlerince uygulanır
--   (audit.history_purge, events.outbox_prune, audit.history_ensure_partitions); kaynakları meta.retention_policy'dir.
--   İşlev değeri çağırandan almaz: dağıtılmamış son onaylı saklama setinden okur, politika doğrulayıcısıyla aynı
--   sınırları yeniden denetler (çevrimiçi en az 13 ay, arşiv çevrimiçi süreden kısa değil) ve yalnız mevcut tablo
--   satırlarının sürelerini değiştirir (amaç ve hukuki dayanak dosyada kalır). Çağıranın verdiği liste yalnız hangi
--   setlerin dağıtılmış sayılacağını söyler; ele geçirilmiş bir servis en çok daha önce onaylanmış bir değeri yeniden
--   uygulatabilir.
BEGIN;

CREATE OR REPLACE VIEW meta.policy_in_force AS
SELECT s.sys_id AS change_set, s.artifact_name, s.published_on, c.sequence, c.target_table, c.target_element,
       c.payload
  FROM meta.schema_change_set s
  JOIN meta.schema_change c ON c.change_set = s.sys_id
 WHERE s.state = 'published' AND s.artifact_name IS NOT NULL AND c.operation = 'set_policy';
COMMENT ON VIEW meta.policy_in_force IS
  'Yayınlanmış politika işlemleri (set_policy); servisler dağıtılmamış olanları yürürlükte sayar (ADR-0067)';

CREATE OR REPLACE FUNCTION meta.apply_published_retention(p_applied text[])
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  tables_payload jsonb;
  parts_payload  jsonb;
  item           jsonb;
  t              text;
  m              integer;
  d              integer;
  y              integer;
  ahead          integer;
  changed        integer := 0;
  n              integer;
BEGIN
  SELECT p.payload INTO tables_payload FROM meta.policy_in_force p
   WHERE p.target_table = 'retention' AND p.target_element = 'tables'
     AND NOT (p.artifact_name = ANY(coalesce(p_applied, ARRAY[]::text[])))
   ORDER BY p.published_on DESC, p.change_set DESC, p.sequence DESC LIMIT 1;
  SELECT p.payload INTO parts_payload FROM meta.policy_in_force p
   WHERE p.target_table = 'retention' AND p.target_element = 'partitions'
     AND NOT (p.artifact_name = ANY(coalesce(p_applied, ARRAY[]::text[])))
   ORDER BY p.published_on DESC, p.change_set DESC, p.sequence DESC LIMIT 1;

  IF jsonb_typeof(tables_payload -> 'value') = 'array' THEN
    FOR item IN SELECT value FROM jsonb_array_elements(tables_payload -> 'value') LOOP
      t := item ->> 'table';
      m := coalesce((item ->> 'online_months')::integer, 0);
      d := coalesce((item ->> 'online_days')::integer, 0);
      y := coalesce((item ->> 'archive_years')::integer, 0);
      IF t IN ('events.outbox', 'events.webhook_delivery') THEN
        IF m <> 0 OR y <> 0 OR d NOT BETWEEN 7 AND 365 THEN
          RAISE EXCEPTION 'saklama değeri sınır dışında: %', t USING ERRCODE = 'check_violation';
        END IF;
      ELSIF m NOT BETWEEN 13 AND 120 OR d <> 0 OR y NOT BETWEEN 1 AND 30 OR y * 12 < m THEN
        RAISE EXCEPTION 'saklama değeri sınır dışında: %', t USING ERRCODE = 'check_violation';
      END IF;
      UPDATE meta.retention_policy r
         SET online_months = m, online_days = d, archive_years = y, updated_at = now()
       WHERE r.tbl = t AND (r.online_months, r.online_days, r.archive_years) IS DISTINCT FROM (m, d, y);
      GET DIAGNOSTICS n = ROW_COUNT;
      changed := changed + n;
    END LOOP;
  END IF;

  IF parts_payload IS NOT NULL THEN
    ahead := coalesce((parts_payload -> 'value' ->> 'months_ahead')::integer, 3);  -- kaldırma: varsayılan 3 ay
    IF ahead NOT BETWEEN 1 AND 24 THEN
      RAISE EXCEPTION 'bölüm hazırlığı sınır dışında' USING ERRCODE = 'check_violation';
    END IF;
    UPDATE meta.retention_policy r SET months_ahead = ahead, updated_at = now()
     WHERE r.months_ahead IS DISTINCT FROM ahead;
    GET DIAGNOSTICS n = ROW_COUNT;
    changed := changed + n;
  END IF;
  RETURN changed;
END $$;
COMMENT ON FUNCTION meta.apply_published_retention(text[]) IS
  'Dağıtılmamış son onaylı saklama setini meta.retention_policy''ye uygular; değeri çağırandan almaz (ADR-0067)';

REVOKE ALL ON meta.policy_in_force FROM PUBLIC;
REVOKE ALL ON FUNCTION meta.apply_published_retention(text[]) FROM PUBLIC;
GRANT USAGE ON SCHEMA meta TO evren_app_api, evren_app_governance, evren_app_reconciler;
GRANT SELECT ON meta.policy_in_force TO evren_app_api, evren_app_governance, evren_app_reconciler;
GRANT EXECUTE ON FUNCTION meta.apply_published_retention(text[]) TO evren_app_api, evren_app_governance;

COMMIT;
