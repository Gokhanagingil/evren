# ADR-0081: Süreç uygulaması 4 — süreç tanımının panelden değişiklik setiyle düzenlenmesi

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (E1.4b; plan F4-06)

## Bağlam

E1.2–E1.4 süreç kayıtlarının davranışını metadata'ya koydu (`metadata/task_model.yaml`):

- form bölümleri;
- izinli durum geçişleri;
- duruma girerken zorunlu alanlar;
- onay isteyen durum;
- iş süresi hedefleri (ADR-0078, ADR-0079, ADR-0080).

Bunları değiştirmek için dosyayı Git'te düzenlemek gerekiyordu. E1.4, süreç tanımının panelden düzenlenmesini bu adıma
ayırdı. Gerekçe: form ve geçiş değişikliği açık kayıtları etkiler; etki provası, doğrulama ve geri alma ister.

İlk soru şuydu: süreç tanımı kurum politikası mı (Z1.3'ün `set_policy` deseni), şema değişiklik seti işlemi mi?

## Karar

### 1. Süreç tanımı şema metadata'sıdır: yeni `set_process` işlemi, şema değişiklik seti

Kural 6 gereği süreç tanımı şemanın parçasıdır. Kayıtların hangi durumda durabileceğini ve sunucunun neyi kabul
edeceğini belirler. Bu yüzden kurum politikası gibi yayından hemen yürürlüğe girmez; kural değişikliği (K1.2) gibi
işler:

- **Kim:** Şema tasarımcısı hazırlar, Şema onaylayıcısı onaylar. Hazırlayan onaylayamaz (veritabanı kısıtı).
- **Prova:** açık kayıtlara etki provası yapılır.
- **Yayın:** `metadata/changes/` altında değişiklik dosyası olur ve PR ile Git'e girer.
- **Yürürlük:** dağıtımla. Her kaydın bir sonraki güncellemesinde uygulanır.
- **Geri alma:** tersi taslaktır (K1.4).

İşlem bir kayıt türünün bir bölümünü değiştirir (`element`):

| Bölüm | Değer | Değişen |
| --- | --- | --- |
| `states` (durum kuralları) | `[{value, requires, sla}]` | Duruma girerken zorunlu alanlar ve durumun iş süresine etkisi |
| `transitions` (durum geçişleri) | `[{from, to, when?, approval?, reopen?}]` | İzinli geçişler |
| `form` | `[{title, fields}]` | Bölümler ve alan sırası |

- `remove: true` sınıfa özgü tanımı kaldırır; tür üst sınıfın tanımına döner.
- Bölüm kalıtılıyorsa (ör. talep kalemi durumları görev kaydından gelir), yeni değer o türe özgü kopya olarak yazılır.
- **Durum eklenip kaldırılmaz.** Durum değeri ServiceNow seçimidir ve kayıtlar o değerde durur. Durumun adı, kapalılığı,
  damgası ve onay tanımı da bu işlemle değişmez.

### 2. İş süresinin durum kuralı süreç modeline taşındı

E1.4'te hangi durumun saati durdurduğu, süreyi tamamladığı ve iptal ettiği `metadata/sla.yaml`'daki `tables`
bölümündeydi. Bu bilgi sürecin parçasıdır, iki yerde yönetilmemeli. Artık durumun `sla` rolüdür:

```yaml
- {value: 6, label: Resolved, ..., sla: pause}
- {value: 7, label: Closed, ..., sla: stop}
```

- Süre tanımları (hangi tür ve öncelikte ne kadar, hangi takvimle) kurum politikası olarak kalır (ADR-0080).
- `sla.yaml`'da `tables` artık reddedilir; ileti nereye taşındığını söyler.
- Çözüm süresi tanımı olan türde tamamlayan durum kalmazsa politika doğrulayıcısı reddeder.

### 3. Tehlikeli değişiklik reddedilir

Süreç modelinin doğrulayıcısı her işlemden sonra bütün modeli yeniden doğrular. Şunlar reddedilir:

- **Mahsur durum:** açık bir durumdan hiçbir geçiş kalmaması (yeni kural). O durumdaki kayıtlar bir daha
  ilerleyemezdi.
- **Onay akışını bozmak:**
  - onay isteyen durumdan onaylı geçişin kaldırılması;
  - ret dönüşünün kaldırılması;
  - kapalı durumda onay istenmesi.
- **Kapalı durumdan yeniden açma dışında geçiş**, tanımsız duruma geçiş, koşulda izinsiz değer.
- **Formdan alan çıkarmak:**
  - zorunlu alanın ya da bir durumun istediği alanın formdan çıkması (ekrandan doldurulamazdı);
  - aynı alanın iki kez yer alması;
  - günlük alanının forma konması.
- **Zorunlu alan seçimi:** salt okunur, günlük ya da bilinmeyen alanın zorunlu yapılması.
- **İş süresi:** ilk durumun süreyi tamamlaması ya da iptal etmesi.
- **İçerik:** biçimi bozuk ya da bilinmeyen anahtar taşıyan içerik (betik ya da koşul ifadesi sokulamaz).

### 4. Açık kayıtlara etki provası

Prova `POST /api/v1/schema/process-preview` ile ve setin "onaya gönder" adımında yapılır. Hiçbir şey yazmaz. Her
değişikliği bir cümleyle söyler; etkilenen açık kayıtları sayar ve örnek numara verir:

| Değişiklik | Açık kayıtlara etkisi |
| --- | --- |
| Kalkan geçiş | Bu durumdaki kayıtlar artık şu duruma geçemez |
| Yeni zorunlu alan | Bu durumda alanı boş kayıtlar bir sonraki güncellemede doldurmak zorunda |
| İş süresi etkisi değişen durum | Bu durumda süresi işleyen kayıtlarda bir sonraki güncellemede uygulanır |
| Formdan çıkan alan | Değeri olan kayıtlar (değer kalır, ekranda görünmez) |
| Artık girilemeyen durum | Yeni kayıt bu duruma giremez; oradaki kayıtlar çıkabilir |

- Etkilenen açık kayıt 25 ya da daha fazlaysa prova "yüksek etki" der; onaylayan gerekçe yazar.
- Kayıtlar silinmez ve durumları değişmez. Hiçbir kayıt kendiliğinden başka duruma taşınmaz.

### 5. Ekran: Yönetim → Süreç tanımı

Kayıt türü sekmeleri, açık kayıt sayılarıyla birlikte gelir. Üç bölüm vardır:

- **Durumlar ve kurallar:** her durumda açık kayıt sayısı, girerken zorunlu alanlar, iş süresi etkisi. Durumlar ilk
  durum, kapalı, onay ister ve girilemez diye işaretlenir.
  - **Düzenle:** zorunlu alan onay kutuları (yalnız formdaki yazılabilir alanlar) ve iş süresi etkisi.
- **Durum geçişleri:** her durumdan elle geçilebilenler ile özel geçişler (onaylar tamamlanınca, türe göre, yeniden
  açma).
  - **Düzenle:** elle geçilebilen durumların onay kutuları. Özel geçişler bu pencereden değişmez.
- **Form:** bölümler ve alanlar (* zorunlu, † bir durumun istediği).
  - **Düzenle:** başlık, alan sırası (yukarı/aşağı), çıkar, alan ekle.
  - **Bölüm ekle**, **Kaldır**.

Ekranda şunlar da görünür:

- Kalıtılan bölüm söylenir: "değiştirirseniz bu türe özgü kopya olur".
- Bekleyen setler (taslak, onayda, onaylı) ve yayınlanıp dağıtım bekleyen setler listelenir. Birbirini geri alan
  çiftler bu listeye girmez.

Akış K1.2 ile aynıdır: değiştir → "Etkiyi gör" → "Taslak oluştur" → Şema'da onaya gönder. Süreç kayıtlarını okuyan
(Süreç uzmanı, Denetçi) ve şema rolleri sayfayı görür. Düzenleme düğmeleri yalnız Şema tasarımcısında görünür.

## İtirazlar ve yapılmayanlar

- **Kurum politikası (yayından hemen yürürlük) seçilmedi.** Geçiş ve zorunlu alan değişikliği sunucunun kabul
  davranışını değiştirir. Bunun Git'te incelenmesi ve dağıtımla, CI'da doğrulanarak gelmesi gerekir; ServiceNow'da da
  update set ile taşınır. Süre ve eşik gibi kurum kararları ise politikadır (ADR-0067, ADR-0080).
- **Form tasarımcısı (sürükle bırak, alan genişliği, koşullu görünürlük) yapılmadı.** Çevre iştir. Bölüm, sıra ve alan
  seçimi yeterlidir.
- **Durum ekleme ve kaldırma yapılmadı.** Kayıtları mahsur bırakma riski taşır ve ServiceNow seçim değerini değiştirir.
  Gerekirse ayrı bir şema işlemi olarak, durumdaki kayıtların taşınma planıyla gelir.
- **Yeni kayıt türünün (ör. İK vakası) panelden eklenmesi bu adımda yok.** Bugün `task_model.yaml`'a sınıf ekleyerek,
  kod yazmadan yapılır (Git'te değişiklik). Panelden eklenmesi, birimlerin süreç kataloğuyla birlikte E1.6'ya (F4-05)
  aktarıldı.
- **Onay politikası ve damga alanları panelden değişmez.** Onay kuralları Z1.3'tedir; damgalar sistem alanıdır.

## Sonuçlar

- Süreç sahibi geçişleri, zorunlu alanları, iş süresinin durum kuralını ve formu panelden değiştirir. Sonucu önceden
  görür (hangi açık kayıt etkilenir). Değişiklik dört gözle onaylanır, Git'te iz bırakır ve geri alınabilir.
- İş süresinin durum kuralı tek yerde, süreç tanımındadır.
- **Sınırlar:**
  - Yürürlük dağıtımladır: yayınlanan değişiklik dosyası PR ile eklenip dağıtılana kadar çalışan süreç değişmez.
    Sayfa bunu "dağıtım bekliyor" diye söyler.
  - Geçiş koşulu (`when`) ve onaylı geçiş panelden düzenlenmez; dosyada kalır.
  - Prova yalnız açık kayıtları sayar; kapalı kayıtların yeniden açılması sonraki güncellemede yeni kurala uyar.
