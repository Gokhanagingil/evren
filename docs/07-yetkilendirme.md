# 07 · Rol ve yetki matrisi

Model: **RBAC + ABAC + alan hassasiyeti + görevler ayrılığı**. Tohum: `db/migrations/0002_iam_seed.sql`. Rol atamaları ve koşullu izinlerin koşulları arayüzde "Yönetim → Kullanıcılar ve Roller" ekranından yönetilir (F1-10; ADR-0034, ADR-0054).

## Boyutlar

Bir izin şu boyutlardan oluşur:

- **Rol:** Entra grubuyla eşlenir.
- **Kaynak:** sınıf adı (alt sınıflara kalıtılır), `cmdb_rel_ci`, `match_queue`, `schema`, `rules`, `iam` veya `*`.
- **İşlem:** `read`, `create`, `write`, `delete`, `merge`, `split`, `review_match`, `ingest`, `schema_draft`, `schema_approve`, `rules_admin`, `iam_admin`, `audit_read`, `audit_review` (0034, ADR-0039: mühür doğrulama ve dönem incelemesi kaydı; Denetçi), `ops_admin` (0035, ADR-0040: `platform` kaynağında; platform uyarısını gerekçeyle onaylama, bildirim yönlendirmesi, sınama bildirimi; Platform operatörü ve Platform yöneticisi), `replica_admin` (0036, ADR-0042: `platform` kaynağında; ServiceNow replikasının modu — kapalı/gölge/etkin —, kapsamı, bekletilen toplu itmenin onayı ve çelişki kararı; Konfigürasyon yöneticisi ve Platform yöneticisi; replikayı `platform` okuma izni olanlar da görür), `connector_read`, `connector_admin` (0018: bağlayıcı kimlikleri ve çalışmayı açan kimlik; sır hiçbir zaman gösterilmez. 0019, ADR-0021: `connector_read` bağlayıcı örneklerini ve çalıştırma isteklerini de gösterir; `connector_admin` ile "şimdi çalıştır", istek iptali, kimlik verme — belirteç bir kez — ve kimlik iptali), `create` (`cmdb_ci` ve alt sınıfları; ADR-0026: elle CI oluşturma isteği, Konfigürasyon analisti; kök sınıfta açılmaz), `attest` (0025, ADR-0027: CI sahibi rolü; izin tek başına yetmez, kişi CI'ın `owned_by`/`managed_by` alanındaki kullanıcı olmalıdır — kendi CI'ını onaylar veya gerekçeyle reddeder; Veri sorumlusu başkası adına onay veremez), `retire` (0026, ADR-0028: Veri sorumlusu eskime önerisinde CI'ı gerekçeyle emekliye ayırır veya korur; emekliye ayırma yalnızca aday aşamasında; CI silinmez), `anomaly_review` (0021, ADR-0025: Veri sorumlusu yetkisiz değişiklik anomalisini "incelendi" veya gerekçeli "yanlış alarm" olarak işaretler ya da yeniden açar; "kapandı" durumunu yalnızca uzlaştırıcı verir; karar `audit.security_event`'e yazılır).
- **Alanlar:** liste; NULL tüm alanlar demektir.
- **En yüksek hassasiyet:** `public` < `internal` < `confidential` < `restricted`. Alanın `sys_dictionary.sensitivity` değeriyle karşılaştırılır.
  Kısıtlı güvenlik duruşu (`cmdb.ci_security_posture`, ADR-0023) CI ayrıntısında yalnızca sınıf için `read` yetkisi `restricted` olan rollere (Güvenlik okuyucu, Denetçi, break-glass) döner; her gösterim `audit.security_event`'e `restricted_read` olarak yazılır.
- **Koşul (ABAC):** satır düzeyi; izin yalnızca koşulu sağlayan CI'da geçerlidir. Örnek: `{"field": "support_group", "op": "in", "value": "$user.groups"}`. Ayrıntı aşağıda ("Koşullu izinler", ADR-0054).
- **Etki:** `allow` / `deny`. Çakışmada `deny` kazanır.

## Matris (tohum)

| Rol | CI okuma | CI yazma | İlişki | Eşleştirme | Kurallar | Şema | IAM | Denetim izi | Kısıtlı alan | Bağlayıcılar | Sistem durumu |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Okuyucu | ✓ | — | okuma | — | — | — | — | — | — | — | — |
| CI sahibi | ✓ | yönetişim alanları, **yalnızca kendi destek grubu** | okuma | — | — | — | — | — | — | — | — |
| Konfigürasyon analisti | ✓ | ✓ (Manual kaynağı) | oluştur/sil (Manual) | — | — | — | — | — | — | — | — |
| Eşleştirme analisti | ✓ | — | okuma | karar, birleştir, ayır | — | — | — | — | — | — | — |
| Veri sorumlusu | ✓ | — | okuma | — | istisna kaydı¹ | — | — | — | — | görme + yönetim | ✓ |
| Şema tasarımcısı | ✓ | — | — | — | — | taslak | — | — | — | — | — |
| Şema onaylayıcı | ✓ | — | — | — | — | onay/yayın | — | — | — | — | — |
| Güvenlik okuyucu | ✓ | — | okuma | — | — | — | — | — | ✓ | — | — |
| Denetçi | ✓ (tümü) | — | okuma | — | — | — | — | ✓ | ✓ | görme | ✓ |
| Yetki yöneticisi | — | — | — | — | — | — | ✓ | — | — | — | — |
| Platform operatörü | — | — | — | — | — | — | — | — | — | — | ✓ |
| Konfigürasyon yöneticisi | ✓ | — | okuma | — | — | — | — | — | — | — | — |
| Talep eden (kişi adına okuyan uygulama; ADR-0064) | **yalnızca sahibi, yöneticisi, atananı olduğu veya destek grubundaki CI'lar**; hizmet ve iş uygulaması listesi | — | — | — | — | — | — | — | — | — | — |
| Platform yöneticisi (break-glass) | ✓ | düzenleme (oluşturma yok)² | okuma² | — | — | — | — | — | ✓ | — | ✓ |
| Entegrasyon hesabı (makine) | ✓ | — | — | — | — | — | — | — | — | — | — |
| sn-sync (makine, ServiceNow replikası) | ✓ | — (yalnızca eşleme ve çalışma kaydı; ServiceNow'a IRE ile yazar) | okuma | — | — | — | — | — | — | — | — |

¹ Kural **değişikliği** (tanımlama, uzlaştırma, tazeleme, eskime) değişiklik setiyle yayınlanır: Şema tasarımcısı hazırlar,
Şema onaylayıcı yayınlar. Veri sorumlusu kuralları ve etkilerini görür, kural istisnalarını (öznitelik engeli, kayıt yok
sayma, birleştirme yasağı) kaydeder ve kaynakların yaşam döngüsünü yönetir. (C1.10'da tablo koddaki izinle eşitlendi.)

² Break-glass rolü bütün sınıflarda okur ve elle düzenleme isteği yazar (`*`/`read`, `*`/`write`); CI oluşturma ve ilişki
ekleme/kaldırma Konfigürasyon analistinin iznidir (`cmdb_ci`/`create`, `cmdb_rel_ci`/`create`, `delete`). Acil durumda
ilişki gerekiyorsa Yetki yöneticisi Konfigürasyon analisti rolünü süreli verir; her kullanım denetim izindedir.

Süreç uzmanı (`evren_itsm_agent`, E1.1, ADR-0077) CMDB izinlerinin yanında **süreç kayıtlarını** (`task`) okur ve yazar: kayıt açar, günceller, durumunu izinli geçişlerle değiştirir (E1.2), iş notu ve yorum ekler. CMDB okuması Okuyucu rolünden gelir. Süreç kayıtlarını ayrıca Denetçi okur. CMDB okuyucusu süreç kayıtlarını görmez, çünkü olay kayıtları kişisel bilgi taşıyabilir.

Onaylayıcı (`evren_approver`, E1.3, ADR-0079):

- Okuyucu rolünü kapsar ve süreç kayıtlarını okur.
- Onay satırlarında karar verir (`approval/write`); kaydı değiştiremez.
- Grup satırında yalnız grubun üyesi karar verir. Üyelik ServiceNow grup üyeliğinden ya da Entra grubunun eşlendiği
  gruptan gelir (iş yönlendirmesi; ServiceNow üyeliği rol vermez, ADR-0091).
- Kaydı açan, onaya gönderen ve kayda atanan kişi onaylayamaz (dört göz).

İş süreleri (E1.4, ADR-0080; `itsm.task_sla`) süreç kaydının parçasıdır ve aynı `task` izniyle okunur. Yazanlar:

- API olayları yazar (bağlama, duraklatma, tamamlama).
- Görev çalışanı yalnız uyarı ve ihlal işaretini ve hedef anlarını yazar; satır ekleyemez, aşamayı değiştiremez.
- Süre tanımları kurum politikasıdır: Politika yöneticisi taslak açar, başkası onaylar.

Değişiklik geçmişi (E1.5, ADR-0082; `itsm.sys_audit`):

- Süreç kaydını okuyan (`task/read`: Süreç uzmanı, Denetçi) kayıt panelinde ve `/records/{numara}/history`'de okur.
- Denetim İzi sayfasında `itsm` akışı `audit_read` ile görünür; süreç kaydı okuma izni yoksa değerler gizlenir.
- Kimse yazamaz: satırları veritabanı tetikleyicileri yazar. API, görev çalışanı ve arşiv aracı yalnız okur; arşiv
  aracı süresi dolan dönemi yalnız `audit.history_purge` ile kaldırır.

Süreç tanımı (E1.4b, ADR-0081):

- Süreç kayıtlarını okuyanlar (Süreç uzmanı, Denetçi) ve şema rolleri görür.
- Değişikliği Şema tasarımcısı hazırlar (`schema_draft`), Şema onaylayıcısı onaylar ve yayınlar (`schema_approve`).
- Hazırlayan onaylayamaz. Süreç uzmanı ve Politika yöneticisi süreç tanımını değiştiremez.

## Koşullu izinler (ABAC; S1.6, ADR-0054)

Koşullu izin kaynağın geneline değil, koşulu sağlayan kayda verilir. Dil `evren_core.abac` modülündedir:

- **Karşılaştırma:** `{"field": alan, "op": işlem, "value": değer}`. Alan yalnızca sözlükten çözülür (`metadata_field_resolver`); SQL'e ham girmez, değerler parametredir.
- **İşlemler:** `eq` (eşittir), `ne` (eşit değildir), `in` (şunlardan biridir), `not_in` (şunlardan biri değildir), `empty` (boştur), `not_empty` (doludur).
- **Değer:** sabit (metin, sayı, mantıksal), en çok 50 sabitlik liste veya kişinin niteliği: `$user.sys_id` (kişinin kendisi), `$user.groups` (grupları; yalnızca `in`/`not_in` ile), `$user.department` (departmanı).
- **Birleşim:** `{"all": [...]}` (hepsi) ve `{"any": [...]}` (en az biri); en çok 3 düzey ve 10 karşılaştırma.
- **Kişinin grupları:** ServiceNow grup üyelikleri (`ref.sys_user_grmember`, etkin gruplar; C1.9d'den beri alımla gelir) ile oturumdaki Entra gruplarının eşlendiği gruplar (`ref.sys_user_group.entra_group_id`).
- **Grup üyeliği ve rol (ADR-0091):** ServiceNow'dan alınan üyelik koşullu izinde (`$user.groups`), iş yönlendirmesinde ("grubumun görevleri", onay satırı, bildirim) sayılır; **rol vermez**. Gruba bağlı rol yalnız Evren'de girilen ya da kimlik sağlayıcıdan (Entra; F1-42) gelen üyelikle kazanılır. Böylece ServiceNow'daki bir grup değişikliği Evren'de yetki yükseltemez.
- **Güvenli varsayılan:** kişinin Evren'de kaydı yoksa veya nitelik bilinmiyorsa karşılaştırma sağlanmaz. Bozuk koşul izin vermez. Boş alan "eşittir" ile eşleşmez; "eşit değildir" ve "şunlardan biri değildir" boş alanda sağlanır.

Uygulama:

| Yer | Davranış |
| --- | --- |
| CI listesi (`/api/v1/ci`), arama, Table API (tablo, tekil kayıt) | Koşul SQL satır süzgecidir. Koşulsuz okunan alt sınıflar olduğu gibi, reddedilen alt sınıflar hiç görünmez. Alanlar koşullu izinlerin en dar hassasiyetiyle gösterilir. |
| CI ayrıntısı, MCP `get_ci` | Kayda göre karar; koşulu sağlamayan CI 403 (denetim izinde `reason: condition`). İlişki, bağımlı ve başvuru listelerinde okunamayan komşunun adı gösterilmez. |
| Table API `cmdb_rel_ci` | İlişkinin iki ucu da okunabilmelidir. |
| Elle düzenleme | Koşul değişiklikten önce **ve sonra** sağlanmalıdır: kişi CI'ı yetkisinin dışına taşıyamaz (`reason: condition_after`). İznin `fields` listesi varsa yalnızca o alanlar yazılır. |
| Koşula duyarlı olmayan uçlar (ör. ilişki haritası, zaman çizelgesi, etki analizi) | Koşullu izni ret sayar (güvenli varsayılan); koşulsuz okuma izni gerekir. |

Python kararı (`evaluate`) ile SQL süzgeci (`compile_sql`) aynı anlamı taşır; PostgreSQL'de aynı CI'ları seçtikleri sınanır.

**Panelden yönetim.** "Roller ve yetkiler" sekmesindeki "Koşullu izinler" bölümü her koşulu Türkçe cümlesiyle gösterir. Yetki yöneticisi CI sınıflarındaki okuma ve düzenleme izinlerinin koşulunu düzenleyicide değiştirir. Kurallar:

- Kaydetmeden önce kişiye göre prova edilebilir: koşulu sağlayan CI sayısı ve örnekler.
- Gerekçe zorunludur.
- Koşul kaldırılamaz ve koşulsuz izne koşul eklenemez. Veritabanı tetikleyicisi de zorlar; izin tanımının kendisi göçle değişir.
- Alanlar sözlükten gelir; iznin göremediği hassasiyetteki alana dayanan koşul reddedilir (yan kanal). Seçim listesi alanlarında yalnızca listedeki değerler kullanılır.
- **Görevler ayrılığı:** kimse sahip olduğu rolün (kalıtılanlar dahil) koşulunu değiştiremez.
- Makine hesabı rollerinin izni panelden değişmez; göçle tanımlanır (API ve veritabanı tetikleyicisi).
- Değişiklik eski ve yeni koşulla, gerekçesiyle `audit.security_event`'e `permission_condition_update` olarak yazılır ve yetki geçmişinde görünür. İzin önbelleği o API örneğinde hemen, diğerlerinde en geç 60 saniyede yenilenir.

## Görevler ayrılığı (veritabanında zorlanır)

| Rol A | Rol B | Gerekçe |
| --- | --- | --- |
| Şema tasarımcısı | Şema onaylayıcı | Hazırlayan onaylayamaz |
| Denetçi | Konfigürasyon analisti | Denetçi denetlediği veriyi değiştiremez |
| Platform yöneticisi | Denetçi | Kendi denetçisi olamaz |
| Yetki yöneticisi | Şema onaylayıcı | Yetki ve şema kontrolü ayrı kişilerde |
| Denetçi | Konfigürasyon yöneticisi | Denetçi denetlediği yönetişim sürecini yönetemez |

Yapay zekâ önerilerini (ADR-0043) `cmdb_ci` okuma izni olan herkes (ve MCP ajanı) ekleyebilir; öneri Evren'e yazmaz. Kararı, uygulanacak işlemin yetkisi olan kişi verir: CI değişikliğinde ilgili sınıfa yazma (Konfigürasyon analisti), eşleştirme kararında `review_match` (Eşleştirme analisti). Öneren kendi önerisine karar veremez (veritabanı kısıtı). MCP araçları çağıranın rolleriyle çalışır.

ServiceNow replikasını (ADR-0042) `platform` okuma izni olanlar ve Konfigürasyon yöneticisi ile Platform yöneticisi görür; mod, kapsam, toplu itme onayı ve çelişki kararı `replica_admin` ister (bu iki rol). sn-sync kendi itmesini onaylayamaz (sütun yetkisi).

Bildirimleri (ADR-0040) herkes kendine, grubuna ve rollerine gelenlerle görür; okundu bilgisi kişi başınadır. Platform uyarılarını ve bildirim yönlendirmesini `platform` okuma izni olanlar görür (Platform operatörü, Veri sorumlusu, Denetçi); onay ve yönlendirme `ops_admin` ister.

Denetim izini (ADR-0039) yalnızca Denetçi görür (`audit` kaynağında `audit_read`); mühür doğrulama ve dönem incelemesi kaydı `audit_review` ister (0034, Denetçi). Platform yöneticisi ve Konfigürasyon yöneticisi denetim izini göremez (görevler ayrılığı). Okuma denetlenmez; dışa aktarma, doğrulama ve inceleme denetim olayıdır.

Konfigürasyon yöneticisi yönetişim görevlerini tanımlar (`governance` kaynağında `task_admin`; U8.4–U8.6): görev açar ve iptal eder, bütün görevleri ve görev kanallarını yönetir, zamanlanmış kampanya tanımlar ve yürütür (ADR-0036; durum değişikliği ve "şimdi çalıştır" gerekçe ister), kalite ve uyum kuralı tanımlar, bulguya istisna verir veya kaldırır (ADR-0037). CMDB sağlık panosunu, kuralları ve bulguları CI okuma izni olan herkes görür. Herkes kendine ve grubuna atanan görevi görür ve kararını verir; Denetçi bütün görevleri ve kampanyaları salt okunur görür (ADR-0035, ADR-0036). Rol–yetki matrisinin canlı hâli uygulamada "Yönetim → Kullanıcılar ve Roller → Roller ve yetkiler" sekmesindedir (ADR-0034).

Ek kurallar:

- Kimse kendine veya üyesi olduğu gruba rol veremez, kendi rolünü geri alamaz (`granted_by <> principal_id`; API "veren" alanını kişinin ham kimliğiyle yazar, böylece kural veritabanında da işler).
- Şema setinde `approved_by <> created_by`.
- Rol atamaları süreli olabilir (`expires_at`) ve gerekçe zorunludur (en az 10 karakter). Yetkili roller süreli verilir: Yetki yöneticisi ve Şema onaylayıcı en çok 90 gün, Platform yöneticisi (break-glass) en çok 1 gün. Makine rolleri kişiye veya gruba verilmez.
- Geri alma da gerekçelidir; pasifleştirilen kişinin doğrudan rolleri geri alınır.
- Her değişiklik `audit.security_event`'e yazılır.
- Grup üyeliği yoluyla oluşan SoD çatışmaları uygulama katmanında ve periyodik raporla denetlenir.

## Break-glass

Platform yöneticisi rolü yalnızca acil durumda, süreli ve gerekçeli atanır. Her kullanımı SIEM'de alarm üretir ve sonradan gözden geçirilir.

## Entra eşlemesi

- Entra grupları `iam.principal_role` içinde `principal_type='group'` ile, grup kimliğiyle (`ref.sys_user_group.entra_group_id`) rollere bağlanır.
- Kişiye verilen rol Entra nesne kimliğiyle (oid) eşlenir; e-posta ve oturum adı değişebildiği için kullanılmaz.
- Uygulama rolleri: `Evren.Reader`, `Evren.CIOwner`, `Evren.CMDBEditor`, `Evren.MatchReviewer`, `Evren.DataSteward`, `Evren.SchemaDesigner`, `Evren.SchemaApprover`, `Evren.SecurityReader`, `Evren.Auditor`, `Evren.IAMAdmin`, `Evren.Admin`, `Evren.Requester` (Talep eden; self-service kişi adına okurken, ADR-0064) ve `Evren.ItsmAgent` (Süreç uzmanı; süreç kayıtları, ADR-0077) ve `Evren.Approver` (Onaylayıcı; değişiklik onayı, ADR-0079). Talep eden rolünün seçim listesi izinleri tabloya özeldir (`cmn_cost_center`, `sys_user_group`, `cmn_location`): CMDB'nin tamamını okuma izni vermez.
- Taşıyıcı belirteçle (makine veya kişi adına) `/api/v1` yalnız okunur; yazma insan oturumu ister (ADR-0064).
- Kişi adına belirteç (self-service, kurum MCP uygulaması): Evren uygulama kaydı "Expose an API" bölümünde `Evren.Access` kapsamını tanımlar (ad `EVREN_ENTRA_SCOPES` ile değişir). Belirteçte `scp` varsa bu kapsamlardan biri bulunmalıdır; yoksa 401. Uygulama belirtecinde `scp` yoktur, uygulama rolleri yeter (R1.3).
- MCP'de araç başına ayrı istek sınırı vardır (kimlik × araç, dakikada 60, birikim 20). Döngüde tek aracı çağıran ajan o araçta durur (araç hatası `cok_fazla_istek`), öteki araçlar çalışır (R1.3).
- Oturum çerezinde yalnızca Entra uygulama rollerinden gelen Evren rolleri ve rol verilmiş gruplar bulunur. `iam.principal_role`'deki roller **her istekte** okunur: verilen rol yeniden girişsiz geçerli olur, geri alınan veya süresi dolan rol hemen düşer (ADR-0034). Yeni grup ataması yeniden girişte görülür (çerez sınırı).
- Görevler ayrılığı girişte ve her istekte denetlenir; çatışan atama oturumu durdurur.
- Entra'dan kişi ve grup eşitlemesi (Graph) hedef ortamla gelecek (U10); o zamana kadar Entra kimliği "Kullanıcılar ve Roller" ekranında elle bağlanır.

## Kayıtlı liste görünümleri (ADR-0084)

- Herkes kendi liste görünümünü kaydeder (sütunlar, süzgeç, sınıf, sıra); bunun için yetki gerekmez.
- Herkesin göreceği (paylaşılan) görünümü yalnız `list_view` / `write` izni olan kaydeder, değiştirir, kaldırır;
  tohumda Konfigürasyon yöneticisi. Bu işlemler denetim izine yazılır.
- Görünüm yetki vermez: açan kişinin sınıf, alan ve koşullu okuma yetkisi uygulanır.

## Yerel giriş (Entra öncesi; ADR-0083)

- `EVREN_AUTH_MODE=local` kurulumlarında (test sunucusu, ilk kurulum) kişi kullanıcı adı ve parolayla girer. Rol eşlemesi
  geliştirme kipindeki gibi kullanıcı adıyladır (küçük harf); gruplar `ref.sys_user_grmember` üyeliğinden gelir (rol
  veren üyelik yalnız Evren'de girilen üyeliktir; ServiceNow'dan alınan üyelik rol vermez, ADR-0091).
- Giriş hesabını Yetki yöneticisi açar, parolasını sıfırlar, girişi kapatır (Kullanıcılar → kişi paneli). Kimse kendi
  hesabını bu yoldan yönetemez. Parola değişince, sıfırlanınca ya da giriş kapanınca kişinin açık oturumları düşer.
- İlk yönetici kurulum komutuyla açılır (`evren local-account bootstrap`): yükseltilmiş olmayan geniş bir rol kümesi ve
  90 gün süreli Yetki yöneticisi. Denetçi rolü görevler ayrılığı gereği ayrı kişiye verilir.
- Entra bağlandığında kip `entra` olur. Yerel hesaplar silinmez; giriş kapanır, rol atamaları Entra nesne kimliğiyle
  yeniden verilir.
