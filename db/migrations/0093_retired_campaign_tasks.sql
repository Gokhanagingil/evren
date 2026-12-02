-- 0093 — Emekliye ayrılan CI'ın açık kampanya görevi iptal edilir (C1.10, F1-39)
--
-- * Kampanya görevi (sahiplik onayı, gözden geçirme, kontrol listesi) CI emekliye ayrılınca anlamını yitirir. Önceden
--   açık kalıyordu: sorumlunun iş listesinde duruyor, süresi geçince hatırlatma alıyor ve kampanyanın GRC sonucunda
--   istisna sayılıyordu.
-- * Görev çalışanı bu görevleri yalnız bu işlevle kapatır (kapama yetkisi sütunda verilmez; maruziyet ve lisans
--   görevindeki desen, göç 0061 ve 0070). Emekliliğin tanımı Evren'in tek tanımıdır: yaşam döngüsü End of Life ya da
--   kurulum durumu Retired (7) (evren_core.governance.not_retired_sql).
-- * Sonuç 'cancelled'; olayın ayrıntısında via=retired. Kampanyanın GRC sonucu bu görevleri örneklemden düşer
--   (evren_core.controls.evaluate_campaign).
BEGIN;
CREATE OR REPLACE FUNCTION gov.cancel_retired_campaign_tasks(p_limit integer)
  RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  v_ids text[];
  v_id text;
BEGIN
  IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
    RAISE EXCEPTION 'Geçersiz parti büyüklüğü' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  SELECT array_agg(x.sys_id) INTO v_ids FROM (
    SELECT t.sys_id FROM gov.task t JOIN cmdb.cmdb_ci c ON c.sys_id = t.ci_sys_id
     WHERE t.source = 'campaign' AND t.state = 'open'
       AND (coalesce(c.install_status, 0) = 7 OR coalesce(c.life_cycle_stage, '') = 'End of Life')
     ORDER BY t.created_at LIMIT p_limit
       FOR UPDATE OF t SKIP LOCKED) x;
  IF v_ids IS NULL THEN
    RETURN 0;
  END IF;
  UPDATE gov.task SET state = 'cancelled', outcome = 'cancelled', closed_by = 'evren:kampanya', closed_at = now(),
                      outcome_note = 'CI emekliye ayrıldı; kampanya görevi iptal edildi.'
   WHERE sys_id = ANY(v_ids);
  INSERT INTO gov.task_event (task, actor, action, detail)
  SELECT u, 'evren:kampanya', 'cancelled', jsonb_build_object('outcome', 'cancelled', 'via', 'retired')
    FROM unnest(v_ids) AS u;
  FOREACH v_id IN ARRAY v_ids LOOP
    PERFORM pg_notify('evren_task', v_id);
  END LOOP;
  RETURN cardinality(v_ids);
END $$;
REVOKE ALL ON FUNCTION gov.cancel_retired_campaign_tasks(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION gov.cancel_retired_campaign_tasks(integer) TO evren_app_governance;
COMMIT;
