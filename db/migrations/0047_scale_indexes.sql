-- 0047 — Ölçek dizinleri (S1.1 yük testi, F1-20, ADR-0048)
--
-- 40.000 sunucu + 100.000 ağ cihazı sentetik yük testinde bulunan iki tam tablo taraması:
--
-- 1. Kapsam politikası kuralının kimlik ipucu (P1.2) "aynı kısa ada sahip başka CI" arar: ad noktaya kadar, küçük
--    harfle (`lower(split_part(name, '.', 1))`). Bu ifadenin dizini yoktu; her bulgu adayı için tablo baştan sona
--    taranıyordu (CI başına ~100 ms; 28.000 sunucuda kural 611 sn). İfade dizini sorgudaki ifadenin aynısıdır; IP koşulu
--    var olan `cmdb_ci_ip` dizinini kullanır (ikisi BitmapOr).
-- 2. CI listesi ada göre sayfalanır: `ORDER BY lower(coalesce(name, '')), sys_id` ve imleç aynı ikiliyle. Var olan
--    `cmdb_ci_name_lower` dizini `lower(name)` üzerindedir, sıralamaya yaramaz; her sayfa bütün CI'ları sıralıyordu
--    (140.000 CI'da ilk sayfa p50 134 ms).
BEGIN;

CREATE INDEX IF NOT EXISTS cmdb_ci_short_name ON cmdb.cmdb_ci (lower(split_part(name, '.', 1)));
CREATE INDEX IF NOT EXISTS cmdb_ci_list_order ON cmdb.cmdb_ci (lower(coalesce(name, '')), sys_id);

COMMIT;
