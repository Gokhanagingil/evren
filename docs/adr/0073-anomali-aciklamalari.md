# ADR-0073: Anomali açıklamaları ve kök neden ipuçları — önce kurallı ilişkilendirme, yapay zekâ seçici

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.8; plan F3-04)

## Bağlam

Evren dört tür anomali açar:
- yetkisiz değişiklik (uzlaştırıcı, ADR-0025);
- kaynak hacmi sapması (devre kesici);
- emekli CI'ın yeniden görülmesi (eskime, ADR-0028);
- reddedilen sahiplik onayı (ADR-0027).

Her biri açılırken tek cümlelik bir açıklama yazılıyordu. Plan, bunlara modelle "kök neden ipucu" yazmayı öngörüyordu.

İnceleme iki şey gösterdi:

1. **Görünürlük boşluğu.** Arayüz yalnız yetkisiz değişikliği gösteriyordu (CI panelinde). Öteki üç tür açılıyor ama hiçbir ekranda incelenemiyordu; "Size düşen işler" de yalnız yetkisiz değişikliği sayıyordu. Önce bu kapatılmalıydı.
2. **Asıl ipucu ilişkilendirmede.** Bir anomalinin nedeni çoğu zaman tek kayıtta değil, çevresindedir. Örnekler:
   - aynı saatlerde beş CI'da aynı değer → toplu işlem;
   - aynı anda iki kaynakta düşüş → ortak altyapı;
   - değer eskiye döndü → veri dalgalanması.
   Bunlar SQL ile kesin bulunur. Modele "neden olabilir?" diye sormak uydurma riski taşır ve bu ilişkileri zaten bilemez.

## Karar

### 1. Anomaliler ekranı (İşlerim → Anomaliler)

- Bütün türler listelenir: açık, incelenen ve hepsi; türe göre süzülür; önem ve tarihe göre sıralanır.
- Panelde ne olduğu, olası nedenler, kanıt ve karar düğmeleri bulunur.
  - Kararlar var olan inceleme ucundan geçer: İncelendi, gerekçeli Yanlış alarm, Yeniden aç.
  - Veri sorumlusu bu kararları verir; ADR-0025 ile aynı.
- "Size düşen işler" bütün türleri sayar.
- Kişinin okuyamadığı CI'ın anomalisi listelenmez; ilişkili kayıtlarda adı "Görülemeyen CI" olur.

### 2. Kurallı açıklama ve kök neden ipuçları (`evren_core.anomaly_explain`, modelsiz)

API bağlamı toplar, çekirdek sıralı ipuçları üretir. Her ipucunun güven düzeyi, kanıtı ve "ne yapmalı" adımı vardır.

| Tür | İpucu | Dayanak |
| --- | --- | --- |
| Yetkisiz değişiklik | Toplu işlem | ±6 saatte aynı öznitelik aynı yeni değere en az 3 başka CI'da |
| | Pencere dışı kayıt | Bakılan kayıt var, penceresi örtüşmüyor |
| | Onaysız kayıt | Bakılan kayıt yetkili ya da onaylı değil |
| | Tekrarlayan | Aynı CI ve öznitelikte son 30 günde başka yetkisiz değişiklik |
| | Veri dalgalanması | Son 7 günde değer eskisine dönmüş |
| | Kayıtsız değişiklik | Hiç kayıt yok ve toplu örüntü yok |
| Kaynak hacmi sapması | Ortak altyapı | ±2 saatte başka kaynaklarda da sapma |
| | Boş çalışma / kısmi çalışma | Kayıt 0 / çalışma tamamlanmadı |
| | Kapsam genişledi / daraldı | Tabanın 1,5 katından fazla / yarısından az |
| | Kronik | Aynı kaynakta son 7 günde iki ve daha fazla sapma |
| Emekli CI yeniden görüldü | Kaynakta kalmış | Hâlâ raporlayan kaynaklar, emeklilik tarihi |
| | Geri döndü | Düşük güven; yaşam döngüsü kararı |
| Sahiplik onayı reddi | Sahiplik yanlış / CI yok / veri yanlış | Ret nedeni ve sorumlunun notu |

İpucu karar değildir ve anomaliyi kapatmaz. Onaylı kayıt gelince yetkisiz değişikliği uzlaştırıcı kapatır (ADR-0025).

### 3. Yapay zekâdan görüş (isteğe bağlı, "anomali-aciklama" kullanımı)

- **Kapı:** ADR-0070. Kullanım pilot; etki değerlendirmesi var; şablon simülatörü onaylı.
- **Modele giden:** anomalinin türü, önemi, CI adı ve sınıfı, kaynağı, Evren'in kaydı (en çok 600 karakter) ve kurallı ipuçları (kimlik, etiket, güven, kanıtın ilk dördü). Kişisel veri ve kısıtlı veri gitmez.
- **Yanıt sınırı:** `{"hypothesis": <ipucu kimliği> | "unsure", "rationale"}`. Model yalnız seçer; yeni neden uyduramaz. Sınır dışı yanıt reddedilir ve metni saklanmaz (`ai_output_rejected`).
- **Kayıt:** seçim öneri kaydı olur. Tür `anomaly_review`, yük `{"status": "acknowledged", "hypothesis", "label"}`, öneren `yz:anomali-aciklama`.
  - Kabul, kabul edenin yetkisiyle inceleme ucundan geçer. Anomali "incelendi" olur, olası neden notuna yazılır.
  - **Yanlış alarm önerilemez:** API reddeder ve veritabanı kısıtı vardır (göç 0071). Yetkisiz bir değişikliği modelin kapatması gizlemek olur.
- **"Emin değilim":** öneri açmaz, denetim izine yazılır (`ai_anomaly_opinion`).
- **Tekrar:** anomali başına tek bekleyen öneri olur; görüş yalnız açık anomali için istenir.

### 4. Kurum asistanı (MCP)

`explain_anomaly` aracı aynı açıklamayı ve ipuçlarını döndürür. Asistan kendi modeliyle yorumlar; inceleme kararını veremez (anomali incelemesi MCP öneri aracı değildir).

## İtirazlar ve yapılmayanlar

- **Serbest metin kök neden yazdırmak yapılmadı.** Model olgularda olmayan bir neden uydurabilir; seçici rol yeterli.
- **Modelin anomaliyi kapatması (yanlış alarm) yapılmadı:** gizleme riski var.
- **Otomatik kök neden kapatması yok:** toplu işlem ipucu kesin görünse de kayıt bulunmadan kapanmaz.
- **Sağlık eğilimi anomalisi** (planda "sağlık eğilimi bulguları") bu adımda yok. Sağlık puanı ölçülüyor, ama eğilimden anomali açan bir bileşen yok. Plana F3-12 olarak eklendi (izlekte Z1.11); açılınca aynı ekrana ve ipucu çatısına girer.

## Sonuçlar

- Üretilen her anomali incelenebilir. Veri sorumlusu nedeni tek tek kayıtlarda aramaz; ilişkili kayıtlar yanında gelir.
- Pencereler (6 saat, 2 saat, 7 ve 30 gün) ve eşikler (en az 3 CI, 1,5 kat, yarı) koddadır; gerçek veriyle ayarlanmalıdır (U10). Panelden yönetilecek bir politika olarak taşınması, kullanıldıkça değerlendirilir.
- **Sınır:**
  - İpuçları sentetik verilerle sınandı.
  - Gerçek kaynak sapmalarıyla ve kurum modeliyle kabul yapılmadı (U10).
  - Toplu işlem örüntüsü yalnız yetkisiz sayılan değişikliklere bakar; yetkili sayılan bir toplu işlemin kapsamadığı CI'lar ayrıca aranmaz.
