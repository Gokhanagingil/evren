-- 0103 CMDB'ye alma politikası (V1, F1-50, ADR-0103)
--
-- Politika (metadata/admission.yaml) yeni CI açılmadan önce uzlaştırıcıda uygulanır. Alınmayan ya da bekletilen kayıt
-- saklanır (ingest.source_record), CI açılmaz; nedeni burada tutulur: "CMDB'ye alınmayanlar" listesi ve etki provası
-- buradan okur. Kayıt alındığında (bekleme doldu, kural kapandı ya da kaldırıldı) satır silinir; tablo yalnız bugünkü
-- durumu tutar. Yalnız uzlaştırıcı yazar; API ve denetçi okur.
BEGIN;

CREATE TABLE IF NOT EXISTS ingest.admission_hold (
  data_source   text NOT NULL,
  source_key    text NOT NULL,
  class_name    text NOT NULL CHECK (length(class_name) BETWEEN 1 AND 100),
  rule_id       text NOT NULL CHECK (rule_id ~ '^[a-z0-9][a-z0-9-]{1,59}$'),
  rule_label    text NOT NULL CHECK (length(rule_label) BETWEEN 3 AND 80),
  action        text NOT NULL CHECK (action IN ('exclude', 'wait')),
  reason        text NOT NULL CHECK (length(reason) BETWEEN 5 AND 600),
  until         timestamptz,                      -- bekleme: bu andan sonra yeniden değerlendirilir
  first_held    timestamptz NOT NULL DEFAULT now(),
  last_checked  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (data_source, source_key),
  FOREIGN KEY (data_source, source_key) REFERENCES ingest.source_record (data_source, source_key),
  CHECK ((action = 'wait') = (until IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS admission_hold_rule ON ingest.admission_hold (rule_id);
CREATE INDEX IF NOT EXISTS admission_hold_due ON ingest.admission_hold (until) WHERE until IS NOT NULL;
COMMENT ON TABLE ingest.admission_hold IS
  'CMDB''ye alınmayan ya da bekletilen kaynak kayıtları ve nedeni (V1, ADR-0103); yalnız bugünkü durum';

REVOKE ALL ON ingest.admission_hold FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON ingest.admission_hold TO evren_app_reconciler;
GRANT SELECT ON ingest.admission_hold TO evren_app_api, evren_auditor_ro;

COMMIT;
