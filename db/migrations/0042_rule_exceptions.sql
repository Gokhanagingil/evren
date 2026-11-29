-- 0042 — Kural merkezi: istisna kayıtları (K1.3, F1-32, ADR-0047)
--
-- Kural herkese uygulanır; istisna tek bir kayda ya da tek bir CI'ın tek bir alanına. Üç tür:
--   attribute_block : bu CI'da bu alan için bu veri kaynağının değeri yok sayılır (sıradaki yetkili kaynak kazanır;
--                     başka kaynak yoksa değer temizlenir). Ör. "keşif bu sunucunun belleğini yanlış okuyor".
--   ignore_record   : bu kaynak kaydı kimlik çözümlemesine girmez, CI açmaz, bağlanmaz (test/laboratuvar nesnesi,
--                     hayalet kayıt). Yalnızca bağlı olmayan kayıt için; bağlı kayıt önce ayrılır (kural 3).
--   no_merge        : bu kaynak kaydı bu CI'a otomatik bağlanmaz (kural veya skorla eşleşse de kuyruğa gider) ve
--                     kuyruk kararıyla da bu CI'a bağlanamaz. Ör. aynı adlı farklı sunucu.
-- Her istisna gerekçeli (en az 10 karakter), süreli (en çok 365 gün) ve dört gözle onaylıdır: açan onaylayamaz
-- (kısıt). Uzlaştırıcı yalnızca etkin ve süresi dolmamış istisnayı uygular; süresi dolanı "expired" yapar ve etkisini
-- geri alır (yeniden uzlaştırma). Golden record'a yine yalnızca uzlaştırıcı yazar (kural 1); istisna silinmez.
BEGIN;

CREATE TABLE ingest.rule_exception (
  sys_id          meta.sysid PRIMARY KEY DEFAULT meta.new_sys_id(),
  kind            text NOT NULL CHECK (kind IN ('attribute_block', 'ignore_record', 'no_merge')),
  data_source     text REFERENCES ingest.data_source(name),
  source_key      text CHECK (length(source_key) <= 512),
  ci_sys_id       meta.sysid REFERENCES cmdb.cmdb_ci(sys_id),
  attribute       text CHECK (attribute ~ '^[a-z][a-z0-9_]{0,79}$'),
  blocked_source  text REFERENCES ingest.data_source(name),
  reason          text NOT NULL CHECK (length(btrim(reason)) BETWEEN 10 AND 2000),
  valid_until     timestamptz NOT NULL,
  status          text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'active', 'rejected', 'revoked', 'expired')),
  requested_by    text NOT NULL,
  requested_at    timestamptz NOT NULL DEFAULT now(),
  decided_by      text,
  decided_at      timestamptz,
  decision_note   text CHECK (length(decision_note) <= 2000),
  ended_by        text,
  ended_at        timestamptz,
  end_note        text CHECK (length(end_note) <= 2000),
  applied         boolean NOT NULL DEFAULT false,   -- uzlaştırıcı etkisini uyguladı mı (etkin ↔ etkisiz geçişte)
  applied_at      timestamptz,                      -- etkinin en son uygulandığı ya da kaldırıldığı an
  apply_error     text CHECK (length(apply_error) <= 500),
  apply_failed_at timestamptz,                      -- uygulanamadıysa bir saat sonra yeniden denenir
  CHECK (kind <> 'attribute_block' OR (ci_sys_id IS NOT NULL AND attribute IS NOT NULL AND blocked_source IS NOT NULL
                                       AND data_source IS NULL AND source_key IS NULL)),
  CHECK (kind <> 'ignore_record' OR (data_source IS NOT NULL AND source_key IS NOT NULL AND ci_sys_id IS NULL
                                     AND attribute IS NULL AND blocked_source IS NULL)),
  CHECK (kind <> 'no_merge' OR (data_source IS NOT NULL AND source_key IS NOT NULL AND ci_sys_id IS NOT NULL
                                AND attribute IS NULL AND blocked_source IS NULL)),
  CHECK (valid_until > requested_at AND valid_until <= requested_at + interval '366 days'),
  CHECK (decided_by IS NULL OR decided_by <> requested_by),          -- dört göz
  CHECK (status = 'pending' OR (decided_by IS NOT NULL AND decided_at IS NOT NULL)),
  CHECK (status <> 'revoked' OR (ended_by IS NOT NULL AND ended_at IS NOT NULL))
);
COMMENT ON TABLE ingest.rule_exception IS 'Kural istisnaları: öznitelik engeli, kayıt yok sayma, birleştirme yasağı (ADR-0047 K1.3)';
-- Aynı hedef için tek açık (bekleyen veya etkin) istisna
CREATE UNIQUE INDEX rule_exception_open ON ingest.rule_exception
  (kind, coalesce(data_source, ''), coalesce(source_key, ''), coalesce(ci_sys_id, ''), coalesce(attribute, ''),
   coalesce(blocked_source, '')) WHERE status IN ('pending', 'active');
CREATE INDEX rule_exception_record ON ingest.rule_exception (data_source, source_key) WHERE status = 'active';
CREATE INDEX rule_exception_ci ON ingest.rule_exception (ci_sys_id) WHERE status = 'active';
CREATE INDEX rule_exception_apply ON ingest.rule_exception (status, applied) WHERE status IN ('active', 'revoked', 'expired');

-- Hedef, gerekçe ve süre değişmez; durum yalnızca izinli geçişlerle ilerler; silinmez (denetim izi).
CREATE FUNCTION ingest.tg_rule_exception_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'İstisna kaydı silinemez (denetim izi)' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF (NEW.kind, NEW.data_source, NEW.source_key, NEW.ci_sys_id, NEW.attribute, NEW.blocked_source, NEW.reason,
      NEW.valid_until, NEW.requested_by, NEW.requested_at)
     IS DISTINCT FROM (OLD.kind, OLD.data_source, OLD.source_key, OLD.ci_sys_id, OLD.attribute, OLD.blocked_source,
                       OLD.reason, OLD.valid_until, OLD.requested_by, OLD.requested_at) THEN
    RAISE EXCEPTION 'İstisnanın hedefi, gerekçesi ve süresi değiştirilemez; yeni istisna açın'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
       (OLD.status = 'pending' AND NEW.status IN ('active', 'rejected'))
    OR (OLD.status = 'active' AND NEW.status IN ('revoked', 'expired'))) THEN
    RAISE EXCEPTION 'İzinsiz istisna durum geçişi: % → %', OLD.status, NEW.status USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status = 'expired' AND OLD.status = 'active' AND NEW.valid_until > now() THEN
    RAISE EXCEPTION 'Süresi dolmamış istisna "süresi doldu" yapılamaz' USING ERRCODE = 'check_violation';
  END IF;
  IF (NEW.decided_by, NEW.decided_at) IS DISTINCT FROM (OLD.decided_by, OLD.decided_at) AND OLD.status <> 'pending' THEN
    RAISE EXCEPTION 'Karar bir kez verilir' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status IS DISTINCT FROM OLD.status THEN  -- yeni durumda uygulama hemen denenir
    NEW.apply_error := NULL;
    NEW.apply_failed_at := NULL;
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION ingest.tg_rule_exception_guard() FROM PUBLIC;
CREATE TRIGGER rule_exception_guard BEFORE UPDATE OR DELETE ON ingest.rule_exception
  FOR EACH ROW EXECUTE FUNCTION ingest.tg_rule_exception_guard();
-- Uzlaştırıcıyı uyandır (karar ve geri alma hemen uygulanır)
CREATE TRIGGER rule_exception_notify AFTER INSERT OR UPDATE OF status ON ingest.rule_exception
  FOR EACH STATEMENT EXECUTE FUNCTION ingest.notify_work();

-- Değişiklik nedeni: istisnanın etkisiyle golden record değişirse denetimde "exception"
ALTER TABLE audit.ci_change DROP CONSTRAINT IF EXISTS ci_change_reason_check;
ALTER TABLE audit.ci_change ADD CONSTRAINT ci_change_reason_check CHECK (reason IN (
  'reconciliation', 'manual', 'merge', 'split', 'reclassification', 'staleness', 'import', 'schema', 'sn_pull',
  'attestation', 'exception'));

-- En az yetki: API istisna açar ve karar verir; etki bayrağını yalnızca uzlaştırıcı yazar, süresi dolanı uzlaştırıcı
-- kapatır. Görev çalışanı ve denetçi okur. Kimse silemez (tetikleyici).
-- Görev çalışanı onay bekleyen, süresi yaklaşan ve dolan istisnayı kural yöneticisine bildirir (salt okur)
GRANT SELECT ON ingest.rule_exception TO evren_app_api, evren_app_reconciler, evren_app_governance, evren_auditor_ro;
GRANT INSERT (kind, data_source, source_key, ci_sys_id, attribute, blocked_source, reason, valid_until, requested_by)
  ON ingest.rule_exception TO evren_app_api;
GRANT UPDATE (status, decided_by, decided_at, decision_note, ended_by, ended_at, end_note)
  ON ingest.rule_exception TO evren_app_api;
GRANT UPDATE (status, ended_at, applied, applied_at, apply_error, apply_failed_at) ON ingest.rule_exception
  TO evren_app_reconciler;

COMMIT;
