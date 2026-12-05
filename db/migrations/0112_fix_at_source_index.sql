-- 0112 — "Kaynakta düzeltilecek" kararının dizini (Q1)
--
-- Veri akışı ekranı (R1.5, ADR-0110) analistin "kaynakta düzeltilecek" dediği ve henüz CI'a bağlanmamış kaydı
-- "alınmadı" sayar. Karar kapanmış satırdadır (status rejected); açık satır dizini (match_candidate_open) onu kapsamaz.
-- Kaynak başına sayımda kayıt başına tablo taraması olmasın diye yalnız bu kararlara küçük kısmi dizin.
BEGIN;

CREATE INDEX IF NOT EXISTS match_candidate_fix_at_source
  ON ingest.match_candidate (data_source, source_key) WHERE decision = 'fix_at_source';

COMMIT;
