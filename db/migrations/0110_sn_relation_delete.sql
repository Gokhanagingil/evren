-- 0110 — Evren'de kalkan ilişkinin ServiceNow replikasında silinmesi (C2.5)
--
-- * IRE ilişki silmez. Etkin modda ve yalnız açıkça açılırsa (replica_setting.delete_relations; öntanımlı kapalı)
--   sn-sync, Evren'de kalkan ilişkiyi ServiceNow'da Table API ile siler: yalnız Evren'in entegrasyon kullanıcısının
--   oluşturduğu ilişki (sys_created_by), uçları replikada eşli ve Evren'de aynı ilişki yeniden yoksa. Bekleyen silme
--   tur sınırını (max_changes) aşarsa hiçbiri silinmez (toplu değişiklik freni).
-- * sn_rel_map durumları: deleted (ServiceNow'da silindi ya da zaten yok), kept (silinmedi: başkasının oluşturduğu,
--   uç eşi bilinmiyor ya da Evren'de yeniden var; işletim prosedürüyle).
BEGIN;

ALTER TABLE sync.replica_setting ADD COLUMN IF NOT EXISTS delete_relations boolean NOT NULL DEFAULT false;
GRANT UPDATE (delete_relations) ON sync.replica_setting TO evren_app_api;

ALTER TABLE sync.sn_rel_map DROP CONSTRAINT IF EXISTS sn_rel_map_state_check;
ALTER TABLE sync.sn_rel_map ADD CONSTRAINT sn_rel_map_state_check
  CHECK (state IN ('in_sync', 'error', 'removed', 'deleted', 'kept'));
ALTER TABLE sync.sn_rel_map ADD COLUMN IF NOT EXISTS deleted_at timestamptz;

COMMIT;
