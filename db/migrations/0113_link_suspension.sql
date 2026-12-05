-- 0113 — Çelişen kimlik bağının askıya alınması (Q2, ADR-0111)
--
-- Bağlı bir kaynak kaydı yeniden değerlendirildiğinde bağlı olduğu CI ile seri, UUID, FQDN ya da işletim sistemi
-- çelişkisi verirse kayıt eşleştirme kuyruğuna gider ve bağı askıya alınır: etkin değildir (yeni değerleri ve
-- ilişkileri golden record'a akmaz; CI'ın son doğru hâli korunur) ve askıda işaretlidir (CI ayrıntısı ve kuyruk nedenini
-- söyler). Kayıt aynı ya da başka bir CI'a yeniden bağlanınca işaret kalkar; satır geçmiş olarak kalır.
BEGIN;

ALTER TABLE ingest.identity_link ADD COLUMN IF NOT EXISTS suspended boolean NOT NULL DEFAULT false;
ALTER TABLE ingest.identity_link DROP CONSTRAINT IF EXISTS identity_link_suspended_inactive;
ALTER TABLE ingest.identity_link ADD CONSTRAINT identity_link_suspended_inactive CHECK (NOT (active AND suspended));
-- Kayıt başına en çok bir askıdaki bağ (veri akışı ve kuyruk bu dizinle okur)
CREATE UNIQUE INDEX IF NOT EXISTS identity_link_suspended
  ON ingest.identity_link (data_source, source_key) WHERE suspended;

-- Değerin askıya alınan bağla CI'dan çekilmesi değişim geçmişinde kendi nedeniyle görünür
ALTER TABLE audit.ci_change DROP CONSTRAINT IF EXISTS ci_change_reason_check;
ALTER TABLE audit.ci_change ADD CONSTRAINT ci_change_reason_check CHECK (reason IN (
  'reconciliation', 'manual', 'merge', 'split', 'reclassification', 'staleness', 'import', 'schema', 'sn_pull',
  'attestation', 'exception', 'suspension'));

COMMIT;
