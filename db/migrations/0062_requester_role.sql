-- 0062 — Self-service'in Evren'den okuması (A1.8, F2-14, ADR-0064): Talep eden rolü ve kimlik dizininde değerle arama
--
-- * evren_requester ("Talep eden"): self-service gibi bir uygulama kişi adına (Entra "on-behalf-of" belirteci)
--   okuduğunda Evren kişinin kapsamını kendisi uygular; uygulamanın süzmesine güvenilmez.
--     - CI'lar: yalnız kişinin sahibi, yöneticisi veya atananı olduğu, ya da destek grubunda bulunduğu CI'lar
--       (koşullu okuma, ADR-0054). Kişinin Evren'deki kaydı (ref.sys_user.entra_oid) yoksa koşul sağlanmaz: hiç CI
--       görmez (güvenli varsayılan).
--     - Talep formunun seçim listeleri: hizmetler ve iş uygulamaları (iç kullanım alanları: ad, iş kritikliği),
--       maliyet merkezi, destek grubu, konum. Kişi listesi (sys_user) ve kişi e-postası verilmez.
--   Makine rolü değildir: kişiye veya gruba (ör. bütün çalışanlar) atanır; panelden koşulu düzenlenebilir.
-- * ingest.identity_key (key_type, value): ad/IP çakışma denetimi değeri sınıf ailesini bilmeden arar; birincil anahtar
--   (key_type, family, value, ci) bu aramaya yaramaz.
BEGIN;

CREATE INDEX IF NOT EXISTS identity_key_value ON ingest.identity_key (key_type, value);

INSERT INTO iam.role (name, label_tr, description, elevated, machine) VALUES
  ('evren_requester', 'Talep eden',
   'Self-service gibi uygulamalar kişi adına okurken: sorumlu olduğu CI''lar, hizmet ve seçim listeleri, ad/IP çakışma denetimi',
   false, false)
ON CONFLICT (name) DO NOTHING;

INSERT INTO iam.permission (role, resource, operation, fields, max_sensitivity, condition, description)
SELECT 'evren_requester', resource, 'read', NULL, sensitivity, condition::jsonb, description
  FROM (VALUES
    ('cmdb_ci', 'internal',
     '{"any": [{"field": "owned_by", "op": "eq", "value": "$user.sys_id"},
               {"field": "managed_by", "op": "eq", "value": "$user.sys_id"},
               {"field": "assigned_to", "op": "eq", "value": "$user.sys_id"},
               {"field": "support_group", "op": "in", "value": "$user.groups"}]}',
     'Yalnız sahibi, yöneticisi, atananı olduğu veya destek grubunda bulunduğu CI''lar'),
    ('cmdb_ci_service', 'internal', NULL, 'Talep formundaki hizmet listesi; değişiklik öncesi etki ve kritiklik'),
    ('cmdb_ci_business_app', 'internal', NULL, 'Talep formundaki iş uygulaması listesi'),
    ('cmn_cost_center', 'internal', NULL, 'Talep formundaki maliyet merkezi listesi'),
    ('sys_user_group', 'internal', NULL, 'Talep formundaki destek grubu listesi'),
    ('cmn_location', 'internal', NULL, 'Talep formundaki konum listesi')
  ) AS v(resource, sensitivity, condition, description)
 WHERE NOT EXISTS (SELECT 1 FROM iam.permission p WHERE p.role = 'evren_requester' AND p.resource = v.resource
                                                    AND p.operation = 'read');

COMMIT;
