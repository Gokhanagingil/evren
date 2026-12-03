-- 0098 — Kurum dizininin alımı (M1.4, F1-42, ADR-0101)
--
-- Kişi, grup ve grup üyeliğinin yetkili kaynağı kurum dizinidir (kural 13). Dizin rolündeki kaynak (bugün Microsoft
-- Entra ID) bu üç tabloyu uzlaştırıcı üzerinden yazar:
-- * Kişi Entra nesne kimliğiyle, yoksa kullanıcı adıyla mevcut satıra bağlanır; ServiceNow'dan gelmiş satır devralınır,
--   sys_id'si korunur (replika doğru kişiyi gönderir). Satırın kaynağı 'entra' olur; ServiceNow alımı onu artık ezmez.
-- * Grup yalnız dizin grup kimliğiyle (entra_group_id; Kullanıcılar ekranında bağlanır) eşlenir. Eşleşmeyen grup yeni
--   satırdır; aynı adlı ServiceNow grubu "Olası mükerrerler"de insan kararıyla kanonik kayda eşlenir (ADR-0099).
-- * Üyelik dizin grubu ve kişisiyle çözülür; aynı üyeliğin ServiceNow satırı devralınır, Evren satırı korunur.
-- * Tam listede görülmeyen dizin kişisi ve grubu pasifleşir, üyeliği kalkar (devre kesici OK iken; kural 4).
-- * Kişinin şirketi (sys_user.company; ServiceNow alan adı): müşteri personelini ayırır (T1). Dizinde şirket adı metin
--   gelir; uzlaştırıcı tek ad anahtarıyla şirket kaydına çözer.
-- * Replikanın karşılığı: dizinde doğan kişinin ya da kanonik grubun ServiceNow'da karşılığı yoksa replika
--   ref.sn_counterpart ile ServiceNow sys_id'sini bulur (kişide aynı kullanıcı adlı ServiceNow kaydı, eşlenmiş
--   tablolarda ServiceNow'da karşılığı olan takma ad satırı). İşlev salt okunurdur ve yalnız replikaya açıktır.
BEGIN;

-- Dizin rol türü
ALTER TABLE meta.source_role DROP CONSTRAINT source_role_kind_check;
ALTER TABLE meta.source_role ADD CONSTRAINT source_role_kind_check
  CHECK (kind IN ('discovery', 'monitoring', 'security', 'itsm', 'provisioning', 'manual', 'platform', 'directory'));
ALTER TABLE ingest.data_source DROP CONSTRAINT data_source_kind_check;
ALTER TABLE ingest.data_source ADD CONSTRAINT data_source_kind_check
  CHECK (kind IN ('discovery', 'monitoring', 'security', 'itsm', 'provisioning', 'manual', 'platform', 'directory'));

-- Kişinin şirketi (ServiceNow sys_user.company)
ALTER TABLE ref.sys_user ADD COLUMN IF NOT EXISTS company meta.sysid;
CREATE INDEX IF NOT EXISTS sys_user_company ON ref.sys_user (company) WHERE company IS NOT NULL;

-- Uzlaştırıcı: ServiceNow kişisinin şirketi; dizin kişi, grup ve üyeliği bağlar ve devralır
GRANT INSERT (company, entra_oid, source) ON ref.sys_user TO evren_app_reconciler;
GRANT UPDATE (company, entra_oid, source) ON ref.sys_user TO evren_app_reconciler;
GRANT INSERT (entra_group_id) ON ref.sys_user_group TO evren_app_reconciler;
GRANT UPDATE (source) ON ref.sys_user_group TO evren_app_reconciler;
GRANT INSERT (source) ON ref.sys_user_grmember TO evren_app_reconciler;
GRANT UPDATE (source) ON ref.sys_user_grmember TO evren_app_reconciler;

-- Uzlaştırıcı ServiceNow ve dizin üyeliğini yazar, değiştirir ya da kaldırır; Evren'in üyeliğine dokunamaz ve Evren
-- üyeliği yazamaz (rol veren üyelik kimlik sağlayıcıdan ya da Evren'den gelir; alım kendine yetki üretemez). Hangi
-- kaynağın hangi satırı değiştirdiğini kod koşulu taşır (ServiceNow alımı yalnız source = 'servicenow', dizin alımı
-- 'servicenow' satırını devralır ve yalnız 'entra' satırını kaldırır).
CREATE OR REPLACE FUNCTION ref.tg_grmember_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  IF current_user = 'evren_app_reconciler' THEN
    IF TG_OP <> 'INSERT' AND OLD.source = 'evren' THEN
      RAISE EXCEPTION 'Evren üyeliği alımla değiştirilemez' USING ERRCODE = '42501';
    END IF;
    IF TG_OP <> 'DELETE' AND NEW.source = 'evren' THEN
      RAISE EXCEPTION 'Alım Evren üyeliği yazamaz' USING ERRCODE = '42501';
    END IF;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION ref.tg_grmember_guard() FROM PUBLIC;
DROP TRIGGER IF EXISTS grmember_guard ON ref.sys_user_grmember;
CREATE TRIGGER grmember_guard BEFORE INSERT OR UPDATE OR DELETE ON ref.sys_user_grmember
  FOR EACH ROW EXECUTE FUNCTION ref.tg_grmember_guard();

-- Replikanın ServiceNow karşılığı araması: kişide kullanıcı adı (ServiceNow alım kaydından)
CREATE INDEX IF NOT EXISTS source_record_sys_user_name ON ingest.source_record (lower(attributes->>'user_name'))
  WHERE class_hint = 'sys_user';

CREATE OR REPLACE FUNCTION ref.sn_counterpart(p_table text, p_sys_id text) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  v_ids text[];
BEGIN
  IF p_table = 'sys_user' THEN
    -- Dizinde doğan kişi: ServiceNow'dan aynı kullanıcı adıyla gelen tek kayıt (ServiceNow anahtarı 32 haneli sys_id)
    SELECT array_agg(DISTINCT s.source_key) INTO v_ids
      FROM ref.sys_user r
      JOIN ingest.source_record s
        ON s.class_hint = 'sys_user' AND s.status IN ('active', 'missing')
       AND s.source_key ~ '^[0-9a-f]{32}$' AND s.source_key <> r.sys_id
       AND lower(s.attributes->>'user_name') = lower(r.user_name)
     WHERE r.sys_id = p_sys_id;
    RETURN CASE WHEN cardinality(v_ids) = 1 THEN v_ids[1] END;
  ELSIF p_table IN ('sys_user_group', 'cmn_location', 'cmn_department', 'cmn_cost_center', 'core_company') THEN
    -- Kanonik kayıt: ServiceNow'da karşılığı olan takma ad satırı (birden çoksa en küçük sys_id; kararlı)
    EXECUTE format($q$SELECT array_agg(a.sys_id::text ORDER BY a.sys_id) FROM ref.%I a
                       WHERE a.canonical = $1
                         AND (a.source = 'servicenow' OR EXISTS (
                              SELECT 1 FROM ingest.source_record s
                               WHERE s.class_hint = $2 AND s.source_key = a.sys_id::text
                                 AND s.status IN ('active', 'missing')))$q$, p_table)
      INTO v_ids USING p_sys_id, p_table;
    RETURN v_ids[1];
  END IF;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION ref.sn_counterpart(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ref.sn_counterpart(text, text) TO evren_app_sync;

COMMIT;
