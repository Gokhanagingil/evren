-- 0096 — Ana verinin tek ad anahtarı ve kanonik eşleme (M1.2, F1-45, ADR-0099)
--
-- "Arçelik", "ARCELIK" ve "Arçelik A.Ş." aynı şirkettir. Bugüne kadar panel büyük/küçük harf duyarsız, uzlaştırıcı
-- şirket anahtarıyla karşılaştırıyordu; veritabanında tekillik yoktu. Bu göç:
-- * meta.name_key(ad, şirket_mi): tek ad anahtarı. evren_core.master_key.name_key ile aynı sonucu verir (testle
--   denetlenir): açık harf eşlemesi (Türkçe ve aksanlı harfler, A–Z), kalan her karakter ayraç; şirkette sondaki tür
--   ekleri atılır ve sözcükler bitişik yazılır. Yerel ayara bağlı lower() kullanılmaz.
-- * Beş referans tablosunda üretilmiş name_key sütunu ve dizini.
-- * canonical: kaynaktaki mükerrer satırın Evren'de eşlendiği kanonik satır (takma ad; ADR-0095 §3'ün izin verdiği tek
--   Evren verisi). Kaynak satırı değişmez ve silinmez; CI'lar kanonik kayda çözülür. Eşleme dört gözlü istekle
--   (alias, unalias) yapılır ve uzlaştırıcı uygular.
-- * Konumda (yetkili kaynağı Evren) kanonik Evren satırları arasında ad anahtarı tekil (veritabanı dizini).
BEGIN;

CREATE FUNCTION meta.name_key(p_name text, p_company boolean) RETURNS text
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
  w text[];
  n integer;
BEGIN
  w := regexp_split_to_array(
         btrim(regexp_replace(translate(coalesce(p_name, ''),
                                        'ABCDEFGHIJKLMNOPQRSTUVWXYZİıŞşĞğÜüÖöÇçÂâÎîÛûÊêÉéÈèËëÄäÁáÀàÃãÅåÍíÌìÏïÓóÒòÕõØøÚúÙùÑñÝýÿ',
                                        'abcdefghijklmnopqrstuvwxyziissgguuooccaaiiuueeeeeeeeaaaaaaaaaaiiiiiioooooooouuuunnyyy'),
                              '[^a-z0-9]+', ' ', 'g')), ' ');
  IF w = ARRAY[''] THEN
    RETURN '';
  END IF;
  IF NOT coalesce(p_company, false) THEN
    RETURN array_to_string(w, ' ');
  END IF;
  LOOP
    n := cardinality(w);
    EXIT WHEN n <= 1;
    IF w[n] = ANY (ARRAY['ag', 'as', 'bv', 'co', 'company', 'corp', 'corporation', 'gmbh', 'inc', 'incorporated', 'kk', 'limited', 'llc', 'ltd', 'nv', 'plc', 'sa', 'spa', 'srl', 'sti']) THEN
      w := w[1:n - 1];
    ELSIF n > 2 AND w[n - 1] = 'a' AND w[n] = 's' THEN
      w := w[1:n - 2];
    ELSE
      EXIT;
    END IF;
  END LOOP;
  RETURN array_to_string(w, '');
END $$;
COMMENT ON FUNCTION meta.name_key(text, boolean) IS
  'Ana verinin tek ad anahtarı (ADR-0099); evren_core.master_key.name_key ile aynı sonuç';
GRANT EXECUTE ON FUNCTION meta.name_key(text, boolean) TO PUBLIC;

ALTER TABLE ref.sys_user_group
  ADD COLUMN name_key text GENERATED ALWAYS AS (meta.name_key(name, false)) STORED,
  ADD COLUMN canonical meta.sysid;
ALTER TABLE ref.cmn_location
  ADD COLUMN name_key text GENERATED ALWAYS AS (meta.name_key(name, false)) STORED,
  ADD COLUMN canonical meta.sysid;
ALTER TABLE ref.cmn_department
  ADD COLUMN name_key text GENERATED ALWAYS AS (meta.name_key(name, false)) STORED,
  ADD COLUMN canonical meta.sysid;
ALTER TABLE ref.cmn_cost_center
  ADD COLUMN name_key text GENERATED ALWAYS AS (meta.name_key(name, false)) STORED,
  ADD COLUMN canonical meta.sysid;
ALTER TABLE ref.core_company
  ADD COLUMN name_key text GENERATED ALWAYS AS (meta.name_key(name, true)) STORED,
  ADD COLUMN canonical meta.sysid;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['sys_user_group', 'cmn_location', 'cmn_department', 'cmn_cost_center', 'core_company'] LOOP
    EXECUTE format('CREATE INDEX %I ON ref.%I (name_key)', t || '_name_key', t);
    EXECUTE format('CREATE INDEX %I ON ref.%I (canonical) WHERE canonical IS NOT NULL', t || '_canonical', t);
    EXECUTE format('ALTER TABLE ref.%I ADD CONSTRAINT %I CHECK (canonical IS NULL OR canonical <> sys_id)',
                   t, t || '_canonical_not_self');
    EXECUTE format('COMMENT ON COLUMN ref.%I.canonical IS %L', t,
                   'Kaynaktaki mükerrer satırın eşlendiği kanonik satır (Evren eşlemesi, ADR-0099); CI''lar ona çözülür');
  END LOOP;
END $$;

-- Konum Evren'in kaydıdır: kanonik Evren satırları arasında ad anahtarı tekil. Kural değişmeden önce aynı anahtarla
-- girilmiş iki Evren konumu varsa dizin açılmaz (göç durmaz); uzlaştırıcı ve API yine yeni mükerreri engeller, iki
-- satırdan biri eşlendiğinde sonraki göç ya da elle CREATE ile dizin açılır.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM ref.cmn_location WHERE source = 'evren' AND canonical IS NULL
              GROUP BY name_key HAVING count(*) > 1) THEN
    RAISE WARNING 'Aynı ad anahtarıyla birden çok Evren konumu var; tekillik dizini açılmadı. Referans verileri → '
                  'Konumlar → Olası mükerrerler''den birini eşleyin.';
  ELSE
    CREATE UNIQUE INDEX cmn_location_evren_name_key ON ref.cmn_location (name_key)
      WHERE source = 'evren' AND canonical IS NULL;
  END IF;
END $$;

-- Eşleme isteği: alias (values.canonical) ve unalias; her tabloda izinli (Evren'in kendi verisi), dört gözden geçer
ALTER TABLE ingest.reference_edit DROP CONSTRAINT reference_edit_action_check;
ALTER TABLE ingest.reference_edit ADD CONSTRAINT reference_edit_action_check
  CHECK (action IN ('create', 'update', 'deactivate', 'activate', 'alias', 'unalias'));
ALTER TABLE ingest.reference_edit ADD CONSTRAINT reference_edit_alias_target
  CHECK (action <> 'alias' OR (values ? 'canonical' AND values ->> 'canonical' ~ '^[0-9a-f]{32}$'));
ALTER TABLE ingest.reference_edit DROP CONSTRAINT reference_edit_master_data;
ALTER TABLE ingest.reference_edit ADD CONSTRAINT reference_edit_master_data
  CHECK (table_name = 'cmn_location' OR action IN ('deactivate', 'activate', 'alias', 'unalias')) NOT VALID;

-- En az yetki: kanonik eşlemeyi yalnız uzlaştırıcı yazar (alım ve elle giriş bu sütuna dokunmaz)
GRANT UPDATE (canonical) ON ref.sys_user_group, ref.cmn_location, ref.cmn_department, ref.cmn_cost_center,
  ref.core_company TO evren_app_reconciler;

COMMIT;
