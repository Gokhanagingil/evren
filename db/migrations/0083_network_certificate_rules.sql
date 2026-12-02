-- 0083 — Ağ ve sertifika kuralları (C1.5, F1-36, ADR-0086)
--
-- * Kalite kuralına iki yeni tür:
--   - network_mismatch: CI'ın kullanım amacı ile içinde bulunduğu ağın (VLAN veya IP ağı) kullanım amacı uyuşmuyor
--     (ör. test VLAN'ındaki üretim sunucusu). Ağ, IP adresinin ağın alt ağında olmasından (meta.try_inet, göç 0081)
--     ya da VLAN → CI "Members::Member of" ilişkisinden bulunur.
--   - certificate_expiry: sertifikanın geçerlilik bitişi geçti ya da seçilen gün içinde.
-- * Yeni tablo yok: sertifika sınıfı (cmdb_ci_certificate) ve VLAN alt ağı metadata ile gelir (kural 6); alanlar
--   class_attributes'ta, sık sorgulananların ifade dizini tohumla açılır.
BEGIN;

ALTER TABLE insight.quality_rule DROP CONSTRAINT IF EXISTS quality_rule_check_kind_check;
ALTER TABLE insight.quality_rule ADD CONSTRAINT quality_rule_check_kind_check
  CHECK (check_kind IN ('no_relation', 'missing_fields', 'not_seen_by_role', 'matches_condition',
                        'relation_not_allowed', 'coverage_gap', 'provisioning_gap', 'lifecycle_risk',
                        'network_mismatch', 'certificate_expiry'));

COMMIT;
