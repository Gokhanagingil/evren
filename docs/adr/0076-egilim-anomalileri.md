# ADR-0076: Eğilim anomalileri — sağlık puanında düşüş ve kaynakta süregelen azalma (kurallı)

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.11; plan F3-12)

## Bağlam

ADR-0073 incelemesinde bir boşluk bulundu: Evren dört anomali türü açıyordu, ama hiçbiri eğilime bakmıyordu.

- **Sağlık:** görev çalışanı CMDB sağlığını saatte bir ölçüp kaydediyor (`insight.health_snapshot`). Pano 30 günlük eğilimi
  gösteriyor. Ama puan bir günde 13 puan düşse ya da bir hafta boyunca her gün biraz düşse kimse uyarılmıyor.
- **Kaynak hacmi:** devre kesici (ADR-0010) her çalışmayı yakın geçmişin ortancasıyla karşılaştırıp ani düşüşü yakalıyor
  (`source_volume`). Her çalışmada %4–5 azalan bir kaynakta ise taban da birlikte kayıyor. Devre kesici hiç açılmıyor;
  bir ay sonra kaynak CI'ların beşte birini görmüyor.

## Karar

### 1. İki yeni anomali türü (göç 0072)

- **`health_decline` (Sağlık puanı düşüşü):** genel puan ya da bir boyut (tamlık, doğruluk, uyum, kapsam) için iki sınama
  var:
  - **Ani düşüş:** son ölçüm, `window_hours` önceki ölçümden en az `drop_points` puan düşük. İki katıysa önem yüksek olur.
  - **Süregelen kötüleşme:** son `sustained_days` günün günlük değeri hiç yükselmemiş ve toplam düşüş en az
    `sustained_points`.
  - Hangi ölçümün düştüğü (ör. "İzleme kapsamı %96 → %70") ölçümün ayrıntısından çıkarılır ve anomaliye yazılır.
  - Genel puan, ancak hiçbir boyut tek başına eşiği aşmıyorsa yazılır. Böylece aynı düşüş iki kez açılmaz.
- **`source_decline` (Kaynak hacmi azalıyor):** devre kesicinin geçtiği (`ok`/`warn`) tam çalışmalar `window_days`
  penceresinde karşılaştırılır.
  - Pencerenin ilk `edge_runs` çalışmasının ortancası ile son `edge_runs` çalışmasının ortancası karşılaştırılır. Azalma en
    az `decline_pct` ise anomali açılır.
  - Ortanca, tek bir dalgalanmayı etkisiz kılar.
  - Devre kesicisi açılan (yarım) çalışma hesaba girmez: o durum `source_volume` anomalisidir.
  - Yalnız gözlemci roller (keşif, izleme, güvenlik türü) sınanır. Değişiklik kaydı, talep, otomasyon işi ve elle girişin
    sayısı doğal olarak dalgalanır.
  - Devredilen ve emekli (`retiring`/`retired`) kaynaklarda azalma beklenir; bunlar sınanmaz.

Aynı konuda (boyut ya da kaynak) açık ya da incelemedeki bir anomali varken yenisi açılmaz. Anomali kendiliğinden kapanmaz:
incelemeyi Veri sorumlusu yapar (ADR-0073). Puan toparlandıysa bu ipucu olarak söylenir.

### 2. Kim açar

Görev çalışanı, saatlik sağlık ölçümünden hemen sonra sınar (`evren_governance.trend`). Karar `evren_core.trend`'dedir
(saf işlevler).

Göç 0072'nin verdiği yetkiler:
- görev çalışanı anomaliyi yalnız belirli sütunlarla ekler;
- açık anomaliyi ve çalışmaların kayıt sayısını okur;
- anomalinin durumunu **değiştiremez**.

### 3. Kurallı ipuçları (modelsiz)

**Sağlık düşüşü.** Ölçüm penceresinde olan bitenle ilişkilendirilir:
- **Kaynak sorunu:** pencerede devre kesicisi açılan ya da hacmi azalan kaynak var. Kapsam ve doğruluk düşüşünde en güçlü
  ipucu budur.
- **Toplu ekleme:** etkin CI sayısı en az %10 ve en az 10 CI arttı. Yeni kayıtların alanları eksik olabilir.
- **Ölçüt değişti, veri değil:** pencerede bir değişiklik seti yayımlandı (yeni zorunlu alan, kural ya da politika).
- **Veri gerçekten bozuluyor:** en çok düşen ölçümler gösterilir.
- **Toparlandı:** şu anki değer, düşüşün yarısından fazlasını geri almış.

**Kaynak azalması.** Kaynakta artık görülmeyen kayıtların CI'larına bakılır:
- **Görünürlük daraldı:** CI başka bir kaynakta son 7 günde görülüyor. Makine çalışıyor; eksik olan bu kaynağın görüşü
  (yetki ya da kapsam).
- **Planlı küçülme:** CI emekli ya da eskime incelemesinde (görülmeyenlerin en az onda biri).
- **Kademeli kayıp:** her çalışma bir öncekinden az. Devre kesicinin yakalayamadığı durum budur.
- **Gölge kaynak:** kaynak henüz gölge modda; kapsamı ayarlanıyor olabilir.

Var olan yapay zekâ görüşü (ADR-0073) bu türlerde de çalışır: model yalnız bu ipuçlarından birini seçebilir.

### 4. Politika (panelden)

`metadata/trend.yaml` on üçüncü kurum politikasıdır: Yönetim → Politikalar → Eğilim anomalileri. Değişiklik setiyle,
dört gözle düzenlenir (ADR-0067).

| Bölüm | Alanlar |
| --- | --- |
| Sağlık puanı | Karşılaştırılan süre, ani düşüş eşiği, süregelen kötüleşmenin gün sayısı ve toplam düşüşü |
| Kaynak hacmi | Bakılan süre, en az çalışma, karşılaştırılan ilk ve son çalışma sayısı, azalma eşiği |

Doğrulayıcı sınırları denetler. Ayrıca en az çalışma sayısının, karşılaştırılan uç çalışma sayısının iki katından az
olmasını reddeder.

## İtirazlar ve yapılmayanlar

- **Devre kesiciye dokunulmadı.** Ani düşüş zaten `source_volume`'dür ve yıkıcı işlemleri durdurur. Eğilim sınaması
  yıkıcı işlemi durdurmaz; yalnız haber verir.
- **İstatistiksel model (mevsimsellik, RCF) kurulmadı.** Saatlik ölçüm ve günlük/haftalık çalışmalarda basit, açıklanabilir
  eşikler yeterli. "Neden açıldı?" sorusunun yanıtı tek cümle olmalı. OpenSearch anomali algılama eklentisi gerekmedi.
- **Anomali kendiliğinden kapatılmadı.** Düşüşün nedeni bilinmeden kapanması, tekrarlayan bir sorunu gizler. Toparlanma
  ipucu olarak söylenir.
- **Sınıf düzeyinde sağlık eğilimi yapılmadı.** Ölçüm sınıf değil boyut ve ölçüm düzeyinde. En çok düşen ölçüm zaten
  sınıfı söylüyor (ör. "Sunucu: zorunlu ve önerilen alanlar").

## Sonuçlar

- Sağlıktaki ani düşüş ve yavaş kötüleşme Anomaliler ekranında, nedeni ve ne yapılacağıyla görünür.
- Devre kesicinin yakalayamadığı kademeli kaynak kaybı fark edilir.
- **Sınır:**
  - Eşikler sentetik veriyle seçildi. Gerçek ölçüm ve çalışma geçmişiyle ayarlanmalı (U10).
  - Ölçüm saatte birdir; bir saatten kısa düşüşler görülmez.
  - Kaynak sınaması en az 6 tam çalışma ister. Haftalık çalışan bir kaynakta bu 6 haftadır.
