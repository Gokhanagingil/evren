# ADR-0110: Evren'e özgü eksiklerin kapatılması ve veri akışı ekranı (R1)

- Durum: Kabul edildi
- Tarih: 05.12.2026
- Karar verenler: Proje sahibi ("GRC uygulamasına dokunmadan yalnız Evren üzerinde yapılması gerekenleri tamamla";
  "akıl katmanından geçip CMDB'ye yazılanı ve yazılmayanı göremiyorum") ve mimari

## Bağlam

Şirket sunucularına kurulumdan önce, dış girdi gerektirmeyen ve yalnız Evren'i ilgilendiren bilinen eksikler kalmıştı:

- Ad çakışma denetimi kuyruktaki Türkçe ve aksanlı adları kaçırıyordu.
- Şirket zincirindeki döngü sessizdi.
- MCP'de kullanıcı belirtecinin kapsamı denetlenmiyordu.
- Webhook sırrı döndürülünce alıcı anında düşüyordu.

Ayrıca proje sahibi, kaynaktan gelen verinin akıl katmanından sonra nereye vardığını tek yerde göremediğini söyledi.
Parçalar vardı ama dağınıktı: Kaynak verisi gezgini, CMDB'ye alınmayanlar, eşleştirme kuyruğu, "bu değer nereden geldi?".
Bunlardan biri OpenSearch ister, öteki yalnız bir nedeni gösterir.

## Kapsam süzgeci (ADR-0095)

Hepsi tekil ve güvenilir CMDB'ye hizmet eder ve Evren'in işidir. Veri akışı yeni bir veri deposu ya da süreç değildir:
bugünkü durumun okunuşudur. ITSM devri için Evren tarafında yalnız sözleşme yazıldı. Taşıma aracı ITSM'in içe aktarma
biçimine bağlı olduğu için yazılmadı (I1).

Proje sahibinin uyarısı ("bir isteği karşılarken ekranları zorlaştırma") tasarım kısıtı olarak alındı: tek ekran, süzgeç
ya da grafik yok.

## Karar

1. **Ad çakışma denetiminde Türkçe katlama** (R1.1): kuyruk ön süzgeci veritabanında da aynı katlama tablosunu
   (`master_key.FOLD_FROM/FOLD_TO`) kullanır. "ŞUBE-01" ile "sube-01" aynı ada düşer.
2. **Şirket zincirinde döngü** (R1.2): teslim denetimi, üst şirket zincirinde döngüye giren şirket sayısını uyarı olarak
   söyler. Düzeltme kaynakta (ServiceNow) yapılır; Evren şirket kaydını değiştirmez (kural 13).
3. **MCP'de kapsam ve araç başına sınır** (R1.3): kullanıcı adına verilen belirteç (`scp` taşıyan) Evren kapsamını
   (`EVREN_ENTRA_SCOPES`, öntanımlı `Evren.Access`) içermelidir. Uygulama belirteci (`scp` yok) roller ve `azp` kapısıyla
   girer. Her MCP aracının kimlik başına kendi kovası vardır (`EVREN_MCP_TOOL_PER_MINUTE`, `EVREN_MCP_TOOL_BURST`); bir
   aracın yoğun kullanımı ötekileri durdurmaz.
   C2'de bu denetim "kapsam adları kurumdan gelmeli" diye ertelenmişti. Kapsam Evren'in kendi uygulama kaydında
   tanımlandığı için karar değişti.
4. **Webhook sırrının geçişli döndürülmesi ve 410** (R1.4, göç 0111): sır yenilenince eski sır 24 saat (0–168)
   saklanır ve teslimler iki imzayla gider (Standard Webhooks). 0 saat eski sırrı hemen geçersiz kılar (sızıntı
   şüphesi). API şifreli sırrı okuyamaz; döndürme yalnız `events.webhook_rotate_secret` işleviyle yapılır. Alıcı 410
   dönerse abonelik yeniden denenmeden askıya alınır.
5. **Veri akışı ekranı** (R1.5): Kaynaklar → Veri akışı.
   - Bugün gelen her kaynak kaydı tek sonuca düşer: CMDB'de, Bekliyor, Alınmadı, Artık gelmiyor. Öncelik sırası
     `evren_core.dataflow.OUTCOME_SQL` içindedir.
   - Kaynak başına dört sayı ve tek cümle özet gösterilir. Sayıya basınca kayıtlar ve kısa nedeni gelir. Kayda basınca
     iz açılır: ne oldu (yeni CI, kimlik kuralıyla bağlandı, eşleştirme kararı, alma politikası, istisna, devre kesici),
     kaynağın değeri, CMDB'deki değer ve sonucu. Sonuç şunlardan biridir: kullanıldı, aynı değer, başka kaynak
     kullanıldı (neden), bu kaynak yazamaz, gölge, geçersiz değer.
   - Saklanmaz, yazmaz. Sayılar CMDB okuyana, kayıtlar ve iz bağlayıcıları gören role açıktır. Görülemeyen CI'ın adı ve
     değerleri gösterilmez.
   - "Yeni CI açtı" bağın kural adından ya da ilk yüklemede `sys_id` eşitliğinden türetilir. Ayrı bir bayrak tutulmaz.
6. **ITSM devir sözleşmesi** (R1.6): `docs/20-itsm-devri.md`. Evren'in ITSM'e verdikleri: `share_v1`, REST uçları
   (`identity/resolve`, `impact`, `recent-changes`), Table API ve webhook. ITSM'den onaylı değişiklik
   `ChangeManagement` rolünde yeni kaynak olarak alınır (gölge → etkin). Belgede ITSM ekibinden istenenler ve kaldırma
   planı da yer alır.

## Sonuçlar

- Konfigürasyon yöneticisi "bu sunucu neden CMDB'de yok?" ve "Zabbix'in seri numarası neden kullanılmadı?" sorularını
  tek ekrandan yanıtlar. Gözlem deposu (OpenSearch) gerekmez.
- Kurum MCP uygulaması kullanıcı adına çağırırken yanlış kapsamlı belirteçle giremez. Tek araç yoğun kullanıldığında
  ötekiler durmaz.
- Webhook alıcısı sır değişiminde kesinti yaşamaz.

## Bilinen sınırlar

- Veri akışı bugünkü durumu gösterir, geçmişi göstermez ("dün kaç kayıt alınmadı?" yok). Kişi, grup, konum ve
  değişiklik kayıtları CI olmadığı için ekranda yoktur. Sayılar kaynak kaydı tablosunu tarar; çok büyük kurulumda
  ölçülmelidir (U10).
- Kapsam adı varsayılanı `Evren.Access`'tir. Entra'da farklı ad verilirse `EVREN_ENTRA_SCOPES` ile ayarlanır.
- Geçiş süresindeki eski sır görev çalışanında çözülür. Süre bitince ilk teslimde silinir; ayrı temizlik işi yoktur.
