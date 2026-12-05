-- 0111 — Webhook sırrının geçişli döndürülmesi (R1.4, ADR-0110)
--
-- * Sır yenilenince eski sır geçiş süresi boyunca (öntanımlı 24 saat, en çok 7 gün) saklanır; görev çalışanı bu sürede
--   her teslimi iki imzayla gönderir (Standard Webhooks: webhook-signature boşlukla ayrılmış imza listesi). Alıcı yeni
--   sırrı girene kadar teslim düşmez. Geçiş süresi 0 ise eski sır hemen geçersizdir (sızıntı şüphesi).
-- * API şifreli sırrı okuyamaz (sütun yetkisi yok); döndürme yalnız bu işlevle yapılır. İşlev eski sırrı şifreli hâliyle
--   taşır, çözmez.
BEGIN;

ALTER TABLE events.webhook_subscription
  ADD COLUMN IF NOT EXISTS previous_secret_enc bytea,
  ADD COLUMN IF NOT EXISTS previous_secret_until timestamptz;
ALTER TABLE events.webhook_subscription DROP CONSTRAINT IF EXISTS webhook_previous_secret_pair;
ALTER TABLE events.webhook_subscription ADD CONSTRAINT webhook_previous_secret_pair
  CHECK ((previous_secret_enc IS NULL) = (previous_secret_until IS NULL));
COMMENT ON COLUMN events.webhook_subscription.previous_secret_enc IS
  'Döndürmeden önceki sır (şifreli); previous_secret_until geçene kadar teslimler bununla da imzalanır (R1.4)';
COMMENT ON COLUMN events.webhook_subscription.previous_secret_until IS 'Eski sırrın geçiş süresinin sonu';

CREATE OR REPLACE FUNCTION events.webhook_rotate_secret(p_sub text, p_secret_enc bytea, p_fingerprint text,
                                                        p_grace_hours integer, p_by text)
  RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  v_until timestamptz;
BEGIN
  IF p_grace_hours IS NULL OR p_grace_hours NOT BETWEEN 0 AND 168 THEN
    RAISE EXCEPTION 'Geçiş süresi 0–168 saat olmalı' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  IF p_secret_enc IS NULL OR p_fingerprint IS NULL OR p_by IS NULL OR length(p_by) NOT BETWEEN 1 AND 200 THEN
    RAISE EXCEPTION 'Eksik parametre' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  v_until := CASE WHEN p_grace_hours > 0 THEN now() + make_interval(hours => p_grace_hours) END;
  UPDATE events.webhook_subscription
     SET previous_secret_enc = CASE WHEN v_until IS NULL THEN NULL ELSE secret_enc END,
         previous_secret_until = v_until,
         secret_enc = p_secret_enc, secret_fingerprint = p_fingerprint, updated_by = p_by, updated_at = now()
   WHERE sys_id = p_sub;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Abonelik yok' USING ERRCODE = 'no_data_found';
  END IF;
  RETURN v_until;
END $$;
REVOKE ALL ON FUNCTION events.webhook_rotate_secret(text, bytea, text, integer, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION events.webhook_rotate_secret(text, bytea, text, integer, text) TO evren_app_api;
GRANT SELECT (previous_secret_until) ON events.webhook_subscription TO evren_app_api, evren_auditor_ro;
-- Görev çalışanı tablonun tamamını zaten okur (0058); süresi geçen eski sırrı temizler
GRANT UPDATE (previous_secret_enc, previous_secret_until) ON events.webhook_subscription TO evren_app_governance;

COMMIT;
