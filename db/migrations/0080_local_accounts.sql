-- 0080 — Yerel kullanıcı hesapları (C1.2, F2-17, ADR-0083): kurumsal kimlik (Entra) bağlanmadan önceki kurulumlar için
--
-- * iam.local_account: kullanıcı adı, görünen ad, parolanın scrypt özeti (evren_core.passwords), ilk girişte değişim
--   zorunluluğu, art arda hatalı deneme sayısı ve geçici kilit. Parola düz metin olarak hiçbir yerde tutulmaz.
-- * Hesap silinmez; devre dışı bırakılır (denetim izi kimin kim olduğunu kaybetmesin). Kullanıcı adı değişmez.
-- * Roller her zamanki gibi iam.principal_role'dedir (kişi = kullanıcı adı); hesap rol taşımaz.
-- * Oturum sürümü (session_version) parola değişince, sıfırlanınca ya da giriş kapatılınca artar: açık oturumlar
--   bir sonraki istekte düşer (saat karşılaştırması yok).
-- * Özeti yalnız API okur ve yazar (giriş, parola değişimi, yönetici sıfırlaması). Denetçi hesabı görür, özeti görmez.
BEGIN;

CREATE TABLE IF NOT EXISTS iam.local_account (
  username            text PRIMARY KEY CHECK (username ~ '^[a-z0-9][a-z0-9._@''-]{1,119}$'),
  display_name        text NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 120),
  password_hash       text NOT NULL CHECK (password_hash ~ '^scrypt\$[0-9]+\$[0-9]+\$[0-9]+\$[A-Za-z0-9_-]+\$[A-Za-z0-9_-]+$'),
  must_change         boolean NOT NULL DEFAULT true,
  active              boolean NOT NULL DEFAULT true,
  failed_count        integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
  locked_until        timestamptz,
  password_changed_at timestamptz NOT NULL DEFAULT now(),
  -- Oturum sürümü: parola değişimi, sıfırlama, kapatma ve açmada artar; çerezdeki sürüm tutmayan oturum düşer
  session_version     integer NOT NULL DEFAULT 1 CHECK (session_version >= 1),
  last_login_at       timestamptz,
  created_at          timestamptz NOT NULL DEFAULT now(),
  created_by          text NOT NULL CHECK (length(created_by) BETWEEN 1 AND 200),
  updated_at          timestamptz NOT NULL DEFAULT now(),
  updated_by          text NOT NULL CHECK (length(updated_by) BETWEEN 1 AND 200)
);
COMMENT ON TABLE iam.local_account IS 'Yerel kullanıcı hesapları (Entra öncesi kurulumlar; ADR-0083); silinmez, devre dışı bırakılır';

CREATE OR REPLACE FUNCTION iam.tg_local_account_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'yerel hesap silinemez; devre dışı bırakılır' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.username <> OLD.username OR NEW.created_at <> OLD.created_at OR NEW.created_by <> OLD.created_by THEN
    RAISE EXCEPTION 'kullanıcı adı ve açılış bilgisi değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS local_account_guard ON iam.local_account;
CREATE TRIGGER local_account_guard BEFORE UPDATE OR DELETE ON iam.local_account
  FOR EACH ROW EXECUTE FUNCTION iam.tg_local_account_guard();

-- ---------------------------------------------------------------- yetkiler
REVOKE ALL ON iam.local_account FROM PUBLIC;
GRANT SELECT, INSERT (username, display_name, password_hash, must_change, created_by, updated_by)
  ON iam.local_account TO evren_app_api;
GRANT UPDATE (display_name, password_hash, must_change, active, failed_count, locked_until, password_changed_at,
              session_version, last_login_at, updated_at, updated_by)
  ON iam.local_account TO evren_app_api;
-- Denetçi hesapları görür (kim, ne zaman, kilitli mi), parola özetini görmez
GRANT SELECT (username, display_name, must_change, active, failed_count, locked_until, password_changed_at,
              last_login_at, created_at, created_by, updated_at, updated_by)
  ON iam.local_account TO evren_auditor_ro;

COMMIT;
