-- 0107 — Uygulamalar arası veri paylaşımı: share_v1 (P2, ADR-0108)
--
-- Evren, GRC ve ITSM (ve sonraki uygulamalar) PostgreSQL Foreign Data Wrappers (postgres_fdw) ile bağlanır. Evren'in
-- tarafı yalnız üreticidir: tüketici uygulama Evren'in CI bilgisini salt okunur görür (ör. ITSM'de olay kaydında CI
-- seçimi, GRC'de destek sonu riskinde sunucu seçimi) ve seçtiği CI'ın sys_id'sini kendi kaydına yazar.
--
-- * share_v1: sürümlü paylaşım sözleşmesi. Yalnız görünümler; temel tablolar asla açılmaz. Görünümler tablolara
--   şemanın sahibiyle erişir, tüketici rolünün başka hiçbir şemada yetkisi yoktur. Sütun tipleri yalnız PostgreSQL'in
--   yerleşik tipleridir (tüketici veritabanında Evren'in meta.sysid alanı yoktur; IMPORT FOREIGN SCHEMA kırılmasın).
--   Sözleşme v1'de sütun kaldırılmaz, adı ve tipi değişmez; eklenen sütun belgeye ve sözleşme testine girer.
-- * Satır süzgeci tüketici rolüne göredir (meta.share_consumer: sınıf, sağlayıcı/müşteri, emekli). Kullanıcı kimliği
--   FDW'den geçmez; son kullanıcıya göre süzme tüketici uygulamanın işidir (Evren her CI'da customer sütununu verir).
--   Görünümler security_barrier: tüketicinin koşulları süzgeçten önce çalışıp gizli satır sızdıramaz.
-- * Kısıtlı veri (Defender maruziyet ve zafiyet) ve kişisel iletişim bilgisi (e-posta, telefon) yoktur.
-- * Destek sonu ve işletim sistemi adı kurum politikasına bağlıdır (panelden değişir): görev çalışanı saatte bir ve
--   politika değişince gov.ci_support'a yazar; share_v1.ci_support okur.
-- * Tüketici rolleri tools/share_consumers.py ile istenen durum dosyasından açılır (sahip rolüyle); bu göç yalnız
--   NOLOGIN okuyucu grubunu açar. Kayıt değişikliği denetim izine düşer.
BEGIN;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'evren_share_reader') THEN
    CREATE ROLE evren_share_reader NOLOGIN NOINHERIT NOCREATEDB NOCREATEROLE NOREPLICATION;
  ELSE
    ALTER ROLE evren_share_reader NOLOGIN NOINHERIT NOCREATEDB NOCREATEROLE NOREPLICATION;
  END IF;
END $$;
COMMENT ON ROLE evren_share_reader IS
  'Veri paylaşımı okuyucusu (ADR-0108): yalnız share_v1 görünümleri; tüketici giriş rolleri bu gruba üyedir';

-- -----------------------------------------------------------------------------------------------------------------
-- Tüketici kaydı (istenen durumdan; yalnız sahip rolü yazar)
-- -----------------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS meta.share_consumer (
  role_name         text PRIMARY KEY CHECK (role_name ~ '^evren_share_[a-z][a-z0-9_]{1,30}$'),
  name              text NOT NULL UNIQUE CHECK (name ~ '^[a-z][a-z0-9_]{1,30}$'),
  description       text NOT NULL CHECK (length(description) BETWEEN 3 AND 300),
  classes           text[] CHECK (classes IS NULL OR cardinality(classes) BETWEEN 1 AND 50),
  include_provider  boolean NOT NULL DEFAULT true,
  customers         text[] CHECK (customers IS NULL OR cardinality(customers) <= 500),
  include_retired   boolean NOT NULL DEFAULT true,
  connection_limit  integer NOT NULL DEFAULT 10 CHECK (connection_limit BETWEEN 1 AND 200),
  enabled           boolean NOT NULL DEFAULT true,
  updated_at        timestamptz NOT NULL DEFAULT now(),
  updated_by        text NOT NULL CHECK (length(updated_by) BETWEEN 1 AND 200)
);
COMMENT ON TABLE meta.share_consumer IS
  'share_v1 tüketicileri (ADR-0108): giriş rolü, satır kapsamı (kök sınıflar, sağlayıcı, müşteriler, emekli); '
  'NULL sınıf = hepsi, NULL müşteri = bütün müşteriler, boş dizi = hiçbiri';

CREATE OR REPLACE FUNCTION meta.tg_audit_share_consumer() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO audit.security_event (principal, action, resource, decision, detail)
  VALUES (COALESCE(current_setting('evren.actor', true), session_user),
          'share_consumer_' || lower(TG_OP),
          'share_consumer:' || COALESCE(NEW.name, OLD.name),
          'allow',
          jsonb_build_object('role', COALESCE(NEW.role_name, OLD.role_name),
                             'enabled', NEW.enabled, 'classes', NEW.classes,
                             'include_provider', NEW.include_provider, 'customers', NEW.customers,
                             'include_retired', NEW.include_retired, 'connection_limit', NEW.connection_limit));
  RETURN COALESCE(NEW, OLD);
END $$;
DROP TRIGGER IF EXISTS share_consumer_audit ON meta.share_consumer;
CREATE TRIGGER share_consumer_audit AFTER INSERT OR UPDATE OR DELETE ON meta.share_consumer
  FOR EACH ROW EXECUTE FUNCTION meta.tg_audit_share_consumer();

-- -----------------------------------------------------------------------------------------------------------------
-- Politikaya bağlı türetilmiş değerler (görev çalışanı yazar)
-- -----------------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gov.ci_support (
  sys_id             meta.sysid PRIMARY KEY,
  os_id              text CHECK (length(os_id) <= 100),
  os_name            text CHECK (length(os_name) <= 200),
  os_family          text CHECK (length(os_family) <= 100),
  os_end_of_support  date,
  end_of_support     date,
  support_status     text CHECK (support_status IN ('supported', 'extended', 'ending', 'ended')),
  computed_at        timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE gov.ci_support IS
  'CI başına işletim sistemi katalog adı ve destek sonu (ADR-0108): kurum politikasından (normalleştirme ve yaşam sonu '
  'kataloğu) görev çalışanının hesabı; share_v1.ci_support okur';
CREATE TABLE IF NOT EXISTS gov.ci_support_run (
  id           integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  computed_at  timestamptz,
  items        integer NOT NULL DEFAULT 0,
  warn_months  integer
);
INSERT INTO gov.ci_support_run (id) VALUES (1) ON CONFLICT DO NOTHING;

-- -----------------------------------------------------------------------------------------------------------------
-- Kapsam: bağlanan tüketicinin görebildiği CI'lar (iç görünüm; tüketiciye açılmaz)
-- -----------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE VIEW meta.share_ci_scope WITH (security_barrier = true) AS
SELECT c.sys_id,
       NOT (coalesce(c.life_cycle_stage, '') <> 'End of Life' AND coalesce(c.install_status, 0) <> 7) AS retired,
       CASE WHEN coalesce(k.customer, cc.customer) THEN coalesce(cc.canonical, cc.sys_id) END AS customer,
       s.include_retired
  FROM meta.share_consumer s
  JOIN cmdb.cmdb_ci c
    ON s.classes IS NULL
    OR c.sys_class_name IN (SELECT cl.descendant FROM meta.class_closure cl WHERE cl.ancestor = ANY (s.classes))
  LEFT JOIN ref.core_company cc ON cc.sys_id = c.company
  LEFT JOIN ref.core_company k ON k.sys_id = cc.canonical
 WHERE s.role_name = current_user
   AND s.enabled
   AND CASE WHEN coalesce(k.customer, cc.customer)
            THEN s.customers IS NULL OR coalesce(cc.canonical, cc.sys_id)::text = ANY (s.customers)
            ELSE s.include_provider END;
COMMENT ON VIEW meta.share_ci_scope IS
  'share_v1 satır süzgeci (ADR-0108): bağlanan rolün (current_user) kapsamındaki CI''lar; emeklilik tek tanımla '
  '(governance.not_retired_sql), müşteri ref.customer_of ile aynı anlam (testli)';

-- -----------------------------------------------------------------------------------------------------------------
-- Paylaşım sözleşmesi v1
-- -----------------------------------------------------------------------------------------------------------------
CREATE SCHEMA IF NOT EXISTS share_v1;
COMMENT ON SCHEMA share_v1 IS
  'Evren CMDB paylaşım sözleşmesi v1 (ADR-0108; docs/19): salt okunur görünümler, tüketici rolüne göre süzülür';
REVOKE ALL ON SCHEMA share_v1 FROM PUBLIC;

CREATE OR REPLACE VIEW share_v1.ci WITH (security_barrier = true) AS
SELECT c.sys_id::text                                        AS sys_id,
       c.name,
       c.sys_class_name,
       coalesce(o.label_tr, o.label, c.sys_class_name)       AS class_label,
       c.short_description,
       c.operational_status,
       coalesce(os.label_tr, os.label)                       AS operational_status_label,
       c.install_status,
       coalesce(ist.label_tr, ist.label)                     AS install_status_label,
       c.life_cycle_stage,
       c.life_cycle_stage_status,
       sc.retired,
       c.duplicate_of::text                                  AS duplicate_of,
       c.company::text                                       AS company,
       co.name                                               AS company_name,
       sc.customer::text                                     AS customer,
       cu.name                                               AS customer_name,
       c.location::text                                      AS location,
       lo.name                                               AS location_name,
       c.department::text                                    AS department,
       de.name                                               AS department_name,
       c.owned_by::text                                      AS owned_by,
       ob.name                                               AS owned_by_name,
       ob.entra_oid                                          AS owned_by_entra_id,
       c.managed_by::text                                    AS managed_by,
       mb.name                                               AS managed_by_name,
       mb.entra_oid                                          AS managed_by_entra_id,
       c.support_group::text                                 AS support_group,
       sg.name                                               AS support_group_name,
       sg.entra_group_id                                     AS support_group_entra_id,
       c.assignment_group::text                              AS assignment_group,
       ag.name                                               AS assignment_group_name,
       ag.entra_group_id                                     AS assignment_group_entra_id,
       c.manufacturer::text                                  AS manufacturer,
       mf.name                                               AS manufacturer_name,
       c.ip_address,
       c.fqdn,
       c.dns_domain,
       c.serial_number,
       c.asset_tag,
       c.class_attributes ->> 'os'                           AS os,
       c.class_attributes ->> 'os_version'                   AS os_version,
       c.class_attributes ->> 'busines_criticality'          AS busines_criticality,
       c.class_attributes ->> 'business_criticality'         AS business_criticality,
       c.used_for,
       c.category,
       c.subcategory,
       c.first_discovered,
       c.last_discovered,
       c.sys_created_on,
       c.sys_updated_on
  FROM meta.share_ci_scope sc
  JOIN cmdb.cmdb_ci c ON c.sys_id = sc.sys_id
  LEFT JOIN meta.sys_db_object o ON o.name = c.sys_class_name
  LEFT JOIN meta.sys_choice os ON os.name = 'cmdb_ci' AND os.element = 'operational_status'
                              AND os.value = c.operational_status::text AND os.dependent_value IS NULL
  LEFT JOIN meta.sys_choice ist ON ist.name = 'cmdb_ci' AND ist.element = 'install_status'
                               AND ist.value = c.install_status::text AND ist.dependent_value IS NULL
  LEFT JOIN ref.core_company co ON co.sys_id = c.company
  LEFT JOIN ref.core_company cu ON cu.sys_id = sc.customer
  LEFT JOIN ref.cmn_location lo ON lo.sys_id = c.location
  LEFT JOIN ref.cmn_department de ON de.sys_id = c.department
  LEFT JOIN ref.sys_user ob ON ob.sys_id = c.owned_by
  LEFT JOIN ref.sys_user mb ON mb.sys_id = c.managed_by
  LEFT JOIN ref.sys_user_group sg ON sg.sys_id = c.support_group
  LEFT JOIN ref.sys_user_group ag ON ag.sys_id = c.assignment_group
  LEFT JOIN ref.core_company mf ON mf.sys_id = c.manufacturer
 WHERE sc.include_retired OR NOT sc.retired;
COMMENT ON VIEW share_v1.ci IS 'CI''lar: kimlik, sınıf, durum, sahiplik, konum, şirket/müşteri, tanıtıcılar (CI seçici için)';

CREATE OR REPLACE VIEW share_v1.ci_support WITH (security_barrier = true) AS
SELECT s.sys_id::text      AS sys_id,
       c.class_attributes ->> 'os'         AS os,
       c.class_attributes ->> 'os_version' AS os_version,
       s.os_name,
       s.os_family,
       s.os_end_of_support,
       s.end_of_support,
       s.support_status,
       s.computed_at
  FROM gov.ci_support s
  JOIN meta.share_ci_scope sc ON sc.sys_id = s.sys_id
  JOIN cmdb.cmdb_ci c ON c.sys_id = s.sys_id
 WHERE sc.include_retired OR NOT sc.retired;
COMMENT ON VIEW share_v1.ci_support IS
  'İşletim sistemi (katalog adı) ve destek sonu (kurum yaşam sonu kataloğundan; saatte bir hesaplanır)';

CREATE OR REPLACE VIEW share_v1.ci_redirect WITH (security_barrier = true) AS
WITH RECURSIVE chain AS (
  SELECT c.sys_id AS from_sys_id, c.duplicate_of AS to_sys_id, 1 AS depth
    FROM cmdb.cmdb_ci c
   WHERE c.duplicate_of IS NOT NULL
  UNION ALL
  SELECT ch.from_sys_id, c.duplicate_of, ch.depth + 1
    FROM chain ch
    JOIN cmdb.cmdb_ci c ON c.sys_id = ch.to_sys_id
   WHERE c.duplicate_of IS NOT NULL AND ch.depth < 10
), ends AS (
  SELECT DISTINCT ON (from_sys_id) from_sys_id, to_sys_id, depth
    FROM chain
   ORDER BY from_sys_id, depth DESC
)
SELECT l.from_sys_id::text AS from_sys_id,
       l.to_sys_id::text   AS to_sys_id,
       l.depth::integer    AS hops
  FROM ends l
  JOIN meta.share_ci_scope f ON f.sys_id = l.from_sys_id
  JOIN meta.share_ci_scope t ON t.sys_id = l.to_sys_id;
COMMENT ON VIEW share_v1.ci_redirect IS
  'Mükerrer birleştirmede eski CI''ın geçerli karşılığı (zincir sona kadar izlenir): tüketicideki eski başvuru kopmasın. '
  'Eski CI emeklidir; emekli CI''ları görmeyen tüketiciye de görünür (sınıf ve müşteri kapsamı yeter)';

CREATE OR REPLACE VIEW share_v1.ci_relation WITH (security_barrier = true) AS
SELECT r.sys_id::text  AS sys_id,
       r.parent::text  AS parent,
       r.child::text   AS child,
       r.type::text    AS type,
       t.name          AS type_name,
       t.parent_descriptor,
       t.child_descriptor,
       r.sys_updated_on
  FROM cmdb.cmdb_rel_ci r
  JOIN cmdb.cmdb_rel_type t ON t.sys_id = r.type
  JOIN meta.share_ci_scope p ON p.sys_id = r.parent AND (p.include_retired OR NOT p.retired)
  JOIN meta.share_ci_scope ch ON ch.sys_id = r.child AND (ch.include_retired OR NOT ch.retired);
COMMENT ON VIEW share_v1.ci_relation IS 'CI ilişkileri (iki ucu da tüketicinin kapsamında olanlar)';

CREATE OR REPLACE VIEW share_v1.ci_class AS
SELECT o.name,
       o.label,
       o.label_tr,
       o.super_class,
       o.is_abstract
  FROM meta.sys_db_object o
 WHERE o.is_cmdb_class AND o.active;
COMMENT ON VIEW share_v1.ci_class IS 'CI sınıf ağacı (ServiceNow adlarıyla)';

CREATE OR REPLACE VIEW share_v1.choice AS
SELECT ch.name,
       ch.element,
       ch.value,
       ch.label,
       ch.label_tr,
       ch.sequence,
       ch.inactive,
       ch.dependent_value
  FROM meta.sys_choice ch
 WHERE ch.name IN (SELECT o.name FROM meta.sys_db_object o WHERE o.is_cmdb_class);
COMMENT ON VIEW share_v1.choice IS 'CI alanlarının seçim değerleri ve adları';

CREATE OR REPLACE VIEW share_v1.consumer AS
SELECT s.name,
       s.description,
       s.classes,
       s.include_provider,
       s.customers,
       s.include_retired,
       '1.0'::text           AS contract_version,
       r.computed_at         AS support_computed_at
  FROM meta.share_consumer s
  CROSS JOIN gov.ci_support_run r
 WHERE s.role_name = current_user AND s.enabled;
COMMENT ON VIEW share_v1.consumer IS 'Bağlanan tüketicinin kendi kapsamı, sözleşme sürümü ve destek sonu hesabının zamanı';

CREATE OR REPLACE VIEW share_v1.contract AS
SELECT c.relname::text                               AS view_name,
       obj_description(c.oid, 'pg_class')            AS view_description,
       a.attnum::integer                             AS position,
       a.attname::text                               AS column_name,
       format_type(a.atttypid, a.atttypmod)          AS data_type,
       col_description(c.oid, a.attnum)              AS description
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'share_v1'
  JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
 WHERE c.relkind = 'v';
COMMENT ON VIEW share_v1.contract IS 'Makinece okunabilir sözleşme: görünüm, sütun, tip ve açıklama';

-- Sütun açıklamaları (sözleşmenin parçası; sözleşme testi her sütunun açıklaması olduğunu denetler)
COMMENT ON COLUMN share_v1.ci.sys_id IS 'CI kimliği (ServiceNow sys_id; tüketici kaydına bu yazılır)';
COMMENT ON COLUMN share_v1.ci.name IS 'CI adı';
COMMENT ON COLUMN share_v1.ci.sys_class_name IS 'Sınıf (ServiceNow tablo adı, ör. cmdb_ci_linux_server)';
COMMENT ON COLUMN share_v1.ci.class_label IS 'Sınıfın Türkçe adı';
COMMENT ON COLUMN share_v1.ci.short_description IS 'Kısa açıklama';
COMMENT ON COLUMN share_v1.ci.operational_status IS 'Çalışma durumu (ServiceNow değeri; adı choice görünümünde)';
COMMENT ON COLUMN share_v1.ci.operational_status_label IS 'Çalışma durumunun adı';
COMMENT ON COLUMN share_v1.ci.install_status IS 'Kurulum durumu (7: emekli)';
COMMENT ON COLUMN share_v1.ci.install_status_label IS 'Kurulum durumunun adı';
COMMENT ON COLUMN share_v1.ci.life_cycle_stage IS 'Yaşam döngüsü evresi (CSDM)';
COMMENT ON COLUMN share_v1.ci.life_cycle_stage_status IS 'Yaşam döngüsü evresinin durumu (CSDM)';
COMMENT ON COLUMN share_v1.ci.retired IS 'Emekli mi (Evren''in tek tanımı: End of Life ya da kurulum durumu 7); yeni kayıtta seçtirmeyin';
COMMENT ON COLUMN share_v1.ci.duplicate_of IS 'Mükerrer olarak birleştirildiyse ana CI (güncel karşılık ci_redirect''te)';
COMMENT ON COLUMN share_v1.ci.company IS 'Şirket kimliği';
COMMENT ON COLUMN share_v1.ci.company_name IS 'Şirket adı';
COMMENT ON COLUMN share_v1.ci.customer IS 'CI''ın müşterisi (müşteri bayraklı şirketin kanonik kimliği; sağlayıcının kendi CI''ında boş)';
COMMENT ON COLUMN share_v1.ci.customer_name IS 'Müşterinin adı';
COMMENT ON COLUMN share_v1.ci.location IS 'Konum kimliği';
COMMENT ON COLUMN share_v1.ci.location_name IS 'Konum adı';
COMMENT ON COLUMN share_v1.ci.department IS 'Departman kimliği';
COMMENT ON COLUMN share_v1.ci.department_name IS 'Departman adı';
COMMENT ON COLUMN share_v1.ci.owned_by IS 'Sahip (kişi kimliği)';
COMMENT ON COLUMN share_v1.ci.owned_by_name IS 'Sahibin adı';
COMMENT ON COLUMN share_v1.ci.owned_by_entra_id IS 'Sahibin Entra nesne kimliği (tüketici kendi kişi kaydıyla eşler)';
COMMENT ON COLUMN share_v1.ci.managed_by IS 'Yöneten (kişi kimliği)';
COMMENT ON COLUMN share_v1.ci.managed_by_name IS 'Yönetenin adı';
COMMENT ON COLUMN share_v1.ci.managed_by_entra_id IS 'Yönetenin Entra nesne kimliği';
COMMENT ON COLUMN share_v1.ci.support_group IS 'Destek grubu kimliği';
COMMENT ON COLUMN share_v1.ci.support_group_name IS 'Destek grubunun adı';
COMMENT ON COLUMN share_v1.ci.support_group_entra_id IS 'Destek grubunun Entra grup kimliği';
COMMENT ON COLUMN share_v1.ci.assignment_group IS 'Atama grubu kimliği';
COMMENT ON COLUMN share_v1.ci.assignment_group_name IS 'Atama grubunun adı';
COMMENT ON COLUMN share_v1.ci.assignment_group_entra_id IS 'Atama grubunun Entra grup kimliği';
COMMENT ON COLUMN share_v1.ci.manufacturer IS 'Üretici (şirket kimliği)';
COMMENT ON COLUMN share_v1.ci.manufacturer_name IS 'Üreticinin adı';
COMMENT ON COLUMN share_v1.ci.ip_address IS 'Birincil IP adresi';
COMMENT ON COLUMN share_v1.ci.fqdn IS 'Tam alan adı';
COMMENT ON COLUMN share_v1.ci.dns_domain IS 'DNS alan adı';
COMMENT ON COLUMN share_v1.ci.serial_number IS 'Seri numarası';
COMMENT ON COLUMN share_v1.ci.asset_tag IS 'Demirbaş etiketi';
COMMENT ON COLUMN share_v1.ci.os IS 'İşletim sistemi (kaynaktaki yazım; katalog adı ci_support''ta)';
COMMENT ON COLUMN share_v1.ci.os_version IS 'İşletim sistemi sürümü (kaynaktaki yazım)';
COMMENT ON COLUMN share_v1.ci.busines_criticality IS 'İş kritikliği (hizmet sınıfları; ServiceNow yazımı korunur)';
COMMENT ON COLUMN share_v1.ci.business_criticality IS 'İş kritikliği (iş uygulaması)';
COMMENT ON COLUMN share_v1.ci.used_for IS 'Kullanım amacı (Production, Development…)';
COMMENT ON COLUMN share_v1.ci.category IS 'Kategori';
COMMENT ON COLUMN share_v1.ci.subcategory IS 'Alt kategori';
COMMENT ON COLUMN share_v1.ci.first_discovered IS 'İlk keşif zamanı';
COMMENT ON COLUMN share_v1.ci.last_discovered IS 'Son keşif zamanı (bir kaynağın en son gördüğü an)';
COMMENT ON COLUMN share_v1.ci.sys_created_on IS 'Evren''de oluşturulma zamanı';
COMMENT ON COLUMN share_v1.ci.sys_updated_on IS 'Son güncelleme zamanı (artımlı okuma için)';

COMMENT ON COLUMN share_v1.ci_support.sys_id IS 'CI kimliği';
COMMENT ON COLUMN share_v1.ci_support.os IS 'İşletim sistemi (kaynaktaki yazım)';
COMMENT ON COLUMN share_v1.ci_support.os_version IS 'İşletim sistemi sürümü (kaynaktaki yazım)';
COMMENT ON COLUMN share_v1.ci_support.os_name IS 'İşletim sisteminin katalog adı (ör. Windows Server 2019)';
COMMENT ON COLUMN share_v1.ci_support.os_family IS 'İşletim sistemi ailesi';
COMMENT ON COLUMN share_v1.ci_support.os_end_of_support IS 'İşletim sisteminin destek sonu (kurum yaşam sonu kataloğu)';
COMMENT ON COLUMN share_v1.ci_support.end_of_support IS 'Yazılım ya da donanım modelinin destek sonu';
COMMENT ON COLUMN share_v1.ci_support.support_status IS 'supported, extended (yalnız güvenlik desteği), ending (uyarı süresi içinde) ya da ended; ürün tanınmadıysa boş';
COMMENT ON COLUMN share_v1.ci_support.computed_at IS 'Hesaplandığı an (saatte bir ve politika değişince)';

COMMENT ON COLUMN share_v1.ci_redirect.from_sys_id IS 'Mükerrer olarak birleştirilen (emekli) CI';
COMMENT ON COLUMN share_v1.ci_redirect.to_sys_id IS 'Geçerli ana CI (zincir sonuna kadar)';
COMMENT ON COLUMN share_v1.ci_redirect.hops IS 'Zincir uzunluğu';

COMMENT ON COLUMN share_v1.ci_relation.sys_id IS 'İlişki kimliği';
COMMENT ON COLUMN share_v1.ci_relation.parent IS 'Üst CI';
COMMENT ON COLUMN share_v1.ci_relation.child IS 'Alt CI';
COMMENT ON COLUMN share_v1.ci_relation.type IS 'İlişki tipi kimliği';
COMMENT ON COLUMN share_v1.ci_relation.type_name IS 'İlişki tipi (ör. Depends on::Used by)';
COMMENT ON COLUMN share_v1.ci_relation.parent_descriptor IS 'Üstten bakış adı';
COMMENT ON COLUMN share_v1.ci_relation.child_descriptor IS 'Alttan bakış adı';
COMMENT ON COLUMN share_v1.ci_relation.sys_updated_on IS 'Son güncelleme zamanı';

COMMENT ON COLUMN share_v1.ci_class.name IS 'Sınıf (ServiceNow tablo adı)';
COMMENT ON COLUMN share_v1.ci_class.label IS 'İngilizce ad';
COMMENT ON COLUMN share_v1.ci_class.label_tr IS 'Türkçe ad';
COMMENT ON COLUMN share_v1.ci_class.super_class IS 'Üst sınıf';
COMMENT ON COLUMN share_v1.ci_class.is_abstract IS 'Soyut mu (doğrudan CI''ı olmaz)';

COMMENT ON COLUMN share_v1.choice.name IS 'Tablo (sınıf)';
COMMENT ON COLUMN share_v1.choice.element IS 'Alan';
COMMENT ON COLUMN share_v1.choice.value IS 'Değer';
COMMENT ON COLUMN share_v1.choice.label IS 'İngilizce ad';
COMMENT ON COLUMN share_v1.choice.label_tr IS 'Türkçe ad';
COMMENT ON COLUMN share_v1.choice.sequence IS 'Sıra';
COMMENT ON COLUMN share_v1.choice.inactive IS 'Kullanımdan kalktı mı';
COMMENT ON COLUMN share_v1.choice.dependent_value IS 'Bağlı olduğu üst değer (alt kategori gibi)';

COMMENT ON COLUMN share_v1.consumer.name IS 'Tüketicinin adı';
COMMENT ON COLUMN share_v1.consumer.description IS 'Tüketicinin açıklaması';
COMMENT ON COLUMN share_v1.consumer.classes IS 'Görebildiği kök sınıflar (boşsa hepsi)';
COMMENT ON COLUMN share_v1.consumer.include_provider IS 'Sağlayıcının kendi (müşterisiz) CI''larını görür mü';
COMMENT ON COLUMN share_v1.consumer.customers IS 'Görebildiği müşteriler (boşsa bütün müşteriler)';
COMMENT ON COLUMN share_v1.consumer.include_retired IS 'Emekli CI''ları görür mü';
COMMENT ON COLUMN share_v1.consumer.contract_version IS 'Sözleşme sürümü';
COMMENT ON COLUMN share_v1.consumer.support_computed_at IS 'Destek sonu hesabının son zamanı';

COMMENT ON COLUMN share_v1.contract.view_name IS 'Görünüm';
COMMENT ON COLUMN share_v1.contract.view_description IS 'Görünümün açıklaması';
COMMENT ON COLUMN share_v1.contract.position IS 'Sütun sırası';
COMMENT ON COLUMN share_v1.contract.column_name IS 'Sütun';
COMMENT ON COLUMN share_v1.contract.data_type IS 'PostgreSQL tipi';
COMMENT ON COLUMN share_v1.contract.description IS 'Sütunun açıklaması';

-- -----------------------------------------------------------------------------------------------------------------
-- Yetkiler
-- -----------------------------------------------------------------------------------------------------------------
GRANT USAGE ON SCHEMA share_v1 TO evren_share_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA share_v1 TO evren_share_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA share_v1 GRANT SELECT ON TABLES TO evren_share_reader;
REVOKE ALL ON meta.share_consumer, meta.share_ci_scope, gov.ci_support, gov.ci_support_run FROM PUBLIC;
GRANT SELECT ON meta.share_consumer TO evren_app_api, evren_auditor_ro;
GRANT SELECT ON gov.ci_support_run TO evren_app_api, evren_auditor_ro;
GRANT SELECT, INSERT, DELETE ON gov.ci_support TO evren_app_governance;
GRANT SELECT, UPDATE ON gov.ci_support_run TO evren_app_governance;
GRANT SELECT ON gov.ci_support TO evren_auditor_ro;

COMMIT;
