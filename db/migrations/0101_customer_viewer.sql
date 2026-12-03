-- 0101 — Müşteri görüntüleyici rolü (T1.4, F1-47, ADR-0102)
--
-- * iam.role.customer: müşteri personeline verilen roller. Görevler ayrılığı genel kuraldır: müşteri rolü kurum
--   personeli rolleriyle aynı kişide (doğrudan ya da grupları yoluyla) birleşemez. Kural rol çiftleriyle değil rolün
--   işaretiyle yazılır; sonradan eklenen personel rolleri de kapsanır (API rol verirken ve her istekte denetler).
-- * evren_customer_viewer ("Müşteri görüntüleyici"): yalnız şirketi kişinin müşteri şirketi (ya da onun takma adı) olan
--   CI'ları, iç ve genel hassasiyetteki alanlarla okur. Kişinin şirketi kurum dizininden gelir (ADR-0101); müşteri
--   değilse koşul sağlanmaz, hiç CI görmez (güvenli varsayılan). Başka hiçbir kaynak, yönetim, kural, kuyruk, kaynak ya da
--   denetim izni yoktur.
-- * Müşteri rolünün izni panelden değişmez (makine rolü gibi, göç 0054): koşulun gevşetilmesi bütün müşterilerin
--   verisini açardı; değişiklik göçle yapılır ve gözden geçirilir.
BEGIN;

ALTER TABLE iam.role ADD COLUMN IF NOT EXISTS customer boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN iam.role.customer IS
  'Müşteri personeli rolü: kurum personeli rolleriyle birleşemez; izni panelden değişmez (ADR-0102)';

INSERT INTO iam.role (name, label_tr, description, elevated, machine, customer) VALUES
  ('evren_customer_viewer', 'Müşteri görüntüleyici',
   'Müşteri personeli: yalnız kendi şirketinin CI''larını iç ve genel alanlarla okur; yönetim işlevi yok',
   false, false, true)
ON CONFLICT (name) DO NOTHING;

INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT 'evren_customer_viewer', 'cmdb_ci', 'read', NULL, 'internal',
       '{"field": "company", "op": "in", "value": "$user.company"}'::jsonb,
       'Yalnız şirketi kişinin müşteri şirketi olan CI''lar (takma ad kayıtlarıyla)'
 WHERE NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = 'evren_customer_viewer' AND p.resource = 'cmdb_ci'
                                                    AND p.operation = 'read');

CREATE OR REPLACE FUNCTION iam.tg_permission_condition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (OLD.condition IS NULL) <> (NEW.condition IS NULL) THEN
    RAISE EXCEPTION 'Koşul kaldırılamaz ve koşulsuz izne koşul eklenemez (ADR-0054)' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.condition IS NOT NULL AND jsonb_typeof(NEW.condition) <> 'object' THEN
    RAISE EXCEPTION 'Koşul bir nesne olmalı (ADR-0054)' USING ERRCODE = 'check_violation';
  END IF;
  IF current_user = 'evren_app_api' AND EXISTS (SELECT 1 FROM iam.role r WHERE r.name = NEW.role AND r.machine) THEN
    RAISE EXCEPTION 'Makine hesabı rolünün izni panelden değişmez (ADR-0054)' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF current_user = 'evren_app_api' AND EXISTS (SELECT 1 FROM iam.role r WHERE r.name = NEW.role AND r.customer) THEN
    RAISE EXCEPTION 'Müşteri rolünün izni panelden değişmez (ADR-0102)' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.condition IS DISTINCT FROM OLD.condition THEN
    INSERT INTO audit.security_event (principal, action, resource, decision, detail)
    VALUES (COALESCE(NULLIF(current_setting('evren.actor', true), ''), session_user),
            'permission_condition_update', 'permission:' || NEW.sys_id, 'allow',
            jsonb_strip_nulls(jsonb_build_object(
              'role', NEW.role, 'resource', NEW.resource, 'operation', NEW.operation,
              'before', OLD.condition, 'after', NEW.condition,
              'reason', NULLIF(current_setting('evren.reason', true), ''),
              'subject', NULLIF(current_setting('evren.subject', true), ''))));
  END IF;
  RETURN NEW;
END $$;

COMMIT;
