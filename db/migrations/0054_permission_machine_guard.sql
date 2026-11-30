-- 0054 — Makine hesabı rollerinin izni panelden değişmez (S1.6, ADR-0054)
--
-- Önizlemede bulundu: tohumdaki sn-sync izninin koşulu (`$data_source`) istek bağlamıdır, CI niteliği değildir; koşul
-- dili onu tanımaz ve izin verilmez (güvenli varsayılan). Ama panel makine rolünün koşulunu düzenlenebilir gösteriyordu:
-- geçerli bir koşul yazılırsa makine hesabına API'den yazma yetkisi açılabilirdi. API zaten reddeder; tetikleyici de
-- API rolünün makine rolü iznine dokunmasını reddeder (savunma derinliği). Makine rolünün izni göçle değişir.
BEGIN;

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
