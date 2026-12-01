-- 0074: süreç kaydı kapalı durumla açılırken kapanış notu (E1.1 düzeltmesi, ADR-0077)
--
-- 0073'te API'nin itsm.task INSERT sütun yetkisinde close_notes yoktu (UPDATE'te vardı). Kapalı durumla ve kapanış
-- notuyla açılan kayıt "permission denied for table task" ile düşüyordu; önizleme sahnesinde bulundu. Yetki yalnız bu
-- sütun için eklenir; başka sütun açılmaz.
GRANT INSERT (close_notes) ON itsm.task TO evren_app_api;
