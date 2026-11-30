-- 0045 — Kapsam politikası: olay tetikli doğrulama ve kanıtlı kapanış (P1.3, F1-30, ADR-0046)
--
-- Bir kaynak rolünün çalışması sağlıklı bitince (tamamlandı, devre kesici OK) o role bağlı etkin kurallar zamanlamayı
-- beklemeden yeniden değerlendirilir: görev çalışanı kural başına tek bir değerlendirme isteği açar ve isteğe tetikleyen
-- çalışmayı yazar. Sağlıksız çalışma tetiklemez (kural 4).
--
-- Bulgu kapanırken görev çalışanı kanıtı bulgunun ayrıntısına yazar (details.closure): eksik olan her rol için CI'ı
-- hangi kaynağın, ne zaman, hangi çalışmada gördüğü; CI kapsamdan çıktıysa veya gözlemci roller artık görmüyorsa
-- "düzeltme kanıtı yok". Görevin kapanış notu ve görev olayı bu kanıtı taşır; görev olayı denetim izine girer.
-- Kanıt yoksa görev "giderildi" diye değil "iptal" diye kapanır.
BEGIN;

ALTER TABLE insight.quality_rule_run DROP CONSTRAINT quality_rule_run_trigger_check;
ALTER TABLE insight.quality_rule_run
  ADD CONSTRAINT quality_rule_run_trigger_check CHECK (trigger IN ('schedule', 'manual', 'source_run')),
  ADD COLUMN source_run  uuid,
  ADD COLUMN data_source text CHECK (length(data_source) <= 100),
  ADD CONSTRAINT quality_rule_run_source_check
    CHECK ((trigger = 'source_run') = (source_run IS NOT NULL AND data_source IS NOT NULL));
COMMENT ON COLUMN insight.quality_rule_run.source_run IS 'Değerlendirmeyi tetikleyen kaynak çalışması (P1.3)';
-- Bir kural için en çok bir bekleyen istek: elle istek ile olay tetiği yarışmaz
CREATE UNIQUE INDEX quality_rule_run_one_request ON insight.quality_rule_run (rule) WHERE status = 'requested';
-- Görev çalışanı her turda son sağlıklı çalışmaları sorar; çalışma geçmişi büyüdükçe tam tarama olmasın
CREATE INDEX source_run_healthy_finished ON ingest.source_run (finished_at) WHERE completed AND breaker_state = 'ok';

-- Kapanış kanıtı görevin notuna ve olayına geçer. Kanıt "iptal" diyorsa (düzeltme kanıtı yok) görev iptal edilir.
CREATE OR REPLACE FUNCTION insight.tg_finding_closes_task() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  r record;
  v_closure jsonb;
  v_cancel boolean;
  v_note text;
BEGIN
  IF NEW.state = 'resolved' AND OLD.state <> 'resolved' THEN
    v_closure := CASE WHEN jsonb_typeof(NEW.details->'closure') = 'object' THEN NEW.details->'closure' END;
    v_cancel := coalesce(v_closure->>'outcome', '') = 'cancelled';
    v_note := left(coalesce(nullif(v_closure->>'text', ''),
                            'Bulgu giderildi: kural artık bu CI için bulgu üretmiyor.'), 2000);
    FOR r IN
      UPDATE gov.task t SET state = CASE WHEN v_cancel THEN 'cancelled' ELSE 'done' END,
                            outcome = CASE WHEN v_cancel THEN 'cancelled' ELSE 'resolved' END,
                            closed_by = 'evren:kural', closed_at = now(), outcome_note = v_note
       WHERE t.source = 'rule' AND t.source_ref = NEW.sys_id AND t.state = 'open'
       RETURNING t.sys_id
    LOOP
      INSERT INTO gov.task_event (task, actor, action, detail)
      VALUES (r.sys_id, 'evren:kural', CASE WHEN v_cancel THEN 'cancelled' ELSE 'completed' END,
              jsonb_build_object('outcome', CASE WHEN v_cancel THEN 'cancelled' ELSE 'resolved' END, 'via', 'finding')
              || CASE WHEN v_closure IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('evidence', v_closure) END);
      PERFORM pg_notify('evren_task', r.sys_id);
    END LOOP;
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION insight.tg_finding_closes_task() FROM PUBLIC;

-- ---------------------------------------------------------------- yetkiler
-- Görev çalışanı: tetikleyen çalışmayı okur ve isteğe yazar; kanıt için kaydı son gören çalışmayı okur
GRANT SELECT (run_id) ON ingest.source_run TO evren_app_governance;
GRANT SELECT (last_run) ON ingest.source_record TO evren_app_governance;

COMMIT;
