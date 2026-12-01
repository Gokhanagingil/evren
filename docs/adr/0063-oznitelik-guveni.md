# ADR-0063: Öznitelik güveni — her değer için açıklanabilir güven düzeyi

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (A1.7; plan F2-13). Tazelik sınırları ve onayla doğrulanan alanlar (`metadata/trust.yaml`) Konfigürasyon yöneticisinin ve veri sorumlusunun onayına açıktır.

## Bağlam

F2-13 şunu istiyor: golden record'daki her öznitelik değerinin ne kadar güvenilir olduğu görünsün, API ve raporlarda "yalnız doğrulanmış veri" süzgeci olsun.

Evren'de bunun malzemesi zaten var:

- **Uzlaştırma kaydı** (`cmdb.ci_reconciliation_state.winners`, ADR-0047): her öznitelik için kazanan kaynak, rol, gerekçe, gözlem anı, ezilen değerler, yetkisiz ve gölge kaynaklar, istisnalar. "Bu değer nereden geldi?" (F1-05) bundan beslenir.
- **Kaynak kayıtları** (`ingest.source_record`): her kaynağın bu CI için bildirdiği değerler, son görülme, durum (etkin, eksik, karantina).
- **Veri tazeleme kuralları** (`reconciliation_rules.yaml` → `data_refresh`): rol başına verinin ne kadar süre taze sayıldığı.
- **Kaynak sağlığı:** kaynağın son çalışması tamamlandı mı, devre kesici `OK` mi.
- **Sahiplik onayı** (ADR-0027): CI'ın sahibi kaydı onayladı mı, onay geçerli mi.

Eksik olanlar:

1. Bu bilgiler bir yargıya dönüşmüyordu. Kullanıcı "bu değer doğru mu?" sorusunu kendisi, ezilen değerlere ve tarihlere bakarak cevaplıyordu.
2. Kaç kaynağın **aynı** değeri söylediği görünmüyordu. Uzlaştırma kaydı yalnız **farklı** değerleri tutuyor.
3. Kararın türü (kural, tazeleme, kural yok) yalnız Türkçe gerekçe metnindeydi.
4. Tüketiciler (GRC, raporlama, otomasyon) doğrulanmamış değeri ayırt edemiyordu.

## Karar

### 1. Puan değil, düzey ve gerekçe

Her değer beş düzeyden birini, Türkçe gerekçe cümleleriyle alır:

| Düzey | Koşul |
| --- | --- |
| **Doğrulanmış** | Yetkili kaynaktan ve taze. Ayrıca en az bir başka bağımsız kaynak aynı değeri bildiriyor, ya da yönetişim alanında CI'ın sahibi kaydı onaylamış ve onay geçerli. |
| **Tek kaynak** | Yetkili kaynaktan, taze, çelişki yok; başka kaynak doğrulamıyor. |
| **Zayıf** | Aşağıdakilerden biri: değer eski (tazelik sınırının ötesinde); bu alan için kural yok (en son gözlem kullanılıyor); öncelikli kaynak eski olduğu için sıradaki kaynağın değeri kullanılıyor; kaynak kaydı son çalışmada görülmedi; elle girilen değer uzun süredir doğrulanmadı. |
| **Çelişkili** | Bu alanda yetkili başka bir kaynak taze gözlemde **farklı** bir değer bildiriyor. |
| **Bilinmiyor** | Uzlaştırma kaydı yok. |

Ayrıntılar:

- **Tazelik sınırı:** rolün veri tazeleme kuralı varsa o kullanılır, yoksa `default_fresh_days` (30 gün). Elle girilen değer için `manual_fresh_days` (365 gün) geçerlidir. Sahiplik onayı elle girilen yönetişim alanını yeniler.
- **Sağlıksız kaynak:** kaynağın son çalışması sağlıksızsa (devre kesici `OK` değil ya da çalışma tamamlanmadı) o kaynağın değeri "doğrulanmış"a çıkmaz ve başka bir değeri doğrulamaz. Bu, kural 4'ün eşidir.
- **Değer karşılaştırması normalleştirilir:**
  - ad ve FQDN, kimlik çözümlemedeki ad normalleştirmesiyle karşılaştırılır (`ANK_DC_02` = `ank-dc-02`);
  - IP, MAC ve seri numarası kendi normalleştirmeleriyle;
  - işletim sistemi aile ve sürümle (`Windows Server 2022 (64-bit)` = `WindowsServer2022`);
  - sayı, metin olarak gelse de değeriyle; metin büyük/küçük harf ve noktalamadan bağımsız.
- **Sayılmayan kaynaklar:** yetkisiz roldeki kaynağın farklı değeri çelişki sayılmaz. Gölge kaynaklar ve istisnayla yok sayılan kaynaklar ne doğrular ne çelişir.

### 2. Türetilir, saklanmaz

Düzey okuma anında hesaplanır; golden record'a ve ayrı bir tabloya yazılmaz (kural 1). Hesap iki yerde aynıdır: çekirdek `evren_core.trust.assess` ve API'de `evren_api.trust_view`.

Uzlaştırıcıda tek değişiklik var: kararın türü (`basis`: `rule`, `refresh`, `latest`) artık kaynak bilgisine yazılıyor. Bu golden record değil, uzlaştırma kaydıdır. Eski kayıtlarda tür gerekçe metninden çıkarılır.

### 3. Nerede görünür

- **CI ayrıntısı** (`GET /api/v1/ci/{sys_id}`): her öznitelikte `trust` (düzey, etiket, gerekçeler, doğrulayan kaynaklar, çelişen kaynaklar, yaş) ve `trust_summary` (düzey başına sayı).
- **Arayüz** (CI paneli): bölüm başında tek satırlık özet ("23 değerin 13'ü doğrulanmış, 10'u tek kaynaktan").
  - Satır özetinde yalnız dikkat isteyen düzey görünür: Doğrulanmış, Zayıf, Çelişkili. "Tek kaynak" olağan durumdur; gürültü yapmasın diye özette yoktur.
  - Satır açılınca güvenin gerekçesi görünür (aşamalı gösterim).
- **ServiceNow uyumlu Table API**: CI tablolarında `sysparm_evren_min_trust=verified` (yalnız doğrulanmış) veya `single` (doğrulanmış ya da tek kaynak) verilebilir.
  - Güveni yetmeyen alanın değeri boş (`""`) döner; satır gizlenmez.
  - Boşaltılan değer sayısı `X-Evren-Trust-Masked` başlığındadır.
  - Sistem alanları (`sys_*`) ve Evren'in türettiği alanlar süzülmez. Nokta yürüyüşlü alan kök alanın düzeyini alır.
  - Bu bir Evren ekidir; ServiceNow'da karşılığı yoktur. Parametreyi göndermeyen tüketicinin davranışı değişmez.

## İtirazlar: önerilen ama yapılmayanlar

1. **0–100 arası tek bir "güven puanı".** F2-13'ün başlığı "puan" diyor. Ama sayı sahte bir kesinlik verir: 73 ile 78 arasındaki farkın anlamı yoktur. Ağırlıklar (tazelik mi, kaynak sayısı mı?) bitmeyen bir tartışmaya döner ve kullanıcının asıl sorusu olan "neden?" cevapsız kalır. Düzey + gerekçe hem süzgeçte kullanılır hem okunur.
2. **Güveni saklamak** (CI alanı veya ayrı tablo). Güven zamanla kendiliğinden değişir: değer eskir, kaynak sağlıksızlaşır, onay biter. Saklanan değer bayatlar ve tazelemek için bir çalışan gerekir. CI alanı olsaydı golden record'a uzlaştırıcı dışında yazılırdı (kural 1) ve replikaya, olay akışına, aramaya giderdi.
3. **Kaynak başına güvenilirlik katsayısı** (ör. "keşif %90, izleme %60"). Kaynağın yetkisi zaten rol önceliğiyle ifade ediliyor. İkinci bir katsayı ikinci bir kural seti demektir; kural merkeziyle (ADR-0047) çelişir.
4. **Table API'de doğrulanmamış satırı gizlemek.** Replika, raporlama ve GRC envanteri eksiksiz görmeli. Satır gizlenirse "sunucu yok" sanılır. Alan boşaltılır ve sayısı başlıkta bildirilir.
5. **Olasılıksal veya yapay zekâ "güveni".** Düzey deterministik kurallarla hesaplanır ve testle doğrulanır. Yapay zekânın açıklaması F3'te ayrı bir iştir ve öneri olarak kalır (kural 10).

## Değerlendirilen seçenekler

| Seçenek | Karar |
| --- | --- |
| Aynı değeri bildiren kaynakları uzlaştırıcıda kaydetmek | Seçilmedi. Kaynak kayıtları zaten okunabiliyor ve okuma anında hesaplamak her zaman güncel sonuç verir. Uzlaştırıcıya yalnız kararın türü eklendi. |
| Süzgeci REST CI listesine de eklemek | Ertelendi. CI listesinde öznitelik değeri az (ad, IP, işletim sistemi); asıl ihtiyaç değer düzeyinde, ayrıntıda ve Table API'de. |
| Sağlık panosuna "doğrulanmış değer oranı" ölçümü | Ertelendi (sınır olarak yazıldı). 40.000 sunucuda bütün kaynak kayıtlarını saatlik okumak ölçek maliyeti getirir. Ölçüm SQL'e taşınınca eklenir. |

## Sonuçlar

**Olumlu:**

- "Bu değer doğru mu?" sorusu tek bakışta ve gerekçesiyle cevaplanıyor. Çelişki ve eski veri görünür oluyor.
- Tüketiciler yalnız doğrulanmış değeri isteyebiliyor; neyin doğrulanmadığını başlıktan öğreniyor.
- Saklanan yeni veri yok; kural merkezindeki tazelik ve öncelik değişince düzey kendiliğinden değişiyor.

**Olumsuz ve riskler:**

- Normalleştirme sezgiseldir. İşletim sistemi sürümü ilk sayıyla karşılaştırılır (32/64 bit hariç). Çok farklı biçimde yazılan aynı değer "çelişkili" görünebilir, gerçek bir fark da kaçabilir. Sınır olarak yazıldı; örnekler testte.
- İki kaynak aynı yanlış değeri bildirirse değer "doğrulanmış" olur. Kaynakların bağımsızlığı varsayılır; örneğin ServiceNow'daki değer de keşiften gelmiş olabilir.
- Table API'de süzgeç her sayfa için kaynak kayıtlarını okur. 10.000 satırlık sayfada ölçüm yapılmadı; ölçümü yük testine eklemek sonraki iştir.

## Güvenlik ve uyum etkisi

- Güven bilgisi yalnız kullanıcının görebildiği alanlar için hesaplanır. Görme sınırı dışındaki alanın varlığı ne ayrıntıda ne Table API'de sezdirilir (testli).
- Gerekçeler kaynak adı ve gün sayısı taşır, değer taşımaz. Çelişen değer, yetkiye göre süzülmüş "ezilen değerler" listesinde kalır.
- Kısıtlı güvenlik duruşu (ADR-0023) uzlaştırma kaydında olmadığı için hesaba girmez.
- ISO/IEC 27001 A.5.9 (varlık envanteri doğruluğu) ve ISO 20000 yapılandırma yönetimi için kanıt: hangi değerin doğrulandığı ve neden.

## Doğrulama

- **Çekirdek** (`test_trust.py`):
  - bağımsız kaynakla doğrulama (ad biçim farkıyla);
  - tek kaynak; yetkili kaynağın farklı değeri → çelişkili;
  - yetkisiz veya eski kaynağın farkı çelişki değil;
  - eski değer, kural yok, tazeleme yedeği, görülmeyen kayıt → zayıf;
  - sağlıksız kaynak doğrulamaz ve doğrulanmaz;
  - istisnalı kaynak sayılmaz;
  - elle girilen değerin yaşı ve onayın yenilemesi;
  - normalleştirme örnekleri;
  - uzlaştırıcının karar türü; politika doğrulaması.
- **API** (`test_api_trust.py`):
  - ayrıntıda beş düzey ve gerekçeler (değer içermez);
  - kısmi kaynak çalışmasında doğrulamanın düşmesi;
  - Table API'de alan boşaltma, başlık sayısı, `display_value=all`, geçersiz düzey ve CI dışı tablo için 400;
  - görme sınırı dışındaki alanın güveni ve varlığı sızmaz.
- **Arayüz** (`test_web_api.py`): özet satırı, satır pilli, Enter ile gerekçe, mobilde taşma yok.
- Veriler sentetiktir. Gerçek kaynaklarla normalleştirmenin kabulü U10'dadır.
