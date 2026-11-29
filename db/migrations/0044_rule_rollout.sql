-- 0044 — Kural merkezi: kural değişikliğinin dağıtımdan sonra uygulanması (K1.5, F1-32, ADR-0047)
--
-- Uzlaştırıcı içeriği değişmeyen kaynak kaydını yeniden uzlaştırmaz; bu yüzden dağıtılan kural değişikliği var olan
-- CI'lara ancak kaynak verisi değişince yansıyordu. Uzlaştırıcı çalışanı başlarken uzlaştırma kurallarının izini
-- (sınıf başına kurallar ve tazeleme, kaynak başına rol/sıra/yaşam döngüsü; evren_core.rule_center) kayıtlı izle
-- karşılaştırır; izi değişen sınıfların ve kaynakların CI'larını partiler hâlinde, kaldığı yerden yeniden uzlaştırır.
-- İlk çalıştırmada yalnız temel çizgi kaydedilir. Golden record'a yine yalnız uzlaştırıcı yazar (kural 1).
BEGIN;

CREATE TABLE meta.reconcile_fingerprint (
  scope       text PRIMARY KEY CHECK (scope ~ '^(class|source):[A-Za-z0-9_.-]{1,100}$'),
  fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{32}$'),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE meta.reconcile_fingerprint IS 'Uzlaştırma kurallarının sınıf ve kaynak başına izi (K1.5)';

CREATE TABLE meta.applied_change_file (
  name          text PRIMARY KEY CHECK (name ~ '^[A-Za-z0-9._-]{1,120}\.yaml$'),
  first_seen_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE meta.applied_change_file IS 'Uzlaştırıcının ilk kez uyguladığı değişiklik dosyaları (dağıtım zamanı; K1.5)';

CREATE TABLE meta.rule_rollout (
  sys_id       meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  created_at   timestamptz NOT NULL DEFAULT now(),
  classes      text[] NOT NULL DEFAULT '{}',
  sources      text[] NOT NULL DEFAULT '{}',
  change_files text[] NOT NULL DEFAULT '{}',
  total        integer NOT NULL DEFAULT 0 CHECK (total >= 0),
  done         integer NOT NULL DEFAULT 0 CHECK (done >= 0),
  changed      integer NOT NULL DEFAULT 0 CHECK (changed >= 0),
  failed       integer NOT NULL DEFAULT 0 CHECK (failed >= 0),
  last_ci      text,
  status       text NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done')),
  finished_at  timestamptz,
  CHECK (cardinality(classes) + cardinality(sources) > 0),
  CHECK ((status = 'done') = (finished_at IS NOT NULL))
);
COMMENT ON TABLE meta.rule_rollout IS 'Dağıtım sonrası yeniden uzlaştırma işi: izi değişen sınıflar ve kaynaklar (K1.5)';
CREATE INDEX rule_rollout_running ON meta.rule_rollout (created_at) WHERE status = 'running';

-- En az yetki: uzlaştırıcı izi ve işi yazar; API ve denetçi okur (Kural merkezinde ilerleme).
GRANT SELECT, INSERT, UPDATE ON meta.reconcile_fingerprint, meta.applied_change_file TO evren_app_reconciler;
GRANT SELECT, INSERT ON meta.rule_rollout TO evren_app_reconciler;
GRANT UPDATE (total, done, changed, failed, last_ci, status, finished_at) ON meta.rule_rollout TO evren_app_reconciler;
GRANT SELECT ON meta.rule_rollout, meta.applied_change_file TO evren_app_api, evren_auditor_ro;

COMMIT;
