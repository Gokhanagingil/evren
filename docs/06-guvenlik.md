# 06 · Güvenlik

Evren kurumsal standartlarda ve güvenlik öncelikli tasarlanır. CMDB, bir saldırgan için altyapının haritasıdır: IP'ler, bağımlılıklar, koruma durumu. Bu yüzden **yüksek değerli varlık** olarak ele alınır.

Hedef doğrulama seviyesi: **OWASP ASVS 4.0 Seviye 2**.

## İlkeler

1. **Varsayılan reddet.** İzin açıkça verilmedikçe yoktur.
2. **En az yetki.** Her servis ayrı veritabanı rolüyle çalışır. Golden record'a yalnızca uzlaştırıcı yazar.
3. **Derinlemesine savunma.** Kurallar hem uygulamada hem veritabanında uygulanır: tetikleyiciler, roller, kısıtlar.
4. **Her değişiklik iz bırakır.** Denetim izi salt eklemelidir.
5. **Sır yok.** Repo, imaj, log ve test verisinde kimlik bilgisi bulunmaz.
6. **Tedarik zinciri kontrol altında.** Hash kilitli bağımlılıklar, sabitlenmiş CI eylemleri, SBOM, tarama.
7. **Yapay zekâ önerir, insan karar verir.**

## Tehdit modeli (STRIDE)

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| **S**poofing | Sahte bağlayıcı veri gönderir | mTLS istemci sertifikası; anahtar ↔ data_source eşlemesi | ingest-gateway |
| S | Oturum çalma | Entra OIDC + PKCE, `__Host-` çerez, kısa oturum, koşullu erişim | api |
| **T**ampering | Kaynak verisi CMDB'yi bozar (ör. kısmi çalışma, eşleme hatası) | Şema doğrulama, devre kesici, uzlaştırma kuralları, birleştirmenin geri alınabilmesi | reconciler, `circuit_breaker.py` |
| T | Denetim izinin değiştirilmesi | UPDATE/DELETE/TRUNCATE engelli tetikleyici (uygulama rolleri); ayrıcalıklı kullanıcıya (tablo sahibi, veritabanı yöneticisi) karşı tespit: akış başına saatlik zincirli mühür, görev çalışanının günlük ve Denetçinin elle doğrulaması (ekleme, silme, değiştirme, mühür kaldırma, dönem atlama yakalanır); mühür ve doğrulama `evren.audit.v1` ile SIEM'e gider (veritabanı dışı tanık) (ADR-0039) | `0003_security.sql`, göç 0034, `evren_core/audit.py`, test_audit, test_audit_seal_pg |
| T | SQL enjeksiyonu (sysparm_query) | Parametreli SQL; alan adları sözlükten; `javascript:` reddi | `encoded_query.py` |
| **R**epudiation | "Bu değişikliği ben yapmadım" | `audit.ci_change` (aktör, kaynak, gerekçe, korelasyon); yetki değişiklikleri `audit.security_event`; her güvenlik olayında istek kimliği (`X-Request-Id`) ve kaynak IP, aynı isteğin olayları birbirine bağlı (ADR-0039) | DB, api `deps.py` |
| **I**nformation disclosure | Güvenlik duruşu verisinin sızması | Ayrı kısıtlı tablo; alan hassasiyeti (`sensitivity`); rol bazlı okuma; okuma denetimi | `ci_security_posture`, IAM |
| I | Hata mesajlarında iç ayrıntı | Standart hata gövdesi; yığın izi yalnızca sunucu logunda | api |
| I | Yapay zekâ modeline hassas veri gitmesi | Onaylı/kurum içi model; veri sınıflandırması; asgari bağlam | docs/11 |
| I | Sistem durumunun (sürüm, bağlantı sayısı, kuyruk, servis adları) her kullanıcıya açılması | Yalnızca `platform` okuma izni (Platform operatörü, Veri sorumlusu, Denetçi); yanıtta sır ve bağlantı bilgisi yok; API olay içeriğini (`payload`) okuyamaz, yalnızca kimlik ve zaman sütunlarını (ADR-0032) | api `system.py`, göç 0029 |
| I | Geçmiş bir andaki değerin veya ilişki haritasının yetkisiz kişiye gösterilmesi | Geçmiş de bugünkü okuma izni ve alan duyarlılığıyla süzülür; okunamayan sınıftaki karşı CI'ın adı dönmez, haritada üzerinden genişlenmez (ADR-0031) | api `timeline.py`, `graph.py` |
| I | Teknik belgelerin (mimari, tehdit modeli) oturumsuz okunması veya belge adıyla dizin dışına çıkılması (`../`, mutlak yol) | Belge uç noktası oturum ister; ad izinli biçimde (`adr/` öneki, harf, rakam, nokta, tire; `..` yasak) ve `docs/` altında çözülür, değilse 400/404; içerik Markdown olarak döner, arayüz HTML dizgesi üretmeden DOM'a çevirir, dış adresler tıklanmaz (ADR-0033) | api `admin.py`, `lib/markdown.js` |
| I | "Size düşen işler" listesinin kişinin yetkisi olmayan işleri (ör. yetkisiz değişiklik, bağlayıcı kimliği) sayıyla da olsa göstermesi | Her satır kişinin ilgili izni varsa sayılır; bağlayıcı kimlikleri belirteç özeti içermeyen görünümden okunur; arayüzdeki görev kilidi yalnızca yönlendirmedir, asıl denetim API'de ve veritabanı rollerinde (ADR-0033) | api `admin.py` |
| **E**levation of privilege | Yetki yöneticisinin kendine veya üyesi olduğu gruba rol vermesi, kendi rolünü geri alması | API kişinin ham kimliğini "veren" olarak yazar; veritabanındaki `granted_by <> principal_id` kuralı ve API'deki grup üyeliği denetimi; kendi kişi kaydı değiştirilemez; rol olayı gerekçeyle denetim izinde (ADR-0034) | api `iam.py`, `0001_core.sql`, `0030_iam_admin.sql` |
| E | Geri alınan rolün oturum süresince (8 saat) geçerli kalması | Veritabanı rolleri çerezde tutulmaz, her istekte okunur; görevler ayrılığı her istekte denetlenir (ADR-0034) | api `deps.py`, `security.py` |
| E | Yetkili rolün süresiz kalması; makine rolünün kişiye verilmesi | Yetkili rol en çok 90 gün (break-glass 1 gün); makine rolü kişiye/gruba verilmez; süresi 14 gün içinde dolacak atamalar Yetki yöneticisine düşer | api `iam.py`, `admin.py` |
| T | ServiceNow kaynaklı kişi kaydının Evren'den değiştirilmesi veya ServiceNow eşlemesinin Entra kimliğini ezmesi | API yalnızca kendi açtığı kişiyi yazar, diğerinde yalnızca Entra kimliğini bağlar (tetikleyici); eşleme `entra_oid` sütununa yazamaz (sütun yetkisi) | `0030_iam_admin.sql`, `0020_reference_ingest.sql` |
| T | Görev kanalının ServiceNow'da standart dışı alana veya tabloya yazması; ServiceNow'da kural/ACL değişikliği gerektirmesi | Yalnızca standart görev alanları (izin listesi, kodda denetlenir ve testli); hedef tablo adı doğrulanır (`sys_`, `cmdb` reddedilir); `correlation_id` ile tekillik (ADR-0035) | `evren_core.governance`, `services/governance` |
| E | Görev çalışanının ele geçirilmesiyle CMDB'ye yazma veya karar verme | `evren_app_governance`: okuyucu + görev teslim sütunları + nabız; karar (durum, sonuç), kanal ayarı ve CMDB yazımı kapalı (testli) | `0031_governance_tasks.sql`, test_postgres |
| T/E/R | Görev kanalı devrinde yanlışlıkla toplu taşıma veya emekliye ayırma; açık görevlerin kaybolması; toplu kararla başkasının görevini kapatma | Devir adımları yalnız Konfigürasyon yöneticisi, gerekçeyle ve güvenlik olayıyla; taşıma kanal devredilmeden istenemez; açık veya taşınmayı bekleyen görevi olan kanal emekliye ayrılamaz ve etkin olmayan kanala görev açılamaz (veritabanı tetikleyicisi); görev silinmez, kimliği ve geçmişi korunur; API kanalı değiştiremez (yalnız istek), görev çalışanı kanal yaşam döngüsünü ve kararı değiştiremez; toplu karar yalnız "Doğrulandı", her görev ayrı yetki denetimiyle, görünmeyen görevin varlığı sızmaz (ADR-0060) | göç 0059, `routers/tasks.py`, governance |
| D/T | Yanlış kampanya koşuluyla binlerce görev açılması; koşuldan SQL enjeksiyonu | Koşul alanları yalnızca metadata sözlüğünden, değerler parametre; önizleme önce; kapsam sınırı (varsayılan 2000, en çok 20 000) aşılırsa çalışma görev açmadan durur; CI başına tek açık görev (tekillik anahtarı) (ADR-0036) | `evren_core.governance.campaign_scope`, `services/governance` |
| I/S | Entegrasyon sihirbazının sır değeri toplaması veya kaynak adresini/dosya yollarını saklaması; sihirbazın ürettiği bloğun kötü yol içermesi | Planda sır alanı yok (`extra="forbid"`), sır anahtarları reddedilir; yollar mutlak, `..` yok; adres https; plan ucu saklamaz ve günlüğe yazmaz (ADR-0021 §2 korunur); belirteç yalnızca kimlik adımında, adımdan çıkınca pencereden silinir; doğrulayıcı çalıştırıcıyla ortak (ADR-0038) | `evren_core.connectors.instances`, api `integrations.py` |
| D/T | Kural koşulundan SQL enjeksiyonu; yanlış kuralla binlerce bulgu ve görev; sağlıksız kaynak yüzünden toplu yanlış bulgu | Kural türleri sabit katalog, parametreler sözlükten doğrulanır (serbest SQL yok), değerler parametre; önizleme önce; bulgu sınırı aşılırsa değerlendirme hiçbir şeyi değiştirmez; rol bağlı kuralda kaynak sağlıksızsa "sonuç yok" (ADR-0037) | `evren_core.quality`, `services/governance` |
| T/R | Bulgunun kanıtsız "giderildi" diye kapanması; sağlıksız veya gölge kaynak çalışmasıyla toplu yeniden değerlendirme; kapanış kanıtının inkârı | Olay tetiği yalnız tamamlanmış, devre kesici OK, etkin/devrediliyor kaynağın çalışmasıyla; kural başına tek bekleyen istek (benzersiz dizin); kapanış kanıtı (kaynak, zaman, çalışma) bulguya, görev notuna ve görev olayına (denetim izi, mühürlü) yazılır; kanıt yoksa görev iptal; API kaynak çalışması tetiği yazamaz (ADR-0046 P1.3) | göç 0045, `evren_core.quality.closure_evidence`, test_quality_pg, test_postgres |
| T/E | Görev önceliğinin elle düşürülmesi (kritik işin geciktirilmesi); önceliğin sessizce değişmesi; ServiceNow'da standart dışı alana yazma | Öncelik hesaplanır (politika metadata'da, ürün adı yok); yalnız görev çalışanı yazar, API ve sorumlu yazamaz; değişiklik görev olayıdır (denetim izi); süre yalnız kısalır; kapanan görevin önceliği değişmez (tetikleyici); ServiceNow'a yalnız standart `priority` ve `due_date` (izin listesi, testli) (ADR-0046 P1.4) | göç 0046, `evren_core.priority`, test_postgres, test_governance |
| I | Kapsam dosyasından (P1.5) okunamayan CI'ın veya hizmetin sızması; kapsam koşulundan enjeksiyon | `GET /ci/{id}/coverage` CI sınıfında okuma ister (yoksa 403, olmayan CI 404); salt okuma; kapsam koşulu sözlükten derlenir, değerler parametre; görev atanan kişi ve grup adı, CI'ı okuyabilen herkese görünür (görev kararı yine yalnız sorumluda) — bilinçli (ADR-0046 P1.5) | `routers/coverage.py`, `evren_core.coverage_file`, test_api_quality |
| E | Görev çalışanının istisna vermesi veya kural değiştirmesi; API'nin bulgu açıp kapatması | Çalışan bulgu ve ölçüm yazar, istisna sütunlarına ve kural tanımına yazamaz; API kural, durum ve istisna yazar, bulgu açamaz/silemez; istisna süre ve kimlik ister, kapanan bulgu yeniden açılmaz (sütun yetkisi + tetikleyici, testli) | `0033_quality_rules.sql`, test_postgres |
| E | Görev çalışanının kampanya tanımını veya durumunu değiştirmesi; API'nin çalışma sonucunu yazması | Görev çalışanı yalnızca zamanlama sütunlarını ve çalışma sonucunu yazar; API tanım, durum ve çalışma isteği yazar; kampanya silinmez (sütun yetkisi, testli) | `0032_governance_campaigns.sql`, test_postgres |
| I | Başkasının görevinin (CI, kişi) görülmesi | Görev yalnızca sorumlu kişiye/grubuna, Konfigürasyon yöneticisine ve Denetçiye görünür; diğerlerine 404 (varlığı sızmaz) | api `tasks.py` |
| I | ServiceNow yazma kimliğinin sızması | Sır yalnızca görev çalışanında, dosyadan; hata iletisi sır ve sunucu gövdesi içermez; panelden değişen kanal ayarı sır içermez | `services/governance`, `connectors/http.py` |
| I | Yedeğin veya WAL arşivinin çalınması; yedek anahtarının sızması | Yedek ve WAL AES-256-GCM ile parça parça şifreli; anahtar yalnızca dosyadan (sır kasası), depodan ayrı; hata iletisi anahtar ve içerik taşımaz; parola alt sürece ortamla geçer, komut satırında görünmez; yedek rolü veri okuyamaz (yalnızca CI `sys_id`, göç defteri, mühür) (ADR-0057) | `evren_core.backup`, `tools/backup.py`, göç 0056, test_backup |
| T | Yedeğin bozulması veya kurcalanması; WAL'ın değiştirilmesi; geri yüklemede yol geçişi (`../`) | Dosya başına SHA-256 manifestoda; şifreli biçimde parça sırası, son parça ve ek veri doğrulanır (kesme, yer değiştirme, ekleme yakalanır); arşivde aynı adla farklı WAL reddedilir; tar üyesi yolu denetlenir ve `filter="data"`; WAL adı katı biçim; tatbikat mühür zincirini geri yüklenen kopyada doğrular (ADR-0057) | `evren_core.backup`, `tools/backup.py`, test_backup_pg |
| R/T | Yedek veya tatbikat kaydının silinmesi, "tatbikat yapıldı" denmesi | `ops.backup_event` salt ekleme (tablo sahibi dahil); tatbikat süresi ve her denetimin sonucu kayıtlı; Sistem Durumu ve uyarılar (yedek eskidi, WAL gecikti, tatbikat gecikti/başarısız) buradan okur (ADR-0057) | göç 0056, test_postgres |
| T | İki örneğin aynı anda ServiceNow'a yazması veya bildirimi iki kez göndermesi | Görev çalışanı ve replikada tek etkin örnek: oturum düzeyinde danışma kilidi; bekleyen örnek yalnızca nabız yazar (ADR-0057) | `evren_core.leader`, test_governance_pg, test_sn_sync_pg |
| T/R | Süresi dolmadan geçmişin silinmesi; "arşivlendi" denip kayıtların değiştirilmesi; geçmiş silinince denetim izinin doğrulanamaz olması | Kaldırma yalnız `audit.history_purge` işleviyle: süre politikadan (çağırandan değil), en eskiden başlanır, dönem mühürlerle hizalı ve mühürlü olmalı, doğrulanmış arşiv kaydı ve kayıt sayısı tutmalı; salt ekleme tetikleyicisi silmeye yalnız katalogdaki tablolarda ve işlevin işlem içi ayarıyla izin verir (DELETE yetkisi yalnız sahipte); arşiv mühürlerle satır satır doğrulanır, kaldırma `audit.history_purge`'a ve güvenlik olayına yazılır; arşivlenmiş dönemin zinciri çevrimiçi doğrulanır (ADR-0058) | göç 0057, `evren_core.retention`, test_history_pg, test_postgres |
| I | Kişisel verinin (değişikliği yapan, IP) gereğinden uzun tutulması | Tablo başına amaç ve hukuki dayanakla saklama süresi (`metadata/retention.yaml`); süresi dolan ay şifreli arşive, arşiv süresi dolunca imha ve imha kaydı; arşiv rolü golden record'u ve kısıtlı tabloyu okuyamaz (ADR-0058) | `metadata/retention.yaml`, `tools/backup.py history-*` |
| **D**enial of service | Büyük sorgu veya derin etki analizi | Koşul ve IN sınırı, sayfalama, sorgu zaman aşımı, derinlik sınırı, hız sınırı; geçmiş an sorgusu 20 000 değişiklikte durur, harita 3 adım ve 120 düğümle sınırlı | api, mcp |
| T | Kaynağın ilişkiyi bırakmasının veya kısmi çalışmanın ilişkileri silmesi | İlişki yalnızca tam ve devre kesicisi OK çalışmada, kaynak kaydı geldiği hâlde listelemiyorsa kalkar; başka bildireni varsa kalmaz; kalkma değişim geçmişinde (ADR-0031) | reconciler |
| D | Kaynak taşması | Alım geçidinde boyut ve hız sınırı; Kafka geri basıncı | ingest-gateway |
| **E**levation of privilege | Kendine rol verme, çatışan roller | `granted_by <> principal`; SoD tetikleyicisi; rol değişikliği denetimi | `iam.*` |
| E | Makine hesabıyla insan işlemi | Makine rolleri (`machine=true`) yönetim işlemlerine kapalı | IAM |
| E | MCP üzerinden istem enjeksiyonu | CMDB içeriği veri olarak işaretlenir; MCP rolü yazamaz; öneriler insan onayına düşer | mcp |
| E | XSS ile oturum ele geçirme | CSP `script-src 'self'`; innerHTML yasak (test ve CI denetimi) | apps/web |
| S | Entra akışında kod/akış tekrarı, nonce sahteciliği | PKCE S256; `state`/`nonce`/doğrulayıcı süreç anahtarıyla mühürlü akış çerezinde; aynı akış ikinci kez reddedilir; RS256, kiracı, hedef kitle, düzenleyen, `nonce`, MFA bağlamı (`acrs`) zorunlu | `evren_api/entra.py`, test_entra |
| S | Oturum çerezinin kurcalanması | Fernet (şifreli + imzalı) süreli çerez; kurcalanan çerez yok sayılır (401) | `evren_api/security.py` |
| S | `dev` modunun üretimde açılması | `dev` yalnızca geri döngü adresinde başlar; Entra ayarı varken reddedilir | `evren_api/config.py` |
| T | Siteler arası istek sahteciliği (CSRF) | Durum değiştiren isteklerde `X-Evren-Request` başlığı + aynı köken; `SameSite=Strict`; CORS yok | `evren_api/deps.py` |
| T | Kuyruk kararının API'den golden record'a doğrudan yazılması | API yalnızca karar sütunlarını güncelleyebilir (sütun düzeyi yetki); bağı ve CI'ı uzlaştırıcı yazar | `0006_api_decisions.sql` |
| T | Aynı kararın tekrar gönderilmesi | `idempotency_key`: aynı içerik → kayıtlı yanıt; farklı içerik → 409 | `api.idempotency` |
| I | Yetki dışı alanların yanıtta görünmesi | Rol izninin en yüksek hassasiyeti üstündeki alanlar yanıta hiç konmaz (arayüzde gizlemek yeterli sayılmaz) | `evren_api/authz.py` |
| I | Doğrulama hatasında girdinin yansıtılması | Hata gövdesi yalnızca alan konumu ve hata türü içerir | `evren_api/errors.py` |
| T | Ayırma (split) ile kimlik dizininin bozulması veya CI kimliğinin kaybı | API yalnızca istek yazar; uzlaştırıcı yeniden doğrular (bağ değişti mi, tek kayıt mı, ilk yükleme kaydı mı); anahtar silme yalnızca tek CI için `SECURITY DEFINER` işlevle (sabit `search_path`), genel DELETE yok | `0007_split.sql`, test_split_pg |
| T | Elle düzenlemeyle sözlük dışı alana veya başka kaynak adına yazma | Alan adları yalnızca sözlükten; tip/seçim/uzunluk/referans doğrulaması; API yalnızca istek yazar, `source_record` yazma yetkisi geri alındı (0008); uzlaştırıcı rol önceliğini uygular | `evren_api/editing.py`, test_edit |
| I | Geçersiz alan adının hata yanıtında yansıtılması | Yalnızca tanımlayıcı biçimindeki adlar yanıta girer; diğerleri "(geçersiz ad)" | `evren_api/editing.py` |
| D | Uygulanamayan (zehirli) bir isteğin uzlaştırıcı kuyruğunu kilitlemesi | İstek başına kayıt noktası; beklenmeyen hata yalnızca o isteği hata kimliğiyle reddeder; geçici hata yeniden denenir | `ReconcilerStore._drain`, test_worker_pg |
| I | Çalışan günlüğünde bağlantı adresinin (parola) görünmesi | Adres yalnızca dosya/ortamdan okunur; yapılandırma `repr`'ında yok; bağlantı hatalarında yalnızca hata sınıfı yazılır (testli) | `evren_reconciler/worker.py` |
| T | GRC'ye giden kanıtın sonradan değiştirilmesi | `insight.evidence_snapshot` salt ekleme (sahibi dahil güncelleme/silme/TRUNCATE tetikleyiciyle engelli); kararlı JSON + SHA-256; indirmede özet yeniden doğrulanır | `0010_shadow_report.sql`, test_report |
| I | Raporda okuma yetkisi olmayan sınıf veya hassas alanın görünmesi | Sınıflar okuma iznine göre süzülür; değer farkı öznitelikleri okuma izninin hassasiyet sınırıyla süzülür | `routers/reports.py` |
| E | Şema değişikliğini hazırlayanın kendi setini onaylaması veya yayınlanmış seti değiştirmesi | API (403), veritabanı kısıtları (onaylayan/reddeden ≠ hazırlayan), tetikleyici (izinli durum geçişleri, yayınlanan/reddedilen set ve işlemleri değişmez/silinmez, işlem yalnız taslağa); API'nin güncelleme yetkisi sütun düzeyinde | `0011_change_sets.sql`, test_schema |
| T | Metadata'nın denetimsiz değişmesi | Yayın yalnızca değişiklik dosyası üretir (SHA-256); dağıtım PR + CI doğrulaması (`load_metadata --check`) ile | ADR-0015 |
| T/E/R | Mükerrer birleştirmeyle iki ayrı nesnenin tek CI'a karışması, yetkisiz birleştirme veya geri alınamaz kayıp (D1.2b) | API yalnız istek yazar (yalnız istek sütunları; durum ve ayrıntıyı uzlaştırıcı yazar, silme yok); iki CI'ın sınıfında `merge` izni (koşullu izin kayda göre), CSRF, idempotency, gerekçe ≥10; engeller önizlemede, istekte ve uygulama anında aynı kuralla (tür ailesi, seri/UUID çelişkisi, emekli veya mükerrer ana CI, birleştirme yasağı istisnası; kural 7); CI silinmez, mükerrer emekliye ayrılır; açık süreç kayıtlarını uzlaştırıcı yalnız `itsm.merge_move_records` işleviyle taşır (süreç tablolarına yazma yetkisi yok; işlev kaynağı, hedefi ve kişiyi bekleyen istekten okur), kapanmış kayıt değişmez, alan geçmişi isteyenin adıyla; taşınanlar `details`'te, geri alma yalnız birleştirmenin kurduğu bağları geri taşır; aynı mükerrer için tek bekleyen istek, birleştirme bir kez geri alınır (benzersiz dizin); `ci_merge`/`ci_unmerge` denetim izinde; olası mükerrer listesinde ve geçmişte görülemeyen CI'ın adı gizli (ADR-0094) | göç 0094, `routers/merge.py`, `store.apply_merges`, test_merge, test_merge_pg, test_postgres |
| R | Yetki reddinin denetim kaydının işlemle birlikte geri alınması | Ret olayı istek işlemi içindeyse ayrı bağlantıyla yazılır; ret testlerle denetim izinde doğrulanır | `evren_api/deps.py`, test_split |
| S | Sahte bağlayıcının veri göndermesi | Bağlayıcı belirteci (`evr_` + 32 bayt; yalnızca SHA-256 özeti saklanır), süre, iptal, son kullanım; ağda TLS zorunlu, isteğe bağlı mTLS | `evren_gateway`, test_gateway |
| E | Bir bağlayıcının başka kaynak adına yazması veya geçidi atlatması | Belirteç tek veri kaynağına bağlı (403 + denetim); emekli kaynak yazamaz; tüketici kaydın çalışmasını doğrular, çalışması olmayan veya başka kaynağa ait kayıt DLQ'ya | `evren_gateway`, `consumer.py`, test_gateway, test_ingest_pg |
| T | Kafka mesajının yeniden teslimiyle sayaç ve değişikliklerin çoğalması | Ofset veritabanı işleminden sonra saklanır; içerik özeti aynı → değişiklik yok; çalışma sayaçları kaynak kayıtlarından (anahtar başına tek satır) | ADR-0017, test_ingest_pg |
| D | Zehirli mesajın tüketiciyi kilitlemesi; büyük veya yoğun gönderim | DLQ (neden ve konum başlıkta); gövde, toplu gönderim ve kayıt boyutu sınırı (`Content-Length` zorunlu); kimlik başına hız sınırı (429) | `evren_gateway`, `messaging.py` |
| T | Kısmi veya terk edilmiş çalışmanın CI'ları emekliye ayırması | Bildirilen sayı teslim edilenden fazla olamaz; eksik veya terk edilmiş çalışma `completed=false` kapanır, devre kesici açık; delta çalışması "görülmeyeni eksik say" işlemine girmez | `store.finalize_ready_runs`, test_ingest_pg |
| I | Olay akışında hassas alan değerinin yayılması | `confidential`/`restricted` alan değerleri olaya konmaz (`redacted`); konu ACL'leri (üretim) | `messaging.redact_payload`, test_messaging |
| I | Kafka trafiğinin dinlenmesi veya Kafka parolasının sızması | İstemci varsayılanı SASL_SSL + ana bilgisayar adı doğrulaması; PLAINTEXT yalnızca açık geliştirme izniyle; parola yalnızca dosyadan, `repr`'da yok (testli) | `messaging.KafkaSettings` |
| I | Aramada okuma yetkisi olmayan sınıfın veya görülmeyen alanın sızması | Okunabilen sınıflar sorgu süzgeci, görülebilen alanlar arama alanı; yanıt sınıf bazında yeniden süzülür (motor süzgeci atlansa bile); gizli hassasiyetteki alan dizine hiç girmez | `routers/search.py`, test_search_api, test_search_os |
| T | Arama sorgusuyla motor sözdizimi enjeksiyonu | Kullanıcı metni yalnızca JSON değeri olarak (`term`, `prefix`, `multi_match`); `query_string` yok; dizin adı doğrulanır; yedek SQL'de joker karakterler kaçırılır ve parametrelidir | `evren_core/search.py`, `opensearch_client.py` |
| E | Dizinleyicinin ele geçirilmesiyle veri değiştirme | `evren_app_indexer`: okuyucu + kaynak bağının üç sütunu + kendi nabzı; CI, olay, kaynak kaydı, kimlik bilgisi ve kısıtlı tabloya yazamaz/okuyamaz (testli) | göç 0013, test_indexer_pg, test_postgres |
| I | OpenSearch kimlik bilgisinin sızması veya trafiğin dinlenmesi | HTTPS + zincir/ana bilgisayar doğrulaması varsayılan; düz HTTP yalnızca açık geliştirme izniyle; kimlik adreste reddedilir, parola yalnızca dosyadan, `repr`'da ve hata iletisinde yok (testli) | `opensearch_client.py`, test_search |
| E | Grup üyeliği yoluyla görevler ayrılığı çatışması | Girişte uygulama rolü + grup ataması birleşimi `iam.sod_constraint` ile denetlenir; çatışmada giriş reddedilir ve denetime yazılır | `routers/auth.py` |
| S | Konteyner içinde dev oturumunun dışarıya açılması | Dev modu 0.0.0.0'a yalnızca açık `EVREN_DEV_CONTAINER=1` ile bağlanır; bu modda loopback ve özel ağ dışından gelen her istek 403; Entra modunda bayrak yok sayılır; compose portları yalnızca 127.0.0.1 (CI denetler) | `evren_api/app.py`, test_dev_container |
| E | Bir servisin ele geçirilmesiyle başka servisin yetkisine erişim | Servis başına LOGIN rolü, `NOINHERIT`, yalnızca kendi grup rolü, bağlantı sınırı; sahip rolü yalnızca göç işinde | `tools/migrate.py`, test_migrate_pg |
| T | Uygulanmış göçün değiştirilmesi veya eski imajın yeni şemaya karşı çalışması | Göç defteri (sürüm + SHA-256); içerik farkı veya bilinmeyen sürümde kurulum durur | `tools/migrate.py`, test_migrate_pg |
| T | Konteyner imajına veya tedarik zincirine müdahale; bilinen zafiyetle yayın | Temel ve dış görüntüler özetle sabit (CI denetler); bağımlılıklar `--require-hashes --no-deps`; derleme anında zorunlu Debian güvenlik güncellemesi; Trivy imaj kapısı (düzeltmesi olan YÜKSEK/KRİTİK, sır) + imaj SBOM'u; uid 10001, salt okunur kök, `cap_drop: ALL`, `no-new-privileges` (CI denetler); kurumsal CA yalnızca derleme sırrı. İmzalama hedef ortamla (U10) | `deploy/`, ADR-0016 |
| I | Kaynak veya geçit kimlik bilgisinin bağlayıcıdan sızması (komut satırı, günlük, hata iletisi, kayıt dosyası) | Sırlar yalnızca dosyadan veya standart girdiden; adreste kullanıcı bilgisi reddedilir; `repr` yalnızca "auth=var/yok"; hata iletisinde başlık, sorgu dizesi ve sunucu gövdesi yok; Zabbix hata iletisi yazılmaz (yalnızca kod); kayıt dosyası yalnızca yöntem + yol + gövde özeti ve yanıt gövdesi tutar (testli) | `connectors/http.py`, test_connector_runtime |
| I | Kayıt dosyasında parola özeti veya oturum kimliği kalması (çevrimdışı parola tahmini, oturum çalma) | İstek parmak izinde kimlik alanları (`password`, `userName` …) özetten önce maskelenir; gizli yanıt başlıkları (oturum kimliği, `set-cookie`) yer tutucuyla, istek başlıkları hiç kaydedilmez; oynatma gerçek kimlik istemez (testli; vCenter testinde bulunup düzeltildi) | `connectors/http.py`, test_connector_vcenter |
| S/I | vCenter oturumunun açık kalması veya kimliğin gereğinden geniş kullanılması | Parola yalnızca `Login` gövdesinde; oturum kimliği yalnızca bellekte, iş bitince ve hata durumunda `Logout`, görünümler `DestroyView` ile kapatılır (testli); servis hesabına salt okunur rol | `sources/vcenter.py` |
| T | İki vCenter'ın aynı `moId`'li nesnelerinin tek CI'da birleşmesi | Kaynak anahtarı ve ilişki hedefi `<vCenter örnek kimliği>/<moId>` (testli) | `sources/vcenter.py`, `esx_host.mapping.yaml` |
| T | ServiceNow kimliğiyle herhangi bir CI'ın sys_id'si hedeflenerek kayıt gönderilmesi | Beklenen davranıştır: replika tüm sys_id'leri bilir (ADR-0004). Belirteç yalnızca ServiceNow kaynağına bağlıdır. ITSM rolü yalnızca uzlaştırma kurallarının ona verdiği alanları yazar. Her değişiklik kaynak ve çalışma kimliğiyle denetim izindedir. Gölge veya devredilen kaynak CI açamaz (testli) | `ReconcilerStore.apply`, test_connector_servicenow_pg |
| I | ServiceNow hata gövdesinin (iç ayrıntı) günlüğe veya rapora sızması | Hata iletisinde yalnızca yöntem, yol ve durum kodu; `error.message`/`detail` yazılmaz (testli) | `sources/servicenow.py`, test_connector_servicenow |
| I | Kaynağın döndürdüğü sayfa bağlantısıyla (ör. BMC `next`) belirtecin başka bir adrese gitmesi | Sayfa adresi sunucudan alınmaz; istemci kendi temel adresiyle kurar (`results_id` + `offset`) | `sources/bmc_discovery.py` |
| I | Entra istemci sırrının veya erişim belirtecinin kayıt dosyasına ya da günlüğe girmesi | Sır yalnızca dosyadan ve yalnızca belirteç isteğinin form gövdesinde; form gövdesindeki kimlik alanları parmak izinde maskelenir; yanıttaki `access_token`/`refresh_token`/`id_token` kayda yer tutucuyla yazılır; belirteç iş sonunda istemciden silinir; hata iletisinde Entra hata açıklaması yok (testli) | `connectors/http.py`, `sources/defender.py`, test_connector_defender |
| I | Defender risk/maruziyet verisinin CI özniteliği olarak genel okuyucuya açılması | Eşleme bu alanları almaz (testli); yalnızca `cmdb.ci_security_posture` (F1-02) | `connectors/defender/mapping.yaml` |
| D/I | Kaynağın XML yanıtıyla varlık genişletme (billion laughs) veya XXE (yerel dosya okuma, SSRF) | `safe_xml`: expat üzerinde DOCTYPE, varlık tanımı ve dış varlık reddedilir; derinlik 64, boyut 64 MB; `xml.etree` doğrudan kullanılmaz (testli: iç varlık, dış varlık, dış DTD, tanımsız varlık, derinlik) | `connectors/safe_xml.py`, test_connector_nnmi |
| T | Kaynağın sıralama güvencesi olmadan sayfalanması nedeniyle kayıt atlanması (sessiz eksik veri) | NNMi kimlikleri artan sırada gelmezse çalışma durur ve tamamlanmamış kapanır; devre kesici yıkıcı işleri durdurur (testli) | `sources/nnmi.py` |
| I | Arayüzde bağlayıcı belirtecinin veya özetinin görünmesi | API rolü kimlik tablosunu okuyamaz; yalnızca belirteç özeti içermeyen `connector_credential_status` görünümünü okur; liste ve çalışmayı açan kimlik `connector_read` izniyle (Veri sorumlusu, Denetçi); yanıtta belirteç/özet olmadığı testli | göç 0018, `routers/platform.py`, test_api, test_web_api |
| S | Sahte kaynak veya ortadaki adam bağlayıcıya veri verir | Kaynakta yalnızca `https`, zincir ve ana bilgisayar adı doğrulaması, kurum CA paketi (`EVREN_SOURCE_CA_FILE`); düz http kaynak için hiç, geçit için yalnızca açık geliştirme izniyle | `connectors/http.py`, ADR-0020 |
| T | Yarıda kalan çekme veya reddedilen gönderimle "tamamlandı" bildirilmesi (CI'ların yanlışlıkla eskimesi) | `completed` yalnızca sayfalama sonuna kadar hatasız, hiçbir toplu gönderim reddedilmemiş ve eşleme hatası yoksa; aksi hâlde çalışma `completed=false` ve hata sayısıyla kapanır, devre kesici yıkıcı işleri durdurur (birim + geçitle uçtan uca test) | `connectors/runtime.py`, test_connector_e2e |
| D | Kaynağı yorma veya aşırı büyük yanıtla bağlayıcıyı çökertme | Sayfa boyutu, tek yanıt için 64 MB sınırı, sınırlı geri çekilmeli yeniden deneme, `Retry-After` (üst sınır 120 sn) | `connectors/http.py` |
| I | Kuru çalıştırma veya kayıt dosyalarında kurum verisinin dışarı çıkması | Dosya yalnızca açık `--out`/`--record` ile yazılır; belgede kurum dışına çıkarılmaz; repoda yalnızca "SENTETİK" işaretli örnek veri (testli) | `tools/connector_run.py`, ADR-0020 |
| E | API'deki bir açıkla kaynak sırlarına (vCenter parolası, Defender istemci sırrı, Zabbix belirteci) ulaşılması | API bağlayıcıyı çalıştırmaz, istek yazar; kaynak sırları yalnızca ayrı çalıştırıcı servisinin makinesinde, dosyadan; örnek yapılandırması veritabanına sırsız özetle gider (adres, kullanıcı, dosya yolu yok; testli) | ADR-0021, `services/connector-runner`, test_runner_pg |
| E | Çalıştırıcı servisinin ele geçirilmesiyle CMDB'nin değiştirilmesi | Ayrı rol `evren_app_connector`: CMDB'yi okuyamaz/yazamaz, kaynak kaydı ve kimlik tablosuna erişemez, isteğin içeriğini değiştiremez; veri yalnızca geçitten (kural 1–2; yetki testleri) | göç 0019, test_postgres, test_runner_pg |
| I | Alt süreç (bağlayıcı) ortamından veritabanı adresinin veya başka sırların sızması | Alt sürecin ortamı en az hâliyle kurulur: geçiş listesi (PATH, vekil, CA) + örneğin dosya yolları; çalıştırıcının veritabanı adresi aktarılmaz (testli); kabuk yok, sabit argüman listesi | `runner.py`, test_runner_pg |
| I | Bağlayıcı hata iletisinde kaynak adresi veya dosya yolunun arayüze çıkması | Sonuç notu en çok 300 karakter; örneğin adresi, kullanıcı adı ve yolları yer tutucuyla, kalan URL'ler `‹adres›` ile değiştirilir; istekte yalnızca sayılar saklanır (testli) | `runner.redact`, test_runner_config, test_runner_pg |
| D | "Şimdi çalıştır" ile kaynağı yorma veya istek seli | `connector_admin` izni; örnek başına tek etkin istek (benzersiz dizin, 409); zamanlanmış dakika bir kez; çalıştırıcı başına eşzamanlılık sınırı; çalışma başına süre sınırı; 24 saati geçen bekleyen istek reddedilir | göç 0019, `runner.py` |
| T | Çalıştırma isteğinin sonucunun veya kökeninin sahtelenmesi | Durum geçişleri tetikleyiciyle (sonuçlanmış istek değişmez); API köken sütununa yazamaz (elle istek `manual`), durum yazamaz, iptal yalnızca işlevle; her istek, iptal ve başlangıç denetim izinde | göç 0019, test_postgres |
| I | Arayüzden verilen geçit belirtecinin sızması (günlük, önbellek, tekrar güvenliği kaydı, tarayıcı) | Belirteç API'de üretilir; veritabanına yalnızca SHA-256 özeti `SECURITY DEFINER` işlevle gider; yanıt `no-store`; tekrar güvenliği kaydı ve denetim izi belirteçsiz (tekrarda belirteç dönmez); iletişim kutusu kapanınca alan temizlenir ve DOM'dan kalkar (testli) | göç 0019, `routers/connectors.py`, test_api_connectors, test_web_api |
| E | Emekli veya bağlayıcısız kaynağa kimlik verilmesi, bozuk özet | İşlev ad, kaynak, yaşam döngüsü, süre (1–730 gün) ve özet biçimini denetler; bağlayıcısız kaynak (Manual, Evren) API'de reddedilir (testli) | göç 0019, test_postgres, test_api_connectors |
| I | ServiceNow referans yüklemesiyle gereğinden fazla kişisel verinin Evren'e girmesi | Yalnızca izinli sütunlar istenir (`sysparm_fields`, tek liste `evren_core/reference.py`); kullanıcıda kullanıcı adı, ad, e-posta, departman, etkinlik. Tabloda olmayan sütun reddedilir (testli; KVKK veri en aza indirme) | ADR-0022, test_reference, test_connector_servicenow |
| E | ServiceNow yöneticisinin bir kişiyi ServiceNow grubuna ekleyerek Evren'de rol kazandırması (C1.9d) | ServiceNow'dan alınan üyelik (`source='servicenow'`) rol çözümüne girmez (`deps.effective_roles`; yerel ve geliştirme kipinde de); Kullanıcılar ve Roller ekranı, rol süzgeci ve "kendi grubu" denetimi yalnız Evren/kimlik sağlayıcı üyeliğini sayar; ServiceNow üyeliği yalnız iş yönlendirmesi ve ABAC `$user.groups` içindir (testli) | ADR-0091, `deps.py`, `routers/iam.py`, test_api_iam |
| T | Alımın Evren ya da Entra üyeliğini değiştirmesi veya silmesi; ServiceNow'da silinen kaydın Evren'de etkin kalması | ServiceNow alımı değiştirme ve silmeyi yalnız `source='servicenow'` satırında yapar (kod koşulu); Evren üyeliğine alım hiç dokunamaz ve alım Evren üyeliği yazamaz (tetikleyici `ref.tg_grmember_guard`, göç 0098; dizin üyeliğini yalnız dizin alımı kaldırır, ADR-0101); görülmeyen referans yalnız tam ve devre kesicisi OK çalışmada, yalnız o çalışmada çekilen tablolarda pasifleşir (testli) | göç 0092, `ReconcilerStore._retire_unseen_references`, test_postgres, test_connector_servicenow_pg |
| E/T | Referans yolundan CMDB'ye, satır kaynağına veya Entra alanlarına yazılması; Entra/Evren satırının ezilmesi | Referans kaydı kimlik çözümlemesine ve CI uzlaştırmasına girmez; uzlaştırıcıya `ref` şemasında yalnızca listedeki sütunlar için yetki (`source`, `entra_oid`, `entra_group_id`, grup üyeliği, silme yok; yetki ↔ liste eşitliği testli); güncelleme yalnızca `source='servicenow'` satırında; değer türü uymayan kayıt yazılmaz | göç 0020, `ReconcilerStore.apply_reference`, test_postgres, test_connector_servicenow_pg |
| I | Kısıtlı güvenlik duruşunun (risk, maruziyet) kaynak kaydına, CI özniteliğine, değişim geçmişine, arama dizinine veya olaya sızması | Zarfta ayrı `posture` bölümü; eşleme duruşu özniteliğe koymaz; kaynak kaydı yalnızca öznitelik/lookup/kimlik/ilişki saklar; uzlaştırıcı yalnızca `cmdb.ci_security_posture`'a yazar; dizinleyici tabloyu okuyamaz (testli: kaynak kaydı, CI ve `audit.ci_change` metninde duruş yok) | ADR-0023, test_mapping, test_connector_servicenow_pg |
| I/R | Duruşun yetkisiz görüntülenmesi; kimin baktığının bilinmemesi | API yalnızca `restricted` okuma yetkisiyle (Güvenlik okuyucu, Denetçi, break-glass) döndürür, diğerlerine bölümün varlığı da gösterilmez; her gösterim `audit.security_event` `restricted_read` (testli) | `routers/ci.py`, test_api_posture, test_web_api |
| T | Başka rolden veya gölgedeki üründen gelen duruşun kısıtlı tabloya yazılması | Yalnızca `posture_source` rolü (EndpointSecurity), etkin/devredilen kaynak; devirde rol içi sırası küçük kaynak kazanır; diğerleri yok sayılır ve günlüğe yazılır (testli) | `ReconcilerStore._write_posture`, test_connector_servicenow_pg |
| I | Maruziyet görevinin, bildirimin, ServiceNow kaydının veya GRC kanıtının kısıtlı duruşu taşıması (düzey, puan, zafiyet sayısı, CVE) | Görev metni politikadan ve geneldir; politika doğrulayıcısı ürün adını ve kısıtlı bilgi ipucunu reddeder; öncelik gerekçesinden aciliyet ve kuralın önemi çıkarılır; görev çalışanı kısıtlı tabloyu değil yalnız kademe görünümünü okur; CMDB-07 kanıtı CI listesi taşımaz, yalnız sayılar (testli: görev, olay, GRC gövdesi ve kanıt dosyasında sızıntı yok) (ADR-0062) | `evren_core.exposure`, `evren_governance.exposure`, göç 0061, test_exposure_pg |
| I/R | Maruziyet listesinin yetkisiz okunması; kimin baktığının bilinmemesi | `GET /api/v1/exposure` yalnız `restricted` okuma yetkisiyle; ret ve her gösterim `audit.security_event` `restricted_read`; satırlar CI okuma süzgecinden (sınıf ve ABAC); okuyucu, MCP, dizinleyici, replika, bağlayıcı ve alım geçidi rolleri kademe görünümünü de okuyamaz; sekme yalnız kısıtlı okuyucuya görünür (ADR-0062) | `routers/exposure.py`, test_api_exposure, test_postgres, test_web_api |
| T/R | Maruziyet görevinin kademe düşmeden "giderildi" diye kapatılması; sağlıksız kaynak verisiyle toplu açma veya kapama | Görev çalışanının görev kararı sütunlarına yazma yetkisi yok; kapanış yalnız `gov.close_exposure_task` ile: işlev görevden sonra gelmiş taze gözlemde kademenin eşiğin altında olduğunu kendisi doğrular, not metni sabittir; duruş kaynağı rolünün son çalışması tamamlanmamış veya devre kesici `OK` değilse açma ve kapama yapılmaz (yalnız emekli CI iptali) (ADR-0062) | göç 0061, test_exposure_pg, test_postgres |
| I/T | Zafiyet okuma izni eksikliğinin bütün sunucuları "temiz" göstermesi; CVE düzeyinde verinin Evren'e girmesi | İzin yoksa (401/403/404) sayılar bilinmiyor kalır ve uyarı yazılır (sırsız); değerlendirilmemiş makine sıfır sayılmaz; istemci yalnız makine başına kritik ve yüksek sayısını tutar, CVE kimliği, ürün ve KB alınmaz; sonraki sayfa yalnız aynı köken (ADR-0062) | `sources/defender.py`, test_connector_defender |
| I | Kafka konusu ve DLQ'da taşınan kısıtlı veri | Konu yalnızca iç ağda; üretimde TLS + konu ACL'i + saklama süresi (U10) | ADR-0023, ADR-0017 |
| I | Ham yük arşivinin (kişisel ve kısıtlı veri içerir) okunması | Fernet ile zorunlu şifreleme (anahtar dosyadan, anahtarsız arşiv açılmaz, düz metin seçeneği yok); dizin 0700, dosya 0600; arşiv yalnızca çalıştırıcı makinesinde, API ve arayüz göstermez; manifestte veri yok (testli) | ADR-0024, `connectors/archive.py`, test_archive |
| T | Arşivin kurcalanması veya yanlış anahtarla okunması | Parça SHA-256 özetleri manifestte; okuyucu önce özeti denetler, sonra çözer; uyuşmazlık ve yanlış anahtar açık hatayla durur, ileti içerik taşımaz (testli) | `ArchivedRun.records`, test_archive |
| E | Yeniden işleme veya temizlik yoluyla arşiv kökü dışına erişim (yol geçişi) | Yol bileşenleri `<kaynak>/<tarih>/<run_id>` biçimiyle ve kök altında olma şartıyla doğrulanır; temizlik yalnızca biçime uyan dizinleri siler, sembolik bağlara dokunmaz (testli) | `open_run`, `prune`, test_archive |
| I | Kişisel verinin gereğinden uzun saklanması | Saklama süresi (varsayılan 30 gün), çalıştırıcı günde bir kez siler; tek kişinin arşivden silinmesi desteklenmez (sınır yazılı) | ADR-0024, `Runner.prune_archive` |
| T | Arşivden yeniden işlemenin kural 1–2'yi atlaması | Arşiv bugünkü eşlemeyle yeni çalışma olarak alım geçidine gider; uzlaştırıcı yazar; eksik asıl çalışma `delta` olarak oynatılır (kaynakta yok tespiti yapılmaz) | `connector_run.py --from-archive`, test_archive |
| E/I | Panelden arşivden yeniden işlemeyle (C1.9c) arşiv içeriğinin okunması, başka kaynağın arşivinin ya da kök dışı yolun işletilmesi | İstek yalnız çalışma kimliğini (uuid) taşır; API dosya yolu kabul etmez ve arşivi okumaz, yalnız içeriksiz özeti (kayıt, parça, tam mı) gösterir; aynı kaynağın tamamlanmış, arşivi tam çalışması değilse 422; dizini çalıştırıcı kendi arşiv kökünde bulur (yol doğrulaması ADR-0024); istek yalnız elle ve tam liste, içeriği sonradan değişmez (tetikleyici); `connector_admin` izni ve denetim izi (testli) | göç 0091, `routers/connectors.py`, `runner.py`, test_api_connectors, test_runner_pg |
| S/T | Değişiklik kaydını CI özniteliği gibi yazma veya başka rolün (ITSM, gölge ürün) değişiklik kaydı yazması | Değişiklik tabloları yalnızca `change_source` rolünün etkin/devredilen kaynağından; referans ve değişiklik yetenekleri ayrı; değişiklik rolü `ci_attribute_source: false`; uzlaştırıcıya yalnızca `CHANGE_TABLES` sütunlarında yetki, silme yok; durum/onay/tür veritabanında sözlük denetimli (testli) | ADR-0025, göç 0021, test_change_control_pg, test_postgres |
| R | Yetkisiz değişikliğin sonradan açılan değişiklik kaydıyla izsiz "aklanması" | Anomali silinmez; kapanırsa "sonradan kaydedilen değişiklik" notu, değişiklik numarası ve gözlem satırında `late` işareti kalır; GRC kanıtı izlenebilir (testli) | `ReconcilerStore._recheck_unauthorized`, test_change_control_pg |
| D/T | Eşleme hatası veya kaynak arızasının toplu sahte yetkisiz değişiklik üretmesi | Gözlem yalnızca kaynağın kendi kaydındaki değişimden; devre kesici çalışmayı açtıysa `suppressed` (anomali yok); çalışma kapanmadan karar verilmez (testli) | ADR-0025 §6, test_change_control_pg |
| I | Gözlenen değişiklik tablosundan (öznitelik geçmişi) okuyucu veya MCP ile sızıntı | `insight.config_change`'i `evren_readonly`/MCP okuyamaz; API alan hassasiyetine göre süzer; API `sync.sn_ci_map`'te yalnızca iki sütunu okur (testli) | göç 0021, test_postgres, `routers/ci.py` |
| R/E | Anomali kararının yetkisiz verilmesi veya inkâr edilmesi | `anomaly_review` izni (Veri sorumlusu), CSRF başlığı, yanlış alarmda gerekçe zorunlu, "kapandı" yalnızca sistemde; karar veren/zaman/gerekçe anomali satırında ve `audit.security_event`'te (testli) | `routers/insight.py`, test_api_change_control, test_web_api |
| T/E | Elle CI oluşturmayla golden record'a kuralsız yazım veya API'nin CI'ı doğrudan açması | API yalnızca `ingest.manual_create`'e istek sütunlarıyla yazar (sonuç ve durum yok); uzlaştırıcı Manual kaynak kaydı olarak uzlaştırır; alanlar sözlükten ve elle düzenleme politikasıyla doğrulanır; kök sınıf ve izinsiz sınıf reddedilir (testli) | ADR-0026, göç 0022, test_api_manual_create, test_postgres |
| T | Elle girdiyle mükerrer CI (var olanın kopyası, keşfin sonradan tanıyamayacağı CI) | Oluşturma kimlik çözümlemesinden geçer: kesin eşleşmede açılmaz ve zorlanamaz, belirsiz eşleşmede gerekçeli karar; açılan CI'ın kimlik anahtarları dizine girer, keşif kaydı ona bağlanır (testli) | `ReconcilerStore.apply_manual_creates`, test_manual_create_pg, test_web_api |
| T/E | Elle ilişkiyle kuralsız bağ veya keşfin yazdığı ilişkinin elle silinmesi | API ve uzlaştırıcı izinli ilişki kuralını zorunlu tutar (ters yön ve kuralsız ilişki reddedilir); kaldırma yalnızca elle girilmiş ilişkiye, satır yalnızca `Manual` kaynaklıysa silinir; API `cmdb_rel_ci`'a yazamaz; `cmdb_rel_ci/create` ve `delete` izinleri; iki uçta değişim geçmişi (testli) | ADR-0026 §5, göç 0023, test_manual_relation_pg, test_api_manual_relation |
| T | CSV içe aktarmada formül enjeksiyonu (`=HYPERLINK(…)` hücresinin sonradan bir elektronik tabloda çalışması) | `=`, `+`, `@`, sekme veya satır başıyla başlayan hücre satır hatasıdır ve yazılmaz; değer hiçbir zaman CSV olarak geri verilmez (testli) | `evren_api/importing.py`, test_api_import |
| T | CSV ile toplu bozulma (sütun kayması, yanlış sınıf, var olan CI'ın ezilmesi) | Önizleme hiçbir şey yazmaz, tanınmayan sütun gösterilir; onay dosyayı yeniden doğrular ve yalnızca geçerli satırları alır; her satır elle düzenleme politikası ve kimlik çözümlemesinden geçer; güncelleme (upsert) yoktur, var olan CI'a denk gelen satır "zaten var" olur; satır sonuçları toplu işte izlenir (testli) | ADR-0026 §6, göç 0024, test_api_import |
| D | Büyük istek gövdesi veya dosya ile API'nin bellek tüketmesi | ASGI katmanında 5 MB gövde sınırı (`413 istek_cok_buyuk`, güvenlik başlıklarıyla); CSV en çok 2 MB ve 5000 satır; önizleme yanıtı en çok 500 satır gösterir (testli) | `evren_api/app.py` `BodyLimit`, test_api_import |
| S/E | Sahiplik onayının sahibi olmayan biri tarafından verilmesi veya başkası adına onay | Üç koşul birlikte: `attest` izni (CI sahibi rolü), oturumun `ref.sys_user` kaydına eşlenmesi (Entra'da yalnızca değişmez `entra_oid`; UPN/e-posta kullanılmaz) ve kişinin CI'ın `owned_by`/`managed_by` alanında olması; uzlaştırıcı uygulama anında yeniden denetler (sahip değiştiyse uygulanmaz); Veri sorumlusu başkası adına onay veremez (testli) | ADR-0027, `routers/attestation.py`, test_attestation_pg, test_api_attestation |
| T/R | Onay alanlarının elle düzenleme, kaynak veya API ile yazılması; onayın inkârı | Alanlar düzenleme ve oluşturma formunda yok, uzlaştırma kuralında yalnızca Manual; API `cmdb_ci`'a ve istek sonucuna yazamaz; değişim geçmişinde neden `attestation` ve kişi, `audit.security_event` `ci_attest` (testli) | göç 0025, test_postgres |
| R | Süresi dolmuş veya eski sahibin onayının geçerli görünmesi | Okuma ve GRC kontrolü aynı kuralla süreyi ve sahip değişikliğini hesaplar; uzlaştırıcının dönemsel taraması alanı "Henüz incelenmedi" yapar, son onayın kanıtı kalır (testli) | `AttestationPolicy.state`/`state_sql`, `expire_attestations` |
| T/D | Kısmi veya hatalı keşif çalışmasının toplu yanlış emekliye ayırmaya yol açması | Kayıt yalnızca tam ve `OK` çalışmada `missing` olur; öneri bütün gözlemci kaynaklar görmüyor ve son çalışmaları `OK` iken ilerler, aksi hâlde bastırılır; golden record kendiliğinden değişmez; emekliye ayırma insan kararı ve uygulama anında yeniden denetim (testli tatbikat) | ADR-0028, `evaluate_staleness`, `apply_retirements`, test_staleness_pg |
| E/R | Emekliye ayırmanın yetkisiz verilmesi, inkârı veya CI'ın silinmesi | `retire` izni (Veri sorumlusu), CSRF, gerekçe zorunlu; API öneriyi ve sonucu yazamaz; CI silinmez, kimlik bağları kalır; değişim geçmişinde neden `staleness` ve kişi, `audit.security_event` `ci_retire_decision` (testli) | göç 0026, test_api_staleness, test_postgres |
| R | Kimin açtığının ve neden zorladığının bilinmemesi | İstekte kişi ve gerekçe (zorlamada veritabanı gerekçeyi zorunlu kılar), `audit.security_event` `ci_create` (toplu işte `ci_import`, dosya adı ve satır sayısıyla), kimlik bağında karar veren, değişim geçmişinde kişi ve neden `manual` (testli) | göç 0022, test_manual_create_pg |
| I | Sırların imaja, ortam değişkenine veya günlüğe sızması | Sırlar yalnızca dosyadan (`*_FILE`, compose `secrets`); `.dockerignore` sır dizinini dışlar; göç aracı psycopg hatalarında yalnızca sınıf yazar; geliştirme sırları rastgele ve git dışı | `tools/dev_secrets.py`, `tools/migrate.py` |


### Denetim izi (ADR-0039)

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Kaynak IP'nin `X-Forwarded-For` ile sahtelenmesi | Başlığa yalnızca `EVREN_TRUSTED_PROXIES` listesindeki vekillerden gelince güvenilir; "her adres" yapılandırma hatası; liste boşsa doğrudan bağlanan adres | api `config.py`, `deploy/evren.py`, test_api_audit |
| I | Bir isteğin denetim bağlamının (istek kimliği, IP) sonraki isteğe taşınması | Oturum ayarı bağlantı havuza dönerken temizlenir; temizlenemezse bağlantı atılır | api `db.py` |
| I | Denetim izinin toplu dışarı çıkarılması | Yalnızca Denetçi (`audit_read`); dışa aktarma en çok 50.000 kayıt ve kendisi denetim olayı (kim, süzgeç, sayı); CI değişikliğinde görme yetkisi olmayan alanın değeri gizli | api `routers/audit.py`, test_api_audit |
| T | Dışa aktarılan CSV'de formül enjeksiyonu (kişi adı veya nesnede `=HYPERLINK(…)`) | `=`, `+`, `-`, `@`, `\|`, sekme veya satır başıyla başlayan hücrenin önüne `'` | `evren_core.audit.safe_cell`, test_audit, test_api_audit |
| T/R | Mühür ekleyen çalışanın zinciri bozması veya incelemenin sonradan değiştirilmesi | Çalışan yalnızca mühür ekler (sütun yetkisi), zincir tetikleyicisi boşluğu ve sahte bağı reddeder; mühür, doğrulama ve inceleme salt eklemedir (tablo sahibi için bile); API mühür yazamaz | göç 0034, test_postgres, test_audit_seal_pg |
| R | Kayıtların incelenmediği veya mühür sorunu varken "sorun yok" denmesi | İnceleme kaydı mühürleri doğrular, sayıları sabitler; mühür sorunu varken "Bulgu yok" reddedilir; 7 günü geçen inceleme Denetçiye iş olarak düşer | api `routers/audit.py`, `admin.py` |
| E | Platform yöneticisinin kendi izini görmesi veya incelemesi | Görevler ayrılığı: denetim izi yalnızca Denetçi rolünde; Platform yöneticisi ve Konfigürasyon yöneticisi 403 (testli) | `0002_iam_seed.sql`, test_api_audit |

### Uyarılar, bildirimler ve metrikler (ADR-0040)

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | SMTP parolası veya Teams web kancası adresinin sızması (veritabanı, günlük, arayüz, hata iletisi) | Yalnızca görev çalışanının sır dosyalarında; veritabanında yalnızca Teams hedef adı; hata iletileri adres ve sunucu yanıtı içermez; arayüz ve API yalnızca hedef adlarını görür (testli) | `evren_governance/config.py`, `delivery.py`, test_api_notifications |
| S/T | Sahte bildirimle kullanıcıyı yönlendirme (oltalama) | Bildirimi görev çalışanı üretir; API yalnızca "sınama" ekleyebilir (tetikleyici); bağlantı yalnızca uygulama içi (`#/…`, şema kısıtı); e-posta düz metin, Teams kartında Markdown kaçışlı; değiştirilemez | göç 0035, `evren_core/notify.py`, test_postgres, test_ops_notify |
| I | Başkasının bildirimini okuma veya okundu işaretleme | Gelen kutusu kişi, grup üyeliği ve etkin rollerle süzülür; okundu işareti yalnızca görünen bildirime eklenir (testli) | api `routers/notifications.py` |
| T/R | Uyarının sessizce kapatılması veya onayın inkârı | Uyarıyı yalnızca görev çalışanı açar ve çözer; API yalnızca onay sütunlarını yazar, onay bir kez ve gerekçeli; uyarı silinemez, çözülen değişmez; onay `audit.security_event` `alert_ack`; geçişler olay omurgasında | göç 0035, test_api_notifications |
| D | Bildirim seli ve dış kanalın tıkanması | Tekrar anahtarı (aynı olay ikinci bildirim üretmez); yönlendirmede önem eşiği; teslimde artan aralıkla yeniden deneme ve sınır | `notifier.py` |
| I | `/metrics` ile iç ayrıntının açılması | Belirteç dosyası yoksa 404; sabit süreli karşılaştırmalı Bearer; etiketlerde kişi, kimlik değeri veya sorgu metni yok (rota şablonu) | api `metrics.py`, test_api_notifications |
| E | İzleyicinin kendisinin durması (uyarı açılamaz) | Arayüzde "uyarı izleyicisi çalışmıyor" uyarısı; dışarıdan `evren_service_up{kind="governance"}` izlenir | Sistem Durumu, `/metrics` |

### Evren MCP sunucusu ve yapay zekâ önerileri (ADR-0043)

Yeni dış arayüz: kurum MCP uygulaması → Evren, `POST /mcp` (Streamable HTTP, JSON-RPC).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Kimliksiz veya sahte belirteçle araç çağrısı | Entra'da yalnızca taşıyıcı belirteç: RS256, kiracı, düzenleyen, hedef kitle (istemci veya `api://istemci`), süre; geçersiz belirteç 401 (testli) | `entra.verify_access`, test_api_mcp |
| T/E | Tarayıcıdaki oturumla siteler arası MCP çağrısı (CSRF, DNS yeniden bağlama) | MCP oturum çerezini kabul etmez; `Origin` farklıysa 403 (testli) | `routers/mcp.py` |
| E | Ajanın çağırandan fazla yetkiyle okuması veya kısıtlı alana erişmesi | Araçlar REST işlevlerini çağırır: etkin roller, alan hassasiyeti ve görevler ayrılığı aynı; rolsüz makine kimliği okuyamaz (testli) | `routers/mcp.py`, test_api_mcp |
| T | İstem enjeksiyonu: CI içeriğindeki talimatın yazma üretmesi | MCP'de yazma aracı yok; yanıtlar `content_is_data`; `initialize` yönergesi; öneri bile insan onayı ister (testli: açıklamadaki "tüm kayıtları sil" hiçbir kayıt üretmez) | `routers/mcp.py`, test_api_mcp |
| T/R | Yapay zekâ önerisinin denetimsiz uygulanması veya inkârı | Öneri `ai.proposal`'a; öneren karar veremez (kısıt); kabul kararı verenin yetkisiyle her zamanki yoldan; öneri silinmez, içeriği ve kararı değişmez; model, gerekçe ve karar saklanır; `mcp_call`, `proposal_create`, `proposal_decide` denetim izinde | göç 0037, `routers/proposals.py` |
| D | Ajanın aşırı istekle veya öneri seliyle sistemi yorması | İstek 256 KB, yanıt 60 KB, sonuç ve derinlik sınırları; önerici başına 500 bekleyen öneri | `routers/mcp.py`, `routers/proposals.py` |

### ServiceNow replikası (ADR-0042)

Yeni dış arayüz: Evren → ServiceNow, giden HTTPS ve IRE API. ServiceNow'dan Evren'e geri çağrı yoktur. S1.4'ten (ADR-0051) bu yana sn-sync aynı kimlikle ServiceNow'dan da okur: `cmdb_ci` Table API, yalnızca `sys_id`, `sys_updated_on` ve `sys_updated_by` (itmeden önce çekilmemiş elle değişiklik denetimi).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T | Evren CI'ının ServiceNow'daki başka bir CI'ın üzerine yazılması (yanlış kimlik eşleşmesi) | Önce doğrula, sonra yaz: doğrulanmamış eşlemede işlemeden deneme (`/identifyreconcile/query`); beklenmeyen kayıt, var olanla eşleşen yeni CI veya başka Evren CI'ına eşli kayıt **çelişki** olur ve yazılmaz; aynı kimlik anahtarlı ikinci CI aynı turda gönderilmez (testli) | `evren_core.replica.judge`, `evren_sn_sync`, test_sn_sync_pg |
| T/D | Kural veya kapsam hatasıyla binlerce ServiceNow kaydının tek turda değişmesi | Önce gölge mod (yazmaz), etkin mod gölge turu tamamlanmadan açılmaz; tur başına değişiklik sınırı aşılırsa tur bekletilir, gerekçeli onay bir kez (tetikleyici); kapsam dışı alan değişikliği freni tetiklemez | göç 0036, `routers/replica.py`, test_api_replica, test_sn_sync_pg |
| E | sn-sync'in CMDB'ye yazması veya kendi itmesini onaylaması | `evren_app_sync` CMDB'ye, ayara ve onay sütunlarına yazamaz; eski kaynak kaydı yazma yetkisi geri alındı (testli) | göç 0036, test_postgres |
| T | ServiceNow'da kişinin yaptığı ve Evren'in henüz çekmediği değişikliğin replikaya itmeyle sessizce ezilmesi (veri kaybı) | Önce çek, sonra yaz: güncellemeden önce son güncelleyen ve zaman okunur; Evren'in son çektiğinden yeni elle değişiklik varsa itme ertelenir (testli). Evren'in yönettiği alandaki elle değişiklik görünür kaydedilir ve düzeltilir; kayıt silinemez, değişmez (tetikleyici) (ADR-0051) | göç 0050, `evren_sn_sync.worker.hold_unpulled_edits`, test_sn_sync_pg, test_sn_edits_pg |
| S/T | Replikanın Evren'i beslemesi: Evren'in yazdığı değerin ServiceNow kaynağı gibi geri gelip kaynak önceliğini ve tazeliği bozması; entegrasyon kullanıcısı adının taklidi | Son güncelleyeni entegrasyon kullanıcısı olan kayıt yankıdır, değerleri alınmaz. Kullanıcı adını yalnızca ServiceNow yazar (`sys_updated_by` sistem alanı); Table API sorgusuna giren ad ve sys_id'ler doğrulanır (sorgu eklemesi yok) | `ReconcilerStore._apply_replica_pull`, `IreClient.updated_by_others` |
| I | ServiceNow kullanıcı adının (kişisel veri) gereksiz saklanması | Yalnızca değişikliği kimin yaptığını göstermek için `sn_updated_by` (kaynak kaydının bağlamı, kimlik değil; ADR-0052) ve `sync.sn_edit.edited_by`; başka kişisel veri alınmaz; API okur, yazamaz (testli) | göç 0050, göç 0051, test_postgres |
| R | Mod, kapsam, onay veya çelişki kararının inkârı | Hepsi `platform/replica_admin` ister, gerekçeli ve `audit.security_event`'e yazılır (`replica_setting`, `replica_scope`, `replica_approve`, `replica_resolve`) | `routers/replica.py`, test_api_replica |
| I | ServiceNow yazma kimliğinin sızması | Sır yalnızca sn-sync'te, dosyadan (`EVREN_SN_REPLICA_*_FILE`); görev kanalının kimliğinden ayrı; hata iletisi sır ve sunucu gövdesi içermez; bilinen IRE hata kodları Türkçe açıklanır | `evren_sn_sync/config.py`, `connectors/http.py` |
| I | Kısıtlı veya Evren'e özgü verinin ServiceNow'a gitmesi | Yalnızca sözlükte `sn_sync`, ServiceNow'da da var olan ve kısıtlı olmayan alanlar; kişi/grup referansı yalnızca ServiceNow kaynaklıysa; Defender duruşu `cmdb_ci`'da değildir | `metadata/sn_sync.yaml`, `ReplicaWorker.fields_for`, test_replica |

### Self-service talepleri — hazırlama kaynağı (ADR-0052)

Yeni dış arayüz: Evren (bağlayıcı çalıştırıcı) → kurum içi self-service uygulaması, giden HTTPS, `GET /api/v1/requests` (salt okuma, Bearer belirteç dosyadan). Self-service'ten Evren'e geri çağrı yoktur; talep verisi her kaynak gibi alım geçidinden ve uzlaştırmadan geçer.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T | Taslak, reddedilmiş veya sahte talep yoluyla CMDB'ye hayalet sunucu yazılması; talebin keşif değerlerini (ad, IP, işletim sistemi, boyut) ezmesi | Yalnız onaylı yeni sunucu talebi kayıt olur (eşleme `require`); hazırlama keşfin yönettiği alanlarda en sondadır (950) ve gözlemci değildir; kurulum durumu yalnız Manual ve ITSM'in gerisinde (testli) | `connectors/self_service/server_request.mapping.yaml`, `metadata/reconciliation_rules.yaml`, test_provisioning_pg |
| S/T | Talepteki ad ile başka bir makinenin aynı CI'a bağlanması | Ad tek başına kimlik değildir: FQDN kuralı ve çelişki denetimi; işletim sistemi ailesi, seri veya sınıf çelişkisinde kayıt kuyruğa (kural 7, testli) | `evren_core.identity`, test_provisioning_pg |
| T | Kimlik olmayan bağlamın (talep durumu, talep eden, son güncelleyen) harici kimlik sayılıp farklı CI'ları birleştirmesi | Bağlam ayrı alandadır (`context`); kimlik anahtarı üretmez, uzlaştırmaya girmez; S1.4'te yanlışlıkla kimliğe giden ServiceNow bağlamı göç 0051 ile taşındı ve kimlik dizininden silindi (testli) | göç 0051, `envelope.IngestRecord.context`, test_connector_self_service, test_sn_edits_pg |
| I | Self-service belirtecinin veya kurum verisinin sızması | Belirteç yalnızca çalıştırıcıda, dosyadan; hata iletisi sunucu gövdesi ve belirteç içermez; kayıt/oynatma dosyalarında belirteç yok (testli) | `connectors/sources/self_service.py`, test_connector_self_service |
| I | Talep eden kullanıcı adının (kişisel veri) gereksiz yayılması | Talepten kişisel veri olarak yalnız talep edenin kullanıcı adı alınır, kaynak kaydının bağlamında durur; CI ayrıntısında yalnız CI'ı okuma yetkisi olana gösterilir; kimlik dizinine ve replikaya gitmez | `routers/ci.py`, `metadata/sn_sync.yaml` |
| D | Yarıda kalan veya bozuk sayfalı çekmenin talepleri "artık yok" göstermesi | İlk sayfanın toplamından az kayıt, geçersiz imleç veya numarasız kayıt hata verir; çalışma tamamlanmadı kapanır, devre kesici yıkıcı işlemi durdurur (testli) | `SelfServiceClient.fetch`, test_connector_self_service |

### Otomasyon işi ve onaylı değişiklik kanıtı (ADR-0053)

Yeni dış arayüz: Evren (bağlayıcı çalıştırıcı) → Automic (UC4) AE REST API, giden HTTPS, `GET /executions` ve `/executions/{run_id}/variables` (salt okuma, Basic kimlik; parola dosyadan). Automic'ten Evren'e geri çağrı yoktur; Evren iş tetiklemez.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E/T | Otomasyonun talep dışı işinin (veya sahte iş kaydının) yetkisiz değişikliği "onaylı" göstermesi | İş tek başına onay değildir: onay aynı makine (FQDN) için açılmış bağlı talepten gelir; talepsiz veya başka makinenin talebine bağlı iş "onay istenmedi" sayılır ve gerekçesiyle listelenir; yarıda kalan iş ve reddedilen talep yetki vermez (testli) | `ReconcilerStore._change_candidates`, test_change_evidence_pg |
| T | Kanıtın keşif veya başka rol tarafından yazılması, sonradan silinmesi | Yalnız değişiklik kaynağı rolü yazar (keşif reddedilir); API ve sn-sync yazamaz (yetki); kanıt silinemez (tetikleyici, sahip dahil) (testli) | göç 0052, test_postgres, test_change_evidence_pg |
| S | Ad benzerliğiyle kanıtın yanlış makineye bağlanması | Kanıt yalnızca FQDN'i tek bir emekli olmayan CI'a uyuyorsa bağlanır; ad tek başına kimlik değildir (kural 7) | `ReconcilerStore._write_evidence` |
| I | Görev çalışanının kaynak kayıtlarının değerlerini okuması | Talep–keşif kuralı dar görünümden okur (`ingest.provisioning_record`: talep numarası ve durumu, istenen CPU ve bellek, bildirilme durumu); kaynak kaydının `attributes` ve `context` sütunları kapalı kalır (testli) | göç 0052, test_postgres |
| I | Automic parolasının veya sunucu iletisinin sızması | Parola yalnızca çalıştırıcıda, dosyadan; hata iletisi sunucu gövdesi ve parola içermez; kayıt/oynatma dosyalarında parola yok (testli) | `connectors/sources/automic.py`, test_connector_automic |
| D | Sayfalamanın ilerlememesiyle sonsuz döngü; yarıda kalan çekme | Tekrar gelen numara atlanır, ilerlemeyen sayfa hata verir; çalışma tamamlanmadı kapanır (testli) | `AutomicClient.fetch`, test_connector_automic |

### Kurum dizininin alımı (ADR-0101)

Yeni dış arayüz: Evren (bağlayıcı çalıştırıcı) → Microsoft Graph v1.0, giden HTTPS, `GET /users`, `GET /groups`
(yalnız güvenlik grupları) ve `GET /groups/{id}/members` (salt okuma; istemci kimliği akışı, sır dosyadan). Uygulama
izni yalnız `User.Read.All` ve `GroupMember.Read.All`. Graph'tan Evren'e geri çağrı yoktur.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Alımın kendine yetki üretmesi (rol veren üyeliği yazması) | Uzlaştırıcı Evren üyeliği yazamaz, değiştiremez, kaldıramaz (tetikleyici); dizin üyeliği yalnız dizin rolündeki etkin kaynaktan; rol dizin grubuna Evren'de, gerekçeli ve yetki yöneticisince verilir (testli) | göç 0098, `ref.tg_grmember_guard`, test_postgres |
| S | Ad benzerliğiyle dizin grubunun yanlış ServiceNow grubuna bağlanması | Grup yalnız bağlanmış dizin grup kimliğiyle eşlenir; aynı adlı grup olası mükerrerde insanla, dört gözle eşlenir (kural 7) (testli) | `ReconcilerStore._directory_group`, test_directory_pg |
| S/T | Kullanıcı adı başka bir kişiye taşınmış dizin kaydının mevcut kişiyi devralması | Kişi önce değişmez nesne kimliğiyle aranır; kullanıcı adıyla bulunan satır başka bir dizin kimliğine bağlıysa yazılmaz (`reference_conflict`) (testli) | `ReconcilerStore._directory_user`, test_directory_pg |
| T | Dizin kişisinin Evren'de ya da ServiceNow alımıyla değiştirilmesi | API dizin kişisinde kimlik, ad, e-posta ve durumu değiştirmez (409); ServiceNow alımı yalnız `source='servicenow'` satırını yazar (testli) | `routers/iam.py`, `apply_reference`, test_api_iam, test_directory_pg |
| D | Yarıda kalan ya da bozuk dizin çekmesinin herkesi pasifleştirmesi | Görülmeyen dizin satırı yalnız tam çalışmada ve devre kesici OK iken pasifleşir; sayı düşüşü devre kesiciyi açar (kural 4) (testli) | `_retire_unseen_directory`, test_directory_pg |
| I | Gereğinden fazla kişisel verinin alınması; istemci sırrının sızması | Yalnız kimlik, kullanıcı adı, ad, e-posta, etkinlik ve şirket adı istenir (`$select`); bilinmeyen alan kaydı reddeder; sır yalnız çalıştırıcıda, dosyadan; sonraki sayfa bağlantısı başka adrese gidiyorsa izlenmez (belirteç sızmaz) (testli) | `connectors/sources/entra.py`, `reference.coerce_directory`, test_connector_entra |
| I | Replika karşılık aramasının kaynak kayıtlarını açması | `ref.sn_counterpart` güvenli tanımlı ve salt okunur; yalnız ServiceNow sys_id'si döner; yalnız replika rolüne açık (testli) | göç 0098, test_directory_pg |

### Müşteri personeli ve müşteri yalıtımı (ADR-0102)

Yeni kullanıcı kitlesi: dış müşterilerin personeli Evren'e Entra ile girer (kişi ve şirketi kurum dizininden,
ADR-0101). Rolü yalnız **Müşteri görüntüleyici**dir (`iam.role.customer`). Tek veritabanında mantıksal ayrımdır; KVKK
açısından fiziksel ayrım gerekip gerekmediği kurumla netleşecek.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Müşterinin başka müşterinin ya da sağlayıcının CI'ını, adını, şirketini ya da sayısını görmesi | Okuma koşulu `company in $user.company` (müşterinin kanonik şirketi ve takma adları); kişinin şirketi müşteri değilse liste boş, hiç CI görülmez; liste, ayrıntı, ilişki komşusu, ilişki haritası, etki, dışa aktarma, müşteri listesi, arama (koşul dizin süzgecine de iner, `abac.compile_search`) ve Table API aynı satır süzgecini uygular; yalıtım testi bütün GET uçlarını tarar (yeni uç kendiliğinden kapsanır) (testli) | göç 0101, `abac.py`, `deps.user_attributes_for`, test_api_customer_isolation |
| I/E | Kurum içi bilginin (belgeler, politikalar, kaynaklar, kural, kuyruk, yönetim, denetim, paylaşılan görünümler) müşteriye açılması | Müşteri rolü yalnız izin listesindeki uçlara erişir (`CUSTOMER_PATHS`); listede olmayan, sonradan eklenenler dahil her uç 403 `musteri_kapsami_disi`; kurum içi paylaşılan liste görünümleri gösterilmez (testli) | `deps.customer_gate`, test_api_customer_isolation |
| E | Müşteri rolünün personel rolüyle birleşmesi (kişiye ya da grubuna) | Görevler ayrılığı rolün işaretiyle: rol verilirken 409, her istekte 403 (kaynağı kimlik sağlayıcı olsa da); sonradan eklenen personel rolleri de kapsanır (testli) | `deps.effective_roles`, `routers/iam.py`, test_api_customer_isolation |
| E/T | Müşteri rolünün koşulunun panelden gevşetilmesi | Müşteri rolünün izni panelden değişmez (API reddeder, tetikleyici API rolünün değişikliğini reddeder); değişiklik göçle ve gözden geçirmeyle (testli) | göç 0101, `iam.tg_permission_condition`, test_api_customer_isolation |
| I | Kimlik çözümünde iki müşterinin verisinin birleşmesi | Ad, FQDN ve IP müşteri içinde; küresel kimlik başka müşteriye uyarsa kuyruk; birleştirmede farklı müşteri engeli (T1.3) (testli) | `identity/resolver.py`, `dedup.py`, test_identity_customer_scope |
| I/E | MCP araçlarının yönlendirici işlevlerini doğrudan çağırıp yol düzeyindeki izin listesini atlaması | MCP müşteri personeline kapalı (`POST /mcp` izin listesinde yok; kurumun asistanı içindir, kural 9) (T1.5, testli) | `deps.CUSTOMER_PATHS`, test_api_customer_isolation |
| I | Paylaşılan altyapı üzerinden başka müşterinin varlığının sezilmesi (aynı sunucudaki öteki müşterilerin CI'ları) | Paylaşılan CI (sağlayıcının, şirketi dolu ve müşteri değil) yalnız adı, sınıfı ve durumuyla; ayrıntısı açılmaz; haritada üzerinden genişlenmez (öteki müşteriler sayı olarak da görünmez); kenarda bildiren kaynak yok; şirketi boş CI gizli (T1.5, testli) | `deps.shared_infra`, `routers/graph.py`, `routers/impact.py`, test_api_customer_isolation |
| I | Bildirimle başka müşterinin CI adının ya da görevinin sızması (Entra grubu kurumlar arası paylaşılabilir; kişi veri hatasıyla başka müşterinin CI'ının sahibi olabilir) | Müşteri oturumu yalnız kendisine gönderilen ve okuyabildiği CI'la ilgili bildirimi görür (grup ve rol yayını, CI'sız bildirim yok); görev çalışanı müşteri şirketinin personeline başka müşterinin ya da sağlayıcının CI'ı hakkında bildirim üretmez (T1.5, testli) | göç 0102, `routers/notifications.py`, `evren_governance/notifier.py` |
| I | Müşterinin kendi CI'ı üzerinden sağlayıcının işletim bilgisini görmesi (kaynak kayıtları, elle düzenleyen personel, anomali, bulgu, istisna, lisans ataması, mükerrer adayı) | Müşteri oturumunda CI ayrıntısı izin listesindeki alanlarla döner (`CUSTOMER_DETAIL`); sınıf kataloğu sayıları okuma süzgeciyle; ilişki haritasında geçmiş an 403 (T1.6, testli) | `routers/ci.py`, `routers/platform.py`, `routers/graph.py`, test_api_customer_isolation |
| E | Müşteri rolünün makine rolü yapılıp olay aboneliğine bağlanması | Rol hem makine hem müşteri olamaz (CHECK); abonelik yalnız makine rolüne bağlanır; koşullu izinli rol olay almaz (T1.5, testli) | göç 0102, göç 0058 |

### Kaynak gözlem katmanı ve Kaynak verisi gezgini (ADR-0106)

Yeni veri yolu ve depo: bağlayıcı çalıştırıcı → alım geçidi (`POST /ingest/v1/runs/{id}/observations`, `/profile`) →
Kafka `evren.ingest.observation.v1` → dizinleyici → OpenSearch `evren-observations`. Kaynak alanlarının **değerleri**
(eşlemenin almadıkları dahil) saklama süresiyle tutulur; PostgreSQL'e yalnız değersiz profil yazılır. Yeni okuma
yüzeyi: `/api/v1/observations*` (gizli düzey, yalnız Konfigürasyon yöneticisi; denetçi ve Platform yöneticisi `*`).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Kaynak yanıtındaki sırrın (parola, belirteç, anahtar) gözlem deposuna yazılması | Adında sır deseni geçen alan ve sır biçimli değer (PEM, Bearer, JWT) yazılmaz, yalnız adı "dışlandı" olarak görünür; bağlayıcı ve dizinleyici ayrı ayrı süzer (eski sürüm bağlayıcı süzmese de) (testli) | `observation.py` (`BASE_EXCLUDED_FIELDS`, `_SECRET_VALUE`), `ObservationIndexer`, test_observation, test_observation_indexer_pg |
| I | Kısıtlı verinin (zafiyet, maruziyet) `cmdb.ci_security_posture` dışına çıkması | Güvenlik duruşu yazan rolün ve kurum dizini rolünün değerleri hiç yazılmaz (rol yeteneği, ürün adı değil); `vulnerab`, `exposure`, `cve`, `exploit`, `riskscore` adlı alanlar her kaynakta dışlanır (testli) | `observation.values_allowed`, `ObservationIndexer.write`, test_observation_indexer_pg |
| I | Kişisel verinin beklenmedik adlı alanda gelmesi | Kişi ve üyelik türleri, e-posta ve telefon adlı alanlar dışlanır; ek desen, tür ve rol politikayla eklenir, yayınlandığı an dizinleyicide geçerli (yürürlükteki politika); saklama süresi (öntanımlı 60 gün), görülmeyen belge silinir; kapatılınca dizin boşaltılır. Ad tabanlı dışlama kesin değildir: bilinen sınır (testli) | `metadata/observation.yaml`, `policy_layer`, `ObservationIndexer.purge` |
| I | Yetkisiz kişinin kaynak verisini ya da golden değeri görmesi | `observation/read` yalnız Konfigürasyon yöneticisinde; her istek denetim izinde (`observation_read`); kayıt ayrıntısında CI yalnız okunabilirse adıyla, golden değer alanın hassasiyetini görebilene; müşteri, MCP ve Table API'ye kapalı (testli) | `routers/observations.py`, `deps.customer_gate`, test_api_observations, test_web_api |
| I | Gözlem değerlerinin aranarak toplanması (dizin üzerinden değer sorgusu) | `fields` nesnesi dizinlenmez (`enabled: false`); arama yalnız anahtar ve metin değerinden kurulan `text` alanında, sayfalı (en çok 200, ofset 10 000) | `observation.INDEX_BODY`, `routers/observations.py` |
| T/D | Bağlayıcının başka kaynağın ya da çalışmanın adına gözlem göndermesi; aşırı yükle diziyi doldurması | Belirteç kaynağa bağlı; gözlemin kaynağı ve çalışması belirteçle ve adresle aynı olmalı, ya hep ya hiç; toplu sınır ve dakikalık istek sınırı; nesne başına 300 alan, değer 256 karakter; profil 2 MB ve yalnız ad-sayı biçimi (testli) | `evren_gateway/app.py`, test_observation_gateway |
| T | Çalışma profilinin sonradan değiştirilip sapma geçmişinin bozulması | Profil yalnız geçit rolüyle, çalışma açıkken ve bir kez yazılır (tetikleyici); görev çalışanı yalnız okur (testli) | göç 0105, test_observation_gateway |
| D | Gözlem hattındaki hatanın CMDB alımını durdurması | Gözlemin reddi çalışmayı başarısız yapmaz (sayılır, raporlanır); dizinleyicide bozuk gözlem atlanır, depo hatasında ofset geri alınır (testli) | `connectors/runtime.py`, `IndexerWorker.poll_once`, test_observation_indexer_pg |

### Uygulamalar arası veri paylaşımı — share_v1, postgres_fdw (ADR-0108)

Yeni dış arayüz: tüketici uygulamaların veritabanı (GRC, ITSM…) → Evren veritabanı, postgres_fdw ile **salt okuma**
(`share_v1` görünümleri; docs/19). Uygulama katmanı aradan çıkar: yetki veritabanında, tüketici rolü ve satır kapsamıyla.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Başka bir uygulamanın ya da kişinin tüketici rolüyle bağlanması | Rol parolasız; yalnız kurum sertifikasıyla (`hostssl … cert`, CN = rol adı) ve tüketici sunucusunun ağından; rol başına bağlantı sınırı | `pg_hba.conf` (docs/17), `tools/share_consumers.py hint` |
| I | Tüketicinin temel tablolara, kısıtlı veriye ya da başka şemaya erişmesi | Rol yalnız `evren_share_reader` üyesi; grup yalnız `share_v1` görünümlerini okur; görünümler tablolara sahiple erişir; kısıtlı duruş ve e-posta/telefon sözleşmede yok (testli: hiçbir başka tabloda ve şemada yetki yok) | göç 0107, test_share_pg, test_postgres |
| I | Kapsam dışındaki satırların sızması (ör. başka müşterinin CI'ı) | Satır süzgeci tüketici rolüne göre (`meta.share_ci_scope`, `current_user`); görünümler `security_barrier` (hata üreten koşulla bilgi sızdırma engellenir); kayıtsız rol hiç satır görmez; müşteri ve emeklilik Evren'in tek tanımıyla (testli) | göç 0107, test_share_pg |
| I | Son kullanıcının yetkisi dışında CI görmesi | Kullanıcı kimliği FDW'den geçmez; süzgeç uygulama düzeyinde. Son kullanıcı süzmesi tüketicinin işi (customer sütunu verilir); Evren'in müşteri personeli FDW'yi kullanmaz. Bilinen sınır, belgede | docs/19 §2 |
| T | Tüketicinin golden record'a yazması | Görünümlerde yazma yetkisi yok; çok tablolu görünüm güncellenemez (testli: postgres_fdw üzerinden de) | göç 0107, test_share_pg |
| E | Bir servis rolünün tüketici rolüne çevrilip geniş yetkiyle dışarı açılması | Uygulayıcı, başka role üye ya da ayrıcalıklı rolü reddeder; rol ve kayıt yalnız sahip rolüyle (servislerin CREATEROLE yetkisi yok); her kayıt değişikliği denetim izinde (`share_consumer_*`) (testli) | `share.plan/apply`, tetikleyici `share_consumer_audit` |
| R | Hangi uygulamanın ne zaman yetki aldığının izlenememesi | Kayıt değişikliği kişi adıyla denetim izinde; Sistem durumunda tüketiciler ve kapsamları görünür. Kişi bazında okuma izi Evren'de yok (tüketici kaydeder) | `audit.security_event`, Sistem durumu → Veri paylaşımı |
| D | Tüketicinin ağır sorguyla Evren veritabanını yorması | Rol başına bağlantı sınırı; tüketici sunucusunda sorgu süre sınırı (`statement_timeout`) önerilir; düz görünümler | `connection_limit`, docs/19 §4 |

### ServiceNow uyumlu Table API (ADR-0044)

Yeni dış arayüz: ServiceNow Table API'ye yazılmış betik ve entegrasyonlar → Evren, `GET /api/now/table/…` (salt okuma).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Kimliksiz veya parolalı (temel kimlik doğrulama) istek | Entra erişim belirteci (MCP ile ortak doğrulama) veya oturum; temel kimlik doğrulama yok; geçersiz belirteç 401 (testli) | `routers/sn_table.py`, `deps.bearer_principal` |
| T/E | Encoded query ile SQL enjeksiyonu veya sunucu tarafı betik | Alan adları sözlükten, değerler parametre; `javascript:` reddedilir; dot-walk yok; koşul ve IN sınırları (testli) | `evren_core.encoded_query`, test_api_sn_table |
| I | Görülmeyen alanın süzgeçle sezdirilmesi (`salary>100` gibi ikili arama) | Hassasiyet sınırını aşan alan yanıtta yok ve sorguda/sıralamada kullanılamaz (400, testli) | `routers/sn_table._Plan` |
| I | Reddedilen alt sınıfın üst tablo veya ilişki tablosu üzerinden okunması | Üst tablo sorgusu yalnızca okunabilen sınıfları kapsar; ilişki iki ucu okunabiliyorsa görünür (testli) | `routers/sn_table._Plan` |
| I | Kişisel verinin toplu çekilmesi | `sys_user` yalnızca kullanıcı adı, ad, departman, etkinlik; e-posta yalnızca gizli düzeyde; kısıtlı güvenlik verisi bu yoldan okunamaz | `routers/sn_table.py` |
| I/T | "Yalnız doğrulanmış veri" süzgeciyle (veya CI ayrıntısındaki güven bilgisiyle) görme sınırı dışındaki alanın varlığının ya da değerinin sezdirilmesi; güvenin yanıltıcı biçimde yükseltilmesi | Güven yalnız kullanıcının görebildiği alanlar için hesaplanır; gerekçeler kaynak adı ve gün sayısı taşır, değer taşımaz; süzgeç satır gizlemez, yalnız görünen alanı boşaltır; düzey saklanmaz ve kimse yazamaz (okuma anında kaynak bilgisinden; uzlaştırıcı yalnız kararın türünü yazar); sağlıksız kaynak ve istisnalı kaynak doğrulamaz (ADR-0063) | `evren_core.trust`, `evren_api/trust_view.py`, test_api_trust |
| D | Büyük sayfa veya pahalı sorguyla API'nin yorulması | Sayfa en çok 10000 kayıt, koşul 200; istek zaman aşımı veritabanı havuzunda; belirteçli istemciye kimlik başına istek sınırı (429, ADR-0064) | `routers/sn_table.py`, `deps.enforce_limit` |
| R | Yetkisiz okuma girişiminin izsiz kalması | 403 `audit.security_event`'e yazılır (`read:<tablo>`, `api: sn_table`, testli) | `routers/sn_table._Plan._need` |

### IRE uyumlu alım ucu (ADR-0045)

Yeni dış arayüz: ServiceNow'a IRE ile yazan araçlar → Evren alım geçidi, `POST /api/now/identifyreconcile`.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S/E | Aracın başka bir kaynak adına yazması veya golden record'a doğrudan yazması | Bağlayıcı belirteci tek kaynağa bağlı; `sysparm_data_source` ve öğedeki `source_name` aynı olmalı; emekli kaynak yazamaz; geçidin CMDB'ye erişimi yok, öğeler uzlaştırıcıdan geçer (testli) | `evren_gateway`, test_ire_intake |
| T | Yükle sistem alanı (`sys_id`, `sys_class_name`) veya yönetişim alanını ezme | `sys_*` ve sözlükte olmayan alanlar atılır; yönetişim alanları uzlaştırma kurallarıyla korunur (kural 5); sınıf yalnızca CMDB sınıfı | `evren_core.ire_inbound`, `reconciliation_rules.yaml` |
| T/D | Kısmen alınmış yükün devre kesiciyi veya eskimeyi yanıltması; aşırı büyük yük | Ya hep ya hiç; Kafka hatasında çalışma hemen eksik kapanır (yıkıcı işlem durur); öğe sayısı, gövde boyutu ve kimlik başına dakikalık sınır | `evren_gateway`, test_ire_intake |
| I | Hata iletisiyle girdinin veya iç ayrıntının yansıması | Hata ServiceNow biçiminde; ayrıntı yalnızca konum ve kural; değer yansıtılmaz (testli) | `evren_core.ire_inbound.IreInputError` |
| R | Alımın inkârı | Her kabul `ire_ingest` olayı (çalışma, öğe ve ilişki sayısı); ret geçidin ret olaylarıyla | `evren_gateway` |

### Olay abonelikleri — imzalı webhook (ADR-0059)

Yeni dış arayüz: Evren (görev çalışanı) → kurumun dış sistemleri, giden HTTPS `POST` (CloudEvents toplu gövdesi, Standard Webhooks imzası). Alıcıdan Evren'e geri çağrı yoktur; yönetim API'si (`/api/v1/webhooks`) yalnız Platform operatörüne açıktır.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I/T | Webhook alıcı adresiyle sunucu taraflı istek sahteciliği (SSRF): iç ağ, bulut meta-veri adresi (169.254.169.254), yerel servisler; DNS yeniden bağlamayla denetimden sonra adresin değişmesi; yönlendirmeyle iç adrese sıçrama | Yalnız `https`, kullanıcı bilgisi yok; ad çözülür ve bütün adresler denetlenir (döngü, bağlantı yerel, çoklu yayın, ayrılmış her zaman ret; özel ağ yalnız kurum izin listesindeki ad için); bağlantı denetlenen adrese sabitlenir, sertifika ve SNI ad üzerinden; yönlendirme izlenmez (3xx başarısızlık); kayıt anında ve her teslimde denetim; yasak adres aboneliği hemen askıya alır (ADR-0059) | `evren_core/webhooks.py`, governance |
| S/T | Sahte Evren isteği veya yakalanan isteğin yeniden oynatılması | HMAC-SHA256 imza (`webhook-id.zaman.gövde`), sabit sürede karşılaştırma, 5 dakikalık zaman penceresi, olay kimliğiyle tekilleştirme; doğrulama örneği belgede ve testte çalıştırılır | alıcı, docs/08 |
| I | Webhook sırrının sızması (veritabanı dökümü, günlük, ekran) | Sır yalnız oluşturma ve yenileme yanıtında bir kez; veritabanında anahtar dosyasıyla şifreli (`EVREN_WEBHOOK_KEY_FILE`); API sır sütununu okuyamaz, görev çalışanı değiştiremez; ekranda, denetim izinde ve günlükte yalnız parmak izi; yenileme eski sırrı hemen geçersiz kılar | göç 0058, api, governance |
| I | Aboneye yetkisi olmayan sınıfın, alanın veya kısıtlı verinin gitmesi | Abonelik yalnız makine rolüne bağlı (veritabanı tetikleyicisi); olay yalnız rolün koşulsuz okuma izni olan sınıftan; rolün hassasiyet sınırını aşan alan adıyla birlikte çıkarılır; gizli alan değeri olay kaydında zaten yok; kısıtlı duruş verisi olaya girmez | governance, `evren_core/authz.py` |
| D/E | Webhook teslimiyle görev çalışanının veya alıcının boğulması; aboneliği değiştirerek veri sızdırma | Tur başına abonelik başına 20, toplam 200 teslim; teslim başına 100 olay; 10 saniye zaman aşımı, yanıt en çok 64 KB okunur; üstel geri çekilme ve askıya alma; abonelik yalnız Platform operatörünce, her değişiklik güvenlik olayı; görev çalışanı aboneliğin adresini, rolünü ve sırrını değiştiremez | governance, api, göç 0058 |

### GRC Platformu aktarımı (ADR-0061)

Yeni dış arayüz: Evren (görev çalışanı) → GRC Platformu, giden HTTPS `POST` (`/api/tdr/evidence/upload`, `/api/tdr/executions`) ve `GET /api/tdr/controls`; kimlik GRC makine anahtarı (`X-API-Key`). Ters yönde GRC, Evren'i Table API ile okur (ADR-0044; Entra istemci kimliği, `Evren.Reader`). Yönetim API'si (`/api/v1/grc`) bağları yönetir; GRC'ye bağlanmaz.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | GRC makine anahtarının sızması (günlük, hata iletisi, veritabanı, ekran) | Anahtar yalnız görev çalışanında, dosyadan ve her istekte okunur (`EVREN_GRC_API_KEY_FILE`); veritabanına, günlüğe ve hata iletisine yazılmaz (testli); API'de yoktur; en az 32 karakter denetlenir; yönlendirme izlenmez (anahtar başka adrese gitmez) | `evren_core/grc.py`, governance |
| T | Kanıtın gönderimden önce veya sonra değiştirilmesi | Kanıt anlık görüntüsü salt eklenir (tetikleyici sahibi de engeller); gönderimden önce içerik kayıtlı özetle denetlenir, uyuşmazsa gönderilmez; GRC'nin döndürdüğü dosya özeti Evren özetiyle karşılaştırılır; GRC'de sonuç ve dosya özeti değiştirilemez; gönderim geçmişi iki sistemdeki özeti gösterir; kanıt indirme ucu uyuşmazlıkta 409 ve güvenlik olayı | göç 0060, governance, api |
| T/R | Teslim kaydının değiştirilmesi veya silinmesi; gönderimin inkârı | Teslimin içeriği ve kimliği değişmez, gönderilmiş teslim geri alınamaz, silme ve boşaltma kapalı (tetikleyici); her bağ değişikliği ve şimdi gönder isteği gerekçeli güvenlik olayı; GRC kayıt ve bulgu numarası teslimde saklanır | göç 0060, api |
| T | Tekrar gönderimle GRC'de çift sonuç veya çift bulgu | Kanıt ve sonuç işlem anahtarıyla gider (teslim + içerik özeti); yeniden deneme aynı anahtar ve aynı içerik; bir GRC kontrolüne tek Evren kontrolü bağlanır (veritabanı tekilliği); kampanya çalışması bir kez | governance, göç 0060 |
| I | Kısmi veriyle "başarılı" kanıt üretilmesi | Bağımlı rolün son çalışması sağlıklı değilse sonuç yalnız `inconclusive`; GRC de aynı kuralı uygular | `evren_core/controls.py` |
| E | Yetkisiz kişinin bağı değiştirip başka kontrole sonuç yazdırması; görev çalışanının bağ tanımını değiştirmesi | Bağ yalnız `platform/ops_admin` ile; GRC'deki etkin otomatik kontrol listesiyle doğrulanır; görev çalışanı yalnız gönderim alanlarını yazar, bağın GRC kontrolünü ve durumunu değiştiremez (sütun yetkisi, testli) | api, göç 0060 |
| I | Dış sistemin (veya araya girenin) yönlendirmesiyle kimlik başlığının (`Authorization`, `X-API-Key`) başka adrese gitmesi | GRC istemcisi yönlendirme izlemez (3xx kalıcı ret, adres denetlensin); diğer giden istemciler (ServiceNow, kaynaklar, OpenSearch) yalnız aynı kökende (şema, ad, kapı) izler; testli (A1.5'te bulundu) | `connectors/http.py`, `opensearch_client.py` |
| I | Table API'de görünen değer veya dot-walk ile görünmeyen veriye ulaşmak | Okunamayan CI'ın adı görünen değerde yok; CI'a dot-walk yok; gizli sütun dot-walk ile de okunamaz ve süzgeçte kullanılamaz; hedef sütun sabit sözlükten | `sn_table.py` |

### Kural merkezi ve kural değişikliği (ADR-0047)

Yeni iç arayüz, dış değil: `GET /api/v1/rules/impact` (yalnızca sayı) ve `POST /api/v1/schema/rule-preview` (etki provası, yazmaz).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E/T | Panelden kural değiştirerek keşif aracına sahiplik veya destek grubu yazdırmak (kural 5'i delmek) | `governance_attributes` doğrulayıcıda: keşif, izleme ve güvenlik rolleri bu alanlara hiçbir sınıfta yazamaz; liste değişiklik setiyle değişmez; arayüz kutuları kilitler, API ve yükleyici yine reddeder (testli) | `evren_core.metadata.validate`, `changeset` |
| E | Tek kişinin kural değiştirmesi | Değişiklik seti: hazırlayan onaylayamaz (API, veritabanı kısıtı, tetikleyici; ADR-0015); yayın Git'te PR ile | `routers/schema.py`, göç 0011 |
| T/D | Toplu etkili hatalı kural (yüzlerce değeri değiştiren öncelik) | Yayın öncesi etki provası onaylayana gösterilir; ≥50 değer veya ≥20 CI'ın eskime durumu değişirse gerekçesiz onay reddedilir (testli) | `rule_preview.py`, `_transition` |
| I | Prova veya etki yanıtıyla okuma yetkisi olmayan alan değerinin sızması | Yanıtlarda değer yok: yalnızca alan adı, kaynak, rol, sayı ve CI bağlantısı (testli); prova Şema tasarımcısı yetkisi ister | `rule_center`, test_api_rule_center |
| T | Tanımlama kuralı değişikliğiyle sessiz yanlış birleşme (ör. yalnız IP ile eşleştirme) | Yeniden çözme provası başka CI'a gitme, bağı yokken otomatik bağlanma ve mükerrer CI risklerini ayrı sayar; toplam ≥5 ise gerekçesiz onay yok; var olan bağlar değişmez (kural 3); prova dizine ve bağlara yazamaz (salt okunur sarmalayıcı, API rolünde yazma yetkisi yok; testli) | `rule_center.identification_dry_run`, `rule_preview.py` |
| D | Büyük CMDB'de prova veya etki sorgusunun API'yi tıkaması | En çok 5000 CI (örneklem işaretli); bağlantı başına 5 saniyelik deyim zaman aşımı; milyonlarca CI'da sayım görev çalışanına taşınır (ADR-0047 sınırı) | `rule_preview.py`, `db.py` |

**Önceki sürüme dönüş (K1.4).** Yeni iç arayüz: `POST /api/v1/schema/change-sets/{id}/revert` (Şema tasarımcısı; yalnız taslak açar). **Kural istisnaları (K1.3).** Yeni iç arayüz: `GET/POST /api/v1/rules/exceptions`, `POST /api/v1/rules/exceptions/{id}/decide` ve `POST /api/v1/rules/exceptions/{id}/revoke`. Tablo `ingest.rule_exception` (göç 0042).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E/T | Tek kişinin istisnayla golden record değerini değiştirmesi (ör. doğru değeri engelleyip yanlışı öne almak) | Dört göz: açan onaylayamaz (API 403, veritabanı kısıtı). Yetki `rules/rules_admin`. Etkiyi yalnızca uzlaştırıcı uygular (kural 1). Değişen değer denetimde `exception` nedeniyle görünür. Açma, karar ve geri alma güvenlik olayıdır (testli). | `routers/rule_exceptions.py`, göç 0042 |
| R | İstisnayı sonradan değiştirip izi bozmak, silmek | Hedef, gerekçe ve süre değişmez; durum yalnızca izinli geçişlerle ilerler; silme yok. Tetikleyici sahip rolünde de çalışır (testli). | `ingest.tg_rule_exception_guard` |
| T | Süresiz istisna kuralı fiilen devre dışı bırakır | En çok 365 gün (veritabanı kısıtı). Uzlaştırıcı süresi doluşu `expired` yapar ve etkiyi geri alır. Görev çalışanı süresi yaklaşanı ve doluşu kural yöneticisine bildirir. Aynı sınıf, alan ve rolde birikme olursa kural değişikliği önerilir. | `store.apply_exceptions`, `notifier.from_exceptions` |
| T | İstisnayla yanlış birleştirmeyi gizlemek ya da kural 3'ü aşmak | Bağlı kayıt yok sayılamaz, bağlı olduğu CI'a yasak konamaz; önce ayırma gerekir. Birleştirme yasağı kuyruk kararında da denetlenir (API 422 ve uzlaştırıcı). | `rule_exceptions._validate`, `queue.decide`, `store.apply_decisions` |
| E | API veya uzlaştırıcının yetkisini aşması | API açar ve karar sütunlarını yazar; etki bayrağını yazamaz. Uzlaştırıcı istisna açamaz, karar sütunlarını yazamaz. Görev çalışanı salt okur. Salt okur rol, bağlayıcı ve MCP göremez (testli). | göç 0042, `test_postgres` |
| T/E | Panelden kural geri almayla sonraki bir değişikliği sessizce ezmek ya da onaysız geri almak (K1.4) | Geri alma yeni bir değişiklik setidir: etki provası, hazırlayan onaylayamaz, yayın. Aynı kurala sonra yayımlanan set varsa reddedilir (en yeniden eskiye). Ters işlemler yalnız yayında yazılır ve değişmez; geri alma bağı değişmez; bir set en çok bir kez geri alınır (testli). | `routers/schema.py`, göç 0043 |
| D/T | Dağıtım sonrası yeniden uzlaştırmanın (K1.5) veritabanını tıkaması ya da değer silmesi | 200 CI'lık partiler, tur başına en çok 25 parti (insan istekleri bekletilmez), `SKIP LOCKED`, kaldığı yerden devam; yalnız etkin kaynak bağı olan CI; kazananı kalmayan değer silinmez (kural 4); işi ve izi yalnız uzlaştırıcı yazar, API yalnız okur (testli) | `store.apply_rule_rollouts`, göç 0044 |
| I | İstisna listesiyle okuma yetkisi olmayan sınıfın görülmesi | Liste, CI sınıfında okuma izni olmayan istisnayı göstermez (yalnızca sayıya girer). Yanıtta alan değeri yoktur; yalnızca alan, kaynak ve gerekçe döner. | `rule_exceptions._row` |

**Toplu kuyruk kararı, atama ve ilişki modeli (S1.2, ADR-0049).** Yeni iç arayüzler: `POST /api/v1/match-queue/bulk-preview`, `/bulk-decision`, `/assign` (Eşleştirme analisti; CSRF, tekrar güvenli); değişiklik setinde dört ilişki işlemi (Şema tasarımcısı hazırlar, Şema onaylayıcı onaylar).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T | Tek gerekçeyle çok sayıda yanlış birleştirme (toplu karar) | Kayıt başına tek kararın kuralları ve daha sıkısı: birleştirme yalnız inceleme kaydında, en iyi aday ≥ %50 ve ikinciden ≥ 0,2 ayrık; birleştirme yasağı ve sınıf uyumsuzluğu atlanır. Önizleme yazmaz; uygulama kilitli satırlarda yeniden denetler. Gerekçe zorunlu (≥10), istek başına en çok 200 kayıt. Toplu karar kimliği ve kayıt başına olay denetim izinde; yanlış birleştirme ayırmayla geri alınır (kural 3) | api `queue._plan`, `queue.bulk_decide`, göç 0048 |
| E | Atamayla karar yetkisi kazanmak ya da başkasının kaydını gizlemek | Atama karar yetkisi vermez; yalnız `review_match` yetkilisi atar. Atanan kişi ve grup etkin olmalı; "bana ata" oturumun kişi kaydına (Entra'da değişmez nesne kimliği). API yalnız atama ve karar sütunlarını yazabilir; atama denetim izinde (`match_assign`) | api `queue.assign`, göç 0048, `test_postgres.py` |
| T | İlişki kuralını kaldırarak veya etki yönünü çevirerek etki analizini ve görev önceliğini saptırmak | Değişiklik seti: hazırlayan onaylayamaz, var olan ilişkilerde etki sayımı (izinli/izinsiz olacak, yönü değişecek ilişki), ≥50'de onay gerekçesi, dosya ile yayın, geri alma taslağı. Ters yönlü kural (kalıtımla da) reddedilir; tip adı (ServiceNow anahtarı) değişmez; ilişkiler silinmez | `changeset._apply_relation`, api `schema._relation_impact` |

**Yetkide nitelik koşulları (S1.6, ADR-0054).** Yeni iç arayüzler: `GET /api/v1/iam/permissions/{id}/condition` (Yetki yöneticisi, Denetçi), `POST …/condition/preview` ve `PUT …/condition` (Yetki yöneticisi; CSRF, tekrar güvenli). Koşul liste, ayrıntı, arama, Table API ve MCP'de uygulanır.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Koşullu yetkisi olan kişinin CI'ı koşulun dışına (ör. başka destek grubuna) taşıyarak ya da izin dışındaki alanı yazarak yetkisini genişletmesi | Koşul değişiklikten önce ve sonra sağlanmalı (`condition_after`); iznin alan listesi dışındaki alan 403; ret denetim izinde nedeniyle (testli) | `deps.require_record`, `editing.EditPolicy` |
| I | Koşul dışındaki CI'ın listede, aramada, Table API'de, MCP'de veya ilişki/bağımlı listesindeki komşu adında görünmesi | Tek satır süzgeci (`read_filter`; sınıf + koşul, reddedilen alt sınıf hariç), tekil okumada kayıt kararı, ilişkide iki uç, komşu adı yalnız okunabiliyorsa; koşula duyarlı olmayan uç koşullu izni ret sayar (testli) | `deps.read_filter`, `deps.readable_cis`, `routers/sn_table.py`, `routers/search.py` |
| T/I | Koşuldan SQL enjeksiyonu; koşulla yan kanal (iznin göremediği alana dayanarak gizli değeri sezmek) | Sabit işlem kataloğu, alanlar yalnız sözlükten (`metadata_field_resolver`), değerler parametre; iznin hassasiyetinin üstündeki alan koşulda reddedilir; Python kararı ile SQL süzgeci aynı CI'ları seçer (PostgreSQL'de testli) | `evren_core.abac`, `routers/iam.py` |
| E | Yetki yöneticisinin kendi rolünün koşulunu genişletmesi, koşulu kaldırarak izni koşulsuz yapması veya makine hesabına koşul yazarak yetki açması | Kendi rolünün (kalıtılan dahil) koşulu değişmez (403, ret olayı); koşul kaldırılamaz, koşulsuz izne eklenemez; makine rolünün izni değişmez (API ve veritabanı tetikleyicisi, göç 0054); API yalnız `condition` sütununu güncelleyebilir; değişiklik eski/yeni koşul ve gerekçeyle denetim izinde (testli) | göç 0053, `routers/iam.py`, `test_postgres.py` |
| S | Kişi kaydı olmayan oturumun koşullu izni geçmesi (bilinmeyen nitelik) | Kişinin Evren'de kaydı yoksa veya nitelik boşsa karşılaştırma sağlanmaz; Entra'da kişi yalnız değişmez nesne kimliğiyle eşlenir (testli) | `evren_core.abac`, `deps.user_attributes_for` |

**Sağlık ölçümleri ve ayrıntıya iniş (S1.7, ADR-0055).** Yeni iç arayüz yok; `GET /api/v1/ci?scope=` üç yeni kapsam alır (`mukerrer-adayi`, `kopuk-referans`, `onay-gecersiz`). Yeni görünüm: `ingest.duplicate_candidate`.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Ayrıntı listesinden okuma yetkisi olmayan sınıfın CI'ının görülmesi | Liste aynı yetki süzgecinden geçer (sınıf izni, alt sınıf reddi, ABAC koşulu); anlık görüntüde CI adı yok, yalnız sayı. Testte bulunan açık düzeltildi: kök sınıf okunurken alt sınıfta reddedilen CI listede görünüyordu (testli) | `deps.read_filter`, test_api_health_scopes |
| I | Görev çalışanının kimlik anahtarlarını (seri, MAC…) okuması | Görev çalışanı yalnız dar görünümü okur (CI, neden, anahtar türü; değer yok); salt okur rol, bağlayıcı ve alım geçidi görünümü okuyamaz (testli) | göç 0055, `test_postgres.py` |
| T | Referans kaynağı arızasında binlerce sahte "kopuk başvuru" | Referans kaynağının son biten çalışması sağlıklı değilse ölçüm sonuçsuz (süren çalışma kararı değiştirmez), puana katılmaz; boş referans tablosu ölçülmez (testli) | `evren_governance.quality._measure_references` |
| T | Ölçüm SQL'inden enjeksiyon | Alanlar sözlükten, tablo adları sabit listeden, değerler parametre; takma ad doğrulanır | `evren_core.health` |

## Uygulanan denetimler (bu depoda, testli)

- `0003_security.sql`: 7 grup rolü, şema ve tablo düzeyinde yetkiler, salt ekleme denetim izi, rol atama denetimi, kısıtlı güvenlik tablosu.
- `tests/test_postgres.py` ile doğrulananlar:
  - 8 yetki sınırı (ör. API golden record'a yazamaz, okuyucu kısıtlı tabloyu göremez, uzlaştırıcı CI silemez, denetçi yazamaz).
  - Denetim izinin değiştirilemezliği.
  - SoD.
  - Kendine yetki verememe.
- `evren_core.web.SECURITY_HEADERS`: CSP (`default-src 'none'`, inline yok), `X-Frame-Options DENY`, `nosniff`, `no-referrer`, COOP/COEP/CORP. Tarayıcı testinde CSP ihlali olursa test başarısız olur.
- Arayüzde `innerHTML`/`eval` yasağı birim testinde ve güvenlik iş akışında denetlenir. Kılavuz ve teknik belgeler için Markdown işleyici (`lib/markdown.js`) HTML dizgesi üretmez; tarayıcı testi `<script>`, `<img onerror>` ve `javascript:` bağlantısı içeren metnin düz metin kaldığını sınar (ADR-0033).
- `.github/workflows/security.yml`: gitleaks (geçmiş dahil), pip-audit, bandit (yüksek eşik), Trivy (dosya sistemi + yanlış yapılandırma + sır), CycloneDX SBOM. Sürümler SHA-256 ile doğrulanır.
  - `.gitleaks.toml` istisnası yalnızca genel anahtar kuralı ve sentetik `source_key` değerleriyle sınırlıdır; iş akışındaki olumsuz test, istisnanın gerçek bir belirteci gizlemediğini her çalıştırmada doğrular (yol bazlı istisna bu nedenle reddedildi).
  - Bağımlılıklar hash'li ve 14 günlük tedarik zinciri bekleme süresiyle kilitlenir (ADR-0005).
- API (`services/api`, ADR-0010): her bağlantı `evren_app_api` rolüne geçer; sorgu zaman aşımı; tüm dinamik SQL `psycopg.sql` ile kurulur; Swagger/ReDoc (dış CDN) kapalı.
  - `services/api/tests` (yaklaşık 500 test, 03.12.2026): yetki reddi ve denetimi, CSRF, idempotency, sütun düzeyi yetki, Entra akışının olumsuz senaryoları (tekrar, MFA bağlamı yok, yanlış kiracı/düzenleyen/hedef kitle, sahte imza, HS256'ya algoritma değişimi, kurcalanmış çerez, SoD).
  - Yüzey testi (`test_api_surface.py`, ADR-0097): uygulamadaki her API ucu kimliksiz çağrılır ve 401 beklenir; bilinçli açık uçlar gerekçesiyle listededir. Kayıtsız tüketici belirteciyle hiçbir uç veri dönmez. Yeni uç kendiliğinden kapsanır.
- Uzlaştırıcı (`services/reconciler`): `evren_app_reconciler` rolüyle; denetim izini okuyamaz, CI ve kimlik anahtarı silemez (testli).
- Alım geçidi (`services/ingest-gateway`, ADR-0017): `evren_app_ingest` rolüyle; kaynak kaydına erişemez, çalışmayı kapatamaz, kimlik bilgisini iptal edemez (testli). `services/ingest-gateway/tests`: 20 test (kimlik, kaynak yetkisi, emekli kaynak, ya hep ya hiç, boyut/hız sınırı, Kafka kesintisi, sayı uyumu, başka kaynağın çalışması görünmez).
- Bağlayıcı çalıştırıcı servisi (`services/connector-runner`, ADR-0021): ayrı rol `evren_app_connector` (CMDB yetkisi yok), her çalışma ayrı alt süreç (süre sınırı, iptal, en az ortam). `services/connector-runner/tests` (33 test: yapılandırmada sır değeri reddi, https, gerçek alt süreçle uçtan uca, not temizliği, süre aşımı, iptal, zamanlama tekrarı, kurtarma, emekli kaynak).
- Bağlayıcı çalıştırıcı (`evren_core/connectors`, ADR-0020): veritabanı erişimi yoktur, tek çıkışı alım geçididir. `tests/test_connector_runtime.py` (30 test: sızıntısız hata, yeniden deneme sınırları, sırların dosyadan okunması, kayıt/oynatma, tamamlanma kuralı, yapılandırma hataları) ve `services/ingest-gateway/tests/test_connector_e2e.py` (gerçek geçitle: Kafka teslimi, yarıda kalan çekme, reddedilen gönderim, başka kaynağın kimliği).
- Yığın (`.github/workflows/ci.yml` → "Yığın", ADR-0016): imaj derlenir, compose yığını açılır, uçtan uca duman testi (API → uzlaştırıcı → golden record, Kafka konuları, OpenSearch) ve konteyner sıkılaştırması (uid, salt okunur kök, yetenekler, port bağlama) ve Trivy imaj taraması her değişiklikte çalışır.

## Son güvenlik gözden geçirmesi (D1.3, 03.12.2026, ADR-0097)

Yayın öncesi bütün yüzey `.claude/commands/guvenlik-gozden-gecir.md` listesiyle gözden geçirildi. Bulgular ve sonuçları:

| # | Bulgu | Düzey | Sonuç |
| --- | --- | --- | --- |
| 1 | Göç aracı servis rolü parolasını düz metin DDL ile gönderiyordu (`log_statement=ddl` açıksa günlüğe düşer) | Orta | Düzeltildi: istemcide SCRAM-SHA-256 doğrulayıcısı; test düz parolanın gitmediğini ve girişin çalıştığını sınar |
| 2 | Belirteçle girilen kapılar (REST okuma, Table API, MCP) istemci uygulamasını denetlemiyordu: Entra'da rolü olan her uygulama girebiliyordu | Orta | Düzeltildi: adı konmuş tüketici kaydı (`azp`), öntanımlı kapalı, ret denetim izinde |
| 3 | Seed üreticisi tanımlama önceliğini ham yazıyordu; literal kaçışı sunucunun `standard_conforming_strings` ayarına bağlıydı | Düşük (depo yazma yetkisi ya da dört göz + PR gerekir) | Düzeltildi: tamsayı denetimi, ayar betikte açılır |
| 4 | Kampanya ve kalite kuralı güncellemesinde sütun adları Pydantic'in öntanımlısına (fazla anahtarı yok sayma) dayanıyordu | Düşük | Düzeltildi: modelin kodda tanımlı alanlarıyla açık süzgeç |
| 5 | SQL tanımlayıcısına giren adların düzenli ifadeleri (`$`) sondaki satır sonunu kabul ediyordu | Bilgi | Düzeltildi: `\Z` |
| 6 | bandit B608: metinle kurulan 102 SQL noktası | Bilgi | Hepsi kaynağına kadar izlendi: sabit parça, kodda izin listesi ya da metadata sözlüğü; değerler parametre |
| 7 | bandit B104/B108 (ön denetim kataloğundaki örnek değerler), B113 (`requests` adlı yerel sözlük), B311 (yük testi aracı), B404/B603 (kabuksuz sabit argümanlı alt süreç) | Bilgi | Yanlış alarm ya da gerekçeli; değişiklik yok |
| 8 | pip-audit (iki kilit dosyası), gitleaks (geçmiş ve çalışma ağacı), Trivy (CI, yüksek/kritik) | — | Temiz; bağımlılıkların hepsi hash kilitli |
| 9 | Yüzey: 242 API ucu | — | 230'u kimlik ister; 12'si bilinçli açık (giriş, sağlık, arayüz işareti, statik dosya, çıkış); teste bağlandı |

### Entegrasyon kapıları (ADR-0097)

Belirteçle girilen kapı yalnız tüketici kaydında adıyla bağlı istemci uygulamasına açılır. Kayıt yoksa kapılar
kapalıdır; sistem durumu hangi kapının kime açık olduğunu gösterir.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Kiracıdaki başka bir uygulama, kullanıcı adına ya da kendi adına Evren belirteci alıp veri okur | Belirtecin `azp` değeri tüketici kaydında o kapıya bağlı olmalı; değilse 403 `kapi_kapali` | `deps.bearer_principal`, `gates.Registry.allowed`, `test_api_gates.py` |
| E | Yanlış yazılmış kayıt satırı bir kapıyı sessizce açar | Bilinmeyen kapı, yinelenen ad/istemci, bozuk GUID açılışta hata; ön denetim önceden söyler | `gates.parse_consumers`, `preflight._consumer_findings` |
| R | Kayıtsız uygulamanın denemeleri görünmez | Her (istemci, kapı) çiftinin ilk reddi `gate_denied` olarak denetim izinde (kaynak IP, istek kimliği) | `deps._deny_gate` |
| D | Kayıtsız uygulama denemeleriyle denetim izini şişirmek | Çift başına bir kayıt; süreç belleğinde en çok 1000 çift | `deps._GATE_DENIALS` |
| I | Kapı açık olmak yetki sanılır | Kapı yalnız girişi açar; roller belirteçten, yazma yine yok, istek sınırı yine var | `test_registered_consumer_still_needs_roles_and_cannot_write` |

## ASVS 4.0.3 Seviye 2 durumu (D1.3, 03.12.2026)

"Karşılanıyor" bu depoda kodla ve testle karşılanan; "kurumda" kurum altyapısının ya da kararının işi olan; "kısmi"
eksiği yazılı olandır. Sentetik veriyle yapılan testler canlı kabul sayılmaz; sızma testi yapılmadı.

| Bölüm | Durum | Kanıt | Eksik ya da kurumda |
| --- | --- | --- | --- |
| V1 Mimari ve tehdit modeli | Karşılanıyor | Bu belge (STRIDE), ADR'ler, en az yetkili veritabanı rolleri, golden record'a tek yazan uzlaştırıcı | Ağ bölütleme kurumda (docs/17) |
| V2 Kimlik doğrulama | Kısmi | Entra ID OIDC + PKCE, koşullu erişim bağlamı (MFA); yerel parolada scrypt, en az 12 karakter, istek sınırı, sabit maliyetli sahte doğrulama (ADR-0083) | Yerel giriş MFA'sız ve geçici: üretimde Entra (ön denetim uyarır) |
| V3 Oturum yönetimi | Karşılanıyor | Şifreli `__Host-` çerez (Secure, HttpOnly, SameSite), süre sınırı, oturum sürümüyle iptal, çıkış; durum değiştiren isteklerde `X-Evren-Request` | — |
| V4 Erişim kontrolü | Karşılanıyor | Sunucu tarafında RBAC + ABAC, alan hassasiyeti, SoD, veritabanı rolleri; yüzey testi; tüketici kaydı | Rol–yetki matrisinin süreç sahiplerince onayı (U10) |
| V5 Doğrulama ve kodlama | Karşılanıyor | Pydantic, parametreli SQL, alan adları sözlükten, encoded query operatör izin listesi, CSV formül koruması, DOM API (HTML dizgesi yok), webhook SSRF koruması, MCP içeriği veri olarak | — |
| V6 Saklanan kriptografi | Karşılanıyor | Fernet (oturum, ham yük arşivi, webhook sırları), AES-256-GCM yedek, scrypt, belirteçlerin yalnız SHA-256 özeti; anahtarlar dosyadan, yedek anahtarı döndürülebilir | Sır kasası entegrasyonu kurumda (açık iş) |
| V7 Hata ve günlük | Kısmi | Türkçe genel hata ve başvuru numarası (yığın izi yok); zincirli mühürlü denetim izi; günlüğe sır yazılmaz | SIEM ürününe teslim açık (konu sözleşmesi hazır) |
| V8 Veri koruma | Karşılanıyor | Kısıtlı veri ayrı tabloda, `Cache-Control: no-store`, KVKK'da en az veri, değişim geçmişi saklama politikası | Disk şifreleme kurumda |
| V9 İletişim | Karşılanıyor | TLS ters vekil, HSTS (iki yıl, alt alan adları), PostgreSQL TLS (`verify-full` önerilir), Kafka `SASL_SSL`, dış adresler https (ön denetim) | Servisler arası karşılıklı TLS isteğe bağlı |
| V10 Kötü amaçlı kod | Karşılanıyor | Hash kilitli bağımlılıklar ve 14 gün bekleme, SBOM, SHA ile sabitlenmiş eylemler, gitleaks, bandit | — |
| V11 İş mantığı | Karşılanıyor | İstek sınırı, devre kesici, toplu değişiklik freni, dört göz, işlem anahtarı (idempotency) | — |
| V12 Dosya ve kaynak | Karşılanıyor | CSV boyut ve satır sınırı, yalnız izinli uzantılı statik dosyalar ve yol geçişi denetimi, yedekte tar yolu denetimi | — |
| V13 API ve web servisi | Karşılanıyor | JSON, CSRF başlığı, belirteçle yalnız okuma, istek ve gövde boyutu sınırı (413), CORS yok, adı konmuş tüketici kapıları | — |
| V14 Yapılandırma | Karşılanıyor | Üretim ön denetimi ve açılış kapısı, yasak ayarlar, sıkılaştırılmış konteyner, güvenlik başlıkları (CSP), Swagger kapalı | — |

## Ağ ve platform

- Servisler arası mTLS hedeftir (alım geçidinde isteğe bağlı, ADR-0093); bağlayıcı, uygulama ve veri bölütleri ayrı.
- ServiceNow'a giden trafik ayrı çıkış kuralı; SN'den gelen geri çağrılar DMZ ağ geçidi veya MID Server üzerinden.
- Konteynerler root olmayan kullanıcıyla, salt okunur kök dosya sistemiyle, `cap_drop: ALL` ve `no-new-privileges` ile çalışır.
- PostgreSQL: TLS zorunlu, `scram-sha-256`, disk şifreleme, şifreli PITR yedekleri, düzenli geri yükleme tatbikatı.
- Sırlar kurum sır kasasından dosya olarak bağlanır (`*_FILE`) ve döndürülebilir.

## Kişisel veri (KVKK)

- CMDB'deki kişisel veri iş gereğiyle sınırlıdır: CI sahibi ve destek grubu üyeleri.
- `ref.sys_user` yalnızca gereken alanları tutar.
- Kaynak kaydının bağlamında (`context`) yalnızca işin gerektirdiği kullanıcı adları durur: ServiceNow'da son güncelleyen (ADR-0051) ve self-service'te talep eden (ADR-0052).
- Kaynak gözlemi (ADR-0106) kişi ve üyelik kayıtlarını, kurum dizini kaynağının değerlerini, e-posta ve telefon adlı alanları yazmaz; öteki değerler saklama süresiyle (öntanımlı 60 gün) tutulur ve yalnız Konfigürasyon yöneticisi, denetim izine yazılarak görür.
- Loglarda kişisel veri tutulmaz.
- Saklama süreleri veri sınıfına göre belirlenir.

## Standart eşlemesi (özet)

| Çerçeve | İlgili denetim | Evren karşılığı |
| --- | --- | --- |
| ISO/IEC 27001:2022 A.5.9 | Bilgi varlıkları envanteri | CMDB'nin kendisi; kapsam boşluğu raporları |
| A.5.15 / A.5.18 / A.8.2 | Erişim kontrolü, ayrıcalıklı erişim | RBAC+ABAC, SoD, break-glass, rol denetimi |
| A.8.9 | Yapılandırma yönetimi | Golden record, kaynak bilgisi, yetkisiz değişiklik tespiti |
| A.8.15 / A.8.16 | Kayıt ve izleme | Salt ekleme denetim izi; tek görünüm, istek kimliği ve kaynak IP; zincirli mühür ve doğrulama; `evren.audit.v1` ile SIEM (ADR-0039); platform uyarıları, `/metrics` (ADR-0040) |
| A.5.28 | Kanıt toplama | Denetlenen dışa aktarma, mühür doğrulama ve dönem incelemesi kaydı |
| CIS Controls v8 8.2, 8.5, 8.9, 8.11 | Kayıt toplama, ayrıntılı kayıt, merkezi toplama, kayıt gözden geçirme | Birleşik denetim izi, SIEM konusu, haftalık inceleme kanıtı (`audit.review`) |
| A.8.25–A.8.28 | Güvenli geliştirme | CI güvenlik kapıları, kod gözden geçirme komutu, ASVS |
| ISO/IEC 20000-1 8.2.6 | Yapılandırma yönetimi | CI tanımı, ilişkiler, doğrulama ve denetim |
| ISO/IEC 42001 | Yapay zekâ yönetim sistemi | docs/11 |

### Self-service'in Evren'den okuması (ADR-0064)

Değişen dış arayüz: `/api/v1` artık Entra taşıyıcı belirteciyle de okunur (makine ve kişi adına; GET ve HEAD). Yeni uç nokta: `GET /api/v1/identity/check` (ad ve IP çakışma denetimi). Yeni rol: Talep eden (`Evren.Requester`).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Başka bir uygulamanın kişi adına belirteçle Evren'i okuması | Belirteç Evren API'sinin hedef kitlesi, kiracı, imza ve süreyle doğrulanır; hangi istemcinin kişi adına belirteç alabileceği Entra'da yönetici onayıyla sınırlanır (Evren `azp` denetlemez; sınır olarak yazılı) | `deps.bearer_principal`, `entra.verify_access` |
| E/T | Belirteçle REST üzerinden değişiklik (insan kararı ve CSRF korumasının atlatılması) | Belirteçle yalnız GET ve HEAD; yazma isteği 403 `belirtecle_yazma_yok` (testli). Makine yazımları alım geçidi, IRE ucu ve öneri araçlarından geçer | `deps.principal_from_request`, test_api_self_service |
| I | Self-service'in başkasının CI'ını göstermesi (uygulamanın süzme hatası ya da ele geçirilmesi) | Kapsamı Evren uygular: Talep eden rolünde CI okuma koşulludur (sahip, yönetici, atanan, destek grubu); kişi kaydı yoksa hiç CI görünmez; kişi listesi verilmez; liste, tekil okuma ve etki aynı koşulla (testli) | göç 0062, `deps.read_filter`, test_api_self_service |
| I | Çakışma denetimiyle görme yetkisi dışındaki CI'ın adının, sınıfının, kimliğinin öğrenilmesi | Görülemeyen CI yalnız durumu belirler ve sayıyla söylenir; okunabilirlik sınıf izni, koşul ve ad alanının hassasiyetiyle; geçersiz girdi değeri yansıtılmaz (testli) | `evren_core.name_check`, `routers/name_check.py` |
| I/D | Çakışma denetimiyle ağ haritası çıkarma (IP ve ad taraması) ya da API'nin boğulması | İstek başına en çok 5 ad, 5 IP; kimlik başına dar istek sınırı, istek değil denetlenen değer sayılır (dakikada 30 değer); belirteçli istemcilere genel sınır (dakikada 600); 429 ve `Retry-After`; her aşım denetim izine bir kez (`rate_limited`), metrik `evren_http_rate_limited_total` (testli). Sınır süreç belleğindedir: küresel sınır ters vekilde | `evren_core.ratelimit`, `deps.enforce_limit` |
| I | Etki analizinde gizli ara katmanın adının ya da gizli hizmetin kritikliğinin sızması | Gizli düğüm yalnız sayıyla; kritiklik yalnız görülebilen hizmetlerden ve kritiklik alanı görülebiliyorsa (testli) | `routers/impact.py` |

### Olaydan CI'a bağlama ve replikada ilişki silme (C2, ADR-0109)

Yeni okuma ucu: `GET /api/v1/identity/resolve` (olaydaki ad, FQDN, IP, seri, UUID ya da MAC → CI; yazma yok). Değişen
dış arayüz: sn-sync, ayar açıksa ServiceNow'da `cmdb_rel_ci` Table API ile okur ve siler (`GET`, `DELETE`).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Çözümle görme yetkisi dışındaki CI'ın adının, sınıfının, kimliğinin öğrenilmesi | Görülemeyen CI yanıtta yer almaz, yalnız `hidden` sayısına girer (ad denetimiyle aynı görünürlük: sınıf izni, koşul, ad alanının hassasiyeti); geçersiz girdi yansıtılmaz; müşteri personeline kapalı (izin listesinde değil) (testli) | `routers/event_ci.py`, test_api_event_ci |
| T | Çözümün kimlik dizinini, bağları ya da kuyruğu değiştirmesi | Çözümleyici salt okunur dizinle ve boş bağ deposuyla çalışır; API rolünün dizine yazma yetkisi yok; testte dizin, bağ ve kuyruk sayısı değişmez | `evren_core.event_ci.NoLinks`, `rule_preview.ReadOnlyIndex` |
| D | Olay fırtınasında API'nin boğulması | Belirteçli istemciye genel istek sınırı (429, `Retry-After`); tek olay, alan başına en çok 5 IP/MAC | `deps.enforce_limit` |
| T | ServiceNow'da bir kişinin oluşturduğu ilişkinin Evren'ce silinmesi | Yalnız `sys_created_by` entegrasyon kullanıcısı olan ilişki silinir; başkasınınki korunur (`kept`); Evren'de aynı ilişki yeniden varsa silinmez; sorguya giren sys_id, tip ve kullanıcı adı doğrulanır (testli) | `IreClient.delete_relation`, test_sn_sync_pg |
| T/D | Evren'de hatalı toplu ilişki kaldırmanın ServiceNow'a yayılması | Ayar öntanımlı kapalı ve gerekçeli (denetim izinde); bekleyen silme tur sınırını aşarsa hiçbiri silinmez, sayı sistem durumunda (testli) | göç 0110, `ReplicaWorker.delete_removed_relations` |

### Değişiklik zekâsı (ADR-0065)

Yeni okuma uçları: `/api/v1/changes`, `/api/v1/changes/{number}`, `/api/v1/change-risk`, `/api/v1/ci/{sys_id}/recent-changes`. Yazma yok; ServiceNow'a gidilmez.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Değişiklik listesi ya da çakışma üzerinden görme yetkisi dışındaki CI'ın, hizmetin veya değişiklik kaydının öğrenilmesi | Değişiklik ancak CI'larından biri okunabiliyorsa görünür (yoksa 404); görülemeyen CI ve hizmet yalnız sayıyla; görülemeyen çakışan kaydın numarası yazılmaz; gözlemlerde alan hassasiyeti uygulanır (testli) | `change_view.py`, `routers/changes.py`, test_api_changes |
| I | Risk düzeyinin görülemeyen kritik bir hizmetin varlığını sezdirmesi | Bilinçli takas: riskin olduğundan düşük gösterilmesi daha zararlı; gerekçe hizmetin adını ve kritiklik değerini söylemez (ADR-0065) | `evren_core.change_risk` |
| T | Taslak risk sorgusuyla başkasının CI'ı hakkında bilgi toplama | Her CI'da kayda göre okuma yetkisi (403); en çok 20 CI; belirteçli istemciye istek sınırı (ADR-0064) | `routers/changes.draft_risk` |
| D | Çok sayıda değişiklik ve CI ile pahalı hesaplama | Liste 200, çakışma adayı 1000 etkin değişiklikle sınırlı; hizmet zinciri tek toplu sorgu (P1.4) | `change_view.py` |

### "Ya şöyle olursa?" (ADR-0066)

Yeni okuma uçları: `/api/v1/scenario`, `/api/v1/ci/{sys_id}/spof`. Yazma yok.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Konum senaryosuyla görme yetkisi dışındaki CI, hizmet veya kümenin adının öğrenilmesi | Görülemeyen düğüm yalnız sayıyla; en kritik kesilen hizmet görülemiyorsa adı yazılmaz; adıyla eklenen CI'da kayda göre okuma (403) (testli) | `routers/scenario.py`, test_api_scenario |
| I | Sonucun görülemeyen kritik bir hizmetin varlığını sezdirmesi | Bilinçli takas (ADR-0065 ile aynı): etkinin olduğundan küçük gösterilmesi daha zararlı | `evren_core.scenario` |
| D | Büyük konum ya da derin grafla pahalı hesaplama | Senaryoda en çok 2000 CI, yayılımda 5000 CI ve 10 adım, tek hata noktasında 300 bağımlılık; adımlar toplu sorgu; belirteçli istemciye istek sınırı (ADR-0064) | `metadata/redundancy.yaml`, `routers/scenario.py` |

### Kurum politikaları (ADR-0067)

Yeni uçlar: `POST /api/v1/schema/policy-preview` (yazmaz), `GET /api/v1/policies`, `GET /api/v1/policies/{politika}`. Değişiklik mevcut değişiklik seti uçlarıyla. Z1.3b: sekiz politika; görev çalışanı ve uzlaştırıcı yürürlükteki politikayı dar görünümden (`meta.policy_in_force`) okur; saklama süresi veritabanına onaylı setten uygulanır (göç 0065).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Değişiklik yöneticisinin politika izniyle sınıf/alan değiştirmesi ya da şema tasarımcısının dondurma takvimine dokunması | İşlem ailesine göre izin: politika seti yalnız `policy_*`, öteki setler yalnız `schema_*`; karışık set 422; set üzerindeki her geçişte aile setin kendi işlemlerinden okunur (testli) | `routers/schema.py` `_family`, `_set_family` |
| R/E | Tek kişinin takvimi değiştirip kendisi yayınlaması | Hazırlayan onaylayamaz/yayınlayamaz (API + veritabanı kısıtı, göç 0011); yayın ve onay denetim izinde | göç 0011, 0064 |
| T | Panelden bozuk değerle politikanın çalışmaz hâle getirilmesi | Değer politikanın doğrulayıcısından geçer (tür, aralık, en çok 50 dönem, 32 KB); set onayda ve yayında yeniden doğrulanır | `evren_core.policy_edit`, `change_risk.validate_change_risk` |
| I | Etki provasıyla görülemeyen değişiklik numaralarının öğrenilmesi | Sayılar bütün değişikliklerden, örnek numara yalnız hazırlayanın görebildiklerinden | `policy_view.policy_dry_run` |
| D | Çok sayıda yayınlanmış politika setinin her istekte uygulanması | Bekleyen set kimlikleriyle önbellek; dağıtılan set katmandan düşer | `evren_core.policy_layer` |
| T/R | Ele geçirilmiş görev çalışanının saklama süresini kısaltıp geçmişi erken sildirmesi (Z1.3b) | Görev çalışanı ve API saklama tablosuna yazamaz; `meta.apply_published_retention` (SECURITY DEFINER) değeri çağırandan değil dağıtılmamış son onaylı setten okur, doğrulayıcıyla aynı alt sınırları (13 ay, 7 gün, arşiv ≥ çevrimiçi) yeniden denetler, yalnız süre sütunlarını değiştirir; saklama kısaltması provada yüksek etki, onay gerekçe ister (testli) | göç 0065, test_postgres, test_api_policies |
| T | Panelden yapısal alanın (sınıf eşlemesi, onay kapsamı, hukuki dayanak, uyarı alıcıları) değiştirilmesi | Panel yalnız form tanımındaki alanları üretir; değer politikanın doğrulayıcısından geçer (ürün adı, kısıtlı bilgi ipucu, sınıf ve alan varlığı); yapısal alan değişikliği dosyada, PR ile (Z1.3b) | `evren_core.policy_edit.POLICIES` |
| I | Maruziyet politikasının provasıyla kısıtlı duruşun öğrenilmesi | Prova kademe görünümünden yalnız sayı döner; CI adı, puan, zafiyet yok (Z1.3b) | `policy_view._exposure_notes` |

### Yaşam sonu radarı (ADR-0068)

Yeni uç: `GET /api/v1/lifecycle` (yalnız okur). Katalog politika işlemiyle değişir (ADR-0067).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T/D | Katalogdaki eşleme metniyle SQL enjeksiyonu ya da pahalı düzenli ifade | Düzenli ifade alınmaz: normalleştirilmiş metin (`[a-z0-9]`, 2–80) ve sürüm öneki (harf, rakam, nokta; 20) parametre olarak `LIKE`'a gider; alanlar sözlükten; en çok 300 ürün, satır başına 5 koşul (testli) | `evren_core.lifecycle` |
| I | Radarla görülemeyen hizmetin ya da CI'ın öğrenilmesi | Sayılar okuma süzgeciyle (`read_filter`); görülemeyen hizmetin adı yazılmaz, yalnız sayılır; CI listesine iniş aynı yetkiyle | `routers/lifecycle.py`, `routers/ci.py` |
| T/R | Tek kişinin destek bitişini değiştirip bulguları kapatması | Katalog değişikliği değişiklik seti: hazırlayan onaylayamaz, prova önce ve sonra CI sayılarını gösterir, değişiklik denetim izinde (ADR-0067) | `policy_edit.POLICIES["lifecycle"]` |

### Maliyet ve toplu güncelleme (ADR-0069)

Yeni uçlar: `GET /api/v1/cost`, `GET /api/v1/cost/template` (okur), `POST /api/v1/bulk-edits/preview` (yazmaz), `POST /api/v1/bulk-edits` (elle düzenleme isteği yazar).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Toplu dosyayla yetki dışı CI'ın ya da alanın değiştirilmesi | Satır başına tek CI düzenlemesiyle aynı yetki: sınıf izni ya da koşullu yazma (koşul değişiklikten sonra da sağlanmalı), alan hassasiyeti ve alan listesi; alan adları yalnız sözlükten; sınıf değişmez | `importing.parse_update`, `deps.record_grant` |
| T | Golden record'a ikinci bir yazma yolu | Toplu güncelleme `ingest.manual_edit` isteği yazar; uzlaştırıcı Manual kaynak kaydı olarak uygular (kural 1); keşif maliyet alanını ezemez | `routers/manual.py`, `reconciliation_rules.yaml` |
| D | Çok büyük dosyayla kaynak tüketimi ya da yanlışlıkla binlerce CI'ın değişmesi | En çok 2000 satır ve 2 MB; önizleme yazmaz, satır başına önce → sonra gösterir; onayda dosya yeniden doğrulanır; işlem anahtarı zorunlu | `importing.MAX_UPDATE_ROWS` |
| T | CSV formül enjeksiyonu (indirilen ya da yüklenen dosya) | Yüklemede `=`, `+`, `@` ile başlayan hücre reddedilir; indirilen dosyada hücreler `safe_cell` ile korunur | `importing`, `audit.safe_cell` |
| R | Toplu değişikliğin kimin, hangi dosyayla yaptığının bilinmemesi | Denetim izinde `ci_bulk_edit` (dosya adı, satır, atlanan, alanlar, CI'lar); her istek kişi ve notla; dosya indirme `cost_template` | `audit.security_event` |
| I | Maliyet ekranıyla görülemeyen hizmetin ya da CI'ın maliyetinin öğrenilmesi | Maliyetler okuma süzgeciyle (`read_filter`); görülemeyen hizmetin adı yazılmaz, payı yalnız toplam olarak söylenir; en büyük kalemlerde görülemeyen CI yazılmaz | `routers/cost.py` |

### Yapay zekâ kapısı (ADR-0070)

Yeni uç: `GET /api/v1/ai/governance` (okur). Kapı öneri ucunda ve MCP `tools/call`'da.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Değerlendirilmemiş ya da kapatılmış yapay zekâ kullanımının çalışması | Kapı her istekte yürürlükteki politikayla: açık kullanım, geçerli değerlendirme, kabul edilen kalan risk; gözden geçirme tarihi geçince kendiliğinden kapanır | `ai_governance.gate`, `proposals.ai_gate`, `mcp._handle` |
| S/T | Onaylı olmayan modelin öneri yapması ya da modelin gizlenmesi | Model zorunlu; onaylı modellerin önekine eşleşmeli; kabul edilen öneriye model kimliği yazılır ve değiştirilemez (tetikleyici) | `ai.proposal.model_id`, göç 0068 |
| I | Modele, onaylı olmadığı hassasiyette veri gitmesi | Kullanımın veri hassasiyeti modelin en yüksek hassasiyetini aşarsa kapı reddeder; okuma kişinin yetkisiyle | `gate` (`veri_hassasiyeti`) |
| R | Reddedilen yapay zekâ isteğinin izinin kalmaması | Her ret `ai_use_denied` olarak denetim izinde (kullanım, kanal, model, neden kodu; girdi değil); mühürlü | `audit.security_event` |
| I | GRC kanıtıyla öneri içeriğinin sızması | Görev çalışanı öneri tablosunu okuyamaz; YZ-02 içeriksiz görünümlerden (numara, tür, yaş) | `ai.proposal_stats`, `ai.proposal_waiting` |
| T | Tek kişinin değerlendirmeyi kendisi onaylayıp kapıyı açması | Değerlendirme politika değişiklik setiyle: hazırlayan onaylayamaz, prova kapının kararını söyler | `policy_edit.POLICIES["ai_governance"]` |
| S/T | GRC'deki kaydın değiştirilmesiyle (ya da sahte GRC yanıtıyla) kapının açılması (G1, ADR-0107) | GRC okuması yalnız görev çalışanında, makine anahtarı dosyadan, yönlendirme izlenmez, TLS; yalnız kapının alanları alınır ve biçimce denetlenir; kullanımın GRC koduna bağlanması dört gözlü politika setiyle; Evren'deki durum, model onayı ve veri hassasiyeti GRC'den bağımsız kalır (sınamalı) | `grc.GrcClient.ai_systems`, `ai_governance.gate`, göç 0106 |
| D | GRC kesilince ya da boş liste dönünce yapay zekâ kullanımlarının toplu kapanması | Boş liste önceki yansımayı silmez; yansıma yedi gün geçerli, sonra yerel değerlendirmeye düşülür (geçiş döneminde); karar kaynağı sayfada görünür (sınamalı) | `evren_governance.grc.refresh_ai_systems`, `with_grc` |

### Lisans yönetimi (ADR-0071)

Yeni uçlar: `GET /api/v1/licenses`, `GET /api/v1/licenses/entitlements/{id}`, `GET /api/now/table/alm_license` (okur), `POST /api/v1/licenses/entitlements`, `PATCH …/{id}`, `POST …/{id}/retire`, `POST …/import/preview` (yazmaz), `POST …/import`. Yeni şema `sam`, yeni rol Lisans yöneticisi.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T/R | Hak adedinin sessizce değiştirilmesi ya da silinmesi (aşımı gizlemek) | API'nin silme izni yok, hak emekliye ayrılır; her değişiklik önce → sonra ve gerekçeyle `sam.alm_license_history`'ye; geçmiş tetikleyiciyle değişmez; denetim izinde `license_*` | göç 0069, `routers/licenses.py` |
| E | Lisans yetkisi olmayan birinin hak girmesi | `license/write` yalnız Lisans yöneticisinde; okuyucu ve servis rolleri `sam` şemasını göremez (veritabanında sınandı) | `0069_licenses.sql`, `test_postgres.py` |
| T | Uyumu iyi göstermek için kataloğun değiştirilmesi | Katalog politika değişiklik seti: hazırlayan onaylayamaz, prova ürünün durumunun nasıl değişeceğini söyler, denetim izinde (ADR-0067) | `policy_edit.POLICIES["licensing"]`, `policy_view._licensing_notes` |
| I | Lisans ekranıyla görülemeyen CI'ın öğrenilmesi | Uyum ürün başına sayıdır, CI adı içermez; CI listesine iniş (`lisans.<ürün>`) kişinin okuma süzgeciyle | `routers/licenses.py`, `routers/ci.py` |
| T | CSV formül enjeksiyonu, büyük dosya | `=`, `+`, `@` ile başlayan hücre reddedilir; en çok 2000 satır; önizleme yazmaz; onayda işlem anahtarı zorunlu, dosya yeniden doğrulanır | `licenses._parse`, `importing.FORMULA_START` |
| I | Yanlış güvence (eksik veriyle "uyumlu") | Çekirdek bilgisi eksik ya da keşif çalışması sağlıksızsa sonuç "sonuçsuz"; aşım yalnız bilinen kullanım hakkı aşınca | `licensing.compliance` |
| T | GRC yansımasının (tedarikçi, sözleşme) Evren'de değiştirilip sahte kodun geçirilmesi | Yansımayı yalnız görev çalışanı yazar (makine anahtarı yalnız onda); API ve denetçi okur, okuyucu göremez; GRC boş ya da hatalı dönerse yansıma korunur | göç 0070, `governance/grc.refresh_reference` |
| E | Görev çalışanının lisans görevini (ya da başka görevi) gerekçesiz kapatması | Görev kararı sütunlarına yazma yetkisi yok; yalnız `gov.close_license_task` (kaynağı `license` olan açık görev; yenileme görevinde kararı işlev verir, ürün görevinde sabit not) | göç 0070 |
| I | Table API'den hakların okunması | `alm_license` yalnız lisans okuma izniyle; kullanım ve uyum Table API'de yok; LIS-01 kanıtında CI adı yok | `sn_table._Plan`, `controls._license` |

### Eşleşme açıklama asistanı (ADR-0072)

Yeni uçlar: `GET /api/v1/match-queue/{id}/explain` (okur) ve `POST …/second-opinion` (Eşleştirme analisti). Yeni dış bağlantı: OpenAI uyumlu şirket içi model ucu (isteğe bağlı).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T | İstem enjeksiyonu: kaynak kaydındaki metnin modele "birleştir" dedirtmesi | Sistem istemi alanları veri sayar; yanıt yalnız JSON ve sabit karar türleri; `merge` yalnız gösterilen adaylardan biri; sınır dışı yanıt reddedilir; öneri insan kararı olmadan uygulanmaz | `match_explain.parse_model_output`, `routers/match_assist.py` |
| I | Model yanıtının (enjeksiyon taşıyabilir) günlüğe ya da denetim izine yazılması | Reddedilen yanıtın metni yazılmaz; yalnız neden ve istem özeti (SHA-256) | `ai_output_rejected` |
| I | Modele kısıtlı ya da kişisel veri gitmesi | Modele yalnız kimlik alanları ve kişinin okuyabildiği adaylar gider; kullanımın veri hassasiyeti "iç"; kapı onaylı modelin hassasiyetini denetler | `match_explain.Facts.to_prompt`, `ai_governance.gate` |
| S/I | Model ucunun taklidi, anahtarın sızması | Yalnız HTTPS (kurum CA dosyası); anahtar dosyadan, her istekte; yönlendirme izlenmez; hata iletisinde sır ve yanıt yok | `llm.OpenAICompatibleModel` |
| R | Yapay zekânın kendi önerisini isteyen kişi adına onaylatması | Öneren `yz:eslesme-aciklama`; isteyen girdi özetinde ve denetim izinde; karar kişinindir ve gerekçe ister | `ai.proposal.proposed_by`, `input_summary.requested_by` |
| D | Model çağrısıyla API'nin tıkanması | Kayıt başına tek bekleyen öneri; zaman aşımı 30 sn, yeniden deneme yok, yanıt en çok 400 belirteç; yalnız Eşleştirme analisti | `llm.MAX_TOKENS`, `second_opinion` |

### Anomali açıklamaları (ADR-0073)

Yeni uçlar: `GET /api/v1/anomalies`, `GET …/{id}/explain` (okur), `POST …/{id}/second-opinion` (Veri sorumlusu); MCP `explain_anomaly`.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T/R | Modelin yetkisiz bir değişikliği "yanlış alarm" diye kapattırması (gizleme) | Model yalnız kurallı ipuçlarından birini seçer; öneri yalnız "incelendi" olabilir (API ve veritabanı kısıtı); kabul kişinin yetkisiyle inceleme ucundan; incelendi kararı geri açılabilir | `anomaly_explain.parse_model_output`, göç 0071, `proposals.decide_proposal` |
| T | Anomali açıklamasındaki metinle istem enjeksiyonu | Sistem istemi alanları veri sayar; açıklama 600 karakterle sınırlı; sınır dışı yanıt reddedilir ve metni saklanmaz (`ai_output_rejected`) | `routers/anomalies.py` |
| I | Anomali listesinden ya da ilişkili kayıtlardan görülemeyen CI'ın öğrenilmesi | Koşullu okuyanın göremediği CI'ın anomalisi listelenmez ve açıklaması 404; ilişkili CI adları "Görülemeyen CI"; sayılar da yalnız görülenlerden | `anomalies._row`, `_context`, `list_anomalies` |
| I | Modele kısıtlı veri gitmesi | Defender duruşu ve maruziyet anomaliye girmez; modele yalnız tür, önem, CI adı ve sınıfı, kaynak, açıklama ve ipuçları gider (iç veri) | `Facts.to_prompt` |

### Doğal dille CI sorgulama (ADR-0074)

Yeni uçlar: `GET /api/v1/query/interpret`, `POST …/interpret/ai` (okur); CI listesinde `query` (encoded query) parametresi.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T/I | Sorgu parametresiyle SQL enjeksiyonu ya da görülemeyen alanın sorgulanması | Table API ile aynı derleyici: alan adları sözlükten çözülür, görülemeyen alan sorgulanamaz, değerler parametre, `javascript:` reddedilir; koşullu okumada satır süzgeci | `routers/ci.list_cis`, `sn_table._Plan`, `encoded_query` |
| T | Model çıktısıyla serbest sorgu ya da istem enjeksiyonu | Model yalnız plan biçiminde yanıt verir; sınıf, kapsam, kaynak, alan, işleç, seçim değeri ve konum sözlükle doğrulanır, metinde `^` yok; sınır dışı yanıt reddedilir ve metni saklanmaz | `nl_query.plan_from_doc`, `routers/nl_query.py` |
| R/I | Yanlış çevrilen sorunun fark edilmeden çalışması | Plan çalışmadan önce parçaları, anlaşılmayan sözcükleri ve eşdeğer ServiceNow sorgusuyla gösterilir; kişi "Listele" der | `pages/cis.js` |
| I | Soru metninin (kişisel bilgi taşıyabilir) kayıtlarda kalması | Denetim izinde soru metni değil SHA-256 özeti; modele giden soru 300 karakterle sınırlı | `ai_query_plan` |

### Operasyon yardımcısı (ADR-0075)

Yeni uçlar ve araçlar:

- `GET /api/v1/change-plan` (okur);
- MCP araçları: `recent_changes`, `change_risk`, `draft_change_plan`, `what_if`, `single_points_of_failure`;
- MCP iş akışı şablonları: `prompts/list`, `prompts/get`.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Plan taslağı ya da senaryo üzerinden görülemeyen CI, hizmet veya sorumlunun öğrenilmesi | Her CI'da okuma yetkisi; görülemeyen hizmet ve CI yalnız sayı; destek grubu ve sahip alan hassasiyetine uyar; operasyon araçları REST işlevlerini çağıranın yetkisiyle çağırır | `routers/change_plan.py`, `routers/mcp.py` |
| T | Asistanın taslakta olmayan uygulama ya da geri dönüş adımı uydurup değişikliğe koyması | Taslak adım içermez ve ekibe bıraktığını yazar; şablon uydurmayı yasaklar; ServiceNow'a yazılmaz, onay ServiceNow'da kalır | `change_plan.draft`, `PROMPTS` |
| T | Şablon bağımsız değişkeniyle istem enjeksiyonu ya da şablon biçiminin bozulması | Değerler 300 karakterle sınırlı, süslü ayraç etkisizleştirilir; şablon metni sabit; kurallar her şablonun sonunda | `mcp.prompt_get` |
| E | Kapalı operasyon kullanımında araçların çağrılması | Kurum asistanı kapısına ek `operasyon-yardimcisi` kapısı; kapalıyken araç ve şablon listelenmez, çağrı `yz_kapisi`, ret `ai_use_denied` olarak yazılır | `mcp._handle`, `_open_uses` |
| D | Plan taslağıyla grafın ağır yürütülmesi | En çok 20 CI; senaryo düğüm ve derinlik sınırları (yedeklilik politikası); sırayla alma hesabı en çok bir ek senaryo | `change_plan._avoidable` |

### Eğilim anomalileri (ADR-0076)

Yeni yazma yolu: görev çalışanı `insight.anomaly`'ye eğilim anomalisi ekler (göç 0072). Yeni dış arayüz yok.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T/R | Görev çalışanının bir anomaliyi kapatması ya da incelenmiş sayması (gizleme) | Görev çalışanı yalnız belirli sütunlarla ekler; durumu değiştiremez, inceleme Veri sorumlusunun (yetki testi) | göç 0072, `tests/test_postgres.py` |
| D | Gürültü: her saat yeni anomali, ekranın dolması | Aynı boyut ya da kaynak için açık anomali varken yenisi açılmaz; dalgalanan roller (değişiklik, talep, otomasyon, elle giriş) ile devredilen ve emekli kaynaklar sınanmaz; eşikler politikadan | `evren_governance.trend` |
| I | İpucu bağlamından görülemeyen CI'ın öğrenilmesi | Kaynak azalması ipucunda CI adı yok, yalnız sayılar; sağlık düşüşü CI'a bağlı değil | `anomalies._source_decline_context` |

### Süreç kayıtları (ADR-0077)

Yeni şema `itsm` (göç 0073). Yeni dış arayüz: `/api/v1/records` (E1.2'de `PATCH` ve `/api/v1/record-forms/{sınıf}`; E1.3'te `/records/{numara}/approvals/{satır}` ve `/api/v1/approvals`; E1.4'te listede `sla` süzgeci, ayrıntıda `slas`; E1.4b'de `/api/v1/processes` ve `/schema/process-preview`). Yeni tablo `itsm.task_sla` (göç 0077); görev çalışanı süreç kayıtlarını ve onay satırlarını okur. E1.5'te `itsm.sys_audit` (göç 0079; alan geçmişi, yalnız tetikleyiciler yazar) ve `/records/{numara}/history`; denetim izinde `itsm` akışı. Yeni roller: Süreç uzmanı (`evren_itsm_agent`), Onaylayıcı (`evren_approver`, göç 0076).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T/R | Kaydın silinmesi, numarasının, sınıfının ya da açanının değiştirilmesi (iz örtme) | Silme yetkisi yok; tetikleyici sahibi de durdurur; sınıf, numara, açan ve açılış anı değişmez; `sys_mod_count` her güncellemede artar | göç 0073, `test_task_record_and_journal_guards_hold_even_for_owner` |
| T/R | İş notunun sonradan değiştirilmesi | `sys_journal_field` yalnız eklenir; güncelleme ve silme tetikleyiciyle reddedilir | göç 0073, `tests/test_postgres.py` |
| I | Olay kayıtlarındaki kişisel bilgilerin (arayan, yorum) CMDB okuyucusuna açılması | Kayıtları yalnız Süreç uzmanı ve Denetçi okur; CMDB okuyucusu ve uzlaştırıcı erişemez (yetki testi) | `iam.permission` (`task`), `tests/test_postgres.py` |
| I | Kayıttaki CI üzerinden görülemeyen CI'ın adının öğrenilmesi | CI'da okuma yetkisi yoksa ad yerine "Görülemeyen CI"; etkilenen CI'lar yalnız sayıyla | `routers/tasks_itsm.py`, `test_hidden_ci_name_is_not_shown` |
| T | Modelde olmayan alan, salt okunur alan (öncelik) ya da geçersiz durum yazılması | Değerler modelden denetlenir; bilinmeyen, salt okunur ve günlük alanı reddedilir; başvurular var olmalı ve kayıt başvurusu doğru sınıfta olmalı | `task_model.coerce`, `test_api_records.py` |
| E | Sayaç tablosuna doğrudan yazıp numara çakıştırma | Sayaca yalnız güvenli tanımlı `itsm.next_number` yazar; numara tekildir | göç 0073 |
| T | Eşzamanlı düzenlemede başkasının değişikliğinin fark edilmeden ezilmesi | Güncelleme okunan sürümle (`sys_mod_count`) yapılır; arada değiştiyse 409, `WHERE sys_mod_count` ikinci koruma (E1.2) | `routers/tasks_itsm.py`, `test_api_records_process.py` |
| E/R | Onaysız değişikliğin planlanması ya da kural dışı durum geçişi (ör. kapanan olayı açmak, eksik çözüm koduyla çözmek) | Geçişler ve zorunlu alanlar metadata'dan, sunucuda denetlenir; onaylı geçiş elle yapılamaz (409); kayıt yalnız ilk durumda ya da oradan elle geçilebilen durumda açılır; kapalı kayıt yalnız yeniden açılır | `task_model.plan_create`, `plan_update`, ADR-0078 |
| E/R | Kendi değişikliğini onaylama ya da başkası adına onay (dört göz ihlali) | Kaydı açan, onaya gönderen ve atanan kişi karar veremez; grup satırında yalnız grubun üyesi (ServiceNow üyeliği ya da Entra grubu); `approval/write` yalnız Onaylayıcı rolünde; ret denemesi güvenlik olayı (E1.3) | `approval.actor_block`, `routers/tasks_itsm.decide_approval`, `test_api_records_approval.py` |
| T/R | Onay kararının sonradan değiştirilmesi ya da silinmesi, gerekçesiz ret | Onay satırı silinmez; karara bağlanan satır sahibi için de değişmez (tetikleyici); onay ya da retle karar veren ve an zorunlu, ret gerekçesiz olamaz (kısıt) | göç 0076, `test_approval_lines_cannot_be_deleted_or_changed_after_decision` |
| E | Onaysız planlama (onaylı geçişin elle ya da kayıt açılışında atlanması) | Onaylı geçiş yalnız onay tamamlanınca ya da politika onay istemiyorsa; kayıt onaylı geçişle varılan durumda açılamaz | `task_model.plan_update(approved=…)`, `plan_create` |
| T | Süreç tanımına betik sokulması (istemci betiği, UI policy betiği) | Form ve kurallar bildirimsel; betik alanı yok, doğrulayıcı bilinmeyen anahtarı reddeder; CSP `script-src 'self'` | `task_model.validate_task_model` |
| T/R | İş süresi ihlalinin örtülmesi (satırı silmek, süreyi uzatmak, başlangıcı ileri almak, ihlal işaretini kaldırmak) | Satır silinmez; kayıt, tanım, başlangıç ve süre hiç değişmez; tamamlanan süre değişmez; ihlal işareti kalkmaz (tetikleyici sahibi de durdurur); görev çalışanı yalnız işaret ve hedef anı yazar (E1.4) | göç 0077, `test_task_sla_cannot_be_deleted_or_changed_after_it_ends` |
| E | Görev çalışanı kimliğiyle süreç kaydının ya da onayın değiştirilmesi | Görev çalışanının süreç kayıtlarında ve onaylarda yalnız okuma yetkisi var; iş süresinde aşama ve süre yazamaz, satır ekleyemez (yetki testi) | göç 0077, `tests/test_postgres.py` |
| E/T | Süreç tanımının tek kişi tarafından değiştirilmesi (ör. onaylı geçişi elle geçilebilir yapmak, zorunlu alanı kaldırmak) | `set_process` şema işlemidir: Şema tasarımcısı hazırlar, başkası onaylar (veritabanı kısıtı); yayın Git'te değişiklik dosyası, dağıtımla yürürlük; tersi taslak (E1.4b) | `process_edit`, göç 0078, `test_api_processes.py` |
| D/I | Süreç değişikliğiyle açık kayıtların mahsur bırakılması ya da onay akışının bozulması | Doğrulayıcı açık durumdan çıkışı olmayan, onaylı geçişi ya da ret dönüşü kalkan, zorunlu alanı formdan çıkan tanımı reddeder; prova etkilenen açık kayıtları sayar; durum eklenip kaldırılamaz | `task_model.validate_task_model`, `process_view.dry_run`, `test_process_edit.py` |
| T/R | Süreç kaydındaki değişikliğin izinin silinmesi ya da sahte geçmiş satırı eklenmesi (ör. onaydan sonra pencereyi kaydırıp izini örtmek) | Alan geçmişini yalnız veritabanı tetikleyicileri yazar (`SECURITY DEFINER`); uygulama rollerinin `itsm.sys_audit`'e yazma, değiştirme ve silme izni yok, yazan işlevi çağıramazlar; tablo sahibi için de salt ekleme (UPDATE, DELETE, TRUNCATE reddedilir); saatlik zincirli mühür sonradan eklenen, değişen ve silinen satırı doğrulamada gösterir; onaydan sonra onaylananın içeriği değişince kayıtta uyarı (E1.5) | göç 0079, `test_process_history_is_written_by_triggers_and_cannot_be_changed`, `test_itsm_stream_is_sealed_hourly_and_verifies` |
| T | Günlük metninin sonradan değiştirilmesinin fark edilmemesi | Geçmiş satırı not metninin SHA-256 özetini taşır ve mühürlenir; geçmiş ekranı bugünkü metnin özeti tutmazsa "metin değişmiş" der | göç 0079, `task_history.history` |
| I | Süreç geçmişindeki kişisel verinin (açıklama, kapanış notu, kişi başvuruları) SIEM'e ya da denetim okuyucusuna yayılması | Geçmiş içeriği ayrı tabloda, süreç kaydı okuma izniyle; SIEM'e yalnız mühür (özet, zincir) gider; süreç kaydı okuma izni olmayan denetim okuyucusu değerleri göremez (kim, ne zaman, hangi alan görünür); not metni geçmişte tekrarlanmaz | `routers/audit._Masker`, `test_process_history_is_the_itsm_stream_of_the_audit_trail_with_masked_values` |
| T | Kapalı kaydın alanlarının API dışından (doğrudan veritabanı, başka servis) değiştirilmesi | Tetikleyici kapalı kalan kayıtta alan değişikliğini sahibi için de reddeder; yalnız yeniden açma ve not damgası geçer (E1.5) | göç 0079, `test_task_record_and_journal_guards_hold_even_for_owner` |
| T/D | Kayıt yazan isteğin yarıda kalması (kayıt güncellendi, onay turu ya da iş süresi yazılmadı) ya da aynı onay satırına eşzamanlı iki karar | Kayıt açma, güncelleme, not ve onay kararı tek veritabanı işlemi; kayıt ve onay satırı işlem boyunca kilitli (E1.5'te düzeltildi: önceden autocommit'te parça parça yazılıyordu) | `routers/tasks_itsm.py` |
| T | Hedef sürenin tek kişi tarafından kısaltılıp uzatılması (ihlalleri gizlemek) | Tanımlar kurum politikası: değişiklik setinde taslak → onay → yayın, hazırlayan onaylayamaz; bağlanmış sürenin süresi bağlandığı anki değerde kalır; doğrulayıcı koşul ifadesi ve bilinmeyen alanı reddeder | `policy_edit` (`sla`), `sla.validate_sla`, ADR-0080 |

### Yerel kullanıcı girişi ve test sunucusu (ADR-0083)

Yeni dış arayüz: `/auth/local/login`, `/auth/local/password`, giriş sayfası `/giris.html`; yetki yöneticisi için
`/api/v1/iam/people/{sys_id}/login` ve `/login/active`. Yeni tablo `iam.local_account` (göç 0080). Yalnız
`EVREN_AUTH_MODE=local` iken açıktır (öteki kiplerde 404); Entra ayarıyla birlikte açılmaz, geri döngü dışında HTTPS
çerezi ister. Test sunucusunda tek dış giriş Caddy ters vekilidir (8443, kendi sertifika otoritesi ya da 443'te Let's
Encrypt); API, veritabanı ve öteki servisler dışarıya port açmaz.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| S | Parola tahmini, parola püskürtme | Art arda 5 hatada 15 dakika kilit; IP başına dakikada 10 deneme (aşım bir kez denetim izine); 12+ karakter, kullanıcı adı ve ad parçası yasak, yaygın parola listesi | `routers/auth.local_login`, `evren_core.passwords`, `test_unknown_wrong_locked_and_inactive_get_one_generic_message` |
| I | Kullanıcı adının var olup olmadığının ileti ya da süreden anlaşılması | Bilinmeyen, yanlış parola, kilitli ve kapalı hesap aynı ileti ve aynı scrypt maliyeti (`DUMMY_HASH`) | `routers/auth.local_login` |
| I | Parola özetinin sızması ve çevrimdışı kırılması | Tuzlu scrypt (bellek-zor), özet yalnız API rolünde; denetçi özet sütununu göremez; öteki servis rolleri tabloyu hiç göremez; parola günlüğe, hata iletisine, komut satırına yazılmaz (kurulum komutu standart girdiden okur) | göç 0080, `test_least_privilege_boundaries` |
| D | Bozuk ya da kötü niyetli özet kaydıyla bellek tüketme | Özet ayrıştırıcı N, r, p ve uzunluk üst sınırlarını uygular; uymayan kayıt doğrulanmadan reddedilir; parola en çok 128 karakter | `evren_core.passwords._parse`, `test_broken_or_hostile_hashes_are_rejected_without_work` |
| S/E | Ele geçirilen oturumun parola değişince ya da hesap kapatılınca sürmesi | Çerez hesabın oturum sürümünü taşır; parola değişimi, sıfırlama, kapatma ve açma sürümü artırır; her istekte denetlenir (saat karşılaştırması yok) | `deps.ensure_local_session`, `test_password_change_ends_other_sessions_and_keeps_this_one` |
| S | Geçici parolanın sızması (ekran, önbellek, e-posta) | Geçici parola yalnız üreten yanıtta bir kez (`no-store`); ilk girişte değişim zorunlu, değiştirilmeden oturum açılmaz; arayüz e-postayla göndermemeyi söyler | `routers/iam.issue_login`, `test_first_login_requires_new_password_then_session_works` |
| E | Yetki yöneticisinin kendi hesabını sıfırlayıp kendine yeni oturum açması ya da başkası adına giriş | Kendi hesabı bu uçlardan yönetilemez (403); parola sıfırlama ve kapatma yalnız `iam_admin`; her işlem güvenlik olayı | `routers/iam._login_target`, `test_admin_issues_resets_and_disables_logins_but_not_own` |
| T/R | Hesabın silinip izinin örtülmesi ya da başka bir kişinin kullanıcı adının devralınması | Hesap silinmez (tetikleyici sahibi de durdurur); kullanıcı adı ve açılış bilgisi değişmez | göç 0080, `test_local_account_cannot_be_deleted_or_renamed_even_by_owner` |
| S | Ters vekilin arkasında istemci IP'sinin sahte `X-Forwarded-For` ile değiştirilmesi (istek sınırını atlatmak) | Caddy istemcinin gönderdiğini yok sayıp kendisi yazar; API yalnız ters vekilin sabit iç adresine güvenir (`EVREN_TRUSTED_PROXIES`) | `deploy/server/compose.yaml`, `Caddyfile.*` |
| T | Test sunucusundaki öteki uygulamanın (GRC Platformu) dağıtımla bozulması | Ayrı compose projesi ve ağ; öteki konteynerlerin önce/sonra karşılaştırması; prune ve `down -v` yok; port ve ağ çakışması önceden denetlenir | `deploy/server/deploy.sh` |
| I | Dağıtım sırlarının (SSH anahtarı, yönetici parolası) iş akışı günlüğüne düşmesi | Değerler GitHub ortam gizli değerinde; günlüğe yalnız parmak izi; parola maskelenir ve SSH standart girdisiyle gider; bilinen sunucu anahtarı zorunlu (`StrictHostKeyChecking=yes`); eylemler SHA ile sabit | `.github/workflows/deploy-test.yml` |

### Liste araçları ve dışa aktarma (ADR-0084)

Yeni dış arayüz: `/api/v1/ci/columns`, `/api/v1/ci/export`, `/api/v1/list-views`; `/api/v1/ci` ve Table API'de
`INSUBNET`/`NOTINSUBNET` işleçleri. Yeni tablo `ui.list_view` (göç 0081).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Göremediği alanı sütun ya da süzgeç olarak ekleyip değerini öğrenme | Sütunlar ve süzgeç alanları Table API'nin alan planından (sınıf izni, hassasiyet, koşullu okuma); görülemeyen alan sütunda atlanır, süzgeçte 400 | `routers/ci._list_plan`, `test_extra_fields_sort_and_cursor` |
| I | Toplu veri sızdırma (bütün CMDB'yi dışa aktarma) | Dışa aktarma kişinin yetkisiyle süzülür, en çok 10.000 satır; her dışa aktarma denetim izinde (kim, süzgeç, satır sayısı) | `routers/ci.export_cis`, `test_export_csv_is_safe_follows_the_view_and_is_audited` |
| T | CSV formül enjeksiyonu (CI adına `=HYPERLINK(...)`) | Hücre `=`, `+`, `-`, `@` ile başlıyorsa önüne `'` konur | `evren_core.audit.safe_cell`, `test_export_neutralizes_formula_cells` |
| T/I | Süzgeç değeriyle SQL enjeksiyonu ya da hata üretme | Alan adları sözlükten; değerler ve ağ blokları parametre; geçersiz IP metni `meta.try_inet` ile NULL (hata yok) | `evren_core.encoded_query`, göç 0081 |
| S/E | Paylaşılan görünümle kullanıcıyı yanıltma ya da başkasının görünümünü değiştirme | Paylaşılan görünümü yalnız `list_view`/`write` (Konfigürasyon yöneticisi) yönetir, işlemler denetim izinde; başkasının kişisel görünümü görünmez ve değiştirilemez (404); görünüm yetki vermez | `routers/list_views`, `test_views_personal_and_shared_with_permissions` |

### Uygulama sahibinin gözden geçirmesi (ADR-0087)

Yeni dış arayüz: `GET/POST /api/v1/tasks/{id}/review`; kampanyada `checklist`. Yeni tablo `gov.task_review` (göç 0085).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| R/T | Teyidin sonradan değiştirilmesi ya da silinmesi (denetimden önce kanıtı düzeltmek) | Kanıt tablosunda güncelleme ve silme tetikleyiciyle reddedilir (sahip dahil); API rolüne yalnız sütun bazında ekleme; kaydın anlık görüntüsünün SHA-256 özeti kanıtla ve GRC'deki özle karşılaştırılır | göç 0085, `test_review_records_evidence_closes_task_and_renews_attestation` |
| S/E | Yöneticinin ya da başkasının sahip adına teyit vermesi | Teyidi yalnız görevin sorumlusu (kişi ya da grubun üyesi) verir; yönetici 403 `kisisel_beyan`; her teyit güvenlik olayı (`task_review`) | `routers/reviews.submit_review`, `test_review_records_evidence_closes_task_and_renews_attestation` |
| R | Maddeleri okumadan toplu "doğrulandı" ile kanıtsız kapanış | Kontrol listeli görev tek görev ucunda (409) ve toplu kapatmada kapalı; teyit bütün maddeler ve beyan işaretlenmeden kabul edilmez (422) | `routers/tasks.complete_task`, `bulk_complete` |
| I | Anlık görüntüyle görme yetkisi olmayan alanın ya da CI adının kanıta (ve GRC'ye) girmesi | Görüntüye kişinin görebildiği alanlar girer; görülemeyen ilişkili CI'ın adı yazılmaz; GRC'ye yalnız kanıtın özü gider (alan değeri yok) | `routers/reviews._visible_fields`, `_relations`, `evren_core.app_review.review_summary` |

### GRC ile sıkı bağ (ADR-0088)

Yeni dış arayüz: Table API'de hesaplanan yaşam sonu sütunları; görev çalışanından GRC'ye `GET /api/tdr/policy_exceptions`
(makine anahtarıyla, yalnız okuma). Yeni tablolar `gov.grc_exception`, `gov.grc_exception_sync`; bulguda GRC kodu ve
istisna talebi (göç 0086).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E/R | Sahibin kendi bulgusunu "geçerli değil" ile istisna yapıp GRC kontrolünü geçirmesi | GRC'ye bağlı kuralda karar yalnız istisna talebidir (tetikleyici); istisnayı Konfigürasyon yöneticisi GRC koduyla verir; talep kontrolde sapma sayılır | göç 0086 `gov.tg_task_decides_finding`, `test_not_applicable_on_grc_linked_rule_is_a_request_not_an_exception` |
| R/T | GRC'de karşılığı olmayan, süresi dolmuş ya da başka kontrolün istisnasıyla kontrolü geçirme | Kod yansımaya karşı denetlenir (yok, onaylı değil, başka kontrol, süresi dolmuş → 422); süre GRC'dekini aşmaz; GRC'de kalkan istisna Evren'de kalkar; kodsuz istisna sapma sayılır, kanıtta görünür | `routers/quality._grc_check`, `evren_governance.grc.refresh_exceptions`, `evren_core.controls.evaluate_quality_rule` |
| T | GRC'nin boş ya da yarım liste döndürmesiyle istisnaların toplu kalkması | Boş liste önceki yansımayı korur; sayfalama sınırı aşılırsa yansıma yazılmaz | `refresh_exceptions`, `GrcClient._list` |
| I | Yaşam sonu sütunuyla görülemeyen CI hakkında bilgi | Sütun yalnız okunabilen satırlar için hesaplanır; sorguda kullanılamaz (görünmeyen değer süzgeçle sezdirilemez) | `routers/sn_table._fill_computed`, `test_grc_mapping_for_evren_reads_criticality_and_end_of_support` |

### Teslim denetimi ve bağımlı kural (ADR-0089)

Yeni uç: `GET /api/v1/admin/readiness` (salt okunur, yalnız sayı). Bağımlı tanımlama kuralı değişiklik setiyle değişir;
uzlaştırıcı yerel anahtarları yeniden yazar (göç 0087: `meta.rule_rollout.rekey_classes`, `conflicts`).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| I | Teslim denetiminden kurulumun yapısı (kaynak adı, kişi, CI) hakkında bilgi | Yalnız yönetim izinleri; yanıtta yalnız sayı ve sabit metin (sınıf adı dışında içerik yok); okuyucu 403 | `routers/admin.readiness`, `test_readiness_counts_what_is_defined_for_admin_roles_only` |
| T/E | Bağımlı kural değişikliğiyle iki ayrı CI'ın aynı anahtarı alıp sonra gelen kaydın yanlış CI'a bağlanması | Prova ayırt edilemeyen CI'ları sayar, eşik üstünde gerekçe zorunlu; dağıtımda başka CI'ın anahtarı ezilmez, çakışma sayılır ve Kural merkezinde uyarı olur; değişiklik dört gözden geçer | `rule_center.dependent_dry_run`, `ReconcilerStore._rekey_dependent`, `test_changed_dependent_rule_rekeys_existing_cis_so_a_second_source_finds_them` |
| T | Kural değişikliğiyle bağımlı CI anahtarlarının silinmesi (geri dönüşsüz kimlik kaybı) | Yeniden anahtarlama yalnız ekler (uzlaştırıcının `ingest.dependent_key` yetkisi SELECT, INSERT, UPDATE); bağımlı kural kaldırılamaz | göç 0027 ve 0087, `changeset._apply_identification` |
| D | Maliyeti olan CI'ın uzlaştırmasının hep düşmesi (kaynak güncellemesi yazılamaz) | Sayısal sütun sayı olarak yerleşir ve karşılaştırılır; geçersiz değer gerekçesiyle düşürülür | `ReconcilerStore._coerce`, `test_changed_cost_reconciles_and_audits_the_old_number` |

### Seçim listeleri ve referans verisi (ADR-0090)

Yeni uçlar: `GET /api/v1/choices/{tablo}/{alan}/unlisted`, `/api/v1/refdata` (okuma, elle giriş, CSV). Yeni tablo
`ingest.reference_edit` (göç 0089); seçim eşlemesinin geriye dönük uygulanması `meta.rule_rollout.value_match` (göç 0088).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | API'nin referans satırını doğrudan yazması ya da isteğin sonucunu değiştirmesi | API yalnız istek sütunlarını ekler; durumu yalnız uzlaştırıcı işaretler, içeriği değiştiremez; istek silinmez | göç 0089, `test_postgres.py` |
| T | Evren satırının ServiceNow alımıyla ezilmesi ya da ServiceNow satırının Evren'den değiştirilmesi | `source` koruması beş tabloda; API 409 `servicenow_kaydi`, uzlaştırıcı yeniden denetler | `ReconcilerStore.apply_reference`, `apply_reference_edits`, `test_servicenow_ingestion_does_not_overwrite_an_evren_location` |
| T | Aynı adla ikinci kayıt açılıp CI'ların yanlış gruba bağlanması | Ad büyük/küçük harf duyarsız denetlenir (API ve uzlaştırıcı); ServiceNow aynı adı sonradan gönderirse işaretlenir, CI taşınması insan kararıdır | `routers/refdata._name_taken`, `apply_reference_edits` |
| T | CSV'de alan adı ya da değerle SQL veya formül enjeksiyonu | Sütunlar `evren_core.refdata.TABLES` sözlüğünden; değer parametreli; başvuru sys_id'ye çözülür, bulunamazsa satır reddedilir; dosya en çok 2000 satır, 2 MB | `refdata.parse_csv`, `plan_csv`, `routers/refdata.import_csv` |
| R | Kimin neden girdiğinin kaybolması | Gerekçe zorunlu (10–2000); istek, sonuç ve kişi `ingest.reference_edit`'te kalır; denetçi okur | göç 0089, `GET /api/v1/refdata/{tablo}/{id}/history` |
| T | Seçim kodunun değiştirilip kayıtların anlamının sessizce değişmesi | Kod ve üst değer değişmez; değişiklik dört gözden geçer; eşleme ve kullanımdan kaldırma geri alınabilir | `changeset._apply_modify_choice`, `inverse_changes` |
| D | Eşleme yayınıyla çok sayıda CI'ın yeniden uzlaştırılması | Etki provasında eşlenecek CI sayısı; 100'ü aşan değişiklik yüksek etki; yeniden uzlaştırma parti parti | `routers/schema._choice_impact`, `apply_rule_rollouts` |

### Ana veri yetkisi ve konumda dört göz (ADR-0098)

Yeni uçlar: `GET /api/v1/refdata/requests`, `POST /api/v1/refdata/requests/{id}/decision`. Yeni işlev
`ingest.decide_reference_edit` (göç 0095). Kapanan yüzey: grup, şirket, departman ve maliyet merkezinde elle giriş ve
CSV; Entra kipinde "Kişi ekle".

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Tek kişinin konum zincirini (veri merkezi, oda) kendi başına değiştirip etki analizini ve müşteri ayrımını bozması | İstek "onay bekliyor" açılır; kararı yalnız işlev verir, isteği açan karar veremez (işlev ve `decided_by <> requested_by` kısıtı); API durum ve karar sütunlarını yazamaz | göç 0095, `test_four_eyes_is_enforced_by_the_database`, `test_postgres.py` |
| T | Ana verinin (grup, şirket, kişi) Evren'de oluşturulup yetkili kaynaktan sapması | API 409 `ana_veri_kaynakta`; `reference_edit_master_data` kısıtı; uzlaştırıcı yeniden denetler; Entra kipinde kişi açılmaz, adı değişmez | `routers/refdata`, `routers/iam.create_person`, `apply_reference_edits` |
| E | ServiceNow replikasının referans tablolarına yazması | Replika rolünün `ref` şemasındaki ekleme ve güncelleme yetkisi geri alındı; referans tablolarına tek yazan uzlaştırıcı | göç 0095, `test_least_privilege` (sn-sync) |
| T | Evren'de doğan konumun ServiceNow'a karşılıksız sys_id olarak gitmesi | Referans alanı yalnız ServiceNow'da karşılığı olan satırla gider (kaynağı ServiceNow ya da alım kaydı duran devralınmış satır); öteki alan atlanır ve görünür | `ReplicaWorker.ref_value`, `test_location_goes_only_when_servicenow_has_it` |
| R | Kimin onayladığının kaybolması | Karar veren, zaman ve gerekçe istek satırında; satır silinmez, karar değişmez; denetçi okur | göç 0095, `GET /api/v1/refdata/{tablo}/{id}/history` |
| D | Bekleyen eski isteğin uzlaştırıcı kuyruğunu tıkaması | Konum dışındaki bekleyen eski oluşturma ve düzenleme istekleri göçte gerekçesiyle kapatıldı (kısıt güncellemeyi de denetler) | göç 0095 |

### Tek ad anahtarı ve kanonik eşleme (ADR-0099)

Yeni uçlar: `GET /api/v1/refdata/{tablo}/duplicates` (JSON ve CSV), `POST /api/v1/refdata/{tablo}/{id}/alias`,
`.../unalias`. Yeni işlev `meta.name_key` (göç 0096).

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| T | Yanlış eşlemeyle CI'ların başka bir gruba ya da şirkete bağlanması (yetki koşulları ve raporlar kayar) | Eşleme dört gözden geçer; Evren yalnız önerir; kaynak satırı değişmez; eşleme kaldırılınca CI'lar geri döner | `routers/refdata.alias`, `ReconcilerStore._apply_alias`, `test_duplicate_group_is_mapped_to_its_canonical_and_cis_follow` |
| T | Eşleme zinciriyle döngü ya da belirsiz kanonik kayıt | Kanonik kayıt takma ad olamaz, takma adı olan kayıt başka kayda eşlenmez, kayıt kendine eşlenmez (API, uzlaştırıcı ve tablo kısıtı) | `ref.*_canonical_not_self`, `_apply_alias` |
| E | API'nin ya da replikanın eşlemeyi doğrudan yazması | `canonical` sütununa yalnız uzlaştırıcı yazar (sütun yetkisi) | göç 0096, `test_postgres.py` |
| T | CSV'de formül enjeksiyonu (kaynak sahibine giden mükerrer listesi) | Hücreler `audit.safe_cell` ile korunur | `routers/refdata.duplicates` |
| I | Grup üyeleri listesinin kişisel veriyi gereğinden çok açması (M1.3, ADR-0100) | Yalnız ad, kullanıcı adı, etkinlik ve kaynak; e-posta yok; okuma referans verisi izniyle; en çok 1000 satır | `routers/refdata.members` |
| D | Yerel ayara bağlı anahtarın Python ile veritabanında ayrışması (mükerrer görünmez ya da tekillik yanlış çalışır) | Açık harf eşlemesi, `lower()` yok; eşdeğerlik 400'den fazla adla test | `master_key`, `test_master_key_pg.py` |

### Devredilen modüllerin dondurulması (ADR-0096)

Saldırı yüzeyi küçülür. Kapanan yüzeyler: 17 REST ucu (süreç kayıtları, onaylar, süreç tanımı, değişiklik riski ve
plan taslağı, maruziyet, maliyet), 2 MCP aracı, 1 şablon, 4 politika, 1 şema işlemi ve iki görev çalışanı işi (iş
süresi sınaması, maruziyet görevleri). Kapalı uçlar `410 devredildi` döner. Tablolar ve roller durur; uzlaştırıcı
etkilenmez.

| Tehdit | Senaryo | Denetim | Nerede |
| --- | --- | --- | --- |
| E | Üretimde biri `EVREN_ENABLE_HANDOVER` ile donmuş modülü açar | Ayar "yalnız geliştirme" grubunda ve yasak: `EVREN_ENV=production` iken servis açılmaz; bilinmeyen modül kimliği de açılışı durdurur | `preflight.SETTINGS`, `handover.parse_enabled`, `test_handover.py` |
| I | Donmuş uç, bölümün varlığını ya da verisini sızdırır | Kapı oturum doğrulamasından sonra, işleyiciden önce çalışır: oturumsuz 401, oturumlu herkese aynı 410; veri okunmaz | `deps.module_gate`, `test_api_handover.py` |
| E | Arayüz gizlense de MCP, politika ya da şema yolu donmuş modülü değiştirir | Aynı katalog MCP araç ve şablonlarında, `set_policy` ve `set_process` doğrulamasında, GRC bağında ve görev çalışanında uygulanır | `routers/mcp`, `routers/schema._frozen_guard`, `routers/grc._refuse_frozen`, `GrcExporter.enqueue` |
| T | Katalogda yanlış yazılmış ad, bir yüzeyi sessizce açık bırakır | Her ad gerçek rota, politika, şema işlemi ve kontrolle test edilir | `handover.check_catalog`, `test_catalog_names_exist` |

## Açık işler

- Kurum sır kasası entegrasyonu ve SIEM ürününe özgü teslim (konu sözleşmesi hazır: `evren.audit.v1`; HEC veya Syslog/CEF ürün seçilince) — açık soru.
- Denetim kaydı saklama ve arşivleme politikası (mühürle birlikte soğuk depolama) ve harici zaman damgası (RFC 3161).
- Dağıtım ortamına göre ağ politikaları (Kubernetes NetworkPolicy veya güvenlik duvarı kuralları).
- Sızma testi: ServiceNow replikası etkin moda alınmadan ve canlı yazıma geçmeden (U10). D1.3 kodu gözden geçirdi; dış test yerine geçmez.
- Yerel girişte MFA yok: yalnız Entra bağlanana kadar (test sunucusu).
