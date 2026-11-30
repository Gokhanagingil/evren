-- 0049 — Bağımlı kaydın ana kayda göre aranması (S1.3, F1-23, ADR-0050)
--
-- Ana kayıt (ör. keşif kaynağının Host düğümü) başka bir CI'a ayrılınca, onu ana kaydı olarak bildiren bağımlı kayıtlar
-- (çalışan yazılım, dosya sistemi) bulunup yeni ana CI'a taşınır. Kaynak kayıtları milyonlara çıkabildiği için arama
-- ana kaydın kaynak anahtarı üzerinde kısmi ifade dizini kullanır (yalnızca bağımlı kayıtlar dizinde).
BEGIN;

CREATE INDEX IF NOT EXISTS source_record_parent_key ON ingest.source_record ((parent->>'source_key'))
  WHERE parent IS NOT NULL;

COMMIT;
