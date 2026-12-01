-- 0061 — Maruziyet yönetimi (A1.6, F2-12, ADR-0062): zafiyet × CI kritikliği × etkilediği iş hizmeti
--
-- Kısıtlı veri kuralı (ADR-0023) değişmez: uç nokta güvenliği duruşu (maruziyet düzeyi, risk puanı, kritik ve
-- yüksek zafiyet sayısı) yalnızca cmdb.ci_security_posture'da durur. Bu göç yeni kısıtlı veri saklamaz:
--
-- * cmdb.ci_exposure_band: duruştan tek bir kademe (critical, high, medium, low, none; veri yoksa NULL). Hesap
--   evren_core.exposure.band ile aynıdır (testle denetlenir). Görünüm sahibinin yetkisiyle çalışır; görev
--   çalışanı tabloyu değil yalnızca bu görünümü okur (düzey, puan, sayı görmez). Okuyucu rolü (MCP, dizinleyici),
--   bağlayıcı, alım geçidi ve replika göremez.
-- * gov.task.source 'exposure': kademe eşiği aşan CI'ın sahibine genel metinli görev ("Güvenlik bakımı gerekiyor").
-- * gov.close_exposure_task: görev çalışanının maruziyet görevini kapatmasının tek yolu. Kapatma kararını işlev
--   kendisi doğrular (görevden sonra gelmiş, taze bir gözlemde kademe eşiğin altında); görev çalışanının görev
--   kararı sütunlarına yazma yetkisi yoktur. Not metni sabittir (çağıran kısıtlı bilgi yazamaz).
BEGIN;

ALTER TABLE gov.task DROP CONSTRAINT IF EXISTS task_source_check;
ALTER TABLE gov.task ADD CONSTRAINT task_source_check
  CHECK (source IN ('manual', 'campaign', 'rule', 'exposure'));

CREATE OR REPLACE VIEW cmdb.ci_exposure_band WITH (security_barrier) AS
SELECT p.ci_sys_id, p.data_source, p.observed_at,
       CASE
         WHEN p.exposure_level IS NULL AND p.risk_score IS NULL AND p.vulnerabilities_critical IS NULL
              AND p.vulnerabilities_high IS NULL THEN NULL
         WHEN coalesce(p.vulnerabilities_critical, 0) > 0
              AND (p.exposure_level = 'High' OR p.risk_score = 'High') THEN 'critical'
         WHEN p.exposure_level = 'High' OR p.risk_score = 'High'
              OR coalesce(p.vulnerabilities_critical, 0) > 0 THEN 'high'
         WHEN p.exposure_level = 'Medium' OR p.risk_score = 'Medium'
              OR coalesce(p.vulnerabilities_high, 0) > 0 THEN 'medium'
         WHEN p.exposure_level = 'Low' OR p.risk_score IN ('Low', 'Informational') THEN 'low'
         ELSE 'none'
       END AS band
  FROM cmdb.ci_security_posture p;
COMMENT ON VIEW cmdb.ci_exposure_band IS
  'Duruştan türetilen maruziyet kademesi (ADR-0062). Kısıtlı tablonun sayı ve düzeyleri görünmez; yalnız görev çalışanı ve API okur.';

-- Kademe sırası (0 en yüksek); bilinmeyen kademe NULL
CREATE OR REPLACE FUNCTION gov.exposure_rank(p_band text) RETURNS integer
  LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
  SELECT array_position(ARRAY['critical', 'high', 'medium', 'low', 'none'], p_band) - 1
$$;

-- Görev çalışanı maruziyet görevini yalnız bu işlevle kapatır. Döner: 'resolved' (kademe düştü), 'cancelled'
-- (CI emekliye ayrıldı) veya NULL (koşul sağlanmadı: görev açık kalır).
CREATE OR REPLACE FUNCTION gov.close_exposure_task(p_task text, p_threshold text, p_max_age_days integer)
  RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  v_id text;
  v_outcome text;
BEGIN
  IF gov.exposure_rank(p_threshold) IS NULL OR p_threshold IN ('low', 'none')
     OR p_max_age_days IS NULL OR p_max_age_days NOT BETWEEN 1 AND 90 THEN
    RAISE EXCEPTION 'Geçersiz maruziyet eşiği' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  SELECT t.sys_id,
         CASE WHEN coalesce(c.install_status, 0) = 7 OR coalesce(c.life_cycle_stage, '') = 'End of Life'
              THEN 'cancelled'
              WHEN b.band IS NOT NULL AND b.observed_at > t.created_at
                   AND b.observed_at > now() - make_interval(days => p_max_age_days)
                   AND gov.exposure_rank(b.band) > gov.exposure_rank(p_threshold)
              THEN 'resolved' END
    INTO v_id, v_outcome
    FROM gov.task t
    JOIN cmdb.cmdb_ci c ON c.sys_id = t.ci_sys_id
    LEFT JOIN cmdb.ci_exposure_band b ON b.ci_sys_id = t.ci_sys_id
   WHERE t.sys_id = p_task AND t.source = 'exposure' AND t.state = 'open'
   FOR UPDATE OF t;
  IF v_id IS NULL OR v_outcome IS NULL THEN
    RETURN NULL;
  END IF;
  UPDATE gov.task SET state = CASE WHEN v_outcome = 'cancelled' THEN 'cancelled' ELSE 'done' END,
                      outcome = v_outcome, closed_by = 'evren:maruziyet', closed_at = now(),
                      outcome_note = CASE WHEN v_outcome = 'cancelled'
                                          THEN 'CI emekliye ayrıldı; güvenlik bakımı görevi iptal edildi.'
                                          ELSE 'Son taramada bu CI için güvenlik bakımı gerekmiyor; görev kendiliğinden kapandı.' END
   WHERE sys_id = v_id;
  INSERT INTO gov.task_event (task, actor, action, detail)
  VALUES (v_id, 'evren:maruziyet', CASE WHEN v_outcome = 'cancelled' THEN 'cancelled' ELSE 'completed' END,
          jsonb_build_object('outcome', v_outcome, 'via', 'exposure'));
  PERFORM pg_notify('evren_task', v_id);
  RETURN v_outcome;
END $$;
REVOKE ALL ON FUNCTION gov.close_exposure_task(text, text, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION gov.exposure_rank(text) FROM PUBLIC;

-- GRC kontrolü CMDB-07 (yüksek maruziyetli sunucu): yalnız sayılar gider, CI listesi gitmez
ALTER TABLE gov.grc_link DROP CONSTRAINT IF EXISTS grc_link_control_check;
ALTER TABLE gov.grc_link ADD CONSTRAINT grc_link_control_check
  CHECK (control ~ '^(CMDB-0[1-7]|quality:[0-9a-f]{32}|campaign:[0-9a-f]{32})$');

-- ---------------------------------------------------------------- yetkiler
-- Görev çalışanı: kademe görünümünü okur (kısıtlı tabloyu değil), görevi yalnız işlevle kapatır.
-- API: kısıtlı okuyucular için maruziyet listesi (alan ve rol denetimi API katmanında, ADR-0023).
GRANT SELECT ON cmdb.ci_exposure_band TO evren_app_governance, evren_app_api;
GRANT EXECUTE ON FUNCTION gov.exposure_rank(text) TO evren_app_governance, evren_app_api;
GRANT EXECUTE ON FUNCTION gov.close_exposure_task(text, text, integer) TO evren_app_governance;

COMMIT;
