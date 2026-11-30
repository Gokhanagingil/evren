# ADR-0051: ServiceNow'da elle yapılan değişikliklerin çekilmesi — yankı ayrımı, alan sahipliği, önce çek sonra yaz

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.4; plan F1-12)

## Bağlam

Geçiş döneminde Evren ana kaynaktır, ServiceNow CMDB replikadır (docs/05, ADR-0042). Kullanıcılar bir süre daha CI'ları ServiceNow formunda düzenleyecek. ServiceNow CMDB kaynağı (ITSM rolü) bu kayıtları artımlı çekiyordu, ama üç sorun vardı:

1. **Yankı.** Evren'in replikaya yazdığı değerler de bir sonraki çekmede ServiceNow kaydı olarak geri geliyor. İnsan düzenlemesinden ayırt edilemiyor ve replika Evren'i besleyen bir kaynak gibi davranıyordu.
2. **Sessiz sapma.** Kişi, Evren'in yönettiği bir alanı (ör. keşfin bildirdiği işletim sistemi) ServiceNow'da değiştirirse uzlaştırma bu değeri almaz; doğrusu budur. Ancak golden record değişmediği için sn-sync yeniden itmiyordu. Replika yanlış değeri taşımaya devam ediyor, kimse de görmüyordu.
3. **Yarış.** Başka bir alan değişince sn-sync CI'ı yeniden itiyordu. Kişinin ServiceNow'da yaptığı ve Evren'in henüz çekmediği düzenlemenin üzerine yazabiliyordu; bu sessiz veri kaybıdır.

ServiceNow tarafında iş kuralı, ACL veya görev alanı değişikliği yapılmaz (kural 11).

## Karar

1. **Yankı, son güncelleyenden ayrılır.**
   - ServiceNow CMDB istemcisi `sys_updated_by` ve `sys_updated_on` alanlarını da çeker. Eşleme bunları kaynak kaydına `sn_updated_by` ve `sn_updated_on` olarak taşır.
   - Son güncelleyeni Evren'in entegrasyon kullanıcısı (`metadata/sn_sync.yaml` → `integration_user`) olan, Evren'e bağlı kayıt yankıdır. Kaynak kaydının değerleri değişmez, golden record değişmez. Kayıt yalnızca "görüldü" sayılır (çalışma sayacı ve devre kesici için).
   - Replikayı geri okuyan kaynak `replica_data_source` ile belirtilir; doğrulayıcı onun ITSM rolünde olmasını ister.
2. **İnsan değişikliği uzlaştırmadan geçer; hangi alanın nerede yönetileceğini uzlaştırma kuralları belirler.** Yalnızca replikaya en az bir kez itilmiş CI'da, kaydın değerleri her zamanki yoldan uzlaştırılır.
   - İnsanın değiştirdiği replika alanları şöyle bulunur: gelen değer kaynağın önceki kaydından da Evren'in bugünkü değerinden de farklı. İkinci koşul, Evren'in son çekmeden sonra ittiği değeri insan düzenlemesi saymamak içindir.
   - Bu alanlar `sync.sn_edit`'e yazılır (göç 0050):
     - `accepted` — ServiceNow bu alanda kazanır (ör. destek grubu; geçiş döneminde ITSM önceliği). Değer Evren'e alınmıştır.
     - `reverted` — alanı başka bir kaynak yönetir (ör. işletim sistemi: keşif). Evren değeri kalır, kazanan kaynak kayda geçer.
   - Kimlik çelişkisi yaratan değişiklik (Linux sunucuda işletim sistemini "Windows" yapmak) her zamanki gibi eşleştirme kuyruğuna gider (kural 7). Değişiklik kaydı açılmaz; insan karar verir.
   - Kayıtlar silinmez ve değişmez; tetikleyici yalnızca geri yazılma anının bir kez işlenmesine izin verir.
3. **Geri yazılacak değişiklik replikaya yeniden itilir.** sn-sync, açık `reverted` kaydı olan CI'ı içerik özeti aynı olsa da aday sayar ve iter; yazınca `repushed_at` işlenir. Böylece replikadaki sapma bir sonraki turda düzelir.
4. **Önce çek, sonra yaz.**
   - sn-sync var olan bir ServiceNow kaydını güncellemeden önce, gönderilecek kayıtların son güncelleyenini ve zamanını tek Table API sorgusuyla okur (`sys_idIN…^sys_updated_by!=<entegrasyon kullanıcısı>`, yalnızca `sys_id` ve `sys_updated_on`).
   - ServiceNow'daki değişiklik Evren'in son çektiği zamandan (`sn_updated_on`; yoksa son itme anı) yeniyse itme 10 dakika ertelenir: "ServiceNow'da henüz çekilmemiş elle değişiklik var; önce Evren'e çekilir, sonra yazılır".
   - Artımlı çekme araya girer, uzlaştırma kimin kazanacağına karar verir, sonra yazılır.
   - İki zaman da yoksa (eski kurulum) engellenmez. Saniye hassasiyetinde eşitlik, çekilen zamanla "görüldü", itme anıyla "belirsiz" (ertele) sayılır.
5. **Görünürlük.**
   - CI ayrıntısında "ServiceNow'da elle değişiklikler" bölümü: alan, ServiceNow'daki değer (başvuru adıyla), sonuç, Evren değeri ve onu yöneten kaynak, kim, ne zaman.
   - SN replikası sayfasında son 7 günün özeti ("N Evren'e alındı, M Evren değeriyle düzeltildi") ve son kayıtlar.
   - Kayıtları uzlaştırıcı yazar, sn-sync yalnızca geri yazılma anını işler, API ve denetçi okur.

## Sonuçlar

- Replika Evren'i beslemez; geçiş döneminde ServiceNow'daki insan değişiklikleri kaybolmaz.
- ServiceNow'un yönettiği alandaki değişiklik Evren'e alınır, Evren'in yönettiği alandaki değişiklik düzeltilir ve görünür olur. Alan sahipliğini tek yer, uzlaştırma kuralları belirler. ServiceNow'da bir alanı yönetmeyi bırakmak (ör. destek grubunu Evren'e almak) yalnızca uzlaştırma kuralında ITSM'i kaldırmaktır (kural merkezinden değişiklik setiyle, K1.2).
- sn-sync ServiceNow'dan da okur: aynı entegrasyon kullanıcısıyla `cmdb_ci` üzerinde yalnızca `sys_id`, `sys_updated_on` ve `sys_updated_by` (tehdit modeli docs/06).
- `sys_updated_by` bir kişinin kullanıcı adıdır. Değişikliğin kim tarafından yapıldığını göstermek için `sync.sn_edit` ve kaynak kaydında tutulur; başka kişisel veri alınmaz.
- Sınırlar:
  - Değişiklik ServiceNow'un kayıt düzeyindeki son güncelleyeninden anlaşılır. Aynı çekme aralığında kişi düzenleyip Evren de iterse son güncelleyen Evren görünür; önce-çek kuralı bu durumda itmeyi zaten erteler.
  - Alan düzeyinde ServiceNow geçmişi (`sys_audit`) okunmaz.
  - Elle değişiklikten kişiye bildirim gitmez; yalnızca CI ayrıntısında ve replika sayfasında görünür (bildirim türü eklenebilir, F1-15 kapsamı).
  - Entegrasyon kullanıcısının adı kurum hesabıyla canlı kabulde (U10) eşitlenir. Simülatörle sınandı; gerçek ServiceNow kabulü değildir.
