# ADR-0082: Süreç olaylarının ortak denetim izi — itsm.sys_audit ve değişiklik geçmişi

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (E1.5; plan F4-04)

## Bağlam

E1.1–E1.4b süreç kayıtlarını, onay akışını ve iş süresi hedeflerini kurdu. Süreç kaydında neyin değiştiği şu
yerlerde dağınık duruyordu:

- `sys_updated_by` ve `sys_mod_count` yalnız son değişikliği söylüyordu.
- İş notları insanların ve sistemin cümleleriydi.
- Onay satırları ve iş süreleri ayrı tablolardaydı.
- İş süresi olayları iş notuna yazılmıyordu; E1.4 denetim izini E1.5'e bırakmıştı.

Ortak denetim izinde (ADR-0039) güvenlik olayları, CI değişiklikleri ve görev olayları vardı, süreç kayıtları
yoktu. Kayıt panelinde "kim, ne zaman, hangi alanı neyden neye değiştirdi" sorusunun cevabı da yoktu.

Sorular:

1. Alan geçmişi ayrı bir tabloya mı (ServiceNow `sys_audit`), ortak denetim olayına mı yazılmalı?
2. Kişisel veri (açıklama, yorum, bildiren) ve saklama süresi nasıl ele alınmalı?
3. Geçmiş değiştirilemez ve silinemez olmalı, kapalı kayıtta da okunmalı.
4. Onaydan sonra kritik alan değişince yeniden onay gerekir mi? E1.3 bu soruyu ertelemişti.

## Karar

### 1. Ayrı tablo: `itsm.sys_audit` (ServiceNow adı ve sütunları), ortak denetim izinin dördüncü akışı

Alan başına bir satır yazılır. Sütunlar ServiceNow adlarıyla:

| Sütun | Anlamı |
| --- | --- |
| `tablename` | Değişen satırın tablosu: kaydın sınıfı, `sysapproval_approver`, `task_sla`, `task_ci`, `sys_journal_field` |
| `documentkey` | Değişen satırın `sys_id`'si |
| `fieldname`, `oldvalue`, `newvalue` | Alan, önceki ve sonraki değer (ham değer: seçim değeri, başvurunun `sys_id`'si) |
| `user` | Değiştiren (kaydın `sys_updated_by`'ı; görev çalışanında `evren:is-suresi`) |
| `reason` | create, update, approval, sla, ci, journal |
| `record_checkpoint` | Kaydın o anki sürümü (`sys_mod_count`) |

Evren'e özgü sütunlar:

- `task`: satırın ait olduğu süreç kaydı.
- `value_digest`: not metninin özeti.
- `request_id`: aynı istekteki güvenlik olaylarına bağ.

**Neden ortak olay tablosu değil:**

- **Kişisel veri:** `audit.security_event` olay omurgasıyla SIEM'e akar. Açıklama, kapanış notu ve kişi başvuruları
  oraya gitmemeli. `sys_audit`'in içeriği yalnız süreç kaydını okuyabilenlere görünür. SIEM'e yalnız mühür (özet ve
  zincir) gider; CI değişikliklerinde de durum böyledir.
- **Saklama:** süreç geçmişinin süresi güvenlik olaylarınınkinden farklıdır. Kendi saklama satırı vardır:
  `itsm.sys_audit`, 36 ay çevrimiçi, 10 yıl arşiv (`metadata/retention.yaml`; kurumun saklama ve imha politikasıyla
  kesinleşir, U10). Süresi dolan ay şifreli arşive alınır, mühürlerle doğrulanır, sonra yalnız
  `audit.history_purge` ile kaldırılır (ADR-0058).
- **ServiceNow uyumu:** satırlar `sys_audit` biçimindedir. İleride ServiceNow'dan geçmiş taşınırken ya da dışa
  verilirken bire bir eşlenir.

**Ortak denetim izinin parçasıdır:**

- `audit.trail` görünümünde `itsm` kaynağıdır (olay türü `itsm_<reason>`, nesne `record:<numara>`).
- Denetim İzi sayfasında "Süreç kayıtları" akışı ve kategorisi vardır. Süreç kaydı okuma izni olmayan denetim
  okuyucusu kimin, ne zaman, hangi alanı değiştirdiğini görür; değerler gizlenir.
- Saatlik zincirli mühür ve günlük doğrulama aynı koddur (`SEAL_SQL["itsm"]`).

**Süreç tanımı değişikliği** (`set_process`, ADR-0081) zaten şema setinin denetim olaylarındadır (`schema_*`). Değişiklik
dosyası Git'tedir. İkinci kez yazılmaz.

### 2. Satırları veritabanı yazar (tetikleyici); uygulama rolü yazamaz

Beş tabloda AFTER tetikleyicisi vardır. Tetikleyiciler `SECURITY DEFINER`'dır ve satırı `itsm.audit_row` ile yazar:

| Tablo | Yazılan |
| --- | --- |
| `itsm.task` | Açılışta dolu her alan; güncellemede değişen her alan (sütunlar ve `class_attributes` tek düzlemde; boş ile yok aynı). Sistem alanları yazılmaz. |
| `itsm.sysapproval_approver` | Onay isteği (yeni tur) ve karar |
| `itsm.task_sla` | Bağlama, aşama (duraklatma, sürdürme, tamamlama, iptal), uyarı eşiği, ihlal |
| `itsm.task_ci` | Etkilenen CI ekleme ve çıkarma |
| `itsm.sys_journal_field` | Not eklendi: metin değil SHA-256 özeti ve not kaydının kimliği |

Sonuçlar:

- API, görev çalışanı ve ileride eklenecek başka bir servis geçmişi atlayamaz.
- Uygulama rollerinin `sys_audit`'e INSERT, UPDATE ve DELETE izni yoktur. Yazan işlevi doğrudan da çağıramazlar.
  Sahte geçmiş satırı eklenemez.
- Tablo salt eklemedir (`audit.tg_append_only`). Sahibi için de UPDATE, DELETE ve TRUNCATE reddedilir. Tek istisna
  arşivlenmiş dönemin denetimli kaldırılmasıdır.
- Not metni geçmişte tekrarlanmaz. Mühür özeti kapsar. Günlük sonradan değiştirilirse geçmiş ekranı
  "metin değişmiş" der. Günlüğün kendisi de tetikleyiciyle değiştirilemez (ADR-0077).

### 3. Kayıt yazan uçlar tek veritabanı işlemi

İnceleme sırasında bir hata bulundu ve düzeltildi. API bağlantıları `autocommit` çalışıyor, süreç kaydı yazan uçlar
ise işlem açmıyordu. Etkilenen uçlar:

- kayıt açma;
- güncelleme ve durum geçişi;
- not ekleme;
- onay kararı.

Bu yüzden bir istekteki yazımlar (kayıt, onay turu, notlar, iş süreleri) parça parça işleniyordu:

- Yarıda kalan istek kaydı tutarsız bırakabilirdi.
- Onay kararındaki `FOR UPDATE` kilidi tutulmuyordu; aynı satıra iki karar yarışabilirdi.

Bu dört uç artık tek işlemdir: hepsi yazılır ya da hiçbiri. Tek işlemin bir sonucu daha var: bir istekteki geçmiş
satırları aynı anı taşır ve geçmiş ekranında tek "değişiklik" olarak görünür (ServiceNow'daki history set).

### 4. Kayıt panelinde "Değişiklik geçmişi"

`GET /api/v1/records/{numara}/history` geçmişi okuma anında kurar (`evren_core.task_history`):

- **Değişiklik:** aynı an ve aynı kişinin satırları tek değişikliktir. Başlıklar: "Kayıt açıldı", "Durum: A → B",
  "Onay kararı: onaylandı", "Onay istendi", "İş süresi", "Not eklendi", "Güncellendi".
- **Satır:** alanın Türkçe adı, önce → sonra.
  - Seçim ve durum değerleri adıyla, başvurular (kişi, grup, CI, kayıt) adıyla gösterilir.
  - Görülemeyen CI'ın adı gizli kalır (kayıt ayrıntısıyla aynı ölçüt).
  - Zaman yerel biçimde, çok satırlı metin açılır bölümde (önce ve sonra) gösterilir.
- **Erişim:** kapalı kayıtta da okunur. Süreç kaydı okuma izni gerekir (Süreç uzmanı, Denetçi).

### 5. Onaydan sonra değişen içerik: göster, yeniden onayı ayrı adımda zorunlu kıl

Onaylanan bir değişikliğin penceresi, planı ya da CI kümesi onaydan sonra değişirse uygulanan şey onaylanan değildir.
Gerekçeler:

- ISO/IEC 20000-1:2018 8.5.1.3 değişikliğin onaylı hâliyle uygulanmasını ister.
- Evren'in yetkisiz değişiklik tespiti onaylı pencereye dayanır (ADR-0025). Kayan pencere bu tespiti de yanıltır.

Bu yüzden yeniden onay **gerekir**. Ancak bu adımda zorunlu kılınmadı, ayrı adım olarak önerildi (E1.5b, F4-12).
Hangi alanın, hangi durumda ve hangi eşikte (ör. pencere birkaç dakika kaydı mı, gün mü) yeni tur açacağı kurum
kararıdır. Bu karar Z1.3 değişiklik politikasında, panelden yönetilmelidir. Yeni tur mevcut onay akışıyla açılır.

Bu adımda yapılan:

- **Süreç modelinde onaylananın içeriği:** onay tanımına `review` eklendi (`task_model.yaml`; değişiklik talebinde tür,
  açıklamalar, CI, risk, etki, aciliyet, gerekçe, planlar, planlanan başlangıç ve bitiş). Doğrulayıcı bilinmeyen
  alanı, günlüğü, durumu ve onay alanını reddeder.
- **Kayıt ayrıntısında `after_approval`:** kayıt onaylıysa, son onaydan sonra `review` alanlarında değişenler ve
  eklenen etkilenen CI'lar listelenir. Liste bu geçmişten hesaplanır. Gerçekleşen başlangıç gibi uygulama alanları
  ve atama değişiklikleri sayılmaz.
- **Panelde uyarı:** Onaylar bölümünde "Onaydan sonra değişti: … Onaylayanlar bu hâli görmedi."

### 6. Kapalı kayıt veritabanında da değişmez

ADR-0078 bu kilidi bu adıma bırakmıştı. Kapalı kaydın alanlarını API reddediyordu; veritabanı reddetmiyordu.
`itsm.tg_task_guard` artık kapalı kalan kayıtta her alan değişikliğini reddeder. Yalnız iki şey geçer:

- yeniden açma (`active` → true);
- not eklerken güncellenen `sys_updated_*`.

Bu kural sahibi ve öteki servisler için de geçerlidir. Geçmiş bu değişikliği zaten kaydederdi; kilit kaydın
kendisini de korur.

## İtirazlar ve yapılmayanlar

- **Geçmiş uygulama kodunda yazılmadı.** Her uçta "önce/sonra" hesaplamak bir yolu (görev çalışanı, ileride başka
  servis) atlamaya açıktı. Tetikleyici tek yerdir ve uygulama rolünü yazar olmaktan çıkarır.
- **SIEM'e içerik gönderilmedi.** Mühür gider. Denetçi gerekirse NDJSON dışa aktarmayla süzülmüş olayları alır; bu
  dışa aktarma da denetim olayıdır.
- **Kişisel verinin silinmesi** (KVKK md. 7) bu adımda yok. Süreç kaydı ve geçmişi saklama süresi dolunca arşivlenip
  kaldırılır. Tek bir kişinin verisinin geçmişten ayıklanması, kurumun imha politikası kesinleşince (U10) ayrı ele
  alınır. Mühür zinciri satır bazında silmeye izin vermez; çözüm anonimleştirme ya da arşiv dönemi bazında imhadır.
- **Zorunlu yeniden onay yapılmadı.** Gerekçe ve öneri yukarıda: E1.5b (F4-12).

## Sonuçlar

- Süreç kaydının bütün değişiklikleri kim, ne zaman, hangi alan, önce ve sonra bilgisiyle değiştirilemez biçimde
  tutulur. Kayıt panelinde okunur ve ortak denetim izinde mühürlenir.
- Kayıt yazan uçlar atomiktir.
- **Sınırlar:**
  - Dış zaman damgası ve SIEM ürününe özgü teslim F1-16'dadır.
  - Saklama süreleri başlangıç önerisidir (U10).
  - Geçmiş satırı sayısı kayıt başına sınırsızdır; ekran son 200 değişikliği gösterir ve "daha eski" bölümü vardır.
