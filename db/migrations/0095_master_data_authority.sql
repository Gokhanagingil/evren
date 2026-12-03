-- 0095 — Ana veri yalnız yetkili kaynaktan; konumda dört göz (M1.1, F1-44, ADR-0095, ADR-0098)
--
-- Kişi, grup, şirket, departman ve maliyet merkezi Evren'de oluşturulmaz ve değiştirilmez (kural 13). Tek istisna
-- konumdur: konumun yetkili kaynağı Evren'dir. ADR-0090'ın elle girişi bu yüzden daralır:
-- * Konumda oluşturma ve düzenleme isteği "onay bekliyor" (proposed) durumuyla açılır. Başka bir kişi onaylayınca
--   ``pending`` olur ve uzlaştırıcı uygular (uzlaştırıcı yalnız pending'i işler, değişmedi). İsteği açan onaylayamaz;
--   kural ``ingest.decide_reference_edit`` işlevindedir, API durumu doğrudan yazamaz.
-- * Öteki tablolarda yeni kayıt ve alan düzenlemesi kapanır. ADR-0090 döneminden kalan Evren satırı yalnız
--   pasifleştirilir ya da yeniden etkinleşir (kaynaktaki karşılığa bağlanması M1.2'nin kanonik eşlemesinde).
-- * Eski istekler (C1.8b) geçmiş olarak durur: yeni kısıt NOT VALID eklenir. Uygulanmayı bekleyen eski oluşturma ve
--   düzenleme isteği (konum dışı) gerekçesiyle kapatılır.
BEGIN;

ALTER TABLE ingest.reference_edit DROP CONSTRAINT reference_edit_status_check;
ALTER TABLE ingest.reference_edit DROP CONSTRAINT reference_edit_check;
ALTER TABLE ingest.reference_edit
  ADD CONSTRAINT reference_edit_status_check
      CHECK (status IN ('proposed', 'pending', 'applied', 'rejected', 'declined')),
  ADD CONSTRAINT reference_edit_check CHECK ((status IN ('proposed', 'pending')) = (applied_at IS NULL)),
  ADD COLUMN IF NOT EXISTS decided_by text,
  ADD COLUMN IF NOT EXISTS decided_at timestamptz,
  ADD COLUMN IF NOT EXISTS decision_note text CHECK (decision_note IS NULL OR length(decision_note) <= 2000),
  -- Karar verilmişse kim ve ne zaman yazılı; isteği açan karar veremez (işlev de denetler)
  ADD CONSTRAINT reference_edit_decision CHECK ((decided_by IS NULL) = (decided_at IS NULL)
                                               AND (decided_by IS NULL OR decided_by <> requested_by));
ALTER TABLE ingest.reference_edit ALTER COLUMN status SET DEFAULT 'proposed';

-- Konum dışındaki tabloda uygulanmayı bekleyen eski oluşturma ve düzenleme isteği kapanır. Kısıt NOT VALID olsa da
-- satırın güncellenmesini denetler; açık kalsaydı uzlaştırıcı onu ne uygulayabilir ne de reddedebilirdi.
UPDATE ingest.reference_edit
   SET status = 'rejected', applied_at = now(),
       result_note = 'Kapatıldı: ana veri yetkili kaynağından gelir, Evren''de oluşturulmaz ve değiştirilmez (göç 0095)'
 WHERE status = 'pending' AND table_name <> 'cmn_location' AND action IN ('create', 'update');

-- Yetkili kaynağı başka olan tabloda yalnız ADR-0090'dan kalan Evren satırının etkinliği değişir
ALTER TABLE ingest.reference_edit ADD CONSTRAINT reference_edit_master_data
  CHECK (table_name = 'cmn_location' OR action IN ('deactivate', 'activate')) NOT VALID;

CREATE INDEX IF NOT EXISTS reference_edit_proposed ON ingest.reference_edit (requested_at) WHERE status = 'proposed';

-- ServiceNow'dan ilk yüklemeyle gelen konumu Evren'deki onaylı düzenleme devralır (kaynağı evren olur; alım ezmez).
-- Konumun etkinlik alanı yok: ServiceNow'un cmn_location tablosunda da yok; kapanan konumun nasıl işaretleneceği
-- replika eşlemesiyle (M1.4) birlikte karar verilir.
GRANT UPDATE (source) ON ref.cmn_location TO evren_app_reconciler;

-- Referans tablolarına tek yazan uzlaştırıcıdır (kural 1, 13). ServiceNow replikası (evren_app_sync) 0003'ten beri
-- ref şemasına ekleme ve güncelleme yetkisi taşıyordu ama hiç yazmaz; yetki geri alınır. Replika, başvurulan satırın
-- ServiceNow'da karşılığı olup olmadığını alım kaydından okur (devralınan konum ServiceNow'da aynı sys_id ile durur).
REVOKE INSERT, UPDATE ON ALL TABLES IN SCHEMA ref FROM evren_app_sync;
GRANT SELECT (class_hint, status) ON ingest.source_record TO evren_app_sync;

CREATE FUNCTION ingest.decide_reference_edit(p_request meta.sysid, p_actor text, p_approve boolean, p_note text)
RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  r record;
  note text := nullif(btrim(coalesce(p_note, '')), '');
BEGIN
  SELECT sys_id, status, requested_by INTO r FROM ingest.reference_edit WHERE sys_id = p_request FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'istek bulunamadı' USING ERRCODE = 'no_data_found';
  END IF;
  IF r.status <> 'proposed' THEN
    RAISE EXCEPTION 'istek onay beklemiyor' USING ERRCODE = 'check_violation';
  END IF;
  IF p_actor IS NULL OR btrim(p_actor) = '' OR r.requested_by = p_actor THEN
    RAISE EXCEPTION 'isteği açan kişi kendi isteğini onaylayamaz' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT p_approve AND (note IS NULL OR length(note) < 10) THEN
    RAISE EXCEPTION 'ret gerekçesi en az 10 karakter olmalı' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE ingest.reference_edit
     SET status = CASE WHEN p_approve THEN 'pending' ELSE 'declined' END,
         decided_by = p_actor, decided_at = now(), decision_note = left(note, 2000),
         applied_at = CASE WHEN p_approve THEN NULL ELSE now() END,
         result_note = CASE WHEN p_approve THEN NULL ELSE 'Onaylanmadı' END
   WHERE sys_id = p_request;
  IF p_approve THEN
    PERFORM pg_notify('evren_work', 'reference_edit');  -- uzlaştırıcı hemen uygular
  END IF;
  RETURN CASE WHEN p_approve THEN 'pending' ELSE 'declined' END;
END $$;
COMMENT ON FUNCTION ingest.decide_reference_edit(meta.sysid, text, boolean, text) IS
  'Ana veri isteğine dört gözle karar (ADR-0098): isteği açan karar veremez; onay pending yapar, ret gerekçe ister';
REVOKE ALL ON FUNCTION ingest.decide_reference_edit(meta.sysid, text, boolean, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ingest.decide_reference_edit(meta.sysid, text, boolean, text) TO evren_app_api;

UPDATE iam.permission SET description = 'Konum girer ve başkasının ana veri isteğini onaylar; öteki referans verisi kaynaktan gelir'
 WHERE role = 'evren_config_manager' AND resource = 'reference' AND operation = 'write';

COMMIT;
