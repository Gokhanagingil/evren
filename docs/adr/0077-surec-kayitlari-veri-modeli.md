# ADR-0077: Süreç kayıtlarının veri modeli — ServiceNow task deseni, metadata'dan; E1 adım planı

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (E1.1; plan F4-02)

## Bağlam

E1 (ESM omurgası) Evren'in task tarafına geçişinin ilk izleğidir. Yön "önce CMDB, sonra task tarafı" idi. CMDB izlekleri
(U, K, P, S, A, Z) tamamlandı; canlı kabul U10'da.

Task tarafının temeli, ServiceNow'dan kademeli çıkışın gereği olan veri modelidir. ServiceNow'da bütün süreç kayıtları
`task` tablosundan türer (incident, problem, change_request, sc_request, sc_req_item, sc_task …). Ortak alanlar şunlardır:
`number`, `short_description`, `state`, `priority`, `impact`, `urgency`, `assignment_group`, `assigned_to`, `cmdb_ci`,
`work_notes`, `comments`. Günlük alanları ayrı `sys_journal_field` tablosunda, etkilenen CI'lar `task_ci`'dadır.

İnceleme üç şey gösterdi:

1. **Büyük resimde ESM tarafını gösteren bir kutu yoktu.** Çizim CMDB merkezliydi. E1 ile ESM kutusu eklendi (önce düşük
   yüzdeyle, dürüst biçimde).
2. **Plan sırası:** F4-03 (Incident/Change pilot kapsamı ve lisans çıkış planı) planın sonundaydı. Ama veri modelinin ve
   pilota özgü işlerin (olay → CI, alarm korelasyonu) kapsamını o belirler. Bu yüzden öne alındı (aşağıda).
3. **Evren'in kendi yönetişim görevleri** (`gov.task`, ADR-0035) zaten var ve görev kanalını ServiceNow'dan devralabiliyor
   (ADR-0060). Bunlar bu adımda task soyağacına taşınmadı (aşağıda "yapılmayanlar").

## Karar

### 1. Model metadata'da (`metadata/task_model.yaml`; kural 6)

- **Soyağacı:**
  - `task` (soyut taban) ve altındaki `incident`, `problem`, `change_request`, `sc_request`, `sc_req_item`, `sc_task`;
  - her sınıfın numara öneki vardır: INC, PRB, CHG, REQ, RITM, SCTASK;
  - numara önek + 7 hanedir (ör. INC0010001); sayaç önek başınadır.
- **Alanlar:** ServiceNow adlarıyla. Taban alanlar `itsm.task` sütunudur; sınıf alanları `class_attributes` JSONB'dedir
  (CMDB'nin `cmdb_ci` deseni). Alanların özellikleri: tip, uzunluk, seçim, başvuru hedefi, zorunlu, salt okunur, çok
  satırlı, günlük. Kalıtım çözülür; seçim listeleri de zincirde kalıtılır (ServiceNow'daki `sys_choice` gibi).
- **Durumlar:** sınıfa göre, ServiceNow'un saklanan tam sayı değerleriyle; kapalı (`inactive`) durumlar işaretlidir.
  - Change: -5 New … 4 Canceled. Değerler ServiceNow belgesinden doğrulandı.
  - Incident: belge 6 Resolved, 7 Closed ve "8 ve üstü etkin değil" diyor; Canceled 8. 1–3 yalnız topluluk kaynaklarında
    bulundu.
  - Doğrulanamayanlar `verify: true` işaretlidir ve kurum örneğinden doğrulanmalıdır (U10).
- **Öncelik:** etki × aciliyet tablosu (ServiceNow'un varsayılanı). Elle girilmez.
- **Doğrulayıcı:** tek kök, öneklerin tekliği, başvuru hedefleri (yalnız Evren'de karşılığı olan tablolar), sütun yalnız
  tabanda, sınıf başına en az bir açık ve bir kapalı durum, seçim listesi var, öncelik tablosu tam.

### 2. Saklama (göç 0073, `itsm` şeması)

- `itsm.task`: kayıt silinmez (kapanır). Sınıf, numara ve açılış bilgisi değişmez (tetikleyici). Kapalı kaydın kapanış
  anı zorunludur. `sys_mod_count` her güncellemede artar.
- `itsm.task_ci` (task, ci_item) ve `itsm.sys_journal_field` (yalnız eklenir; tetikleyici sahibi de durdurur).
- `itsm.next_number(önek)`: güvenli tanımlı işlev; sayaç tablosuna yalnız bu işlev yazar.
- Yazan yalnız API'dir (`evren_app_api`). Uzlaştırıcı ve salt okuyucu süreç kayıtlarına erişemez (yetki testi).
  Golden record'a dokunulmaz (kural 1).

### 3. Yetki

Yeni rol: **Süreç uzmanı** (`evren_itsm_agent`, Entra `Evren.ItsmAgent`). Kayıt açar, okur, iş notu ve yorum ekler.
Denetçi okur.

CMDB okuyucusu süreç kayıtlarını **görmez**: olay kayıtları kişisel bilgi taşıyabilir. Kayıttaki CI'ı göremeyen kişiye
CI'ın adı yazılmaz.

### 4. API ve ekran

- **API:**
  - `GET /api/v1/records` (tür, açık/hepsi, arama; tür başına açık sayı);
  - `GET /api/v1/records/{numara}` (alanlar seçim ve başvuru adlarıyla, günlük, etkilenen CI'lar, alt kayıtlar);
  - `POST /api/v1/records` (alanlar modelden; bilinmeyen, salt okunur ve günlük alanı reddedilir; başvurular var olmalı
    ve kayıt başvurusu doğru türde olmalı; CI'da okuma yetkisi);
  - `POST …/journal`.
- **Ekran:** İşlerim → **Kayıtlar**. Türe göre sekme, arama, ayrıntı paneli, iş notu ve yorum ekleme.

### 5. E1 adım planı (13 adım)

| Adım | İş | Plan |
| --- | --- | --- |
| E1.1 | Task veri modeli (bu karar) | F4-02 |
| E1.2 | Süreç uygulaması 1: kayıt türü ve form metadata'dan; kayıt açma formu, güncelleme, durum geçişleri | F4-06 |
| E1.3 | Süreç uygulaması 2: onay akışı (ServiceNow `sysapproval_approver` deseni, dört göz) | F4-06 |
| E1.4 | Süreç uygulaması 3: iş süresi hedefi (SLA; takvim, duraklatma) | F4-06 |
| E1.5 | Süreç olaylarının ortak denetim izi (mühür, SIEM) | F4-04 |
| E1.6 | ESM süreç kataloğu ve ISO/IEC 20000-1 eşlemesi | F4-05 |
| E1.7 | Incident/Change pilot kapsamı ve lisans çıkış planı (**öne alındı**) | F4-03 |
| E1.8 | Olay → CI bağlama (kimlik motoruyla) | F4-01 |
| E1.9 | Topolojiye dayalı alarm korelasyonu ve hizmet sağlığı | F4-07 |
| E1.10 | Teams ve e-postadan etkileşimli onay | F4-08 |
| E1.11 | Kapalı döngü self servis | F4-09 |
| E1.12 | Otomasyon kataloğu ve talep karşılama | F4-11 |
| E1.13 | Deneyim göstergeleri (XLA) | F4-10 |

## İtirazlar ve yapılmayanlar

- **ServiceNow'daki task kayıtları taşınmadı ve ServiceNow'a yazılmadı.** Geçiş döneminde ServiceNow task tarafının sahibi
  olmaya devam eder (kural 11). Evren'in değişiklik zekâsı ServiceNow kayıtlarını referans olarak okur
  (`ref.sn_change_request`); bu ayrı kalır. Evren'deki kayıtlar pilot kapsamı netleşince (E1.7) kullanılır.
- **`gov.task` task soyağacına taşınmadı.** Yönetişim görevleri çalışıyor ve ServiceNow kanalıyla eşleşiyor. Taşıma, durum
  ve kanal modelini değiştirir; pilot kapsamından sonra ayrı karar konusudur.
- **Güncelleme, durum geçişi, form ve onay bu adımda yok** (E1.2, E1.3). Bu adımda kayıt açılır ve not eklenir.
- **Table API'de task tabloları yok.** Gerçek bir tüketici çıkınca, okumayla birlikte eklenecek.
- **Kayıt açma ve not ekleme için süreç denetim izi** E1.5'te (ortak denetim izi). Şimdilik kim, ne zaman bilgisi
  kayıttadır (`opened_by`, `sys_created_by`, günlükte yazan).

## Sonuçlar

- Evren'in task tarafı ServiceNow'la aynı adlarla başlar. Geçişte alan eşlemesi gerekmez; ServiceNow'dan veri aktarımı ve
  replika deseni (ileride) doğrudandır.
- Yeni bir süreç (İK, idari işler) aynı tabanla, metadata'dan eklenir (E1.2–E1.4).
- **Sınır:** `verify: true` işaretli durum ve seçim değerleri kurum örneğinden doğrulanmalı (U10). Pilot kapsamı (E1.7)
  modeli daraltabilir ya da genişletebilir.
