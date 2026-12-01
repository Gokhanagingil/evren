# ADR-0067: Kurum politikalarının panelden yönetimi — dondurma takvimi, onay kuralları, risk eşikleri

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.3; plan F3-10, proje sahibinin isteği)

## Bağlam

Z1.1'den sonra (ADR-0065) proje sahibi şunu istedi: değişiklik dondurma takvimi gibi bilgileri elle eklemek ve düzenlemek, risk eşiklerini ve onayları bu sistemde yönetmek.

Var olanlar:

- **Politika değerleri metadata dosyalarındaydı** (`metadata/change_risk.yaml` ve öncelik, maruziyet, güven, yedeklilik, sahiplik onayı, saklama, uyarı dosyaları). Değiştirmek dosya düzenlemesi ve yeniden dağıtım demekti.
- **Değişiklik seti akışı hazırdı:** taslak → onay → yayın; hazırlayan onaylayamaz (API, veritabanı kısıtı, tetikleyici); etki provası, yüksek etkide gerekçe; yayımlanmış setin tersiyle geri alma (ADR-0015, ADR-0047).
- **Yayın yalnız dosya üretiyordu:** dosya PR ile `metadata/changes/` altına eklenir, servisler yeniden başlayınca uygular. Sınıf, alan ve kural için bu doğrudur (sürüm kontrolü, inceleme).

Eksik olan:

1. **Politika için değişiklik seti işlemi yoktu.** ADR-0065 "değişiklik setiyle yayınlanır" diyordu, ama işlem tanımlı değildi.
2. **Dağıtım beklemek takvim için uygun değildi.** Dondurma dönemi operasyonel bir karardır. PR ve yeniden başlatma beklemesi "sistemde yönetmek" isteğini karşılamaz.
3. **Onay kuralı yoktu.** Risk düzeyi hesaplanıyordu, ama "bu riskte kim onaylar" sorusunun cevabı ve ServiceNow'daki onayla karşılaştırması yoktu.

## Karar

### 1. `set_policy` işlemi (`evren_core.policy_edit`)

Değişiklik setine tek bir yeni işlem eklendi: politika belgesinin bir bölümünün yeni değeri (`value`) ya da kaldırılması (`remove: true`, varsayılana dönüş).

- Örnek bölümler: dondurma takvimi, onay kuralları, yakın geçmiş eşiği.
- Değer politikanın kendi doğrulayıcısından geçer. Doğrulayıcılar panelden gelen girdiye göre sağlamlaştırıldı: tür denetimi, istisna yerine Türkçe ileti.
- İşlemin tersi bölümün önceki değeridir. Böylece geri alma (ADR-0047) politikalar için de çalışır.
- Panelden düzenlenebilen politikalar `POLICIES` kataloğundadır. İlk sürümde yalnız değişiklik politikası var.

### 2. Yayından hemen sonra yürürlük (`policy_state`)

Politika değişikliği yayınlanınca hemen geçerlidir. API, dağıtılmış metadata'nın üzerine yayınlanmış ama henüz dağıtılmamış politika setlerini yayın sırasıyla uygular.

- Dosya yine üretilir ve PR ile eklenir; bu kalıcı kayıttır. Dağıtılınca set katmandan düşer, aynı içerik dosyadan gelir.
- Sonuç, bekleyen set kimlikleriyle önbelleklenir. Her istekte tek bir küçük sorgu çalışır.
- Bu yalnız politika işlemleri içindir. Sınıf, alan ve kural değişiklikleri yine dağıtımla etkili olur (ADR-0015). Bunu korumak için politika işlemi başka işlemle aynı sete konamaz.

### 3. Ayrı yetki: Politika yöneticisi

- Yeni izinler: `policy/policy_draft` (hazırlama) ve `policy/policy_approve` (onay ve yayın).
- Yeni rol: **Politika yöneticisi** (`evren_policy_manager`, Entra `Evren.PolicyManager`). Konfigürasyon yöneticisi de bu izinleri taşır.
- Şema izinleri politika setini, politika izinleri şema setini açmaz. Değişiklik yöneticisi sınıf veya alan değiştiremez; şema tasarımcısı dondurma takvimine dokunamaz.
- Aynı kişi hazırlayıp onaylayamaz (göç 0011 kısıtı, API).

### 4. Onay kuralları ve ServiceNow karşılaştırması (`evren_core.change_risk`)

Değişiklik politikasına `approval` bölümü eklendi:

- her risk düzeyi için onay gerekli mi;
- kim onaylar (ServiceNow destek grupları, en çok beş);
- hangi türler önceden onaylıdır (varsayılan: standart değişiklik).

Evren onay vermez ve ServiceNow'a yazmaz (kural 11). Değişikliğin ServiceNow'daki onay durumu (`change_request.approval`) bu kuralla karşılaştırılır:

| Durum | Anlamı |
| --- | --- |
| Onay gerekmiyor | Bu risk düzeyinde onay gerekmiyor. |
| Önceden onaylı | Değişiklik önceden onaylı bir türde (ör. standart). |
| Onaylı | Gereken onay ServiceNow'da verilmiş. |
| Onay bekleniyor | Değişiklik henüz planlanmamış; onay bekleniyor. |
| Reddedildi | ServiceNow'da reddedilmiş, değişiklik henüz başlamamış. |
| **Onay eksik** | Onay gerekirken ServiceNow'da onay yok, ama değişiklik planlanmış, uygulanıyor ya da kapanmış. ServiceNow'un kendi risk değerlendirmesi düşük kalmış olabilir. |

Değişiklikler sekmesinde "Onay eksik" kartı ve işareti, ayrıntıda "Onay" bölümü vardır. Taslak risk sorgusu (`/change-risk`) da bu riskte onay gerekip gerekmediğini ve kimin onaylayacağını söyler.

### 5. Etki provası

Politika değişikliği yaklaşan ve süren değişikliklerde eski ve yeni politikayla çalıştırılır. Prova şunları söyler:

- kaç değişikliğin risk düzeyi değişir, hangi yönde;
- kaç değişiklikte onay eksik kalır;
- örnek numaralar; bunlar yalnız hazırlayanın görebildiği değişikliklerden seçilir.

En az 10 değişikliğin düzeyi değişirse ya da en az 5 yeni "onay eksik" çıkarsa etki yüksek sayılır; onaylayan gerekçe yazar.

### 6. Ekran

- **Yönetim → Politikalar:** dondurma takvimi (ekle, düzenle, kaldır), onay kuralları (düzey başına onay ve grup seçimi), risk eşikleri, bekleyen değişiklikler. Her pencere "Etkiyi gör" sonrası taslak açar.
- Yönetim panelinde "Kurum politikaları" görevleri. Politika onaycısının "bekleyen işler" listesinde onay ve yayın bekleyen politika setleri görünür.

## Değerlendirilen ve reddedilen seçenekler

- **Politikayı veritabanında tutmak (dosya yerine):** Sürüm kontrolündeki doğruluk kaynağı ve inceleme kaybolurdu (ADR-0015). Seçilen yol ikisini birleştirir: yayın hemen geçerli olur, dosya kalıcı kayıttır.
- **Dağıtımı beklemek (kural değişikliği gibi):** Takvim gibi operasyonel bir değer için yavaş ve ağır. Reddedildi.
- **Kimin onayladığını şimdi denetlemek:** ServiceNow'un onaylayan tabloları (`sysapproval_approver`, `sysapproval_group`) için herkese açık belgelerden yalnız kısmi doğrulama yapılabildi. Grup onayının değişikliğe bağlanan alanı ve durum alanı doğrulanamadı. Doğrulanmamış alan adıyla bağlayıcı yazılmadı. Kural "kim onaylar" bilgisini taşır ve gösterir; denetim, alan adları kurum örneğinden doğrulanınca (U10) eklenir.
- **Değişikliğin kendisini Evren'de onaylamak:** Change süreci geçişi ESM omurgasındadır (F4-03 pilot, F4-08 etkileşimli onay). Bu adım yalnız kuralı ve karşılaştırmayı getirir.
- **Bütün politika dosyalarını aynı adımda panele açmak:** Öteki politikaları okuyan servisler var (görev çalışanı: maruziyet, uyarı; uzlaştırıcı: sahiplik onayı; saklama veritabanı tohumu). "Yayından hemen sonra yürürlük" onlarda da sağlanmadan panele açmak, yayınlanıp etkisiz kalan değer demekti. Bunlar Z1.3b'de, tüketicileriyle birlikte açılacak.

## Sonuçlar

- Değişiklik yöneticisi dondurma takvimini ve onay kurallarını panelden, dört gözle ve etkisini görerek yönetir; yayınlanan değer hemen geçerlidir.
- ServiceNow'da riski düşük değerlendirilip onaysız planlanan değişiklik Evren'de "Onay eksik" olarak görünür.
- Politika değişikliği de denetim izinde değişiklik seti olaylarıyla görünür (`schema_draft`, `schema_submit`, `schema_approve`, `schema_publish`).

## Sınırlar

- Kimin onayladığı denetlenmez (onaylayan bilgisi alınmıyor; U10).
- Yalnız değişiklik politikası panelden düzenlenir; öteki politika dosyaları Z1.3b'de.
- Yürürlük katmanı API'dedir. Bu politikayı okuyan başka servis yok. Öteki politikalar açılırken görev çalışanı ve uzlaştırıcı da aynı katmanı kullanmalıdır.
- Onaylayan grup kaydı ServiceNow'dan silinirse kural "bilinmeyen grup" gösterir; politika doğrulayıcısı grubun varlığını denetlemez (referans verisi veritabanında).
- Testler sentetik verilerle yapıldı; ServiceNow değişiklik süreciyle kabul U10'dadır.
