# ADR-0058: Değişim geçmişinin saklanması, bölüm yönetimi ve arşivi

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (A1.2; plan F2-10). Saklama süreleri kurumun saklama ve imha politikasıyla kesinleşir (açık soru).

## Bağlam

Değişim geçmişi (`audit.ci_change`) Evren'in en hızlı büyüyen tablosudur:

- 10.000 sunucuda ilk gün 439.500 kayıt üretir (ADR-0050).
- 40.000 sunucuda günde yüz binlerce kayıt üretir.

Tablo baştan beri aylık bölümlüydü, ama üç açık vardı.

1. **Bölümler yalnızca 2027 Aralık'a kadar açılmıştı.** Sonraki kayıtlar varsayılan bölüme düşer. PostgreSQL, varsayılan bölümde o aya ait kayıt varken o ayın bölümünü açmaz. Bölümleme sessizce işlemez hâle gelirdi.
2. **Saklama süresi yoktu.** Geçmiş, değişikliği yapanın kimliği gibi kişisel veri taşır; güvenlik olayları ayrıca kişinin IP adresini taşır. KVKK, amaç ortadan kalkınca silmeyi ister. Denetim ise geçmişin belli bir süre tutulmasını ister. Göç 0003'teki not "süresi dolan bölümleri DBA elle kaldırır" diyordu; elle kaldırma denetimsizdir ve iz bırakmaz.
3. **Geçmiş silinince mühür zinciri doğrulanamazdı.** Mühür doğrulaması (ADR-0039) dönemin kayıtlarını yeniden özetler. Kaldırılmış dönem "kayıtlar silinmiş" diye kurcalama gibi görünürdü. Tatbikat (ADR-0057) da bütün zinciri doğruladığı için başarısız olurdu.

Diğer büyüyen tablolar:

- `audit.security_event` ve `gov.task_event` yalnızca eylem ve retlerde yazılır, küçük kalır.
- Olay kaydında (`events.outbox`) yayımlanmış satırlar hiç silinmiyordu.

## Karar

1. **Katalog ve politika.**
   - Büyüyen tablolar kodda sabit bir katalogdur (`evren_core.retention.CATALOG`): CI değişim geçmişi, güvenlik ve yönetim olayları, görev olayları, olay kaydı.
   - Süreler `metadata/retention.yaml`'dadır. Her tablo için amaç ve hukuki dayanak zorunludur.
   - Doğrulayıcı alt sınırları zorlar: çevrimiçi en az 13 ay (yıllık denetim döngüsü), arşiv en az 1 yıl ve çevrimiçi süreden kısa olamaz.
   - Yükleyici politikayı `meta.retention_policy`'ye yazar. Veritabanı işlevleri süreyi oradan okur, çağıranın verdiği süreye güvenmez.

   | Tablo | Çevrimiçi | Arşiv |
   | --- | --- | --- |
   | CI değişim geçmişi | 24 ay | 10 yıl |
   | Güvenlik ve yönetim olayları | 24 ay | 5 yıl |
   | Görev olayları | 36 ay | 10 yıl |
   | Olay kaydı (türetilmiş, arşivlenmez) | 30 gün | — |

   Bunlar başlangıç önerisidir.
2. **Bölümler önceden açılır.**
   - Görev çalışanı saatte bir `audit.history_ensure_partitions()` işlevini çağırır. İşlev SECURITY DEFINER'dır; görev çalışanının DDL yetkisi yoktur.
   - Bölümler 3 ay önceden açılır. Sınırlar son bölümün bitişinden devam eder (oturum saat dilimine bağlı değildir).
   - **Kurtarma:** Bir ayın kayıtları bölüm açılmadan varsayılan bölüme düşmüşse varsayılan bölüm ayrılır, yeni ay ve yeni varsayılan bölüm açılır, kayıtlar aynı kimlikle yeniden yönlendirilir. Mühür özetleri değişmez.
   - Gelecek ayın bölümü yoksa Sistem Durumu "sorun var" der ve `gecmis_bolumu_yok` uyarısı açılır.
3. **Süresi dolan ay önce arşivlenir, sonra kaldırılır.**
   - `tools/backup.py history-archive` ayı en eskiden başlayarak dışa aktarır. Her satır, mühürde özetlenen biçimdedir (`canonical_line`).
   - Dosya A1.1'in biçimiyle şifrelenir (`EVRNBK1`, AES-256-GCM). Ayın her mühür dönemi için kayıt sayısı ve özeti mühürle karşılaştırılır.
   - Şu durumlardan biri varsa arşiv "başarısız" kaydedilir ve kaldırma yapılmaz: mühürsüz kayıt, sayısı veya özeti tutmayan dönem, ay sınırını aşan mühür.
   - Kaldırma yalnızca `audit.history_purge(tablo, başlangıç, bitiş, arşiv)` işleviyle yapılır. Veritabanı şunları kendisi denetler:
     - süre dolmuş olmalı;
     - en eskiden başlanmış olmalı (ufuk tek sınırdır);
     - akış dönemin sonuna kadar mühürlü olmalı ve hiçbir mühür dönem sınırını aşmamalı;
     - dönem için doğrulanmış arşiv kaydı bulunmalı;
     - tablodaki kayıt sayısı arşivdekiyle aynı olmalı.
   - Bölüm varsa bölüm DETACH + DROP ile, yoksa denetimli silmeyle kaldırılır.
   - Kaldırma `audit.history_purge`'a ve güvenlik olayına (`history_purge`, mühürlenir) yazılır.
4. **Salt ekleme kuralı korunur.**
   - Tetikleyici silmeye yalnızca katalogdaki geçmiş tablolarında izin verir.
   - O da yalnızca kaldırma işlevinin işlem içinde açtığı ayar varken geçerlidir.
   - Bu tablolarda DELETE yetkisi yalnızca sahiptedir. Uygulama ve arşiv rolleri doğrudan silemez.
   - Ayar başka bir salt ekleme tablosunda (ör. yedek kaydı) işe yaramaz.
5. **Arşivlenmiş dönemin mühürleri doğrulanabilir kalır.**
   - Mühürler kalıcıdır.
   - `verify_chain`, ufuktan önce biten dönemlerde kayıtları çevrimiçi aramaz; zinciri (bağ, özet zinciri, bitişiklik) yine doğrular. Mühür kaydının değiştirilmesi arşivde de yakalanır.
   - Arşivin içeriği `history-verify` ile mühürlere karşı yeniden doğrulanır.
   - Görev çalışanının günlük doğrulaması, Denetçinin elle doğrulaması ve geri yükleme tatbikatı aynı ufku kullanır (`ARCHIVED_UNTIL_SQL`).
6. **Zaman içinde sorgunun ufku.**
   - Ufuktan önceki bir an sorulursa "CI'ın o andaki hâli" ve ilişki haritası 422 `arsivde` döner ve açık bir ileti verir. Kaldırılmış değişiklikler geri sarılamayacağı için eksik geri sarılmış bir hâl gösterilmez.
   - Zaman çizelgesi en eski sayfada ufku söyler.
7. **Arşivin imhası.**
   - `history-prune`, arşiv süresi dolmuş ve çevrimiçi tablodan kaldırılmış dönemin arşivini siler ve imha kaydı tutar (KVKK periyodik imha). Önce `--dry-run` ile bakılır.
   - Dönem hâlâ çevrimiçiyse imha etmez; uyarır.
8. **Olay kaydı.** Görev çalışanı saatte bir `events.outbox_prune()` çağırır: süresi dolmuş yayımlanmış olayları siler. Yayımlanmamış olay hiç silinmez. Kafka kaybından sonra yeniden yayın penceresi (ADR-0057) bu süreyle sınırlıdır.
9. **Roller.**
   - `evren_app_archive` (yeni): geçmiş tablolarını ve mühürleri okur, arşiv kaydı ekler, kaldırma işlevini çağırır. Golden record'u, kimlik anahtarlarını ve kısıtlı tabloyu okuyamaz.
   - Görev çalışanı: yalnızca bölüm açar ve olay kaydını temizler.
   - API, görev çalışanı ve denetçi: politika, arşiv ve kaldırma kayıtlarını okur.
   - Arşiv ve kaldırma kayıtları salt eklemedir.

## Sonuçlar

- **Ölçüm** (geçici veritabanı, 20.000 CI × 24 ay = 2,88 milyon kayıt, 39 bölüm, tek makine; aynı sorgular bölümsüz bir kopyada da çalıştırıldı):

  | Sorgu (p50 / p95) | Bölümlü | Bölümsüz |
  | --- | --- | --- |
  | CI zaman çizelgesi (200 değişiklik) | 2,1 / 2,9 ms | 1,6 / 2,0 ms |
  | CI'ın 6 ay önceki hâli | 1,9 / 2,7 ms | 0,9 / 1,1 ms |
  | Bir saatlik mühür dönemi | 1,7 / 2,3 ms | 1,5 / 1,7 ms |

  | Bir ayı kaldırma (120.000 kayıt) | Süre |
  | --- | --- |
  | Bölüm düşürme | 0,035 sn |
  | Denetimli silme | 0,28 sn (ölü satır bırakır) |

  Bölümleme CI başına okumayı hızlandırmaz. Sorgu CI'a göredir ve her bölümün dizinine bakar, bu yüzden hafif bir ek yük vardır; yine de 3 ms'nin altındadır. Asıl kazanç kaldırmadadır: sabit süre, şişme yok, temizlik (VACUUM) yükü yok. Bu yüzden çevrimiçi süre kısa tutulur (24 ay) ve bölümler en çok 3 ay önceden açılır; boş bölüm her sorguya küçük bir maliyet ekler.
- **Uçtan uca test** (`test_history_pg.py`, CI'da, kendi geçici veritabanında):
  - bölümlerin önceden açılması ve varsayılan bölümdeki kaydın aynı kimlikle kurtarılması;
  - kaldırmanın beş ret koşulu ve doğrudan silme denemeleri;
  - araçla arşivleme ve kaldırma (bölüm düşürme ve denetimli silme yolları);
  - kaldırmadan sonra bütün mühür zincirinin ve tatbikat denetiminin geçmesi (ufuk olmadan "silinmiş" görünürdü);
  - bozuk arşivin yakalanması;
  - olay kaydı temizliği.
- **Diğer testler:**
  - Çekirdek: politika doğrulaması, ay hesapları, arşivin beş bozulma türü, arşivlenmiş dönemde zincir, durum bulguları, uyarı.
  - API: ufuktan önceki an ve harita 422, zaman çizelgesinde ufuk.
  - Tarayıcı: arşivlenmiş anın iletisi, Sistem Durumu kartı.
  - Görev çalışanı: saatlik bakım turu.
  - Yetki: 25 satır.
- **Sınırlar:**
  - Saklama süreleri kurumun saklama ve imha politikasıyla, hukuk birimi ve veri koruma sorumlusunun görüşüyle kesinleşir (açık soru). Değişiklik `retention.yaml`'da yapılır.
  - Arşivden geri yükleme (arşivlenmiş dönemi sorgulanabilir hâle getirme) araçla yapılmaz. Arşiv dosyası çözülüp ayrı bir veritabanına yüklenebilir. İhtiyaç doğarsa ayrı bir adım olur.
  - `security_event` ve `task_event` bölümlü değildir; kaldırma denetimli silmeyle olur. Hacimleri küçüktür. Büyürlerse aynı katalog bölümlemeye çevrilir.
  - Mühür dönemi ay sınırını aşarsa (örneğin kurulumdan aylar sonra ilk mühür) o ay tek başına arşivlenemez; araç bunu açıkça söyler.
  - Ölçüm sentetik veriyle ve tek makinede yapıldı. Kurum ortamında arşivleme ve imha U10'da sınanır.
