-- 0108 — Bildirim boşlukları (C2.2)
--
-- * Eşleştirme kuyruğunda atama bildirimi: görev çalışanı atanan kişiye ya da gruba "size N eşleştirme kaydı atanmış"
--   bildirimi üretir (atanan başına tek bildirim; toplu atamada kayıt başına değil). Bunun için kuyruktan yalnız
--   atama sütunlarını okur; kaynak kaydının içeriğini (öznitelikler, adaylar) göremez.
-- * Emekliye ayırma adayı CI'ın destek grubuna da bilgi gider (sahibe gidenin yanında); yeni yetki gerekmez.
BEGIN;
GRANT SELECT (sys_id, status, assigned_user, assigned_group, assigned_at) ON ingest.match_candidate TO evren_app_governance;
COMMIT;
