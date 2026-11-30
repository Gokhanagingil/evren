# ADR-0059: Olay akışı ve imzalı webhook

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (A1.3; plan F2-06). Canlı alıcıyla kabul U10'dadır (açık soru).

## Bağlam

ITSM, izleme ve GRC Platformu gibi dış sistemler CI değişikliklerinden haber almak ister. Bugüne kadar iki yol vardı, ikisi de bu iş için uygun değildi.

- **Kafka konuları** (ADR-0017) kurum içindir. Dış sisteme Kafka istemcisi, ağ erişimi ve ACL vermek gerekir. Konu bütün olayları taşır; tüketiciye göre süzme yapılmaz.
- **REST ile sorgulama** (`GET /api/v1/cis?updated_since=`) değişikliği gecikmeli bulur ve sürekli istek üretir.

Dış sistemlerin beklediği biçim, imzalı bir HTTPS isteğidir (webhook). Bu yeni bir dış arayüzdür. Evren artık kendisi dışarıya bağlantı açar. Bu yüzden üç risk vardır:

- sunucu taraflı istek sahteciliği (SSRF);
- alıcıya fazla veri gitmesi (yetki aşımı);
- sır sızıntısı.

## Seçenekler: teslimin kaynağı

| | Kafka tüketicisi | Olay kaydı (outbox) |
| --- | --- | --- |
| Kaynak | `evren.cmdb.ci.*` konuları | `events.outbox`; golden record değişikliğiyle aynı işlemde yazılır |
| Kafka kapalıyken | Çalışmaz | Çalışır |
| Sıra ve kayıp | Bölüm içinde sıralı; tüketici grubunun konumu ayrıca saklanır | Satır kimliği sıralı; dağıtım satırı işaretler, geç kesinleşen işlem atlanmaz |
| Yeniden gönderme | Konunun saklama süresine bağlı; geri sarma bütün grubu etkiler | Teslim satırı yeniden kuyruğa girer; olay kaydı 30 gün tutulur (ADR-0058) |
| Tek etkin örnek | Tüketici grubu dengeler | Görev çalışanının kilidi (ADR-0057) |
| Bağımlılık | Kafka istemcisi | Yok |

## Karar

1. **Kaynak olay kaydıdır, teslimi görev çalışanı yapar.**
   - Görev çalışanı tek etkin örnekle çalışır (danışma kilidi, ADR-0057). Her turda olay kaydının dağıtılmamış satırlarını (`fanout_at IS NULL`) okur.
   - Satırlar abonelere göre teslimlere bölünür. Bir teslim en çok 100 olay taşır. Ardından satır işaretlenir.
   - İmleç yerine satır işareti kullanılır. Böylece geç kesinleşen bir işlemin olayı atlanmaz.
   - Göç anındaki olaylar dağıtılmış sayılır: abonelik oluşturulduğu andan sonrasını alır.
   - Kafka açık olsun olmasın aynı çalışır. Kafka tüketicisi seçeneği reddedildi: dış teslim Kafka'nın ayakta olmasına bağlanmamalı. Teslim satırı da kendi yeniden deneme ve yeniden gönderme geçmişini taşımalı.

2. **Biçim: mevcut olay sözleşmesi, CloudEvents toplu gövdesi.**
   - Her olay, Kafka'ya giden olayla aynıdır (`evren_core.messaging.outbox_message`). Kimlik `outbox-<id>` biçimindedir.
   - Gövde `application/cloudevents-batch+json` türünde bir dizidir.
   - Olay türleri: `evren.cmdb.ci.created.v1`, `evren.cmdb.ci.changed.v1` (öznitelik, ilişki, yaşam döngüsü) ve `evren.ci.split.v1`.
   - Sınama olayının türü `evren.webhook.ping.v1`'dir ve CI içermez.

3. **İmza: "Standard Webhooks" düzeni.**
   - Başlıklar: `webhook-id` (teslim kimliği `dlv_<n>`), `webhook-timestamp` (Unix saniyesi) ve `webhook-signature: v1,<Base64(HMAC-SHA256(anahtar, "<id>.<zaman>.<gövde>"))>`.
   - Sır `whsec_` önekli 32 baytlık rastgele değerdir.
   - Alıcı imzayı sabit sürede karşılaştırır ve 5 dakikadan eski zaman damgasını reddeder (yeniden oynatma).
   - Alıcı tekrarı olayın `id` alanıyla ayıklar. Teslim **en az bir kez** yapılır.
   - Doğrulama örneği `docs/08-api-ve-entegrasyon.md`'dedir.

4. **Sır yalnız bir kez gösterilir; veritabanı açık sırrı tutmaz.**
   - Sır, oluşturma ve yenileme yanıtında bir kez döner.
   - Veritabanında anahtar dosyasıyla (`EVREN_WEBHOOK_KEY_FILE`, Fernet) şifreli durur. Aynı dosya API'ye ve görev çalışanına verilir.
   - API sır sütununu yazabilir ama okuyamaz (sütun yetkisi). Görev çalışanı okur ama değiştiremez.
   - Ekranda, denetim izinde ve günlükte yalnız 12 karakterlik parmak izi görünür.
   - Anahtar yoksa abonelik oluşturulmaz ve teslim yapılmaz. Sistem Durumu "kapalı (anahtar yok)" gösterir.
   - Yeni bağımlılık yoktur: `cryptography` paketi zaten kullanılıyor (ADR-0005, ADR-0024).

5. **Görünürlük: abonelik bir makine rolüne bağlıdır.**
   - Abonelik yalnız makine rolüne bağlanır; veritabanı tetikleyicisi bunu zorlar. Makine rolü kişiye verilemez ve izni panelden değişmez (göç 0054).
   - Olay, rolün o sınıfta **koşulsuz** okuma izni varsa gider (`evren_core.authz`; API ve MCP ile aynı karar). Koşullu izin (ADR-0054) olay anında değerlendirilemez; o sınıf gönderilmez.
   - Değişiklik listesinden rolün hassasiyet sınırını aşan alanlar çıkarılır, alan adıyla birlikte.
   - Gizli alanın değeri olay kaydında zaten yoktur; webhook'ta o alan hiç görünmez.
   - Kısıtlı güvenlik verisi (`cmdb.ci_security_posture`) olay kaydına girmez.
   - İsteğe bağlı sınıf süzgeci alt sınıfları kapsar.

6. **Adres denetimi (SSRF).**
   - Adres yalnız `https` olabilir. Kullanıcı bilgisi ve parça kabul edilmez.
   - Ad çözülür ve **bütün** adresler denetlenir. Döngü, bağlantı yerel (bulut meta-veri), çoklu yayın, belirtilmemiş ve ayrılmış adresler her zaman reddedilir.
   - Özel ağ adresi yalnız ad kurum izin listesindeyse kabul edilir (`EVREN_WEBHOOK_ALLOWED_HOSTS`: tam ad veya `.alan` soneki).
   - Bağlantı denetlenen adrese sabitlenir; DNS yeniden bağlama ile ad sonradan başka adrese dönemez. Ad birden çok adrese çözülürse denetlenen adresler sırayla denenir; istek yalnız bağlantı kurulunca gider, tekrar teslim olmaz. Sertifika ve SNI ad üzerinden doğrulanır.
   - **Yönlendirme izlenmez:** 3xx başarısızlıktır. Yanıt gövdesi işlenmez; en çok 64 KB okunup atılır. Zaman aşımı 10 saniyedir.
   - API kayıt anında da aynı denetimi yapar ve yasak adresi hemen reddeder. Çözülemeyen ad kabul edilir ve teslimde yeniden denenir.

7. **Yeniden deneme, askıya alma, yeniden gönderme.**
   - 2xx dışındaki yanıt ve bağlantı hatası yeniden denenir. Bekleme 1, 2, 4 … dakikadır, en çok 60 dakika (üstel geri çekilme).
   - Bir başarısızlık o aboneliğin turunu durdurur. Sıra korunur ve alıcı yüklenmez.
   - Üst üste 10 başarısızlıkta abonelik **askıya** alınır. Yasak adres ya da açılamayan sır gibi kalıcı hatada hemen askıya alınır.
   - Askıya alınınca Platform operatörüne uyarı gider (`webhook_askida`, ADR-0040).
   - Duraklatılmış ve askıdaki abonelik **olay kaybetmez**: teslimler birikir, sürdürülünce sırayla gider. Olay kaydının saklama süresini aşan teslim "süresi doldu" olur.
   - Teslim geçmişinden elle **yeniden gönderme** yapılabilir. Aynı olaylar aynı kimliklerle gider.

8. **Hız sınırı ve saklama.**
   - Bir turda abonelik başına en çok 20 teslim (2.000 olay), toplam en çok 200 teslim gönderilir.
   - Teslim geçmişi türetilmiş veridir ve 30 gün tutulur (`metadata/retention.yaml`, `events.webhook_prune`). Bekleyen teslim ve yeniden gönderimin kaynağı silinmez.

9. **Yönetim ve iz.**
   - Platform operatörü yönetir (`platform/ops_admin`). Platform operatörü, Veri sorumlusu ve Denetçi görür.
   - Her değişiklik güvenlik olayıdır: `webhook_create`, `webhook_update`, `webhook_secret_rotate`, `webhook_ping` ve `webhook_resend`.
   - Sistem Durumu'nda "Olay abonelikleri" bileşeni şunları gösterir: etkin, duraklatılmış ve askıdaki abonelikler, bekleyen ve biriken teslimler, son 24 saat.

## Sonuçlar

- Dış sistemler Kafka'ya erişmeden, kendi rollerinin gördüğü kadarıyla, imzalı ve tekrar ayıklanabilir olay alır.
- Görev çalışanının işi büyür. Tur başına sınırlar teslimi yayar; görev çalışanı tek etkin örnek olduğu için ölçek, teslim sayısıyla sınırlıdır. Çok sayıda abonelikte ayrı bir teslim servisi düşünülür (bilinen sınır).
- Koşullu izinli sınıflar abonelikte görünmez. Yöneticinin bunu bilmesi gerekir; kılavuzda yazılıdır.
- `authz` kararı çekirdeğe taşındı (`evren_core.authz`). API, MCP ve görev çalışanı aynı kararı verir.

## Bilinen sınırlar

- Canlı ortamda (U10) gerçek alıcıyla kabul yapılmadı. Testler simülatör alıcıyla ve yerel TLS sunucusuyla yapıldı (imza, yönlendirme reddi, sertifika doğrulaması).
- Sır yenilemede eski ve yeni sır birlikte geçerli değildir. Alıcı yeni sırrı girene kadar imzayı doğrulayamaz; çoklu imza başlığı (Standard Webhooks) ileride eklenebilir.
- Görev, uyarı ve sağlık olayları henüz abone olunabilir değildir. Yalnız CI olayları gider.
- 410 (Gone) yanıtı ayrıca ele alınmaz, öteki hatalar gibi yeniden denenir.
