-- 0102 Müşteri yalıtımının çevresi (T1.5, ADR-0102)
--
-- * Bir rol hem makine hem müşteri rolü olamaz. Makine rolü olay aboneliğine ve entegrasyona bağlanır; müşteri rolünün
--   okuma koşulu kişiye göredir ($user.company) ve kişisiz bir abonelikte anlamsızdır.
-- * Bildirimin ilgili olduğu CI (notify.notification.ci): müşteri personeli yalnız kendisine gönderilen ve okuyabildiği
--   bir CI'la ilgili bildirimi görür (grup ve rol yayınları Entra grupları kurumlar arası paylaşılabildiği için
--   gösterilmez). Görev çalışanı, şirketi müşteri olan kişiye başka müşterinin (ya da sağlayıcının) CI'ı hakkında
--   bildirim üretmez.
BEGIN;

ALTER TABLE iam.role DROP CONSTRAINT IF EXISTS role_machine_or_customer;
ALTER TABLE iam.role ADD CONSTRAINT role_machine_or_customer CHECK (NOT (machine AND customer));

ALTER TABLE notify.notification ADD COLUMN IF NOT EXISTS ci meta.sysid REFERENCES cmdb.cmdb_ci (sys_id);
COMMENT ON COLUMN notify.notification.ci IS
  'Bildirimin ilgili olduğu CI (varsa): müşteri personeline yalnız okuyabildiği CI''ın bildirimi gösterilir (T1.5)';
CREATE INDEX IF NOT EXISTS notification_ci ON notify.notification (ci) WHERE ci IS NOT NULL;
GRANT INSERT (ci) ON notify.notification TO evren_app_governance;

COMMIT;
