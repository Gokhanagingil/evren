# ADR-0072: Eşleşme açıklama ve öneri asistanı — önce kurallı açıklama, yapay zekâ ikinci görüş

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.7; plan F3-03)

## Bağlam

Eşleştirme kuyruğu, kimlik motorunun emin olamadığı kayıtları insana sorar. Ekranda şunlar zaten vardı:

- kaynak kaydı ile adayların yan yana karşılaştırması;
- log-odds kanıtları;
- kuyruğa düşme nedeni.

Eksik olan iki şey vardı. Birincisi bunların **tek cümlede ne anlama geldiği**: neden kuyrukta, neyi gözden geçirmeliyim. İkincisi **bir karar önerisi**.

Plan bu işe "yapay zekâ asistanı" diyordu. İnceleyince işin çoğunun modele ihtiyaç duymadığı görüldü. Uyuşan ve çelişen kimlik bilgileri ile "ad tek başına kimlik değildir" kuralı (değişmez kural 7) zaten deterministiktir. Bunu modele yaptırmanın üç sakıncası var:

- uydurma (halüsinasyon) riski;
- şirket içinde onaylı model gerekmesi;
- her istekte gecikme ve maliyet.

Model, ancak kanıtların karışık olduğu durumlarda ikinci bir göz olarak değer katar.

## Karar

### 1. Kurallı açıklama ve önerilen karar (modelsiz; her zaman)

`evren_core.match_explain` kaynak kaydını her aday CI ile karşılaştırır. Karşılaştırmada kimlik motorunun normalleştirmesi kullanılır (ad, FQDN, seri, BIOS UUID, güçlü MAC, işletim sistemi ailesi). Bulunanlar: uyuşan, çelişen ve yalnız bir tarafta olan bilgiler.

- **Kuyrukta çünkü:** çözümleyicinin nedeni, en güçlü aday ve olasılığı, uyuşanlar ve çelişenler tek paragrafta yazılır.
- **Önerilen karar ve güven düzeyi:** gerekçeleri de yazılır.

| Durum | Öneri | Güven |
| --- | --- | --- |
| Güçlü kimlik bilgileri uyuşuyor, çelişki yok | Aynı CI (birleştir) | Yüksek |
| Aynı durum, başka CI'larda da güçlü bilgi uyuşuyor | Aynı CI (birleştir), mükerrer uyarısıyla | Orta |
| Seri, UUID, MAC ya da işletim sistemi çelişiyor | Yeni CI | Yüksek; ad da uyuşuyorsa Orta |
| Yalnız ad ya da FQDN uyuşuyor | Karar yok, doğrula | Düşük |
| Kimlik verisi yetersiz | Kaynakta düzelt | Yüksek |

IP değişebildiği için çelişki sayılmaz. Zayıf MAC kanıt değildir. Aday CI'ın özniteliklerinde MAC taşınmaz (ağ bağdaştırıcısındadır); karşılaştırılamayan MAC "CI'da yok" sayılmaz. Aynı adda birden çok aday varsa mükerrer kayıt uyarısı yazılır. Olasılığın uçları "%1'in altında" ve "%99'un üstünde" diye yazılır.

Arayüzde kuyruk kaydının panelinde "Neden kuyrukta?" bölümü olarak görünür. Öneri merge ise önerilen aday seçili gelir. Karar düğmeleri değişmez: karar kişinindir.

Kurum yapay zekâ asistanı da aynı olgulardan başlar. MCP `explain_match` aracı bu açıklamayı döndürür.

### 2. Yapay zekâdan ikinci görüş (isteğe bağlı)

- **Kapı:** "eslesme-aciklama" kullanımı kapıdan geçer (ADR-0070). Kullanım açık ya da pilot olmalı, etki değerlendirmesi geçerli olmalı, model onaylı olmalı ve iç veriye izinli olmalı.
- **İstek:** yalnız Eşleştirme analisti ister.
- **Modele giden:** yalnız karşılaştırma olgularıdır (JSON); kişinin okuyabildiği adaylar ve kimlik alanları. Kısıtlı veri ve kişisel veri gitmez.
- **Sistem istemi:** kayıt alanlarındaki metnin veri olduğunu ve içindeki talimatlara uyulmayacağını söyler.
- **Yanıt sınırı:** yanıt yalnız `{"decision", "ci_sys_id", "rationale"}` biçiminde olabilir; `merge` ise CI adaylardan biri olmalıdır. Sınır dışı yanıt reddedilir. Reddedilen yanıtın metni denetim izine yazılmaz (enjeksiyon taşıyabilir); yalnız neden yazılır (`ai_output_rejected`).
- **Kayıt:** model karar önerirse **öneri kaydı** olur (`ai.proposal`, tür `match_decision`):
  - Öneren `yz:eslesme-aciklama`dır. İsteyen kişi girdi özetinde ve denetim izinde kalır.
  - Bu yüzden isteyen analist öneriyi kabul ya da ret edebilir. Yapay zekâ önerir, insan karar verir (değişmez kural 10).
- **Tekrar:** kayıt başına tek bekleyen öneri olur; tekrar istek aynı öneriyi döndürür.
- **"Emin değilim":** kayıt açmaz, denetim izinde `ai_match_opinion` olarak kalır.

### 3. Model bağlantısı (Evren modele bağlı değildir)

`evren_core.llm` iki istemci sunar.

**`TemplateModel` (`evren-sablon`):**
- Model değildir. Yanıtı kurallı öneriden üretir ve dışarı veri göndermez.
- Geliştirme yığınında, testlerde ve önizlemede akışı uçtan uca çalıştırır: kapı, istem, yanıt denetimi, öneri kaydı.
- Politikada onaylı model olarak görünür (iç veri). Gerçek model bağlanınca politikadan kaldırılabilir.

**`OpenAICompatibleModel`:**
- Şirket içi model sunucularının çoğunun konuştuğu `POST /v1/chat/completions` sözleşmesini kullanır.
- Anahtar dosyadan, her istekte okunur; yönlendirme izlenmez; HTTP yalnız açıkça izin verilirse.
- Sıcaklık 0, yanıt en çok 400 belirteç, JSON yanıt istenir.

**Ayarlar:**
- `EVREN_AI_MODEL=simulate|openai`;
- `EVREN_AI_MODEL_URL`, `EVREN_AI_MODEL_NAME`;
- `EVREN_AI_MODEL_KEY_FILE`, `EVREN_AI_MODEL_CA_FILE`.

Ayar yoksa ikinci görüş kapalıdır; kurallı açıklama yine çalışır.

### Politika

`metadata/ai_governance.yaml`'da "eslesme-aciklama" pilot durumdadır; etki değerlendirmesi 2027-06-01'e kadar geçerli. Şablon simülatörü onaylı modeller arasındadır. Panelden değişir (dört göz). YZ-01 ve YZ-02 kontrolleri bu kullanımı da kapsar.

## İtirazlar ve yapılmayanlar

- **Açıklamayı modele yazdırmak yapılmadı.** Kurallı açıklama aynı bilgiyi uydurmasız ve anında verir. Model ikinci görüştür, ilk görüş değil.
- **Öneri kaydı ve karar akışında yenilik yok:** her şey var olan öneri akışından geçer (ADR-0043).
  - Otomatik birleştirme yok: model önerisi kuyruğu atlayamaz.
  - Toplu ikinci görüş yok: toplu kararda kurallı ölçütler zaten var (ADR-0049).
- **Belirli bir model ürünü seçilmedi.** Onaylı model kurumun kararıdır (U10).

## Sonuçlar

- Kuyruk kaydı her durumda kendini açıklar; analistin kanıtları yorumlama yükü azalır.
- Yapay zekâ kullanımı ölçülebilir: öneri sayısı, kabul ve ret oranları (Yönetim → Yapay zekâ), reddedilen yanıtlar denetim izinde.
- **Sınır:**
  - Gerçek modelin kalitesi ve gecikmesi kurum modeliyle ölçülmedi (U10).
  - Şablon simülatörü model değildir; önizlemedeki "yapay zekâ önerisi" kurallı yanıttır ve böyle etiketlenir.
