# ADR-0048: Alımda paralellik — kısa toplu işlem ve kimlik kilidi

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (yük testi bulgusu, S1.1 / F1-20)

## Bağlam

ADR-0017'ye göre alım tüketicisi (`evren ingest`) Kafka bölüm sayısı kadar örnekle paralel çalışabilir (6 bölüm). Aynı nesnenin kayıtları aynı bölüme düşer, çünkü anahtar `<veri_kaynağı>:<source_key>`'dir. Bu yalnızca **aynı kaynağın** kayıtlarının sırasını korur. Aynı sunucuyu anlatan BMC, Zabbix ve Defender kayıtları farklı bölümlere, dolayısıyla farklı tüketicilere düşebilir.

40.000 sunucu ve 100.000 ağ cihazı hacmindeki sentetik yük testi (`tools/load_test.py`, docs/12) üç şey gösterdi:

1. **Mükerrer CI riski.** Uzlaştırıcının kilidi yalnızca kaynak anahtarındaydı. İki tüketici aynı yeni sunucunun iki farklı kaynak kaydını aynı anda çözerse ikisi de aday bulamaz, "yeni" kararı verir ve iki CI açılır. Her işlem diğerinin henüz onaylanmamış anahtarlarını görmez. Sıralı testlerde bu hiç görünmez.
2. **Kayıt başına işlem pahalı.** Tüketici her kaydı ayrı işlemde onaylıyordu. Değişmeyen günlük tekrarda kayıt başına iş azdır, süreyi onay (fsync) belirler: tek çalışanla 384 kayıt/sn.
3. **Uzun işlem paralelliği öldürür.** Kayıtları 200'lük işlemlerle uygulamak tek çalışanda tekrarları iki katına çıkardı. Ama 4 çalışanla birinci gün yüklemesi 99'dan yalnız 105 kayıt/sn'ye çıktı. Bir kaydın CI satırı ve kimlik kilitleri işlem sonuna kadar tutulur; aynı sunucunun kayıtları farklı çalışanlarda olduğundan çalışanlar birbirini bekledi.

Ayrıca bulanık eşleştirme aday başına ayrı profil sorgusu yapıyordu: yeni kayıt başına ~50 sorgu.

## Karar

1. **Kimlik kilidi.** Bağı olmayan (ilk kez gelen) ve elle girilmemiş kaydın kimlik anahtarları üzerinde, kimlik çözümlemesinden önce işlem kilidi alınır (`pg_advisory_xact_lock`):
   - Kapsam: ad, ayırıcısız ad, FQDN, seri, UUID, MAC, harici kimlik. IP hariç tutulur: paylaşılır, yeniden kullanılır ve tek başına kimlik değildir.
   - Biçim: tek sorguda, kilit özetine göre sıralı. PostgreSQL seçim listesindeki işlevi `ORDER BY`'dan sonra değerlendirir; iki işlem aynı kilitleri hep aynı sırayla ister.
   - Etki: anahtarları kesişen ikinci kayıt, ilkinin işlemi bitince çözülür ve onun anahtarlarını görür (READ COMMITTED: her sorgu yeni anlık görüntü). Bağlı kayıt kilit almaz; günlük tekrarların çoğu bağlıdır.
   - Bağımlı CI'da (ADR-0029) kilit ana CI × aile × imza × değer üzerindedir.
2. **Kısa toplu işlem.** Tüketici Kafka'dan 200 mesaj okur, `tx_batch` (varsayılan 20) kayıtlık işlemlerle uygular:
   - Her kayıt kendi kayıt noktasındadır (SAVEPOINT); hatalı kayıt yalnız kendini geri alır ve DLQ'ya gider.
   - Ofsetler yalnız işlem onaylanınca saklanır.
   - Geçici hatada (kilitlenme, bağlantı) o işlem geri alınır ve her bölüm işlenmemiş ilk mesajına sarılır.
   - Sonraki okuma kayıt başına işlemle yapılır. Bu, ilerleme güvencesidir: başka tüketiciyle kilitlenen toplu işlem aynı toplulukta yeniden kilitlenmez. Başarılı okumadan sonra toplu işleme dönülür.
3. **Toplu profil okuma.** Kimlik çözümleyici adayların profillerini tek sorguda okur (`CandidateIndex.profiles`); davranış aynı.

20, ölçümle seçildi (400 sunucu + 1.000 ağ cihazı, 4 çalışan):

| İşlem boyutu | Birinci gün (4 kaynak aynı anda) | Tekrar, değişiklik yok |
| --- | --- | --- |
| 1 | 446 kayıt/sn | 1.354 kayıt/sn |
| 20 | 420 kayıt/sn | 2.369 kayıt/sn |
| 200 | 105 kayıt/sn | 2.743 kayıt/sn |

## Sonuçlar

- Paralel tüketicilerde mükerrer CI açılmaz. Yük testi her ölçekte bütünlüğü denetler (her sentetik nesne tek CI, kuyrukta bekleyen kayıt yok) ve tam ölçekte de temiz çıktı.
- Teslim garantisi değişmedi: en az bir kez okunur, etkisi bir kez olur.
- Geri alınan işlemdeki zehirli mesaj DLQ'da ikinci kez görülebilir; başlıktaki bölüm ve ofset aynıdır.
- Kimlik kilidi bağsız kayıt başına bir sorgu ekler; bağlı kayıtta ek maliyet yoktur.
- Kilitlenme olasılığı yalnız toplu işlemler arasındadır. Tüketici bunu geçici hata olarak yeniden dener; yük testinde 20'lik işlemle kilitlenme görülmedi.
- Sınır: kilitler aynı veritabanında çalışan tüketiciler içindir. Bölümleri birden çok veritabanına dağıtmak (sharding) gündemde değildir.
