-- 0053 — Yetkide nitelik koşulları (ABAC; S1.6, F1-10, ADR-0054)
--
-- Koşullu izin (iam.permission.condition) yalnızca koşulu sağlayan CI'larda geçerlidir: API, MCP ve Table API aynı
-- koşulu uygular (evren_core.abac). Bu göç koşulun panelden yönetilmesini sağlar:
--   * API yalnızca koşul sütununu güncelleyebilir (rol, kaynak, işlem, alanlar, hassasiyet, etki değişmez).
--   * Koşul kaldırılamaz ve koşulsuz izne koşul eklenemez: koşullu izin koşullu kalır (yetki genişlemez; izin
--     tanımının kendisi göçle değişir).
--   * Her değişiklik eski ve yeni koşulla, gerekçesiyle denetim izine düşer (permission_condition_update).
BEGIN;

CREATE OR REPLACE FUNCTION iam.tg_permission_condition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (OLD.condition IS NULL) <> (NEW.condition IS NULL) THEN
    RAISE EXCEPTION 'Koşul kaldırılamaz ve koşulsuz izne koşul eklenemez (ADR-0054)' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.condition IS NOT NULL AND jsonb_typeof(NEW.condition) <> 'object' THEN
    RAISE EXCEPTION 'Koşul bir nesne olmalı (ADR-0054)' USING ERRCODE = 'check_violation';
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
DROP TRIGGER IF EXISTS permission_condition_guard ON iam.permission;
CREATE TRIGGER permission_condition_guard BEFORE UPDATE ON iam.permission
  FOR EACH ROW EXECUTE FUNCTION iam.tg_permission_condition();

-- API yalnızca koşulu yazar (Yetki yöneticisi; görevler ayrılığı API'de: kendi rolünün koşulunu değiştiremez)
GRANT UPDATE (condition) ON iam.permission TO evren_app_api;

COMMENT ON COLUMN iam.permission.condition IS
  'ABAC koşulu (evren_core.abac; ADR-0054). NULL: koşulsuz. Koşullu izin yalnızca koşulu sağlayan kayıtta geçerli';

COMMIT;
