-- 0057 — Değişim geçmişinin saklanması, bölüm yönetimi ve arşivi (A1.2, F2-10, ADR-0058)
--
-- * meta.retention_policy: saklama ve arşiv süreleri (metadata/retention.yaml'dan tohumlanır). İşlevler süreyi
--   buradan okur; çağıranın verdiği süreye güvenmez.
-- * audit.history_ensure_partitions: değişim geçmişinin aylık bölümlerini önceden açar (görev çalışanı). Bir ayın
--   kayıtları bölüm açılmadan varsayılan bölüme düştüyse bölüm yine açılır, kayıtlar aynı kimlikle taşınır.
-- * audit.history_purge: çevrimiçi süresi dolmuş, mühürlü ve doğrulanmış arşive alınmış bir dönemi kaldırır
--   (bölüm varsa DETACH + DROP, yoksa denetimli silme). Kaldırma audit.history_purge'a ve güvenlik olayına yazılır.
-- * events.outbox_prune: süresi dolmuş YAYIMLANMIŞ olayları siler; yayımlanmamış olay silinmez.
-- * audit.history_overview: sistem durumu için özet (satır tahmini, en eski kayıt, arşiv ufku, bölümler).
--
-- Salt ekleme kuralı korunur: tetikleyici silmeye yalnızca katalogdaki geçmiş tablolarında ve yalnızca kaldırma
-- işlevinin işlem içinde açtığı ayar varken izin verir. Bu tablolarda DELETE yetkisi zaten yalnızca sahiptedir.
BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'evren_app_archive') THEN
    CREATE ROLE evren_app_archive NOLOGIN INHERIT NOCREATEDB NOCREATEROLE NOREPLICATION;
  END IF;
END $$;

-- ---------------------------------------------------------------- politika
CREATE TABLE IF NOT EXISTS meta.retention_policy (
  tbl           text PRIMARY KEY CHECK (tbl IN ('audit.ci_change', 'audit.security_event', 'gov.task_event',
                                                'events.outbox')),
  online_months integer NOT NULL DEFAULT 0 CHECK (online_months BETWEEN 0 AND 120),
  online_days   integer NOT NULL DEFAULT 0 CHECK (online_days BETWEEN 0 AND 365),
  archive_years integer NOT NULL DEFAULT 0 CHECK (archive_years BETWEEN 0 AND 30),
  personal_data boolean NOT NULL DEFAULT false,
  purpose       text NOT NULL CHECK (length(purpose) BETWEEN 1 AND 1000),
  legal_basis   text NOT NULL CHECK (length(legal_basis) BETWEEN 1 AND 1000),
  months_ahead  integer NOT NULL DEFAULT 3 CHECK (months_ahead BETWEEN 1 AND 24),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (online_months > 0 OR online_days > 0)
);
COMMENT ON TABLE meta.retention_policy IS 'Saklama ve arşiv süreleri (metadata/retention.yaml; ADR-0058)';

-- ---------------------------------------------------------------- arşiv ve kaldırma kayıtları (salt ekleme)
CREATE TABLE IF NOT EXISTS ops.history_archive (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('archive', 'verify', 'destroy')),
  status       text NOT NULL CHECK (status IN ('ok', 'failed')),
  tbl          text NOT NULL CHECK (tbl IN ('audit.ci_change', 'audit.security_event', 'gov.task_event')),
  period_start timestamptz NOT NULL,
  period_end   timestamptz NOT NULL,
  row_count    bigint CHECK (row_count IS NULL OR row_count >= 0),
  location     text CHECK (location IS NULL OR location ~ '^history/[a-z_.]+/[0-9]{6}-[0-9a-f]{6}$'),
  sha256       text CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
  key_id       text CHECK (key_id IS NULL OR key_id ~ '^[0-9a-f]{12}$'),
  actor        text NOT NULL CHECK (length(actor) BETWEEN 1 AND 120),
  details      jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
  created_at   timestamptz NOT NULL DEFAULT now(),
  CHECK (period_end > period_start)
);
COMMENT ON TABLE ops.history_archive IS 'Geçmiş arşivi: arşivleme, doğrulama ve imha kayıtları (ADR-0058); salt ekleme';
CREATE INDEX IF NOT EXISTS history_archive_period ON ops.history_archive (tbl, period_start, kind);

CREATE TABLE IF NOT EXISTS audit.history_purge (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tbl          text NOT NULL,
  period_start timestamptz NOT NULL,
  period_end   timestamptz NOT NULL,
  row_count    bigint NOT NULL CHECK (row_count >= 0),
  archive      bigint NOT NULL REFERENCES ops.history_archive (id),
  method       text NOT NULL CHECK (method IN ('drop_partition', 'delete')),
  purged_at    timestamptz NOT NULL DEFAULT now(),
  purged_by    text NOT NULL DEFAULT session_user
);
COMMENT ON TABLE audit.history_purge IS 'Arşivlendikten sonra çevrimiçi tablodan kaldırılan dönemler (ADR-0058); salt ekleme';
CREATE INDEX IF NOT EXISTS history_purge_tbl ON audit.history_purge (tbl, period_end DESC);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ops.history_archive', 'audit.history_purge'] LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS append_only ON %s', t);
    EXECUTE format('CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON %s '
                   'FOR EACH ROW EXECUTE FUNCTION audit.tg_append_only()', t);
    EXECUTE format('DROP TRIGGER IF EXISTS no_truncate ON %s', t);
    EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s '
                   'FOR EACH STATEMENT EXECUTE FUNCTION audit.tg_append_only()', t);
  END LOOP;
END $$;

-- ---------------------------------------------------------------- salt ekleme tetikleyicisi: denetimli kaldırma
CREATE OR REPLACE FUNCTION audit.tg_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- Saklama süresi dolmuş geçmiş yalnızca audit.history_purge işlevinin içinden silinir (ADR-0058)
  IF TG_OP = 'DELETE' AND current_setting('evren.history_purge', true) = 'on'
     AND ((TG_TABLE_SCHEMA = 'audit' AND (TG_TABLE_NAME = 'security_event' OR TG_TABLE_NAME LIKE 'ci\_change\_%'))
          OR (TG_TABLE_SCHEMA = 'gov' AND TG_TABLE_NAME = 'task_event')) THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION 'Denetim izi değiştirilemez (% on %)', TG_OP, TG_TABLE_NAME
    USING ERRCODE = 'insufficient_privilege';
END $$;

-- ---------------------------------------------------------------- olay kaydı temizliği için dizin
CREATE INDEX IF NOT EXISTS outbox_published_created ON events.outbox (created_at) WHERE published_at IS NOT NULL;

-- ---------------------------------------------------------------- bölümlerin önceden açılması
CREATE OR REPLACE FUNCTION audit.history_ensure_partitions(p_months_ahead integer DEFAULT NULL)
RETURNS TABLE (partition_name text, range_start timestamptz, range_end timestamptz, rescued bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET "TimeZone" = 'UTC' AS $$
DECLARE
  ahead  integer;
  target timestamptz;
  lo     timestamptz;
  hi     timestamptz;
  pname  text;
  moved  bigint;
BEGIN
  ahead := coalesce(p_months_ahead,
                    (SELECT months_ahead FROM meta.retention_policy WHERE tbl = 'audit.ci_change'), 3);
  ahead := least(greatest(ahead, 1), 24);
  target := date_trunc('month', now()) + make_interval(months => ahead + 1);
  PERFORM pg_advisory_xact_lock(hashtext('audit.history_ensure_partitions'));
  LOOP
    SELECT max(substring(pg_get_expr(c.relpartbound, c.oid) FROM 'TO \(''([^'']+)''\)')::timestamptz)
      INTO lo
      FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
     WHERE i.inhparent = 'audit.ci_change'::regclass;
    lo := coalesce(lo, date_trunc('month', now()));
    EXIT WHEN lo >= target;
    hi := lo + interval '1 month';
    pname := 'ci_change_' || to_char(lo + interval '2 days', 'YYYYMM');
    IF to_regclass('audit.' || pname) IS NOT NULL THEN
      RAISE EXCEPTION 'Bölüm adı kullanılıyor: audit.%', pname USING ERRCODE = 'duplicate_table';
    END IF;
    moved := 0;
    IF EXISTS (SELECT 1 FROM audit.ci_change_default WHERE changed_at >= lo AND changed_at < hi) THEN
      -- Kurtarma: bölüm açılmadan düşmüş kayıtlar var. Varsayılan bölüm ayrılır, yeni ay ve yeni varsayılan bölüm
      -- açılır, eski varsayılanın kayıtları aynı kimlikle yeniden yönlendirilir (mühür özetleri değişmez).
      ALTER TABLE audit.ci_change DETACH PARTITION audit.ci_change_default;
      ALTER TABLE audit.ci_change_default RENAME TO ci_change_default_old;
      EXECUTE format('CREATE TABLE audit.%I PARTITION OF audit.ci_change FOR VALUES FROM (%L) TO (%L)', pname, lo, hi);
      CREATE TABLE audit.ci_change_default PARTITION OF audit.ci_change DEFAULT;
      INSERT INTO audit.ci_change OVERRIDING SYSTEM VALUE SELECT * FROM audit.ci_change_default_old;
      GET DIAGNOSTICS moved = ROW_COUNT;
      DROP TABLE audit.ci_change_default_old;
    ELSE
      EXECUTE format('CREATE TABLE audit.%I PARTITION OF audit.ci_change FOR VALUES FROM (%L) TO (%L)', pname, lo, hi);
    END IF;
    partition_name := pname;
    range_start := lo;
    range_end := hi;
    rescued := moved;
    RETURN NEXT;
  END LOOP;
END $$;

-- ---------------------------------------------------------------- arşivlenmiş dönemin kaldırılması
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

-- ---------------------------------------------------------------- olay kaydı temizliği
CREATE OR REPLACE FUNCTION events.outbox_prune(p_limit integer DEFAULT 50000)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  days integer;
  n    bigint;
BEGIN
  SELECT online_days INTO days FROM meta.retention_policy WHERE tbl = 'events.outbox';
  IF days IS NULL OR days < 7 THEN
    RETURN 0;  -- politika yoksa hiçbir şey silinmez
  END IF;
  DELETE FROM events.outbox
   WHERE id IN (SELECT id FROM events.outbox
                 WHERE published_at IS NOT NULL AND created_at < now() - make_interval(days => days)
                 ORDER BY created_at LIMIT least(greatest(coalesce(p_limit, 50000), 1), 500000));
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- ---------------------------------------------------------------- özet (sistem durumu)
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
REVOKE ALL ON meta.retention_policy, ops.history_archive, audit.history_purge FROM PUBLIC;
REVOKE ALL ON FUNCTION audit.history_ensure_partitions(integer), audit.history_purge(text, timestamptz, timestamptz, bigint),
  events.outbox_prune(integer), audit.history_overview() FROM PUBLIC;

GRANT USAGE ON SCHEMA meta, audit, ops TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT SELECT ON meta.retention_policy, ops.history_archive, audit.history_purge
  TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT EXECUTE ON FUNCTION audit.history_overview() TO evren_app_api, evren_app_governance, evren_auditor_ro,
  evren_app_archive;
-- Görev çalışanı: bölümleri önceden açar, yayımlanmış eski olayları temizler (tek etkin örnek)
GRANT EXECUTE ON FUNCTION audit.history_ensure_partitions(integer), events.outbox_prune(integer) TO evren_app_governance;
-- Arşiv aracı (tools/backup.py history-*): geçmişi okur, arşiv kaydı ekler, doğrulanmış dönemi kaldırır.
-- Golden record'u, kimlik anahtarlarını ve kısıtlı tabloyu okuyamaz.
GRANT USAGE ON SCHEMA meta, audit, gov, ops TO evren_app_archive;
GRANT SELECT ON audit.ci_change, audit.security_event, gov.task_event, audit.seal, meta.retention_policy,
  audit.history_purge, ops.history_archive TO evren_app_archive;
GRANT INSERT (kind, status, tbl, period_start, period_end, row_count, location, sha256, key_id, actor, details)
  ON ops.history_archive TO evren_app_archive;
GRANT EXECUTE ON FUNCTION audit.history_purge(text, timestamptz, timestamptz, bigint) TO evren_app_archive;

COMMIT;
