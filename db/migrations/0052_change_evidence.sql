-- 0052 — Onaylı değişiklik kanıtı: talep ve otomasyon (S1.5b, F1-31, ADR-0053)
--
-- Yetkisiz değişiklik tespiti (ADR-0025) bugüne dek yalnızca ServiceNow değişiklik kayıtlarına bakıyordu. Hazırlama
-- rolündeki kaynaklar da onaylı değişiklik kanıtı verir:
--   request    — self-service'teki kaynak artırma veya emekliye ayırma talebi (onay talepte; pencere talepten
--                tamamlanmaya),
--   automation — otomasyon işi (ör. Atomic): gerçekleşen pencere işin başlangıç ve bitişi; onayı bağlı olduğu talepten
--                gelir. Talebi olmayan iş tek başına onay sayılmaz.
-- Değerler Evren'in değişiklik sözlüğündedir (ürün kodu eşleme dosyasında çevrilir). Satırı yalnızca uzlaştırıcı yazar
-- (değişiklik kaynağı rolü); kanıt silinmez.
BEGIN;

CREATE TABLE IF NOT EXISTS ref.change_evidence (
  sys_id            meta.sysid PRIMARY KEY,
  data_source       text NOT NULL REFERENCES ingest.data_source(name),
  source_key        text NOT NULL CHECK (length(source_key) BETWEEN 1 AND 512),
  kind              text NOT NULL CHECK (kind IN ('request', 'automation')),
  number            text NOT NULL CHECK (length(number) BETWEEN 1 AND 100),
  short_description text CHECK (short_description IS NULL OR length(short_description) <= 1000),
  type              text CHECK (type IN ('standard', 'normal', 'emergency', 'other')),
  state             text CHECK (state IN ('new', 'assess', 'authorize', 'scheduled', 'implement', 'review', 'closed',
                                          'canceled', 'other')),
  approval          text CHECK (approval IN ('not_requested', 'requested', 'approved', 'rejected', 'cancelled',
                                             'not_required', 'skipped', 'other')),
  start_date        timestamptz,
  end_date          timestamptz,
  work_start        timestamptz,
  work_end          timestamptz,
  target            text CHECK (target IS NULL OR (length(target) <= 255 AND target = lower(target))),
  ci_sys_id         meta.sysid REFERENCES cmdb.cmdb_ci(sys_id),
  request_number    text CHECK (request_number IS NULL OR length(request_number) <= 100),
  sys_updated_on    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (data_source, source_key)
);
COMMENT ON TABLE ref.change_evidence IS 'Onaylı değişiklik kanıtı: self-service talebi ve otomasyon işi (ADR-0053)';
COMMENT ON COLUMN ref.change_evidence.target IS 'Hedef makinenin FQDN''i (küçük harf); CI buna göre bulunur';
COMMENT ON COLUMN ref.change_evidence.request_number IS 'Otomasyon işinin bağlı olduğu talep; onay ondan gelir';
CREATE INDEX IF NOT EXISTS change_evidence_ci ON ref.change_evidence (ci_sys_id) WHERE ci_sys_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS change_evidence_target ON ref.change_evidence (target) WHERE target IS NOT NULL;
CREATE INDEX IF NOT EXISTS change_evidence_request ON ref.change_evidence (number) WHERE kind = 'request';

-- Kanıt silinmez (tetikleyici, sahibi dahil); yalnızca uzlaştırıcı yazar
CREATE OR REPLACE FUNCTION ref.change_evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Değişiklik kanıtı silinmez (ADR-0053)' USING ERRCODE = 'check_violation';
END $$;
DROP TRIGGER IF EXISTS change_evidence_no_delete ON ref.change_evidence;
CREATE TRIGGER change_evidence_no_delete BEFORE DELETE ON ref.change_evidence
  FOR EACH ROW EXECUTE FUNCTION ref.change_evidence_guard();

REVOKE ALL ON ref.change_evidence FROM PUBLIC;
GRANT SELECT ON ref.change_evidence TO evren_readonly, evren_auditor_ro;
GRANT INSERT (sys_id, data_source, source_key, kind, number, short_description, type, state, approval, start_date,
              end_date, work_start, work_end, target, ci_sys_id, request_number, sys_updated_on)
  ON ref.change_evidence TO evren_app_reconciler;
GRANT UPDATE (kind, number, short_description, type, state, approval, start_date, end_date, work_start, work_end,
              target, ci_sys_id, request_number, sys_updated_on)
  ON ref.change_evidence TO evren_app_reconciler;

-- Değerlendirilen gözlemin hangi kanıtla onaylandığı: ServiceNow kaydında sys_id, kanıtta türü (talep/otomasyon)
ALTER TABLE insight.config_change ADD COLUMN IF NOT EXISTS change_kind text
  CHECK (change_kind IS NULL OR change_kind IN ('servicenow', 'request', 'automation'));

-- Talep ile keşif karşılaştırması: yeni kalite kural türü (hazırlandı ama görülmüyor, görülüyor ama talebi yok, istenen
-- boyuttan sapma, talebi kalmayan kurulum bekliyor CI'ı)
ALTER TABLE insight.quality_rule DROP CONSTRAINT IF EXISTS quality_rule_check_kind_check;
ALTER TABLE insight.quality_rule ADD CONSTRAINT quality_rule_check_kind_check
  CHECK (check_kind IN ('no_relation', 'missing_fields', 'not_seen_by_role', 'matches_condition',
                        'relation_not_allowed', 'coverage_gap', 'provisioning_gap'));
-- Talep ile keşif karşılaştırması için dar görünüm: yalnızca hazırlama rolündeki etkin/devredilen kaynakların kayıtları,
-- talep numarası ve durumu, istenen CPU ve bellek, bildirilme durumu. Görev çalışanı kaynak kayıtlarının değerlerini
-- (attributes, context) doğrudan okumaz; yalnızca bu izdüşümü görür (görünüm sahibinin yetkisiyle çalışır).
CREATE OR REPLACE VIEW ingest.provisioning_record AS
SELECT sr.data_source, sr.source_key,
       left(sr.context->>'request_number', 100) AS request_number,
       left(sr.context->>'request_state', 40) AS request_state,
       CASE WHEN jsonb_typeof(sr.attributes->'cpu_count') = 'number' THEN (sr.attributes->>'cpu_count')::numeric END
         AS requested_cpu,
       CASE WHEN jsonb_typeof(sr.attributes->'ram') = 'number' THEN (sr.attributes->>'ram')::numeric END AS requested_ram,
       sr.status, sr.last_seen, sr.last_changed
  FROM ingest.source_record sr
  JOIN ingest.data_source d ON d.name = sr.data_source
  JOIN meta.source_role r ON r.name = d.role
 WHERE r.kind = 'provisioning' AND r.ci_attribute_source AND d.lifecycle IN ('active', 'retiring')
   AND sr.class_hint <> 'change_evidence';
COMMENT ON VIEW ingest.provisioning_record IS 'Talep kaydının izdüşümü: talep–keşif karşılaştırması (ADR-0053)';
REVOKE ALL ON ingest.provisioning_record FROM PUBLIC;
GRANT SELECT ON ingest.provisioning_record TO evren_app_governance, evren_app_api, evren_auditor_ro;

COMMIT;
