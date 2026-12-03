-- 0094 — Mükerrer CI giderme: iki CI'ın birleştirilmesi ve geri alınması (D1.2b, F1-43, ADR-0094)
--
-- Evren mükerrer adayını buluyordu (ingest.duplicate_candidate, ADR-0055) ama gideremiyordu: iki CI birleştirilemiyor,
-- CI'ın tek kaynak kaydı ayırmayla başka CI'a taşınamıyordu. ServiceNow'un deseni (Duplicate CI Remediator,
-- Remediate Duplicate Task [reconcile_duplicate_task]): ana CI seçilir, ilişkiler ve ilgili kayıtlar ana CI'a taşınır,
-- mükerrer CI'ın duplicate_of alanı ana CI'ı gösterir ve mükerrer emekliye ayrılır (Evren'de silme yoktur, kural 3).
--
-- Akış (CLAUDE.md kural 1 ve 3: golden record'a tek yazan uzlaştırıcıdır; birleştirme geri alınabilir):
--   API: yetki (cmdb_ci/merge, iki sınıfta) → ingest.merge_request (action = 'merge') + olay + denetim
--   Uzlaştırıcı: mükerrerin kaynak bağlarını ana CI'a 'merge' yöntemiyle taşır, iki kimlik profilini yeniden kurar,
--     ilişkileri bildiren kaynaklara göre yeniden türetir, bağımlıları taşır, yalnız mükerrerde elle girilmiş değerleri
--     ana CI'a aktarır, mükerreri emekliye ayırır ve duplicate_of'u yazar. Ne taşındığı details'e yazılır.
--   Geri alma: action = 'unmerge', undo_of = birleştirme isteği; uzlaştırıcı details'e göre geri taşır.
-- CI silinmez; bağ geçmişi identity_link'te kalır (active = false, end_reason). Açık süreç kayıtları ana CI'a
-- taşınır (itsm.merge_move_records); kapanmış kayıtlar kanıttır, olduğu gibi kalır.
BEGIN;

ALTER TABLE ingest.identity_link DROP CONSTRAINT IF EXISTS identity_link_method_check;
ALTER TABLE ingest.identity_link ADD CONSTRAINT identity_link_method_check
  CHECK (method IN ('rule', 'score', 'manual', 'import', 'split', 'merge'));

CREATE TABLE ingest.merge_request (
  sys_id        meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  action        text NOT NULL CHECK (action IN ('merge', 'unmerge')),
  main_ci       meta.sysid NOT NULL REFERENCES cmdb.cmdb_ci(sys_id),
  duplicate_ci  meta.sysid NOT NULL REFERENCES cmdb.cmdb_ci(sys_id),
  undo_of       meta.sysid REFERENCES ingest.merge_request(sys_id),
  note          text NOT NULL CHECK (length(note) BETWEEN 10 AND 2000),
  requested_by  text NOT NULL,
  requested_at  timestamptz NOT NULL DEFAULT now(),
  status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'rejected')),
  result_note   text,
  details       jsonb NOT NULL DEFAULT '{}'::jsonb,
  applied_at    timestamptz,
  CHECK (main_ci <> duplicate_ci),
  CHECK ((action = 'unmerge') = (undo_of IS NOT NULL)),
  CHECK ((status = 'pending') = (applied_at IS NULL))
);
-- Aynı mükerrer için aynı anda tek bekleyen istek; bir birleştirme en çok bir kez geri alınır
CREATE UNIQUE INDEX merge_request_pending ON ingest.merge_request (duplicate_ci) WHERE status = 'pending';
CREATE UNIQUE INDEX merge_request_undo ON ingest.merge_request (undo_of) WHERE undo_of IS NOT NULL AND status <> 'rejected';
CREATE INDEX merge_request_queue ON ingest.merge_request (requested_at) WHERE status = 'pending';
CREATE INDEX merge_request_main ON ingest.merge_request (main_ci, requested_at DESC);
CREATE INDEX merge_request_duplicate ON ingest.merge_request (duplicate_ci, requested_at DESC);

CREATE TRIGGER merge_request_notify AFTER INSERT ON ingest.merge_request
  FOR EACH STATEMENT EXECUTE FUNCTION ingest.notify_work();

-- API: isteği yazar (yalnızca istek sütunları), durumu ve ayrıntıyı değiştiremez.
GRANT SELECT ON ingest.merge_request TO evren_app_api;
GRANT INSERT (action, main_ci, duplicate_ci, undo_of, note, requested_by) ON ingest.merge_request TO evren_app_api;
-- Uzlaştırıcı: uygular; isteğin içeriğini değiştiremez.
GRANT SELECT ON ingest.merge_request TO evren_app_reconciler;
GRANT UPDATE (status, result_note, details, applied_at) ON ingest.merge_request TO evren_app_reconciler;
GRANT SELECT ON ingest.merge_request TO evren_auditor_ro;

COMMENT ON TABLE ingest.merge_request IS
  'Mükerrer CI birleştirme ve geri alma istekleri: API yazar, uzlaştırıcı uygular (D1.2b, F1-43, ADR-0094)';
COMMENT ON COLUMN ingest.merge_request.details IS
  'Uzlaştırıcının taşıdıkları: kaynak bağları, aktarılan elle değerler, elle ilişkiler, emekliye ayrılan bağımlılar, '
  'mükerrerin önceki yaşam döngüsü değerleri (geri alma bunlara göre yapılır)';

-- Açık süreç kayıtları (olay, problem, değişiklik, talep; itsm.task.cmdb_ci ve etkilenen CI'lar itsm.task_ci) ana CI'a
-- taşınır (ServiceNow'un "related items" adımı). Kapanmış kayıtlar kanıttır, dokunulmaz. Uzlaştırıcının süreç
-- tablolarında yazma yetkisi yoktur; yalnız bu işlevi çağırır ve işlev kaynak/hedef CI'ı ve kişiyi bekleyen
-- birleştirme isteğinden okur (keyfi taşıma yapılamaz). Alan geçmişi (itsm.sys_audit) var olan tetikleyicilerle,
-- isteyenin adıyla yazılır. Geri almada yalnız birleştirmenin taşıdığı ve hâlâ açık olup ana CI'ı gösteren kayıtlar
-- döner.
CREATE OR REPLACE FUNCTION itsm.merge_move_records(p_request text)
  RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  r record;
  v_from text;
  v_to text;
  v_rec jsonb;
  v_tasks jsonb;
  v_ci jsonb;
BEGIN
  SELECT action, main_ci, duplicate_ci, undo_of, requested_by, status INTO r
    FROM ingest.merge_request WHERE sys_id = p_request;
  IF NOT FOUND OR r.status <> 'pending' THEN
    RAISE EXCEPTION 'Bekleyen birleştirme isteği yok' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  PERFORM set_config('evren.actor', r.requested_by, true);
  IF r.action = 'merge' THEN
    v_from := r.duplicate_ci;
    v_to := r.main_ci;
    WITH m AS (
      UPDATE itsm.task SET cmdb_ci = v_to, sys_updated_by = r.requested_by, sys_updated_on = now(),
                           sys_mod_count = sys_mod_count + 1
       WHERE active AND cmdb_ci = v_from RETURNING sys_id)
    SELECT coalesce(jsonb_agg(sys_id ORDER BY sys_id), '[]'::jsonb) INTO v_tasks FROM m;
    WITH a AS (
      SELECT tc.sys_id, tc.task,
             EXISTS (SELECT 1 FROM itsm.task_ci x WHERE x.task = tc.task AND x.ci_item = v_to) AS had_main
        FROM itsm.task_ci tc JOIN itsm.task t ON t.sys_id = tc.task
       WHERE t.active AND tc.ci_item = v_from),
    d AS (DELETE FROM itsm.task_ci tc USING a WHERE tc.sys_id = a.sys_id RETURNING a.task, a.had_main),
    i AS (INSERT INTO itsm.task_ci (task, ci_item, sys_created_by)
          SELECT task, v_to, r.requested_by FROM d WHERE NOT had_main RETURNING task)
    SELECT coalesce(jsonb_agg(jsonb_build_object('task', d.task, 'had_main', d.had_main) ORDER BY d.task), '[]'::jsonb)
      INTO v_ci FROM d;
    RETURN jsonb_build_object('tasks', v_tasks, 'task_ci', v_ci);
  END IF;
  -- Geri alma: birleştirmenin kaydettiği listeye göre
  SELECT coalesce(details -> 'records', '{}'::jsonb) INTO v_rec FROM ingest.merge_request
   WHERE sys_id = r.undo_of AND action = 'merge' AND main_ci = r.main_ci AND duplicate_ci = r.duplicate_ci;
  IF v_rec IS NULL THEN
    RAISE EXCEPTION 'Geri alınacak birleştirme bulunamadı' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  WITH m AS (
    UPDATE itsm.task SET cmdb_ci = r.duplicate_ci, sys_updated_by = r.requested_by, sys_updated_on = now(),
                         sys_mod_count = sys_mod_count + 1
     WHERE active AND cmdb_ci = r.main_ci
       AND sys_id IN (SELECT jsonb_array_elements_text(coalesce(v_rec -> 'tasks', '[]'::jsonb))) RETURNING sys_id)
  SELECT coalesce(jsonb_agg(sys_id ORDER BY sys_id), '[]'::jsonb) INTO v_tasks FROM m;
  WITH e AS (
    SELECT x ->> 'task' AS task, coalesce((x ->> 'had_main')::boolean, false) AS had_main
      FROM jsonb_array_elements(coalesce(v_rec -> 'task_ci', '[]'::jsonb)) x
      JOIN itsm.task t ON t.sys_id = x ->> 'task' WHERE t.active),
  d AS (DELETE FROM itsm.task_ci tc USING e
         WHERE NOT e.had_main AND tc.task = e.task AND tc.ci_item = r.main_ci RETURNING tc.task),
  i AS (INSERT INTO itsm.task_ci (task, ci_item, sys_created_by)
        SELECT e.task, r.duplicate_ci, r.requested_by FROM e
         WHERE NOT EXISTS (SELECT 1 FROM itsm.task_ci y WHERE y.task = e.task AND y.ci_item = r.duplicate_ci)
        RETURNING task)
  SELECT coalesce(jsonb_agg(task ORDER BY task), '[]'::jsonb) INTO v_ci FROM i;
  RETURN jsonb_build_object('tasks', v_tasks, 'task_ci', v_ci);
END $$;
REVOKE ALL ON FUNCTION itsm.merge_move_records(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION itsm.merge_move_records(text) TO evren_app_reconciler;
GRANT USAGE ON SCHEMA itsm TO evren_app_reconciler;

-- Yetki: birleştirme ve geri alma Eşleştirme analistinindir (izin 0002'de vardı; açıklaması güncellenir)
UPDATE iam.permission SET description = 'Mükerrer CI''ları birleştirme ve birleştirmeyi geri alma (F1-43)'
 WHERE role = 'evren_match_reviewer' AND resource = 'cmdb_ci' AND operation = 'merge';

COMMIT;
