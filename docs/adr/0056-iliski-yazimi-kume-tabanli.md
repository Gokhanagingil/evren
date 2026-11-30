# ADR-0056: Çalışma kapanışında ilişki yazımı küme tabanlı

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.8; plan F1-33)

## Bağlam

Kaynak çalışması kapanırken uzlaştırıcı, çalışmadaki kayıtların bildirdiği ilişkileri `cmdb_rel_ci`'a yazar. Her ilişkinin bildireni `cmdb_rel_ci_source`'a, yeni açılan ilişki de iki ucun değişim geçmişine ve olay akışına yazılır (ADR-0031). Bu iş ilişki başına yapılıyordu: hedef bağını aramak, ilişkiyi eklemek, bildireni eklemek ve yeni ilişkide iki değişim kaydı ile iki olay. Bir ilişki 3–7 sorgu demekti.

S1.3 ölçümü bunu darboğaz olarak buldu (ADR-0050):

- 10.000 sunucu × 8 bağımlı kayıtta kapanış dakikaya yaklaşıyordu.
- 40.000 sunucu × 10 yazılımda dakikalar sürer.
- Kapanış tek işlemdir; uzun sürerse aynı kaynağın sonraki çalışması ve görev çalışanının olay tetikli kuralları bekler (ADR-0046).

## Karar

1. **Hedefler tek sorguda çözülür.** Kaynak kaydı, ilişki listesi (`jsonb_array_elements`), hedefin etkin bağı ve ilişki tipi birlikte birleştirilir.
   - Bilinmeyen tip, bağlanmamış hedef ve kendine ilişki birleştirmede düşer. Bu, ilişki başına yazımdaki atlamanın aynısıdır.
   - İlişki kuralı denetimi ilişki başına yazımda da yoktu: kuralsız ilişki atılmaz, kalite bulgusu olur (ADR-0037).
2. **İlişkiler ve bildirenler dizi parametreli toplu eklemeyle yazılır** (`unnest`). Python yalnızca tekilleştirir:
   - ilişki başına ilk ve son görülme;
   - kayıt başına tek bildiren (aynı ilişkiyi iki kez listeleyen kayıt tek satır üretir; aynı komutta iki kez güncelleme hatası olmaz).
3. **Değişmeyen satır yazılmaz.**
   - İlişkinin son görülmesi yalnızca ilerlediğinde güncellenir (`ON CONFLICT … WHERE`).
   - Bildiren satırı yalnızca çalışma veya zaman değiştiğinde güncellenir. "Bildirilmeyen ilişki kalkar" kuralı her çalışmada bildireni işaretlemeyi gerektirdiği için bu güncelleme kalır (ADR-0031).
4. **Değişim kaydı ve olay toplu yazılır, içerik aynıdır.** Yeni veya biten her ilişki için iki ucun geçmişine birer `relation` kaydı ve birer `cmdb.ci.changed.v1` olayı yazılır. Uçların sınıfı tek sorguda okunur; iki toplu ekleme yapılır.
5. **Yıkıcı işlemin koşulu değişmez.** Bildirilmeyen ilişki yalnızca tam çalışmada ve devre kesici OK iken kalkar (kural 4). Başka kaynağın veya elle girişin bildirdiği ilişki kalır.

## Sonuçlar

- Aynı ortamda ve aynı veride (10.000 sunucu × 8 bağımlı kayıt, 40.000 "Runs on" ilişkisi, 4 çalışan) ölçüldü:

  | Aşama | Önce | Sonra |
  | --- | --- | --- |
  | İlk gün kapanışı | 68,7 sn | 10,5 sn |
  | Tekrar (keşif, %5 değişti) | 21,3 sn | 4,3 sn |

- Sonuç birebir aynıdır:
  - 40.000 ilişki, 40.000 bildiren, 80.000 `relation` değişim kaydı ve 80.000 olay;
  - toplam değişim kaydı sayısı iki koşuda eşit (439.500);
  - bütünlük denetimi aynı (80.000 bağımlı CI, mükerrer yok, bekleyen yok).
- Mevcut ilişki yaşam döngüsü testleri değişmeden yeşil. Yeni testler: aynı ilişkiyi iki kez listeleyen kayıt, ters yön, bilinmeyen tip, bağlanmamış hedef, kendine ilişki, değişmeyen tekrarda ilişki satırının yeniden yazılmaması, çok ilişkili kayıtta uç başına tek olay.
- Sınırlar:
  - Kapanış hâlâ tek işlemdir. Çok büyük bir kaynakta (ör. 400.000 ilişki) dizi parametreleri belleğe sığar ama işlem süresi doğrusal büyür; gerekirse kaynak anahtarı aralıklarıyla parçalara bölünür.
  - Ölçüm sentetik veriyle ve tek makinede yapıldı; canlı kabul değildir (U10).
