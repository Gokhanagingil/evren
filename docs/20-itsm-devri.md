# ITSM devri: Evren ile ITSM uygulaması arasındaki sözleşme (F4-13, Evren tarafı)

ITSM uygulamasını başka bir ekip yazıyor. Bu belge o ekibe Evren'in ne verdiğini, Evren'in ne beklediğini ve Evren'de
dondurulan süreç modülünün nasıl kaldırılacağını anlatır. Karar ADR-0095'tedir (kural 12): süreç kayıtları, onay, iş
süresi ve değişiklik riski ITSM'in işidir. Evren ITSM'e CI bilgisi, etki ve olay verir. Bu iş Evren'de O1 ile
dondurulmuştur (ADR-0096).

Evren tarafında kod değişikliği gerekmez. Aşağıdaki her yol bugün çalışır ve sınanmıştır. ITSM ekibi başlayınca yalnız
kayıtlar (tüketici adı, bağlayıcı belirteci, Entra uygulama kaydı) açılır.

## 1. Ne devrediliyor, ne Evren'de kalıyor

| Konu | Sahibi | Evren'de bugün |
|---|---|---|
| Olay, problem, değişiklik, talep kayıtları; onay; iş süresi; süreç tanımı | ITSM | Donmuş modül `itsm` (410 `devredildi`) |
| Değişikliğin risk düzeyi, onay kuralı, dondurma takvimi, değişiklik planı taslağı | ITSM | Donmuş modül `change` |
| CI kaydı, ilişkiler, kimlik, uzlaştırma | Evren | Açık |
| "Bu CI'da ne değişti?", etki, tek hata noktası | Evren | Açık (`/ci/{id}/recent-changes`, `/ci/{id}/impact`, `/ci/{id}/spof`) |
| Yetkisiz değişiklik tespiti (keşif ↔ onaylı değişiklik) | Evren | Açık; onaylı değişiklik kaydını ITSM'den okur (bölüm 3) |

## 2. Evren → ITSM: okuma

ITSM yalnız okur. CMDB'ye doğrudan yazamaz (kural 1).

1. **Veritabanından okuma (önerilen).** ITSM veritabanı Evren'in `share_v1` şemasını `postgres_fdw` ile bağlar: CI, ilişki,
   sınıf, seçim listesi, destek sonu, birleştirilen CI'ın yönlendirmesi (`ci_redirect`). Ayrıntı ve tüketici dosyası
   `docs/19-veri-paylasimi.md`. ITSM'in tüketici adı ve kapsamı (sınıflar, müşteri, emekli CI görünsün mü)
   `share_consumers.py apply` ile açılır.
2. **REST (anlık sorular).** `/api/v1` taşıyıcı belirteçle yalnız okunur. `rest` kapısından yalnız adı konmuş tüketici
   girer (ADR-0097; `EVREN_INTEGRATION_CONSUMERS_FILE`'a ITSM'in Entra istemci kimliği eklenir). ITSM'in en çok
   kullanacağı uçlar:
   - `GET /api/v1/identity/resolve`: olaydaki ad, FQDN, IP, seri ya da UUID'den CI bulur. Sonuç `bulundu`, `olası`,
     `belirsiz` ya da `bulunamadı` olur ve güven bilgisi taşır. Yazmaz (ADR-0109).
   - `GET /api/v1/ci/{sys_id}/impact`: CI'ın taşıdığı hizmetler ve kritiklik.
   - `GET /api/v1/ci/{sys_id}/recent-changes`: CI'da son günlerde ne değişti (keşfin gördüğü).
   - `GET /api/now/table/{tablo}`: ServiceNow uyumlu Table API (`table_api` kapısı); ServiceNow'u okuyan kod
     değişmeden Evren'i okur.
3. **Olaylar (itme).** İmzalı webhook aboneliği (ADR-0059, Standard Webhooks): `cmdb.ci.created.v1`,
   `cmdb.ci.changed.v1`, `evren.ci.merged.v1`, `evren.ci.unmerged.v1`, `evren.ci.split.v1`. ITSM, açık kaydının CI'ı
   birleştirilince `merged` olayıyla başvurusunu ana CI'a taşır. Sır döndürmede 24 saatlik geçiş vardır (R1.4).

**CI başvurusu `sys_id` iledir.** Evren'in `sys_id`'si ServiceNow'daki ile aynıdır (ilk yükleme). Birleştirilen CI
silinmez; `share_v1.ci_redirect` ve `merged` olayı ana CI'ı söyler.

## 3. ITSM → Evren: onaylı değişiklik

Evren'in yetkisiz değişiklik denetimi (ADR-0025) onaylı değişiklik penceresini ister. Bugün bu bilgi ServiceNow'dan
`ChangeManagement` rolündeki kaynakla gelir. ITSM canlıya geçince aynı rolde yeni bir veri kaynağı olur (ADR-0009). Kural
yazılmaz, ürün adı geçmez:

1. Veri kaynakları ekranında `ChangeManagement` rolüyle yeni kaynak açılır (ör. "ITSM değişiklikleri"); önce `shadow`.
2. ITSM, bağlayıcı belirteciyle (ADR-0017) alım geçidine iki ServiceNow tablosu biçiminde kayıt gönderir:
   - `change_request`: numara, durum, onay durumu, tür, planlanan başlangıç ve bitiş, uygulama başlangıcı ve bitişi.
   - `task_ci`: değişiklik ↔ CI (`ci_item` = Evren `sys_id`).
   İzinli sütunlar ve değer denetimi `evren_core.reference` (`CHANGE_TABLES`) içindedir; uymayan satır gerekçeyle reddedilir.
3. Gölgede Evren iki kaynağı karşılaştırır. Tutarlıysa yeni kaynak `active`, ServiceNow değişiklik kaynağı `retiring` →
   `retired` olur.

Değişiklik kaydını Evren yalnız okur; riskini hesaplamaz, onaylamaz, kapatmaz.

## 4. Evren'de donmuş verinin taşınması

Donmuş modülün verisi silinmez: `itsm.task`, `itsm.task_ci`, `itsm.sys_journal_field`, `itsm.sysapproval_approver`,
`itsm.task_sla`, `itsm.sys_audit`. Tablolar ServiceNow adlarını ve alanlarını kullanır. Bu sayede ITSM'in içe aktarması
ServiceNow'dan taşımayla aynı eşlemeyi kullanabilir.

Taşıma aracı ITSM ekibinin içe aktarma biçimi belli olunca yazılır (izlek I1). Bugün yazılmaz, çünkü biçim bilinmiyor.
Test kurulumunda bu tablolarda yalnız sentetik kayıt var. Üretimde modül hiç açılmadığı için tablolar boş olmalıdır. Doğrulama:
`SELECT count(*) FROM itsm.task` sonucu 0 ise taşınacak veri yoktur ve yalnız kaldırma yapılır.

## 5. ITSM ekibinden istenenler

- Entra uygulama kaydı ve istemci kimliği. Bunlar `rest` (ve gerekiyorsa `table_api`) kapısına tüketici olarak eklenir.
  Belirteçteki kapsam `Evren.Access` olmalıdır (R1.3).
- FDW tüketici adı, hangi sınıfları ve müşterileri okuyacağı, emekli CI'ı görüp görmeyeceği.
- Webhook alıcı adresi. Adres HTTPS ve kurum içi olmalı, imza doğrulanmalı, olay kimliğiyle tekrar ayıklanmalıdır.
- Değişiklik kayıtlarını gönderen iş için bağlayıcı belirteci isteği (Veri kaynakları → Kimlik ver).
- Canlıya geçiş tarihi. Kaldırma planı bu tarihe göre yürür.

## 6. Kaldırma planı (ITSM canlıya geçince)

1. Değişiklik kaynağı geçişi (bölüm 3) tamamlanır; ServiceNow değişiklik kaynağı `retired`.
2. `itsm.task` boşsa (ya da taşındıysa) `evren_core.handover.MODULES` içinden `itsm` ve `change` çıkarılır. Rotalar,
   sayfalar, MCP araçları (`change_risk`, `draft_change_plan`), politikalar (`sla`, `change_risk`) ve testleri tek
   değişiklikle kaldırılır.
3. `itsm` şeması bir göçle salt okunur arşive alınır. Saklama süresi dolunca `tools/backup.py history-archive` ile
   arşivlenip kaldırılır. Denetim izinin `itsm` akışındaki mühürler doğrulanabilir kalır.
4. `docs/adr/0096` ve bu belgeye "kaldırıldı" notu düşülür.

## 7. Kabul ölçütleri

- ITSM, bir olaydaki sunucu adından `identity/resolve` ile doğru CI'ı bulur. Emekli adaş elenir.
- ITSM'in FDW sorgusu yalnız kendi kapsamındaki CI'ları görür. Kapsam dışındaki tabloya erişim reddedilir.
- Birleştirilen CI'a başvuran açık ITSM kaydı `merged` olayıyla ana CI'a taşınır.
- ITSM'den gelen onaylı değişiklik penceresindeki keşif değişikliği "yetkisiz" sayılmaz. Pencere dışındaki sayılır.
- Gölge dönemde iki değişiklik kaynağının kayıt sayıları ve CI bağları tutarlıdır.
