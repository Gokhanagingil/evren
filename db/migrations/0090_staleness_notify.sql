-- 0090 — Emekliye ayırma adayı bildirimi (C1.9b)
--
-- Görev çalışanı eskime önerisinin aşamasını ve aday olduğu anı okur: son bir günde aday olan varsa Veri sorumlusu
-- rolüne günlük özet, adayın etkin sahibine bir kez bilgi bildirimi üretir. Öneriyi değiştiremez; kararı Veri
-- sorumlusu Eskime sayfasında verir (ADR-0028). Gözlemler (observations) okunmaz.
BEGIN;
GRANT SELECT (sys_id, stage, last_seen, updated_at) ON insight.staleness_case TO evren_app_governance;
COMMIT;
