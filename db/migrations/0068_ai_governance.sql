-- 0068 — Yapay zekâ yönetişimi (Z1.5, F3-05, ADR-0070)
--
-- * ai.proposal.ai_use: önerinin geldiği yapay zekâ kullanımı (metadata/ai_governance.yaml; ör. kurum-asistani).
-- * ai.proposal.model_id: bildirilen modelin eşleştiği onaylı model. Kapı (API) öneriyi bunlar olmadan kaydetmez;
--   eski öneriler boş kalır. İçerik değiştirilemez: koruma tetikleyicisi bu sütunları da kapsar.
-- * ai.proposal_stats ve ai.proposal_waiting: öneri içeriği (yük, gerekçe, girdi özeti) olmadan sayılar ve bekleyen
--   önerilerin numarası, türü ve yaşı. Görev çalışanı YZ-02 kontrolünü (süresinde karara bağlanmayan öneri) bunlardan
--   hesaplar ve GRC Platformu'na gönderir; öneri tablosunu okuyamaz (en az yetki).
-- * gov.grc_link: GRC kontrolüne bağlanabilen Evren kontrollerine YZ-01 ve YZ-02 eklenir.
BEGIN;

ALTER TABLE ai.proposal ADD COLUMN IF NOT EXISTS ai_use text
  CHECK (ai_use IS NULL OR ai_use ~ '^[a-z0-9][a-z0-9-]{1,59}$');
ALTER TABLE ai.proposal ADD COLUMN IF NOT EXISTS model_id text
  CHECK (model_id IS NULL OR model_id ~ '^[a-z0-9][a-z0-9-]{1,59}$');

CREATE OR REPLACE FUNCTION ai.tg_proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'öneri silinemez' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.status <> 'pending' THEN
    RAISE EXCEPTION 'karar verilmiş öneri değişmez' USING ERRCODE = 'check_violation';
  END IF;
  IF (NEW.kind, NEW.target, NEW.payload, NEW.rationale, NEW.model, NEW.prompt_version, NEW.input_summary, NEW.channel,
      NEW.proposed_by, NEW.proposed_at, NEW.number, NEW.ai_use, NEW.model_id) IS DISTINCT FROM
     (OLD.kind, OLD.target, OLD.payload, OLD.rationale, OLD.model, OLD.prompt_version, OLD.input_summary, OLD.channel,
      OLD.proposed_by, OLD.proposed_at, OLD.number, OLD.ai_use, OLD.model_id) THEN
    RAISE EXCEPTION 'önerinin içeriği değiştirilemez' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

GRANT INSERT (ai_use, model_id) ON ai.proposal TO evren_app_api;

CREATE OR REPLACE VIEW ai.proposal_stats WITH (security_barrier) AS
SELECT coalesce(ai_use, 'tanimsiz') AS ai_use,
       count(*) FILTER (WHERE proposed_at > now() - interval '30 days')                       AS proposed_30d,
       count(*) FILTER (WHERE status = 'accepted' AND decided_at > now() - interval '30 days') AS accepted_30d,
       count(*) FILTER (WHERE status = 'rejected' AND decided_at > now() - interval '30 days') AS rejected_30d,
       count(*) FILTER (WHERE status = 'failed' AND decided_at > now() - interval '30 days')   AS failed_30d,
       count(*) FILTER (WHERE status = 'pending')                                              AS pending,
       min(proposed_at) FILTER (WHERE status = 'pending')                                      AS oldest_pending,
       count(DISTINCT model_id) FILTER (WHERE proposed_at > now() - interval '30 days')        AS models_30d
  FROM ai.proposal GROUP BY 1;

CREATE OR REPLACE VIEW ai.proposal_waiting WITH (security_barrier) AS
SELECT number, kind, coalesce(ai_use, 'tanimsiz') AS ai_use, model_id, proposed_at
  FROM ai.proposal WHERE status = 'pending';

GRANT SELECT ON ai.proposal_stats, ai.proposal_waiting TO evren_app_api, evren_app_governance, evren_auditor_ro;
GRANT USAGE ON SCHEMA ai TO evren_app_governance;

ALTER TABLE gov.grc_link DROP CONSTRAINT IF EXISTS grc_link_control_check;
ALTER TABLE gov.grc_link ADD CONSTRAINT grc_link_control_check
  CHECK (control ~ '^(CMDB-0[1-7]|YZ-0[12]|quality:[0-9a-f]{32}|campaign:[0-9a-f]{32})$');

COMMIT;
