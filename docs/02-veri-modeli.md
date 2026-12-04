# 02 · Veri modeli

## ServiceNow uyumu: neler aynı?

- Tablo ve sınıf adları (`cmdb_ci`, `cmdb_ci_linux_server`, `cmdb_rel_ci`, `cmdb_rel_type`).
- `sys_id` (32 haneli küçük harf hex), `sys_class_name` ve `sys_*` sistem alanları.
- Seçim değerleri (`operational_status`, `install_status`). ServiceNow'daki yazım hataları dahil alan adları korunur (`busines_criticality`).
- Kalıtım: bir sınıfın alanları alt sınıflara geçer. Alt sınıf üst sınıfın alanını yeniden tanımlayamaz.
- CSDM 5 sınıfları modele dahildir: iş yeteneği, iş uygulaması, iş süreci, bilgi nesnesi, iş/teknik servis ve sunumları, uygulama servisi, dinamik CI grubu.

**ServiceNow kökenli CI'lar aynı sys_id'yi korur.** Böylece task tarafı taşındığında `task.cmdb_ci` referansları dönüşümsüz çözülür.

## Sınıf kütüphanesi (ADR-0019)

93 sınıf, ServiceNow temel adlarıyla. Tam liste `metadata/classes.yaml`. Adlar ve üst sınıflar herkese açık ServiceNow belgeleriyle doğrulandı (kanıt defteri `metadata/verification.yaml`); belgede tam karşılığı bulunamayanlar `verify: true`.

| Dal | Sınıflar (örnek) | Kimlik ailesi |
| --- | --- | --- |
| Donanım | sunucu (Linux, Windows, UNIX, AIX, Solaris, HP-UX, ESXi, NAS, yük dengeleyici), kişisel bilgisayar, yazıcı, ağ cihazı (switch, router, güvenlik duvarı, kablosuz erişim noktası), depolama cihazı (disk) | `cmdb_ci_hardware` |
| Sanallaştırma | VM örneği, VMware VM, vCenter nesnesi, host kümesi (vCenter kümesi), datastore (vCenter datastore) | `cmdb_ci_vm_object` |
| Yazılım | uygulama, vCenter, uygulama sunucusu (Tomcat, JBoss, BEA Weblogic, IBM Websphere), web sunucusu (Apache, IIS, NGINX), veritabanı örneği (MSFT SQL, Oracle, MySQL, PostgreSQL, DB2) | `cmdb_ci_appl` |
| Mantıksal ağ | IP ağı, VLAN, DNS adı, IP adresi, ağ adaptörü | her biri kendi dalı |
| Küme ve konteyner | küme (Windows, Kubernetes), küme düğümü, konteyner (Docker), Kubernetes bileşenleri (ad alanı, düğüm, pod, servis, iş yükü: dağıtım, DaemonSet, StatefulSet) | `cmdb_ci_cluster`, `cmdb_ci_kubernetes_component`… |
| Bulut ve veri merkezi | bulut hizmet hesabı, mantıksal veri merkezi (Azure, AWS bölgesi, vCenter veri merkezi), kabin | kendi dalı |
| Depolama ve veritabanı | depolama birimi (dosya sistemi), veritabanı (katalog: MySQL, MSFT SQL, DB2) | kendi dalı |
| CSDM | iş yeteneği, iş süreci, bilgi nesnesi, iş uygulaması, servis ve sunumlar, uygulama servisi (haritalanmış, hesaplanan, etiket tabanlı), dinamik CI grubu | `cmdb_ci_service`, `cmdb_ci_business_app`… |

Eşleştirme adayları aile içinde aranır. Aile listesinde olmayan bir dal, `cmdb_ci` altındaki ilk sınıfıyla kendi ailesini oluşturur. Böylece "prod" adlı bir Kubernetes ad alanı ile "prod" adlı bir IP ağı birbirinin adayı olmaz.

## Yaşam döngüsü (CSDM 5)

Aşama ve durumlar CSDM 5 belgelerinden alındı (kaynaklar kanıt defterinde). Varlık (asset) durumları CMDB kapsamı dışında bırakıldı.

| Aşama | Durumlar | Eski alanlar (`operational_status` / `install_status`) |
| --- | --- | --- |
| Fikir | Taslak, Değerlendiriliyor | Planlanan / — |
| Tasarım | Onaylı proje | Planlanan / — |
| Yapım, Satın alma, Envanter, Devreye alma | belgede durum görülmedi | — |
| Operasyonel | Kullanımda, Bakımda, Emeklilik bekliyor, Destek sona erdi | Çalışıyor·Onarımda / Kurulu·Bakımda |
| Operasyon sonu | Değerlendirme bekliyor | Çalışmıyor / — |
| Kayıp | Kayıp, Çalıntı | Çalışmıyor·Emekli / Bulunamıyor·Çalıntı |
| Ömür sonu | Emekli, Kullanım dışı, İmha edildi | Emekli / Emekli |

- Durum aşamaya bağımlıdır (`sys_choice.dependent_value`); ServiceNow'da geçerli çiftler `life_cycle_control` tablosundadır ve değiştirilemez.
- Önceki sürümdeki "Taslak → Planlanıyor → Yapılıyor → Hazır" dizisi belgede yoktu; kaldırıldı. "Kayıp" ayrı bir aşamadır.
- Her durum, eski iki alanda taşınması gereken değeri bilir (`legacy`). ServiceNow bunu `life_cycle_mapping` tablosunda N:1 tutar; birebir değer çiftleri belgede doğrulanmadı, Evren tanımıdır. Evren tutarsızlığı bu eşlemeden denetler (U7).
- ServiceNow'da bu iki alan referans tablosudur; replika değeri ilgili kaydın sys_id'sine çevirir.

## Fiziksel tasarım: hibrit şema

| Katman | Nerede | Ne zaman |
| --- | --- | --- |
| Çekirdek alanlar (40) | `cmdb.cmdb_ci` fiziksel kolonları | Tüm sınıflarda ortak, sık sorgulanan; kök alan eklemek göç ister (0001 + sonraki `ADD COLUMN`) |
| Sınıfa özgü alanlar | `cmdb.cmdb_ci.class_attributes` (JSONB) | `ram`, `cpu_count`, `can_route`… |
| Sık sorgulanan JSONB alanı | `indexed: true` → ifade indeksi | `bios_uuid`, `vcenter_uuid`, `ram` |

- Sözlük (`meta.sys_dictionary`) her alanın tipini, etiketini, hassasiyetini ve ServiceNow'a gidip gitmeyeceğini (`sn_sync`) tutar.
- `cmdb.tg_ci_validate` tetikleyicisi sözlükte olmayan veya yanlış tipteki JSONB alanını reddeder. Kardeş sınıfın alanı da kabul edilmez.
- **Yeni alan veya sınıf DDL gerektirmez.** Sözlüğe eklenir; `sn.<sınıf>` görünümü yeniden üretilir.
- `sn` şemasındaki görünümler (`sn.cmdb_ci_server`) ServiceNow tablo adlarıyla tipli kolonlar sunar. Görünüm alt sınıfları da kapsar; ServiceNow'daki tablo kalıtımıyla aynı davranır.
- Kalıtım kapanışı `meta.class_closure` tablosundadır. `INSTANCEOF` sorguları ve doğrulama bunu kullanır.

## Kaynak ve kimlik katmanı

| Tablo | İçerik |
| --- | --- |
| `ingest.data_source` | Kaynak tanımı, devre kesici eşikleri |
| `ingest.source_run` | Her çalışma: kayıt/değişim/hata sayısı, devre kesici durumu |
| `ingest.source_record` | Her kaynağın her nesne için son normalleştirilmiş durumu (kaynağa göre bölümlü) |
| `ingest.identity_link` | Kaynak kaydı → CI bağı; yöntem, olasılık, kanıtlar, karar veren. Geri alınabilir |
| `ingest.match_candidate` | Eşleştirme kuyruğu; adaylar, açıklama, yapay zekâ önerisi |
| `cmdb.ci_reconciliation_state` | Öznitelik başına kazanan kaynak, gözlem zamanı, gerekçe |

## İlişkiler

- `cmdb.cmdb_rel_ci (parent, child, type)` + `cmdb.cmdb_rel_type ("Runs on::Runs")`.
- VMware modeli ServiceNow'daki gibidir:
  - Misafir sunucu → `Instantiates::Instantiated by` → VM örneği.
  - Misafir sunucu → `Virtualized by::Virtualizes` → ESXi.
  - VM örneği → `Registered on::Has registered` → ESXi.
- Etki analizi derinlik sınırlı özyinelemeli sorguyla yapılır. Büyük servis haritaları için önbellekli görünüm F1'de değerlendirilecek.

### İzinli ilişki kuralları (ADR-0019)

ServiceNow hangi sınıfın hangi sınıfa hangi tiple bağlanacağını yalnızca önerir. Evren bunu denetler: `metadata/relationship_rules.yaml` → `meta.cmdb_rel_rule`.

- Kural `parent --type--> child` biçimindedir ve alt sınıflara kalıtılır. `cmdb_ci_appl Runs on cmdb_ci_computer` kuralı Tomcat → Linux sunucu ilişkisini de kapsar.
- `cmdb_ci Depends on::Used by cmdb_ci` her düzeyde genel bağımlılıktır (CSDM).
- Karar üç değerlidir:
  - **izinli**;
  - **yön ters**: "sunucu Runs on uygulama" yazılmış, tersi izinli;
  - **izinsiz**.
- Uygulama kipi `off` (kapalı), `warn` (uyar) veya `enforce` (zorla) olabilir; öntanımlı `warn`. Kapalı: kural denetlenmez, bulgu açılmaz, elle ilişki denetlenmez. Uyar: kaynak ilişkisi yazılır ve "izinli olmayan ilişki" bulgusu olur; elle izinsiz ilişki girilemez. Zorla: kaynaktan gelen izinsiz ilişki yazılmaz, var olan izinsiz kaynak ilişkisi bildirilmediği için ilişki yaşam döngüsüyle kalkar. Kip Veri modeli → İlişki kuralları'ndan değişiklik setiyle değişir (etki provası, onay, dağıtım; ADR-0109). Bağlayıcı eşlemeleri ve demo verisi bu kurallarla test edilir.

## Referans veriler

`ref.sys_user`, `ref.sys_user_group`, `ref.cmn_location`, `ref.core_company`, `ref.cmn_department`, `ref.cmdb_model` ve `ref.cmn_cost_center` ServiceNow'dan aynı sys_id'lerle yansıtılır.

- CI üzerindeki referans alanları yumuşak referanstır; ServiceNow'da da yabancı anahtar yoktur.
- Kopuk referanslar CMDB sağlığında "yetim referans" metriği olarak izlenir.

**Ana veri yetkisi (M1.1, ADR-0098; ADR-0090'ın elle giriş bölümünün yerine).** Ana veri Evren'de oluşturulmaz ve
değiştirilmez (kural 13). Yetkili kaynağı Evren olan tek tablo konumdur (`reference.OWNED_BY_EVREN`).

- Grup, şirket, departman ve maliyet merkezi salt okunurdur: API 409 `ana_veri_kaynakta`, göç 0095'in
  `reference_edit_master_data` kısıtı ve uzlaştırıcı aynı kuralı uygular. ADR-0090'dan kalan Evren satırı yalnız
  pasifleşir ya da yeniden etkinleşir.
- Konum Yönetim → Referans verileri'nden elle ya da CSV ile girilir. İstek `ingest.reference_edit`'e "onay bekliyor"
  (`proposed`) yazılır; başka bir kişi `ingest.decide_reference_edit` ile onaylar (dört göz); satırı uzlaştırıcı
  `source = 'evren'` ile yazar.
- ServiceNow'dan gelen konum onaylı ilk düzenlemede devralınır (kaynağı `evren` olur); Evren satırını ServiceNow alımı
  ezmez (`source` koruması).
- Aynı adla ikinci kayıt açılmaz; onay bekleyen istekteki ad da sayılır.
- Satır silinmez; destek grubu ve maliyet merkezi pasifleşir. Konumun etkinlik alanı yok (ServiceNow'da da yok).
- ServiceNow replikası referans alanını yalnız ServiceNow'da karşılığı olan satırla gönderir (kaynağı ServiceNow ya da
  ServiceNow alım kaydı duran devralınmış satır).
- **Tek ad anahtarı (M1.2, ADR-0099).** Beş referans tablosunda üretilmiş `name_key` sütunu (`meta.name_key`,
  `evren_core.master_key.name_key` ile aynı sonuç): açık harf eşlemesi, yerel ayardan bağımsız; şirkette tür ekleri atılır.
  Ad denetimi, CSV planı, uzlaştırıcı ve üretici çözümü bu anahtarı kullanır. Konumda kanonik Evren satırları arasında
  tekil (dizin).
- **Kanonik eşleme.** Kaynaktaki mükerrer satır `canonical` sütunuyla aynı tablodaki kanonik satıra eşlenir (istek
  `alias`/`unalias`, dört göz, uzlaştırıcı uygular; zincir yok). Kaynak satırı değişmez. CI başvurusu takma ada düşerse
  uzlaştırıcı kanonik kaydı yazar; eşleme değişince ilgili CI'lar yeniden uzlaştırılır (`meta.rule_rollout.value_match`).
- **Şirket modeli (M1.3, ADR-0100).** `core_company.customer` (müşteri) ve `parent` (üst şirket) ServiceNow adlarıyla
  alınır; Evren değiştirmez. Müşteri ayrımı (T1) bunlara dayanır. Grup panelinde üyeler (`sys_user_grmember`), kaynağıyla.
- Kişi (`sys_user`) bu sayfada yok. Kaynağı kurum dizinidir (F1-42): Entra kipinde Evren'de açılmaz; yerel giriş ve
  geliştirme kipinde (test ortamı) Kullanıcılar ve Roller → Kişi ekle ile açılır.

## Seçim listeleri (C1.8b, ADR-0090)

Seçim değerleri `metadata/choices.yaml`'dadır; ServiceNow `sys_choice` deseniyle kod (`value`), etiket, sıra ve bağımlı
değer (`dependent_value`) taşır. Panelden (Veri modeli → Değerler) değişiklik setiyle yönetilir:

- `add_choice`: yeni değer; bağımlı listede üst değer zorunlu; isteğe bağlı sıra (varsayılan 10, 20, 30…).
- `modify_choice`: Türkçe/İngilizce etiket, sıra, kullanımdan kaldırma (`inactive`), eşlenen eski yazımlar (`aliases`).
  Kod ve üst değer değişmez. Yalnız `modify_choice`'tan oluşan set geri alınabilir.
- Kullanımdan kaldırılan değer kayıtta kalır, yeni elle seçimde sunulmaz; kaynak gönderirse yazılır.
- Eşlenen eski yazım uzlaştırıcıda liste değerine çevrilir (büyük/küçük harf ve boşluk duyarsız); kaynağın yazımı
  `normalized_from` olarak saklanır. Yayımlanan eşleme dağıtılınca o yazımı taşıyan CI'lar yeniden uzlaştırılır (göç
  0088, `meta.rule_rollout.value_match`, iz anahtarı `norm:choice.<tablo>.<alan>`).
- Kategori (`category`) ve alt kategori (`subcategory`) Evren uzantısı seçim listesidir; tür ServiceNow'daki gibi
  metindir. Alt kategori kategoriye bağlıdır. Liste dışı değer reddedilmez, saklanır ve "Liste dışı değerler"de sayılır.

## Yüksek hacimli tablolar

| Tablo | Tahmini satır | Strateji |
| --- | --- | --- |
| `cmdb.cmdb_ci` | 3–5 M | Sınıf, ad, seri, IP, durum indeksleri; trigram ad indeksi |
| `cmdb.cmdb_rel_ci` | 10–20 M | `(parent, child, type)` benzersiz, `(child, type)` indeksi |
| `cmdb.cmdb_sam_sw_install` | 8–10 M | 16 parçalı hash bölümleme |
| `ingest.source_record` | 5–10 M | Kaynağa göre liste bölümleme |
| `audit.ci_change` | ~100 M/yıl | Aylık aralık bölümleme; saklama süresi dolan bölüm DBA tarafından ayrılır |

## Hangi şey CI, hangisi ilişkili kayıt?

Ölçeği belirleyen asıl karar budur:

- **Switch portu:** başlangıçta CI değil, ağ cihazına bağlı ilişkili kayıt. Bağlantı haritası NNMi L2 verisinden `Connects to::Connected by` ilişkisiyle kurulur.
- **Yazılım kurulumu:** CI değil (`cmdb_sam_sw_install`).
- **Sunucu ağ adaptörü:** CI (`cmdb_ci_network_adapter`), ServiceNow'daki gibi. Bağımlı CI'dır (`cmdb_ci` alanı bağlı olduğu CI); birincil adresini ve maskesini taşır. CI'ın ağı ve ad/IP çakışma denetimi adaptör adreslerini de sayar (C1.9e, ADR-0091).
- **IP adresi:** CI (`cmdb_ci_ip_address`), ServiceNow'daki gibi.

## Süreç kayıtları: task deseni (E1, ADR-0077)

Evren'in task tarafı ServiceNow'la aynı adlarla başlar. Model `metadata/task_model.yaml`'dadır (kural 6); kod
`evren_core.task_model`'dir.

- **Soyağacı:** `task` (soyut) → `incident`, `problem`, `change_request`, `sc_request`, `sc_req_item`, `sc_task`.
- **Numara:** sınıf öneki + 7 hane (INC0010001, CHG…, PRB…, REQ…, RITM…, SCTASK…). Sayaç önek başınadır
  (`itsm.next_number`).
- **Alanlar:**
  - Taban alanlar `itsm.task` sütunudur: `number`, `short_description`, `description`, `state`, `active`, `impact`,
    `urgency`, `priority`, `assignment_group`, `assigned_to`, `cmdb_ci`, `parent`, `contact_type`, `due_date`,
    `opened_by`, `opened_at`, `closed_by`, `closed_at`, `close_notes`.
  - Sınıf alanları (ör. `caller_id`, `close_code`, `known_error`, `implementation_plan`, `backout_plan`,
    `request_item`) `class_attributes` JSONB'dedir; bu, `cmdb_ci` desenidir.
- **Durum:** sınıfa göre, ServiceNow'un saklanan tam sayılarıyla. Kapalı durumlar işaretlidir (`active` buradan
  türer). Doğrulanamayan değerler `verify: true` taşır ve U10'da kurum örneğinden doğrulanır.
- **Öncelik:** etki × aciliyet tablosundan hesaplanır; elle girilmez.
- **Süreç uygulaması (E1.2, ADR-0078):**
  - form bölümleri (`form`);
  - izinli geçişler (`transitions`; `when` türe göre, `approval` onay akışıyla, `reopen` yeniden açma);
  - duruma girerken zorunlu alanlar (`requires`) ve sistem damgaları (`stamp`, ör. `resolved_at`).

  Hepsi aynı dosyada ve bildirimseldir. Kapalı durumdan yalnız yeniden açma geçişi çıkar.
- **Onay (E1.3, ADR-0079):** onay isteyen durum (`approval: {policy, on_reject}`; değişiklikte Yetkilendirme).
  - Onay satırları `itsm.sysapproval_approver`'dadır (ServiceNow adıyla). Her satır şunları taşır: `sysapproval`,
    `group`, `approver`, `state`, `iteration`, `comments`.
  - Satır silinmez; karara bağlanan satır değişmez.
- **İş süresi (E1.4, ADR-0080):** tanımlar kurum politikasıdır (`metadata/sla.yaml`; panelden, dört göz).
  - Kayda bağlanan süre `itsm.task_sla`'dadır (ServiceNow adıyla). Satır şunları taşır: tanım, `stage` (işliyor,
    duraklatıldı, tamamlandı, iptal), `start_time`, `end_time`, `business_elapsed`, `planned_end_time`,
    `has_breached`.
  - Olayları API kaydın işleminde yazar; uyarı ve ihlal işaretini görev çalışanı koyar; ilerleme okuma anında
    hesaplanır.
  - Satır silinmez; biten satır değişmez; ihlal işareti kalkmaz.
  - Hangi durumun saati durdurduğu (`pause`), süreyi tamamladığı (`stop`) ve iptal ettiği (`cancel`) sürecin
    parçasıdır: durumun `sla` rolü `task_model.yaml`'dadır (E1.4b).
- **Süreç tanımının değişmesi (E1.4b, ADR-0081):** form, geçişler ve durum kuralları (girerken zorunlu alanlar, iş
  süresi etkisi) panelden `set_process` şema işlemiyle değişir.
  - Şema değişiklik setidir: dört göz, değişiklik dosyası, dağıtımla yürürlük, tersi taslak.
  - Durum eklenip kaldırılmaz. Açık bir durumdan hiçbir geçiş kalmazsa doğrulayıcı reddeder.
- **Değişiklik geçmişi (E1.5, ADR-0082):** alan geçmişi `itsm.sys_audit`'tedir (ServiceNow `sys_audit`: `tablename`,
  `documentkey`, `fieldname`, `oldvalue`, `newvalue`, `user`, `reason`, `record_checkpoint`). `task` satırın ait
  olduğu kayıttır.
  - Satırları veritabanı tetikleyicileri yazar: kayıt (açılışta dolu alanlar, güncellemede değişen alanlar; sütunlar ve
    `class_attributes` tek düzlemde), onay satırı (istek ve karar), iş süresi (bağlama, aşama, uyarı, ihlal), etkilenen
    CI (ekleme, çıkarma), günlük (metin değil SHA-256 özeti, `value_digest`).
  - Uygulama rolleri yazamaz; tablo salt eklemedir. Ortak denetim izinin `itsm` akışıdır: saatlik mühür, saklama 36 ay
    çevrimiçi ve 10 yıl arşiv (`metadata/retention.yaml`).
  - Onay durumunun `review` listesi onaylananın içeriğidir; onaydan sonra değişirse ayrıntıda `after_approval`.
- **İlişkili tablolar:**
  - `itsm.task_ci (task, ci_item)`: etkilenen CI'lar;
  - `itsm.sys_journal_field`: `work_notes` ve `comments` günlüğü, yalnız eklenir.
- **Kurallar:**
  - Kayıt silinmez; kapanır.
  - Sınıf, numara ve açılış bilgisi değişmez (tetikleyici).
  - Golden record'a dokunulmaz.
  - ServiceNow'daki task kayıtları taşınmaz, ServiceNow'a yazılmaz (kural 11). Pilot kapsamı E1.7'dedir.

## Şema değişikliği yönetişimi

Kaynak tabloları: `meta.schema_change_set` ve `meta.schema_change`.

1. Taslak: Şema ve Değişiklikler sayfasında hazırlanır; işlemler kaydedilmeden önce tüm metadata kurallarıyla doğrulanır.
2. Onaya gönderme ve etki analizi: etkilenen CI sayısı, değerli CI sayısı (kullanımdan kaldırmada), kaynağın tek başına verdiği öznitelikler (emeklilikte).
3. Onay. Hazırlayan onaylayamaz ve reddedemez; API, veritabanı kısıtı ve tetikleyiciyle zorlanır.
4. Yayın: `metadata/changes/` altına konacak değişiklik dosyası (SHA-256). PR ile repoya girer; yükleyici temel dosyalardan sonra ad sırasıyla uygular (ADR-0015).

İşlemler: sınıf ekle (`u_`), alan ekle (`u_`, JSONB), alan etiketi/hassasiyeti/uzunluğu, alanı kullanımdan kaldır, seçim değeri ekle ve değiştir (etiket, sıra, kullanımdan kaldırma, eşleme; ADR-0090), veri kaynağı ekle (gölge), yaşam döngüsü değiştir.

Alan silme şu sırayla yapılır: `deprecate_field` → arayüzden gizleme → saklama süresi → `drop_field`.
