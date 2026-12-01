# ADR-0061: GRC Platformu entegrasyonu — CMDB okuma ve kontrol kanıtı aktarımı

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (A1.5; plan F2-08). GRC'deki kontrollerin seçimi ve Entra uygulama kaydı kurumun kararıdır (U10).

## Bağlam

GRC Platformu (`github.com/Gokhanagingil/tedarik`) iki yoldan Evren'e bağlanacaktı. Her ikisinin GRC tarafı zaten var:

- **CMDB modülü** ServiceNow'u Table API ile okur (`tedarik/servicenow.py`, `modules/cmdb.py`).
  - `sysparm_display_value=all` ile çalışır: sahip, destek grubu, konum ve üretici adlarını görünen değerden alır.
  - İlişkileri `type.nameIN…` dot-walk sorgusuyla süzer.
  - Artımlı okur: `sys_updated_on` filigranı. Tam senkronda görünmeyen kaydı eskimiş işaretler.
  - Alan ve değer eşlemesi GRC'nin kendi politikasındadır (`cmdb.servicenow`).
- **Otomatik kontroller** sonucu makine anahtarıyla (`X-API-Key`) yazar.
  - Uçlar: `POST /api/tdr/executions` ve kanıt dosyası için `POST /api/tdr/evidence/upload`.
  - Kurallar: yalnız `execution_mode=automatic` kontrole yazılır; `idempotency_key` kullanılır; `collection_status` `partial` ya da `error` ise sonuç yalnız `inconclusive` olabilir; başarısız sonuç bulgu açar.

Evren tarafında eksik olanlar:

1. **Table API GRC'nin isteğini karşılamıyordu.** Görünen değer ve dot-walk reddediliyordu (ADR-0044). GRC'nin senkronu Evren'e yalnız adres değiştirerek bağlanamazdı.
2. **Kontrol sonuçları GRC'ye gitmiyordu.** GRC Kontrolleri sayfası yalnız önizlemeydi. Belge (docs/08) sonucu "kurum MCP uygulaması veya GRC zamanlayıcısı çalıştırır" diyordu; oysa GRC'de dış bir adresten sonuç çeken bir zamanlayıcı yoktur.
3. **Kampanya ve kalite kuralı sonuçları kanıt olarak aktarılmıyordu.** Bu F1-25 ve F1-09'un kalan işiydi.
4. **Kontrol hesabı API'ye gömülüydü.** Gönderimi yapacak görev çalışanı aynı hesabı kullanamıyordu.

## İtirazlar: önerilen ama yapılmayanlar

- **CMDB modülünü olay aboneliğiyle (webhook, ADR-0059) beslemek.** GRC'de webhook alıcısı yoktur; özel geliştirme gerekirdi. GRC'nin senkronu zaten artımlı, eskimiş kaydı işaretliyor ve kendi eşlemesini kullanıyor. Table API ile okumak GRC'de kod değişikliği istemez. Webhook ancak GRC'de gerçek zamanlılık gerekirse düşünülür.
- **GRC'nin CMDB itme ucunu (`/api/tdr/cmdb/cis/bulk`) Evren'den çağırmak.** Evren'in, GRC'nin sözlüğüne (`ci_class`, `environment` …) ikinci bir eşleme tutması gerekirdi. Bu eşleme GRC'nin politikasında zaten var. Tek eşleme, iki eşlemeden iyidir.
- **Sonucu kurum MCP uygulamasının çekip GRC'ye yazması.** Araya üçüncü bir sistem girer; kanıtın bütünlüğü üç yerde korunmak zorunda kalır. Evren sonucu doğrudan yazar. "MCP veri aktarımı için kullanılmaz" kuralıyla da uyumludur.
- **Salt okunur makine hesabı için Evren'de yeni bir yerel kimlik türü (kalıcı belirteç).** Entra uygulama kaydı ve `Evren.Reader` uygulama rolü yeterlidir; Evren bunu zaten doğruluyor (ADR-0043, ADR-0044). Yeni bir kimlik türü açılmadı.

## Karar

1. **Table API'de görünen değer ve sınırlı dot-walk** (`sn_table.py`).
   - `sysparm_display_value=true|all`. Görünen değerler:
     - referans için hedef kaydın adı;
     - seçim alanı için etiket;
     - sınıf için sınıf etiketi.
   - Okunamayan CI'ın adı görünen değerde de gösterilmez.
   - Dot-walk tek düzeydir; hedef ilişki türü veya referans tablosudur (`type.name`, `owned_by.user_name`).
     - Gizli sütuna (kişi e-postası) dot-walk ile de ulaşılmaz.
     - CI'a dot-walk yoktur: CI'ın görünürlüğü sınıf ve koşulla süzülür, alt sorgu bu süzgeci taşıyamaz.
   - Sözleşme testi GRC istemcisinin birebir isteğini ve okuma kurallarını kopyalar.

2. **Kontroller tek yerde değerlendirilir** (`evren_core.controls`). API'deki sayfa ile görev çalışanının gönderimi aynı hesabı kullanır.
   - **Hazır kontroller (CMDB-01…06):** örnek büyüklüğü ve istisna sayısıyla. Emekli CI'lar artık kapsam dışıdır.
   - **Kalite ve uyum kuralları:** son tamamlanan çalışma; açık bulgu istisnadır. Kesin olmayan çalışma `inconclusive` olur.
   - **Kampanyalar:** sonuçlanmış son çalışma. Görevlerin hepsi kapandığında veya süre dolduğunda çalışma sonuçlanmış sayılır. Doğrulanmayan her CI istisnadır.

3. **Bağ** (`gov.grc_link`): bir Evren kontrolü bir GRC otomatik kontrolüne bağlanır.
   - İki yönde de tekildir: aynı GRC kontrolüne iki kaynak çelişen sonuç yazamaz.
   - Sıklık günlük, haftalık veya aylıktır. Kampanya sonucu çalışma başına bir kez gider.
   - Bağı Platform operatörü kurar. Her değişiklik gerekçe ister ve güvenlik olayı yazar.
   - GRC'deki etkin otomatik kontrollerin listesi görev çalışanınca okunur ve panelde seçim listesi olur. GRC elle yürütülen kontrole makine sonucu yazdırmaz.

4. **Teslimi görev çalışanı yapar** (tek etkin örnek, ADR-0057). Sırası:
   1. Sonuç değiştirilemez kanıt anlık görüntüsü olarak sabitlenir: `insight.evidence_snapshot`, tür `grc_control`, salt ekleme, SHA-256.
   2. Kanıt dosyası GRC'ye yüklenir. GRC'nin döndürdüğü özet Evren'deki özetle aynı olmalıdır; değilse sonuç gönderilmez.
   3. Sonuç gönderilir: `evidence_ids` ile birlikte; `provenance.evidence_snapshot` içinde kimlik, özet ve Evren bağlantısı bulunur.

   Gönderim kuralları:
   - İki istek de işlem anahtarı taşır. Yanıtı kaybolan istek aynı anahtar ve aynı içerikle yeniden gönderilir; GRC'de ikinci kayıt oluşmaz.
   - Geçici hatada üstel geri çekilme uygulanır, en çok 10 deneme yapılır.
   - Kalıcı hata "reddedildi" olur ve nedeniyle görünür: kontrol otomatik değil, içerik çakışması, özet uyuşmazlığı.
   - Kanıt içeriği kayıtlı özetle uyuşmazsa (kurcalanmış) gönderilmez.

5. **Kurcalamanın görülmesi:**
   - Evren'de kanıt salt eklenir; tetikleyici sahibi de engeller.
   - Gönderilmiş teslimin içeriği değişmez ve silinmez.
   - GRC'de kontrol sonucu ve dosya özeti değiştirilemez.
   - Gönderim geçmişi iki sistemdeki özetin aynı olduğunu gösterir.
   - Kanıt indirme ucu (`/api/v1/grc/evidence/{id}`) içerik özetle uyuşmazsa 409 döner ve güvenlik olayı yazar.

6. **GRC makine anahtarı** yalnız görev çalışanındadır.
   - Dosyadan, her istekte okunur; değiştirmek yeniden başlatma istemez.
   - Günlüğe ve hata iletisine yazılmaz.
   - API GRC'ye bağlanmaz.
   - Yönlendirme izlenmez: urllib yönlendirmede özel başlıkları yeni adrese de gönderir. Bu incelemede, öteki giden istemcilerin (ServiceNow, kaynaklar, OpenSearch) de yönlendirmeyle kimlik başlığını başka adrese taşıyabildiği bulundu; onlar artık yalnız aynı kökende yönlendirme izler.

## GRC tarafında yapılması gerekenler (öneri)

Hiçbiri GRC'de kod değişikliği gerektirmez.

- **CMDB senkronu:**
  - `TEDARIK_SN_INSTANCE` Evren'in adresi olur; `TEDARIK_SN_TOKEN_FILE` belirteç dosyasını gösterir.
  - Entra'da GRC için bir uygulama kaydı açılır. Evren API'sinin `Evren.Reader` uygulama rolü verilir (yönetici onayı).
  - Erişim belirteci yaklaşık bir saat geçerlidir. GRC sunucusunda belirteç dosyasını 30 dakikada bir yenileyen zamanlanmış bir iş çalışır (istemci kimlik bilgisi akışı; sır dosyada; örnek docs/08).
  - GRC belirteç dosyasını her senkronda yeniden okur; bu yüzden kodu değişmez.
  - İsteğe bağlı iyileştirme (GRC geliştirmesi): Table API istemcisine, MCP istemcisindeki istemci kimlik bilgisi sağlayıcısı bağlanırsa zamanlanmış iş gerekmez.
- **Eşleme politikası (`cmdb.servicenow`):**
  - Kurumun ServiceNow'daki `u_` alanları Evren'de yoktur: yaşam sonu, son yama, eksik kritik yama, son açılış. Bu yüzden GRC'nin yaşam sonu, yama ve açılış süresi kuralları Evren'den beslenmez. ServiceNow'un davranışıyla aynı şekilde, bilinmeyen alan sessizce atlanır.
  - Yaşam sonu bilgisi Evren'de yaşam sonu radarıyla (Z1) alan olarak gelecek.
  - Yama ve maruziyet bilgisi kısıtlı veridir; ham Defender verisi Table API'ye açılmaz. ADR-0062'de karara bağlandı: GRC'nin "eksik kritik yama" kontrolü CMDB-07'ye (yalnız sayılar) bağlanır, `u_` yama kuralı Evren kaynağında kapatılır.
  - `busines_criticality` ServiceNow'daki gibi yalnız hizmet sınıflarındadır.
- **Otomatik kontroller:**
  - GRC'de, Evren'den sonuç alacak kontroller `execution_mode=automatic` tanımlanır.
  - GRC'nin makine anahtarı (en az 32 karakter) Evren görev çalışanının sır dosyasına konur.
- **Denetçi için:** GRC'deki sonucun `provenance.evidence_snapshot.url` bağlantısı Evren'de Denetçi rolüyle açılır. İndirilen dosyanın özeti GRC'deki dosya özetiyle karşılaştırılabilir.

## Sonuçlar

- GRC'de ve ServiceNow'da özel geliştirme gerekmez. Kural 11 ve "önce kurumun var olanı" ilkesiyle uyumludur.
- Hazır kontrollerin tanımında değişiklik var: emekli CI'lar artık kapsam dışıdır. Bu, emekli sunucunun "izlenmiyor" diye başarısızlık üretmesini önler.
- Bir GRC kontrolüne yalnız bir Evren kontrolü bağlanır. Birden çok Evren kontrolünü birleştirmek GRC'nin kontrol-gereksinim eşlemesinin işidir.

## Bilinen sınırlar

- GRC Platformu ve Entra ile canlı kabul yapılmadı (U10). Testler GRC'nin kurallarını taşıyan bir simülatörle yapıldı: makine anahtarı, otomatik kontrol, işlem anahtarı, kısmi veri, bulgu tekrarı.
- GRC'nin makine anahtarı tek ve geniştir (GRC'nin modeli): Evren'e verilen anahtar GRC'deki diğer makine işlemlerini de (SLA ölçümü, CMDB itmesi) yapabilir. GRC'de makine kimliğinin kapsamının daraltılması önerilir (GRC geliştirmesi, ileride).
- Kanıt listesi en çok 500 CI'dır; toplam sayı ayrıca gider.
- Kampanya sonucu, çalışma sonuçlanınca bir kez gider. Sonuçlanmadan önce ara sonuç gönderilmez.
