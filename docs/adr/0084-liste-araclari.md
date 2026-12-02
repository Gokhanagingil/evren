# ADR-0084: Liste araçları — koşul kurucu, sütunlar, kayıtlı görünümler, dışa aktarma

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.3; plan F1-34)

## Bağlam

Proje sahibi CI listesinde sütun eklemek ve çıkarmak ve etkin süzgeç kurmak istedi. Örneği: "kullanım amacı üretim
olmayan, 10.20 IP bloğunda olmayan Linux sunucular". Bu bir örnektir; ihtiyaç bütün listeler için ortaktır.

Var olanlar:

- Sabit beş sütun.
- Sınıf, kaynak ve kapsam açılır listeleri ve serbest arama.
- Doğal dille sorgu (Z1.9). Sunucuda ServiceNow encoded query'ye derlenir.
- ServiceNow uyumlu Table API. Alan görünürlüğü ve görünen değer üretimi burada.

Ağ bloğu için ServiceNow'da bir işleç yok. `STARTSWITH 10.20.` yanlış eşleşir (ör. 110.20.x).

## Karar

1. **Süzgeç dili ServiceNow encoded query'dir:**
   - Kurucu bu sorguyu üretir ve geri okur. Sunucu aynı derleyiciyle güvenli SQL'e çevirir: alan adları sözlükten,
     değerler parametre, görülemeyen alan sorgulanamaz.
   - Arayüz, `/api/v1/ci?query=`, Table API ve kayıtlı görünüm aynı dili konuşur. Sorgu ServiceNow'a da taşınabilir
     (ağ işleçleri hariç).
2. **Evren eki: `INSUBNET`, `NOTINSUBNET`:**
   - Değer CIDR, tek adres ya da eksik oktetli önek olabilir (`10.20` → `10.20.0.0/16`). Birden çok blok virgülle
     verilir, en çok 50.
   - SQL tarafında `meta.try_inet()` geçersiz metni NULL'a çevirir, hata vermez; blok listesi parametre olarak gider.
   - `NOTINSUBNET`, `!=` gibi boş değeri de kapsar. Bu arayüzde yazar; yalnız adresi olanlar için `ISNOTEMPTY` eklenir.
   - İşleçler Table API'de de tanınır ve Evren eki olarak belgelenir.
3. **Sütunlar sözlükten:**
   - `/api/v1/ci/columns` sınıfın görülebilen alanlarını, seçim değerlerini (Türkçe etiketle) ve başvuru hedefini verir.
   - `/api/v1/ci?fields=` en çok 20 ek sütun alır. Değer ve görünen değer, Table API'nin alan planıyla tek sorguda
     gelir; görülemeyen alan atlanır ve `skipped_fields` ile bildirilir.
   - Arayüzde Türkçe seçim etiketi gösterilir. Table API ServiceNow'daki gibi sözlük etiketini döndürmeye devam eder.
4. **Sıralama sunucuda:**
   - `sort=alan` ya da `-alan`. Öntanımlı ad sırası dizinli imleçle kalır (yük testi yolu).
   - Başka alana göre sıralamada sayfalama ilk 10.000 kayıtla sınırlıdır (`o:<n>` imleci).
   - IP adresi metin olarak değil adres sırasıyla sıralanır.
5. **Kayıtlı görünüm: `ui.list_view`** (göç 0081; ServiceNow'daki kayıtlı süzgeç ve liste düzeni karşılığı).
   - Sütunlar, süzgeç, sınıf, kapsam, kaynak, arama ve sıra birlikte saklanır.
   - Kişisel görünümü sahibi yönetir. Paylaşılan görünümü yalnız `list_view`/`write` yetkisi olan yönetir
     (Konfigürasyon yöneticisi); bu işlemler denetim izine yazılır.
   - Görünüm yetki vermez: açan kişinin yetkisi uygulanır.
   - Görünüm bir arayüz tercihidir, CMDB kaydı değildir; silinebilir.
6. **Dışa aktarma:**
   - `/api/v1/ci/export` listenin o anki hâlini (süzgeç, sütun, sıra) CSV olarak verir: `;` ayraç, UTF-8 BOM, Türkçe
     Excel'de doğru açılır.
   - En çok 10.000 satır; kesilirse `X-Evren-Truncated: 1`.
   - Hücreler formül olarak yorumlanmaz (`safe_cell`). Her dışa aktarma denetim izine yazılır: kim, hangi süzgeç,
     kaç satır.
7. **Ortak bileşen:**
   - `apps/web/assets/js/lib/listtools.js`: koşul kurucu, sütun seçici, görünüm kaydı.
   - İlk kullanım CI listesidir. Öteki listeler aynı bileşeni ve aynı API desenini kullanır.

## Değerlendirilen seçenekler

- **Ayrı bir süzgeç dili ya da JSON koşul ağacı:** ServiceNow'dan gelenlerin bildiği dil kaybolur; Table API ile iki
  derleyici olur.
- **Listeyi doğrudan Table API'den çekmek:** kaynak çipleri, kapsam süzgeçleri ve bağımlı CI'ın ana CI'ı gibi Evren'e
  özgü bilgiler kaybolur. Bunun yerine Table API'nin alan planı yeniden kullanıldı.
- **Görünümü tarayıcıda saklamak:** paylaşılamaz, cihaz değişince kaybolur.

## Sonuçlar

- Proje sahibinin örneği tek süzgeçle çalışıyor ve görünüm olarak kaydedilip paylaşılabiliyor.
- Ek sütun değerleri sayfa başına tek ek sorgu ister. 20 sütun ve 100 satırda ölçüldü; ölçek testi (yük testi aracı)
  sonraki ölçümde bu yolu da kapsamalı.
- Kalan: öteki listelere (görevler, eşleştirme kuyruğu, süreç kayıtları) bağlanması; başvuru alanının adıyla süzme
  yalnız kişi, grup, konum, departman, şirket ve maliyet merkezinde.
- Tehdit modeli: toplu veri sızdırma (10.000 sınırı + denetim izi), CSV formül enjeksiyonu (`safe_cell`), görülemeyen
  alanın sütun ya da süzgeçle sızması (alan planı), paylaşılan görünümle yanıltma (yetki + denetim izi).
  Ayrıntı: `docs/06-guvenlik.md`.
