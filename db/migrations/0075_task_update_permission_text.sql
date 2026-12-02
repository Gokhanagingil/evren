-- 0075: Süreç uzmanı rolünün ve yazma izninin açıklaması (E1.2, ADR-0078)
--
-- E1.2 ile Süreç uzmanı kaydı günceller ve durumunu değiştirir (izinli geçişler, okunan sürümle). Yetki değişmez
-- (UPDATE sütun yetkisi 0073'te verildi); yalnız Kullanıcılar ve Roller ekranında görünen açıklamalar düzeltilir.
UPDATE iam.role
   SET description = 'Olay, problem, değişiklik ve talep kayıtlarını açar, okur, günceller, durumunu değiştirir; iş notu ve yorum ekler (ESM süreç kayıtları)'
 WHERE name = 'evren_itsm_agent';
UPDATE iam.permission
   SET description = 'Süreç kaydı açar, günceller ve durumunu değiştirir (izinli geçişlerle); iş notu ve yorum ekler'
 WHERE role = 'evren_itsm_agent' AND resource = 'task' AND operation = 'write';
