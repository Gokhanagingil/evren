-- 0079 — Süreç kayıtlarının değişiklik geçmişi ve ortak denetim izi (E1.5, F4-04, ADR-0082): ServiceNow sys_audit deseni
--
-- * itsm.sys_audit: alan başına önce → sonra satırı (tablename, documentkey, fieldname, oldvalue, newvalue, user,
--   reason, record_checkpoint, sys_created_on; ServiceNow adları). task, satırın ait olduğu süreç kaydıdır (onay, iş
--   süresi, etkilenen CI ve günlük satırları da kayda bağlanır). Geçmiş ekranı (history set) okuma anında bundan kurulur.
-- * Satırları uygulama değil veritabanı yazar: itsm.task, sysapproval_approver, task_sla, task_ci ve sys_journal_field
--   üzerindeki AFTER tetikleyicileri (SECURITY DEFINER). Uygulama rollerinin sys_audit'e yazma izni yoktur; hiçbir yol
--   (API, görev çalışanı, ileride başka servis) geçmişi atlayamaz ya da sahte satır ekleyemez.
-- * Günlük (iş notu, yorum) metni ikinci kez yazılmaz: satırda günlük kaydının kimliği ve metnin SHA-256 özeti vardır;
--   mühür özeti kapsar, günlüğün sonradan değiştirilmesi geçmiş ekranında "uyuşmuyor" olarak görünür.
-- * Salt eklemedir: değiştirilemez, silinemez (audit.tg_append_only). Saklama süresi dolan ay yalnız arşivlendikten ve
--   mühürlerle doğrulandıktan sonra audit.history_purge ile kaldırılır (ADR-0058).
-- * Ortak denetim izinin dördüncü akışıdır ('itsm'): saatlik zincirli mühür, audit.trail görünümü. SIEM'e içerik
--   değil mühür gider (kişisel veri: açıklama, kişi başvuruları kayıt okuyanlarda kalır).
BEGIN;

CREATE TABLE IF NOT EXISTS itsm.sys_audit (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  task              meta.sysid NOT NULL REFERENCES itsm.task(sys_id),
  tablename         text NOT NULL CHECK (tablename ~ '^[a-z][a-z0-9_]{1,79}$'),
  documentkey       meta.sysid NOT NULL,
  fieldname         text NOT NULL CHECK (fieldname ~ '^[a-z][a-z0-9_]{0,79}$'),
  oldvalue          text,
  newvalue          text,
  "user"            text NOT NULL,
  reason            text NOT NULL CHECK (reason IN ('create', 'update', 'approval', 'sla', 'ci', 'journal')),
  record_checkpoint integer NOT NULL DEFAULT 0,
  value_digest      text CHECK (value_digest IS NULL OR value_digest ~ '^[0-9a-f]{64}$'),
  request_id        text,
  sys_created_on    timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE itsm.sys_audit IS 'Süreç kayıtlarının alan geçmişi (ServiceNow sys_audit; ADR-0082); yalnız tetikleyiciler yazar, salt ekleme';
CREATE INDEX IF NOT EXISTS sys_audit_task ON itsm.sys_audit (task, id);
CREATE INDEX IF NOT EXISTS sys_audit_created ON itsm.sys_audit (sys_created_on);

-- ---------------------------------------------------------------- yazan tetikleyiciler (uygulama rolü yazamaz)
CREATE OR REPLACE FUNCTION itsm.audit_row(p_task text, p_table text, p_key text, p_field text, p_old text, p_new text,
                                          p_user text, p_reason text, p_checkpoint integer, p_digest text DEFAULT NULL)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
  INSERT INTO itsm.sys_audit (task, tablename, documentkey, fieldname, oldvalue, newvalue, "user", reason,
                              record_checkpoint, value_digest, request_id)
  VALUES (p_task, p_table, p_key, p_field, p_old, p_new,
          coalesce(nullif(p_user, ''), nullif(current_setting('evren.actor', true), ''), session_user),
          p_reason, coalesce(p_checkpoint, 0), p_digest, nullif(current_setting('evren.request_id', true), ''));
$$;
REVOKE ALL ON FUNCTION itsm.audit_row(text, text, text, text, text, text, text, text, integer, text) FROM PUBLIC;

-- Süreç kaydı: sütunlar ve class_attributes tek düzlemde karşılaştırılır; sistem alanları geçmişe girmez
CREATE OR REPLACE FUNCTION itsm.tg_task_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET "TimeZone" = 'UTC' AS $$
DECLARE
  skip constant text[] := ARRAY['sys_id', 'sys_class_name', 'number', 'opened_by', 'opened_at', 'sys_created_on',
                                'sys_created_by', 'sys_updated_on', 'sys_updated_by', 'sys_mod_count', 'class_attributes'];
  o jsonb := '{}'::jsonb;
  n jsonb;
  k text;
BEGIN
  -- Boş değer (null) ile alanın hiç olmaması aynıdır
  n := jsonb_strip_nulls((to_jsonb(NEW) - skip) || coalesce(NEW.class_attributes, '{}'::jsonb));
  IF TG_OP = 'UPDATE' THEN
    o := jsonb_strip_nulls((to_jsonb(OLD) - skip) || coalesce(OLD.class_attributes, '{}'::jsonb));
  END IF;
  FOR k IN SELECT x FROM (SELECT jsonb_object_keys(o) AS x UNION SELECT jsonb_object_keys(n)) keys ORDER BY x LOOP
    CONTINUE WHEN (o -> k) IS NOT DISTINCT FROM (n -> k);
    PERFORM itsm.audit_row(NEW.sys_id, NEW.sys_class_name, NEW.sys_id, k, o ->> k, n ->> k,
                           CASE WHEN TG_OP = 'INSERT' THEN NEW.sys_created_by ELSE NEW.sys_updated_by END,
                           CASE WHEN TG_OP = 'INSERT' THEN 'create' ELSE 'update' END, NEW.sys_mod_count);
  END LOOP;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS task_audit ON itsm.task;
CREATE TRIGGER task_audit AFTER INSERT OR UPDATE ON itsm.task FOR EACH ROW EXECUTE FUNCTION itsm.tg_task_audit();

-- Onay satırı: istek (yeni tur) ve karar
CREATE OR REPLACE FUNCTION itsm.tg_approval_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE cp integer;
BEGIN
  SELECT sys_mod_count INTO cp FROM itsm.task WHERE sys_id = NEW.sysapproval;
  IF TG_OP = 'INSERT' THEN
    PERFORM itsm.audit_row(NEW.sysapproval, 'sysapproval_approver', NEW.sys_id, 'state', NULL, NEW.state,
                           NEW.sys_created_by, 'approval', cp);
  ELSIF NEW.state IS DISTINCT FROM OLD.state THEN
    PERFORM itsm.audit_row(NEW.sysapproval, 'sysapproval_approver', NEW.sys_id, 'state', OLD.state, NEW.state,
                           NEW.sys_updated_by, 'approval', cp);
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS approval_audit ON itsm.sysapproval_approver;
CREATE TRIGGER approval_audit AFTER INSERT OR UPDATE ON itsm.sysapproval_approver
  FOR EACH ROW EXECUTE FUNCTION itsm.tg_approval_audit();

-- İş süresi: bağlama, aşama (duraklatma, sürdürme, tamamlama, iptal), uyarı ve ihlal
CREATE OR REPLACE FUNCTION itsm.tg_task_sla_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET "TimeZone" = 'UTC' AS $$
DECLARE
  cp integer;
  who text := CASE WHEN TG_OP = 'INSERT' THEN NEW.sys_created_by ELSE NEW.sys_updated_by END;
BEGIN
  SELECT sys_mod_count INTO cp FROM itsm.task WHERE sys_id = NEW.task;
  IF TG_OP = 'INSERT' OR NEW.stage IS DISTINCT FROM OLD.stage THEN
    PERFORM itsm.audit_row(NEW.task, 'task_sla', NEW.sys_id, 'stage', CASE WHEN TG_OP = 'UPDATE' THEN OLD.stage END,
                           NEW.stage, who, 'sla', cp);
  END IF;
  IF NEW.warned_at IS NOT NULL AND (TG_OP = 'INSERT' OR OLD.warned_at IS NULL) THEN
    PERFORM itsm.audit_row(NEW.task, 'task_sla', NEW.sys_id, 'warned_at', NULL, to_jsonb(NEW.warned_at) #>> '{}',
                           who, 'sla', cp);
  END IF;
  IF NEW.has_breached AND (TG_OP = 'INSERT' OR NOT OLD.has_breached) THEN
    PERFORM itsm.audit_row(NEW.task, 'task_sla', NEW.sys_id, 'has_breached', 'false', 'true', who, 'sla', cp);
  END IF;
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS task_sla_audit ON itsm.task_sla;
CREATE TRIGGER task_sla_audit AFTER INSERT OR UPDATE ON itsm.task_sla FOR EACH ROW EXECUTE FUNCTION itsm.tg_task_sla_audit();

-- Etkilenen CI: ekleme ve çıkarma
CREATE OR REPLACE FUNCTION itsm.tg_task_ci_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE cp integer;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT sys_mod_count INTO cp FROM itsm.task WHERE sys_id = NEW.task;
    PERFORM itsm.audit_row(NEW.task, 'task_ci', NEW.sys_id, 'ci_item', NULL, NEW.ci_item, NEW.sys_created_by, 'ci', cp);
    RETURN NULL;
  END IF;
  SELECT sys_mod_count INTO cp FROM itsm.task WHERE sys_id = OLD.task;
  PERFORM itsm.audit_row(OLD.task, 'task_ci', OLD.sys_id, 'ci_item', OLD.ci_item, NULL, NULL, 'ci', cp);
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS task_ci_audit ON itsm.task_ci;
CREATE TRIGGER task_ci_audit AFTER INSERT OR DELETE ON itsm.task_ci FOR EACH ROW EXECUTE FUNCTION itsm.tg_task_ci_audit();

-- Günlük: metin yazılmaz, kimliği ve özeti yazılır
CREATE OR REPLACE FUNCTION itsm.tg_journal_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE cp integer;
BEGIN
  SELECT sys_mod_count INTO cp FROM itsm.task WHERE sys_id = NEW.element_id;
  PERFORM itsm.audit_row(NEW.element_id, 'sys_journal_field', NEW.sys_id, NEW.element, NULL, NULL, NEW.sys_created_by,
                         'journal', cp, encode(sha256(convert_to(NEW.value, 'UTF8')), 'hex'));
  RETURN NULL;
END $$;
DROP TRIGGER IF EXISTS journal_audit ON itsm.sys_journal_field;
CREATE TRIGGER journal_audit AFTER INSERT ON itsm.sys_journal_field FOR EACH ROW EXECUTE FUNCTION itsm.tg_journal_audit();

-- ---------------------------------------------------------------- kapalı kayıt (ADR-0078'de ertelenmişti)
-- Kapalı kaydın alanları veritabanında da değişmez: yalnız yeniden açma (active → true) ve not eklerken güncellenen
-- sys_updated_* geçer. API zaten reddediyordu; artık sahibi ve başka bir servis de değiştiremez.
CREATE OR REPLACE FUNCTION itsm.tg_task_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  meta constant text[] := ARRAY['sys_updated_on', 'sys_updated_by', 'sys_mod_count'];
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'süreç kaydı silinemez; kapatılır' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.sys_class_name <> OLD.sys_class_name OR NEW.number <> OLD.number OR NEW.opened_by <> OLD.opened_by
     OR NEW.opened_at <> OLD.opened_at THEN
    RAISE EXCEPTION 'sınıf, numara ve açılış bilgisi değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  IF NOT OLD.active AND NOT NEW.active AND (to_jsonb(NEW) - meta) IS DISTINCT FROM (to_jsonb(OLD) - meta) THEN
    RAISE EXCEPTION 'kapalı kayıt değiştirilemez; önce yeniden açılır' USING ERRCODE = 'check_violation';
  END IF;
  NEW.sys_mod_count := OLD.sys_mod_count + 1;
  RETURN NEW;
END $$;

-- ---------------------------------------------------------------- salt ekleme (denetimli kaldırma dahil)
CREATE OR REPLACE FUNCTION audit.tg_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- Saklama süresi dolmuş geçmiş yalnızca audit.history_purge işlevinin içinden silinir (ADR-0058)
  IF TG_OP = 'DELETE' AND current_setting('evren.history_purge', true) = 'on'
     AND ((TG_TABLE_SCHEMA = 'audit' AND (TG_TABLE_NAME = 'security_event' OR TG_TABLE_NAME LIKE 'ci\_change\_%'))
          OR (TG_TABLE_SCHEMA = 'gov' AND TG_TABLE_NAME = 'task_event')
          OR (TG_TABLE_SCHEMA = 'itsm' AND TG_TABLE_NAME = 'sys_audit')) THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION 'Denetim izi değiştirilemez (% on %)', TG_OP, TG_TABLE_NAME
    USING ERRCODE = 'insufficient_privilege';
END $$;
DROP TRIGGER IF EXISTS append_only ON itsm.sys_audit;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON itsm.sys_audit FOR EACH ROW EXECUTE FUNCTION audit.tg_append_only();
DROP TRIGGER IF EXISTS no_truncate ON itsm.sys_audit;
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON itsm.sys_audit FOR EACH STATEMENT EXECUTE FUNCTION audit.tg_append_only();

-- ---------------------------------------------------------------- ortak denetim izi: dördüncü akış
ALTER TABLE audit.seal DROP CONSTRAINT IF EXISTS seal_stream_check;
ALTER TABLE audit.seal ADD CONSTRAINT seal_stream_check CHECK (stream IN ('security', 'ci', 'task', 'itsm'));

CREATE OR REPLACE VIEW audit.trail AS
SELECT 'security'::text AS source, e.id, e.at, e.principal AS actor, e.action, e.resource AS object,
       e.decision AS outcome, e.detail, host(e.client_ip) AS client_ip, e.request_id
  FROM audit.security_event e
UNION ALL
SELECT 'ci', c.id, c.changed_at, c.actor, 'ci_attribute_' || c.reason, 'ci:' || c.ci_sys_id, 'allow',
       jsonb_build_object('attribute', c.attribute, 'old', c.old_value, 'new', c.new_value, 'data_source', c.data_source,
                          'class', c.sys_class_name, 'correlation', c.correlation),
       NULL, NULL
  FROM audit.ci_change c
UNION ALL
SELECT 'task', t.id, t.at, t.actor, 'task_' || t.action, 'task:' || t.task, 'allow', t.detail, NULL, NULL
  FROM gov.task_event t
UNION ALL
SELECT 'itsm', a.id, a.sys_created_on, a."user", 'itsm_' || a.reason, 'record:' || r.number, 'allow',
       jsonb_strip_nulls(jsonb_build_object('class', r.sys_class_name, 'table', a.tablename, 'field', a.fieldname,
                                            'old', a.oldvalue, 'new', a.newvalue, 'checkpoint', a.record_checkpoint,
                                            'digest', a.value_digest)),
       NULL, a.request_id
  FROM itsm.sys_audit a JOIN itsm.task r ON r.sys_id = a.task;
COMMENT ON VIEW audit.trail IS 'Denetim izi: güvenlik/yönetim olayları, CI değişiklikleri, görev olayları ve süreç kaydı geçmişi (ADR-0039, ADR-0082)';

-- ---------------------------------------------------------------- saklama kataloğu (ADR-0058)
ALTER TABLE meta.retention_policy DROP CONSTRAINT IF EXISTS retention_policy_tbl_check;
ALTER TABLE meta.retention_policy ADD CONSTRAINT retention_policy_tbl_check
  CHECK (tbl IN ('audit.ci_change', 'audit.security_event', 'gov.task_event', 'itsm.sys_audit', 'events.outbox',
                 'events.webhook_delivery'));
ALTER TABLE ops.history_archive DROP CONSTRAINT IF EXISTS history_archive_tbl_check;
ALTER TABLE ops.history_archive ADD CONSTRAINT history_archive_tbl_check
  CHECK (tbl IN ('audit.ci_change', 'audit.security_event', 'gov.task_event', 'itsm.sys_audit'));

-- Arşivlenmiş dönemin kaldırılması: süreç geçmişi de (ADR-0058)
CREATE OR REPLACE FUNCTION audit.history_purge(p_table text, p_start timestamptz, p_end timestamptz,
                                               p_archive bigint)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET "TimeZone" = 'UTC' AS $$
DECLARE
  pol     meta.retention_policy%ROWTYPE;
  arc     ops.history_archive%ROWTYPE;
  sch     text;
  rel     text;
  col     text;
  strm    text;
  cutoff  timestamptz;
  n       bigint;
  older   boolean;
  part    text;
  how     text;
BEGIN
  CASE p_table
    WHEN 'audit.ci_change' THEN sch := 'audit'; rel := 'ci_change'; col := 'changed_at'; strm := 'ci';
    WHEN 'audit.security_event' THEN sch := 'audit'; rel := 'security_event'; col := 'at'; strm := 'security';
    WHEN 'gov.task_event' THEN sch := 'gov'; rel := 'task_event'; col := 'at'; strm := 'task';
    WHEN 'itsm.sys_audit' THEN sch := 'itsm'; rel := 'sys_audit'; col := 'sys_created_on'; strm := 'itsm';
    ELSE RAISE EXCEPTION 'Arşivlenen geçmiş tablosu değil: %', p_table USING ERRCODE = 'invalid_parameter_value';
  END CASE;
  SELECT * INTO pol FROM meta.retention_policy WHERE tbl = p_table;
  IF NOT FOUND OR pol.online_months < 1 OR pol.archive_years < 1 THEN
    RAISE EXCEPTION 'Saklama politikası tanımlı değil: %', p_table USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF p_start IS NULL OR p_end IS NULL OR p_end <= p_start THEN
    RAISE EXCEPTION 'Dönem geçersiz' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  cutoff := date_trunc('month', now()) - make_interval(months => pol.online_months);
  IF p_end > cutoff THEN
    RAISE EXCEPTION 'Saklama süresi dolmadı: % kaydı en az % ay çevrimiçi kalır (en geç % öncesi kaldırılabilir)',
      p_table, pol.online_months, cutoff USING ERRCODE = 'check_violation';
  END IF;
  -- En eskiden başlanır: ufuk tek bir sınırdır (zaman içinde sorgu ve mühür doğrulaması buna dayanır)
  EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I.%I WHERE %I < $1)', sch, rel, col) INTO older USING p_start;
  IF older THEN
    RAISE EXCEPTION 'Önce daha eski dönem kaldırılmalı (% öncesinde kayıt var)', p_start USING ERRCODE = 'check_violation';
  END IF;
  -- Dönem mühürlerle hizalı ve mühürlü olmalı (arşiv mühürlerle doğrulanır)
  IF NOT EXISTS (SELECT 1 FROM audit.seal WHERE stream = strm AND period_end >= p_end)
     OR EXISTS (SELECT 1 FROM audit.seal WHERE stream = strm
                 AND ((period_start < p_end AND period_end > p_end) OR (period_start < p_start AND period_end > p_start)))
  THEN
    RAISE EXCEPTION 'Dönem mühürlenmemiş veya bir mühür dönem sınırını aşıyor' USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO arc FROM ops.history_archive WHERE id = p_archive;
  IF NOT FOUND OR arc.kind <> 'archive' OR arc.status <> 'ok' OR arc.tbl <> p_table
     OR arc.period_start <> p_start OR arc.period_end <> p_end THEN
    RAISE EXCEPTION 'Bu dönem için doğrulanmış arşiv kaydı yok' USING ERRCODE = 'check_violation';
  END IF;
  EXECUTE format('SELECT count(*) FROM %I.%I WHERE %I >= $1 AND %I < $2', sch, rel, col, col)
    INTO n USING p_start, p_end;
  IF n <> arc.row_count THEN
    RAISE EXCEPTION 'Arşivdeki kayıt sayısı (%) tablodakiyle (%) tutmuyor', arc.row_count, n
      USING ERRCODE = 'check_violation';
  END IF;
  part := NULL;
  IF p_table = 'audit.ci_change' THEN
    SELECT c.relname INTO part
      FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
     WHERE i.inhparent = 'audit.ci_change'::regclass
       AND substring(pg_get_expr(c.relpartbound, c.oid) FROM 'FROM \(''([^'']+)''\)')::timestamptz = p_start
       AND substring(pg_get_expr(c.relpartbound, c.oid) FROM 'TO \(''([^'']+)''\)')::timestamptz = p_end;
  END IF;
  IF part IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM audit.ci_change_default WHERE changed_at >= p_start AND changed_at < p_end) THEN
    EXECUTE format('ALTER TABLE audit.ci_change DETACH PARTITION audit.%I', part);
    EXECUTE format('DROP TABLE audit.%I', part);
    how := 'drop_partition';
  ELSE
    PERFORM set_config('evren.history_purge', 'on', true);
    EXECUTE format('DELETE FROM %I.%I WHERE %I >= $1 AND %I < $2', sch, rel, col, col) USING p_start, p_end;
    PERFORM set_config('evren.history_purge', 'off', true);
    how := 'delete';
  END IF;
  INSERT INTO audit.history_purge (tbl, period_start, period_end, row_count, archive, method)
  VALUES (p_table, p_start, p_end, n, p_archive, how);
  INSERT INTO audit.security_event (principal, action, resource, decision, detail)
  VALUES (session_user, 'history_purge', p_table, 'allow',
          jsonb_build_object('period_start', p_start, 'period_end', p_end, 'rows', n, 'archive', p_archive,
                             'method', how));
  RETURN n;
END $$;


-- Özet (sistem durumu): süreç geçmişi satırı eklendi
CREATE OR REPLACE FUNCTION audit.history_overview()
RETURNS TABLE (tbl text, rows_estimate bigint, oldest timestamptz, purged_until timestamptz,
               ahead_until timestamptz, partitions integer, default_rows bigint, expired_rows bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  days integer;
BEGIN
  tbl := 'audit.ci_change';
  SELECT coalesce(sum(greatest(c.reltuples, 0)), 0)::bigint,
         max(substring(pg_get_expr(c.relpartbound, c.oid) FROM 'TO \(''([^'']+)''\)')::timestamptz),
         count(*) FILTER (WHERE pg_get_expr(c.relpartbound, c.oid) <> 'DEFAULT')::integer
    INTO rows_estimate, ahead_until, partitions
    FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
   WHERE i.inhparent = 'audit.ci_change'::regclass;
  SELECT min(changed_at) INTO oldest FROM audit.ci_change;
  SELECT max(h.period_end) INTO purged_until FROM audit.history_purge h WHERE h.tbl = 'audit.ci_change';
  SELECT count(*) INTO default_rows FROM (SELECT 1 FROM audit.ci_change_default LIMIT 100000) d;
  expired_rows := 0;
  RETURN NEXT;

  tbl := 'audit.security_event';
  SELECT greatest(reltuples, 0)::bigint INTO rows_estimate FROM pg_class WHERE oid = 'audit.security_event'::regclass;
  SELECT min(at) INTO oldest FROM audit.security_event;
  SELECT max(h.period_end) INTO purged_until FROM audit.history_purge h WHERE h.tbl = 'audit.security_event';
  ahead_until := NULL; partitions := NULL; default_rows := 0; expired_rows := 0;
  RETURN NEXT;

  tbl := 'gov.task_event';
  SELECT greatest(reltuples, 0)::bigint INTO rows_estimate FROM pg_class WHERE oid = 'gov.task_event'::regclass;
  SELECT min(at) INTO oldest FROM gov.task_event;
  SELECT max(h.period_end) INTO purged_until FROM audit.history_purge h WHERE h.tbl = 'gov.task_event';
  RETURN NEXT;

  tbl := 'itsm.sys_audit';
  SELECT greatest(reltuples, 0)::bigint INTO rows_estimate FROM pg_class WHERE oid = 'itsm.sys_audit'::regclass;
  SELECT min(sys_created_on) INTO oldest FROM itsm.sys_audit;
  SELECT max(h.period_end) INTO purged_until FROM audit.history_purge h WHERE h.tbl = 'itsm.sys_audit';
  RETURN NEXT;

  tbl := 'events.outbox';
  SELECT greatest(reltuples, 0)::bigint INTO rows_estimate FROM pg_class WHERE oid = 'events.outbox'::regclass;
  SELECT min(created_at) INTO oldest FROM events.outbox;
  purged_until := NULL;
  SELECT online_days INTO days FROM meta.retention_policy WHERE meta.retention_policy.tbl = 'events.outbox';
  expired_rows := 0;
  IF days IS NOT NULL AND days >= 7 THEN
    SELECT count(*) INTO expired_rows
      FROM (SELECT 1 FROM events.outbox WHERE published_at IS NOT NULL
               AND created_at < now() - make_interval(days => days) LIMIT 100000) e;
  END IF;
  RETURN NEXT;
END $$;


-- ---------------------------------------------------------------- yetkiler
-- Okuma: kayıt okuyan API (yetki denetimiyle), denetçi, mühürleyen görev çalışanı, arşiv aracı. Yazma: yalnız tetikleyici.
REVOKE ALL ON itsm.sys_audit FROM PUBLIC;
GRANT SELECT ON itsm.sys_audit TO evren_app_api, evren_auditor_ro, evren_app_governance;
GRANT USAGE ON SCHEMA itsm TO evren_app_archive;
GRANT SELECT ON itsm.sys_audit TO evren_app_archive;
REVOKE ALL ON FUNCTION itsm.tg_task_audit(), itsm.tg_approval_audit(), itsm.tg_task_sla_audit(), itsm.tg_task_ci_audit(),
  itsm.tg_journal_audit() FROM PUBLIC;

COMMIT;
