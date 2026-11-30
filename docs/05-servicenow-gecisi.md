# 05 · ServiceNow ile geçiş deseni

## Hedef

ServiceNow CMDB'yi bir süre canlı ve eşlenik tutmak. Incident ve Change gibi süreçlerde CI seçiminin önce ServiceNow'dan, sonra Evren aramasıyla yapılabilmesi. Tüm bunların **ServiceNow'da business rule, ACL veya task alanı değiştirmeden** gerçekleşmesi.

## Seçilen desen: Evren ana kaynak, ServiceNow CMDB replika

```
Evren golden record ──► sn-sync ──► SN IRE API ──► SN CMDB (replika) ◄── task.cmdb_ci (değişmez)
        ▲                                               │
        └──── değişiklik çekme (sys_updated_on) ◄───────┘  (geçiş döneminde SN'de elle düzenleme)
```

- `task.cmdb_ci` ve benzeri reference alanları ServiceNow'un `cmdb_ci` tablosunu göstermeye devam eder. Atama kuralları, CI tabanlı onaylar, change conflict ve etki hesaplamaları aynen çalışır.
- SN replikasına yalnızca süreçlerin ihtiyaç duyduğu sınıflar ve alanlar gider (`sync.sn_sync_scope`): sunucu, ağ cihazı, uygulama, servis. Port ve yazılım kurulumu gibi yüksek hacimli kayıtlar gitmez.
- SN tarafında "Evren" bir veri kaynağı olarak tanımlanır. Kapsamdaki alanlarda en yüksek öncelikli uzlaştırma kuralı ona verilir. SN'e doğrudan yazan eski entegrasyonlar (SG bağlayıcıları, import set'ler) kapatılır (F2-03).

## Neden Remote Tables değil?

ServiceNow Remote Tables, CI referanslarının yerine geçmek için uygun değil:

- Dot-walk desteklenmez.
- Dış kaynak için Integration Hub aboneliği gerekir.
- "Full remote" yaklaşımı formların, reference alanların, reference qualifier'ların, UI action'ların ve script'lerin güncellenmesini gerektirir.

Kaçındığımız değişiklik tam olarak budur.

## Fazlar

| Faz | ServiceNow'a yazma | Ne olur |
| --- | --- | --- |
| F0 gölge | **Yok** | SN CMDB aynı sys_id'lerle Evren'e alınır; kaynaklar eşleştirilir; mükerrer ve kapsam raporları çıkar |
| F1 | Yok | Tüm kaynaklar ve uzlaştırma; SN'deki elle değişiklikler çekilir |
| F2 ana kaynak | IRE API ile | Evren SN CMDB'yi besler; eski entegrasyonlar kapanır |
| F3 CI seçici | — | SN formunda Evren araması; seçim replikadaki sys_id'ye çözülür |
| F4 | — | Task tarafı tasarımı; SN lisans çıkış planı |

## sys_id stratejisi

- **SN kökenli CI'lar:** Evren'de aynı sys_id. `sync.sn_ci_map` kaydında iki değer eşittir.
- **Alım yolunda:** ServiceNow bağlayıcısından gelen, bağı olmayan kayıt kimlik çözümlemesine girmez. Önce `sync.sn_ci_map`'te aranır, eşleme varsa Evren CI'ına bağlanır; yoksa CI aynı sys_id ile açılır (ADR-0020 §10). Replikadan geri gelen kayıt bu sayede mükerrer CI açmaz.
- **Evren'de doğan CI'lar:** IRE API ile gönderilir; ServiceNow'un verdiği sys_id eşleme tablosuna yazılır. Table API ile sys_id'yi önceden belirleyerek ekleme seçeneği F2'de bir PoC ile değerlendirilecek; o zamana kadar eşleme tablosu esastır.

## Uygulama durumu (U9.1, ADR-0042)

İtme yönü hazırdır ve bellek içi ServiceNow simülatörüyle sınanmıştır; canlı kabul U10'dadır.

- **Servis:** sn-sync (`services/sn-sync`). Kapsam `metadata/sn_sync.yaml`'dadır.
- **Mod:** kapalı → gölge (`/identifyreconcile/query`, yazmaz) → etkin (`/identifyreconcile`).
- **Önce doğrula, sonra yaz:** beklenmeyen eşleşme çelişki olur ve yazılmaz.
- **Toplu değişiklik freni:** sınırı aşan tur bekletilir; gerekçeli onaydan sonra gönderilir.
- **İzleme ve kararlar:** Kaynaklar → SN replikası sayfasında.

ServiceNow tarafında yapılacaklar (veri kaynağı değeri, uzlaştırma kuralı, entegrasyon kullanıcısı) ADR-0042'de listelidir.

## ServiceNow'da elle yapılan değişiklikler (S1.4, ADR-0051)

Geçiş döneminde kişiler CI'ları ServiceNow formunda düzenlemeye devam edebilir. ServiceNow CMDB kaynağı replikayı artımlı çeker (`sys_updated_on`).

- **Yankı alınmaz:** son güncelleyeni Evren'in entegrasyon kullanıcısı (`metadata/sn_sync.yaml` → `integration_user`) olan kayıt Evren'in kendi yazdığıdır.
- **İnsan değişikliği uzlaştırmadan geçer:** ServiceNow'un yönettiği alanda (ör. destek grubu; ITSM önceliği) Evren'e alınır. Başka kaynağın yönettiği alanda (ör. işletim sistemi: keşif) Evren değeri replikaya yeniden yazılır. İkisi de CI ayrıntısında ve SN replikası sayfasında görünür (`sync.sn_edit`).
- **Önce çek, sonra yaz:** sn-sync, Evren'in henüz çekmediği bir elle değişikliğin üzerine yazmaz; itmeyi erteler, çekme araya girer.

Bir alanın yönetimini ServiceNow'dan Evren'e almak, uzlaştırma kuralından ITSM'i kaldırmaktır (kural merkezi, değişiklik seti). ServiceNow tarafında değişiklik gerekmez.

## Eski tüketicilerin Evren'e yönlenmesi (U9.3a, ADR-0044)

ServiceNow CMDB'sini Table API ile okuyan betik ve entegrasyonlar (raporlar, otomasyonlar, GRC Platformu'nun CMDB modülü) Evren'in uyumlu ucunu okur: `GET /api/now/table/{tablo}`.

- **Gereken değişiklik:** Adres ve kimlik. Temel kimlik doğrulama yerine Entra istemci kimliği kullanılır. Sorgu, alan listesi, sayfalama ve yanıt biçimi aynı kalır.
- **Kapsam:** CMDB sınıfları, ilişkiler ve referans tabloları.
- **Görünen değer ve dot-walk (ADR-0061):** `sysparm_display_value=true|all` desteklenir. Dot-walk tek düzeydir; hedef ilişki türü veya referans tablosudur (`type.name`, `owned_by.user_name`). CI'a dot-walk yoktur; CI ayrıca okunur. GRC Platformu'nun CMDB senkronu bu uçla çalışır.
- **Uygulama sırası:** Her tüketici önce iki kaynağı da okur ve sonuçları karşılaştırır; tutarlıysa Evren'e geçer. Böylece ServiceNow replikası yalnızca süreçlerin ihtiyacı kadar kalır.
- **Kaynak verisi gönderen araçlar (U9.3b, ADR-0045):** ServiceNow'a IRE ile yazan araçlar aynı yükü Evren'in alım geçidine (`/api/now/identifyreconcile`) gönderir. Uç golden record'a yazmaz; veriyi kaynak kaydı olarak alır ve uzlaştırıcıdan geçirir. Böylece replikaya ikinci bir yazar girmez. Araç önce gölge modda bir veri kaynağı olarak tanımlanır.
- **Önce envanter:** Hangi araçların bugün ServiceNow CMDB'sine yazdığı, ServiceNow'daki `discovery_source` dağılımından anlaşılır. Bu döküm henüz Evren'de yok, çünkü ServiceNow CMDB bağlayıcısı bu alanı okumuyor. Gölge mod raporuna eklenmesi plandadır (F0-13). Hiç IRE yazarı yoksa bu uç kullanılmaz; olanlar tek tek yönlendirilir.

## Geçiş dönemi kuralları

- **Hangi alan nerede yönetilir:** uzlaştırma kuralları belirler. Sahiplik ve destek grubu başlangıçta ServiceNow'da kalabilir ("ServiceNow" kaynağı). Evren arayüzü olgunlaşınca Manual kaynağına geçer.
- **Çift yönetimi önlemek:** bir alanın ana kaynağı Evren'e geçtiğinde, SN formunda o alan salt okunur yapılabilir. Bu bir UI policy veya sözlük ayarıdır, business rule değildir. Proje sahibinin onayıyla yapılır.

## Yönetişim görevleri ServiceNow'da (plan F1-24, kanal ileride Evren'e)

Evren'in sorumlulara açtığı görevler (veri güncelliği teyidi, erişim gözden geçirme, ilişkisiz veritabanı gibi bulgular) geçiş döneminde ServiceNow'da açılır; insanlar görevi alıştıkları yerde görür.

- Görev **standart bir görev tablosuna, standart alanlarla** Table API ile yazılır: kısa açıklama, açıklama, atama grubu, atanan kişi, CI (`cmdb_ci`), son tarih, `correlation_id` (Evren görev kimliği; tekrar denemede ikinci görev açılmaz) ve `correlation_display`. ServiceNow'da iş kuralı, ACL veya alan değişikliği gerekmez (kural 11).
- **Karar Evren'de verilir.** Görevde Evren'deki ilgili sayfanın adresi bulunur. Karar verilince Evren görevi kapatır. ServiceNow'da kararsız kapatılan görev Evren'de "kanalda kapatıldı, karar yok" olarak görünür ve görev izleme ekranına düşer.
- Görevin durumu ServiceNow'dan geri okunur; entegrasyon hesabı yalnızca seçilen görev tablosuna yazabilir. Teslim, eşitleme ve kapatmayı ayrı görev çalışanı yapar (`services/governance`, ADR-0035); ServiceNow yazma kimliği yalnızca onda durur.
- Kanal soyutlaması: aynı görev Evren'in kendi kanalında da tutulur. Kanal ServiceNow'dan Evren'e ürün değişimi deseniyle geçer (ADR-0060): yeni görevler Evren'de açılır, ServiceNow kanalı devredilir; açık görevler taşınır, ServiceNow kayıtları standart alanlarla "atlandı" durumuna kapatılır; kanal emekliye ayrılır. ServiceNow'da kural veya alan değişikliği gerekmez.

## Ağ ve güvenlik

- **Evren → ServiceNow:** giden HTTPS ve OAuth. Ayrı entegrasyon kullanıcısı, en az yetki.
- **ServiceNow → Evren:** CI seçici gibi geri çağrılar SaaS'ta MID Server veya DMZ'deki bir API ağ geçidi gerektirir. Kimlik doğrulama ve IP kısıtlaması uygulanır.

## Açık konular

- ITOM abonelik birimlerinin üçüncü taraf kaynaklı CI'larda nasıl sayıldığı (F2-04).
- ServiceNow IRE API kapasitesi. İlk itme büyük olacağından sınıf sınıf ve gece pencerelerinde yapılır.
