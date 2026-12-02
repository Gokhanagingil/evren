-- 0081 — Liste ekranları (C1.3, F1-34, ADR-0084): ağ bloğu süzgeci ve kayıtlı liste görünümleri
--
-- * meta.try_inet(text): metni IP adresine çevirir, geçersizse NULL (hata vermez). Sorgu derleyicisinin INSUBNET /
--   NOTINSUBNET işleçleri (evren_core.encoded_query) kullanır; arayüz, REST ve ServiceNow uyumlu Table API aynı yolu izler.
-- * ui.list_view: kayıtlı liste görünümü (ServiceNow'daki kayıtlı süzgeç ve liste düzeni karşılığı): sütunlar, süzgeç
--   (encoded query), sınıf, kapsam, sıralama. Kişisel görünümü sahibi yönetir; paylaşılan görünümü "Paylaşılan liste
--   görünümleri" yetkisi olan (Konfigürasyon yöneticisi) yönetir. Görünüm yetki vermez: listeyi açan kişinin yetkisi
--   uygulanır (görmediği alan sütun olarak gelmez, süzgeçte kullanılamaz).
BEGIN;

CREATE OR REPLACE FUNCTION meta.try_inet(value text) RETURNS inet
  LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
BEGIN
  RETURN btrim(value)::inet;
EXCEPTION WHEN others THEN
  RETURN NULL;
END $$;
COMMENT ON FUNCTION meta.try_inet(text) IS 'Metin → inet; geçersizse NULL (INSUBNET süzgeci, ADR-0084)';
GRANT EXECUTE ON FUNCTION meta.try_inet(text) TO PUBLIC;

CREATE SCHEMA IF NOT EXISTS ui;
COMMENT ON SCHEMA ui IS 'Kullanıcı arayüzü tercihleri (kayıtlı liste görünümleri); CMDB verisi değildir';

CREATE TABLE IF NOT EXISTS ui.list_view (
  sys_id      meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  list_id     text NOT NULL CHECK (list_id IN ('cmdb_ci')),
  name        text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 80),
  owner       text NOT NULL CHECK (length(owner) BETWEEN 1 AND 200),
  shared      boolean NOT NULL DEFAULT false,
  definition  jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object' AND length(definition::text) <= 16000),
  created_at  timestamptz NOT NULL DEFAULT now(),
  created_by  text NOT NULL,
  updated_at  timestamptz NOT NULL DEFAULT now(),
  updated_by  text NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS list_view_personal_name ON ui.list_view (list_id, owner, lower(name)) WHERE NOT shared;
CREATE UNIQUE INDEX IF NOT EXISTS list_view_shared_name ON ui.list_view (list_id, lower(name)) WHERE shared;
COMMENT ON TABLE ui.list_view IS 'Kayıtlı liste görünümleri (kişisel ve paylaşılan; ADR-0084)';

REVOKE ALL ON SCHEMA ui FROM PUBLIC;
GRANT USAGE ON SCHEMA ui TO evren_app_api, evren_auditor_ro;
GRANT SELECT, INSERT, UPDATE, DELETE ON ui.list_view TO evren_app_api;
GRANT SELECT ON ui.list_view TO evren_auditor_ro;

-- Paylaşılan görünümleri yönetme yetkisi (kişisel görünüm için yetki gerekmez)
INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT r, 'list_view', 'write', NULL, 'internal', NULL, d
  FROM (VALUES ('evren_config_manager', 'Herkesin göreceği liste görünümlerini kaydeder, değiştirir, kaldırır')) AS v(r, d)
 WHERE EXISTS (SELECT 1 FROM iam.role WHERE name = v.r)
   AND NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = v.r AND p.resource = 'list_view' AND p.operation = 'write');

COMMIT;
