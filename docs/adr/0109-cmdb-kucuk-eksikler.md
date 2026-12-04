# ADR-0109: CMDB'nin küçük eksikleri (C2)

- Durum: Kabul edildi
- Tarih: 04.12.2026
- Karar verenler: Proje sahibi ("CMDB kapsamındaki küçük eksikleri tamamla") ve mimari

## Bağlam

Büyük resimde CMDB'nin kendi görevine ait, dış girdi gerektirmeyen birkaç boşluk kalmıştı: zaman çizelgesi koşullu
okumada açılmıyordu, eşleştirme kuyruğunda atanana haber gitmiyordu, olaydaki makine adından CI bulmanın (F4-01) Evren'de
kalan parçası yoktu, ilişki kurallarının uygulama kipi tanımlı olduğu hâlde çalışma anında okunmuyordu, Evren'de kalkan
ilişki ServiceNow replikasında kalıyordu ve bağlayıcı süreci çalıştırıcı ölünce yetim kalabiliyordu.

## Kapsam süzgeci (ADR-0095)

Hepsi tekil CMDB'ye ya da tüketicilere veri sağlamaya hizmet eder. Olaydan CI'a bağlamada yalnız **CI tanıma** Evren'in
işidir; olayın işlenmesi, korelasyon ve olay kaydı ITSM'indir. Görev ve uyarı olaylarının webhook'u, MCP'de `scp`
denetimi ve genel SIEM biçimi (Syslog/CEF) bu adımda yapılmadı: üçü de adı konmuş bir tüketiciye ya da kurumun
seçimine (SIEM ürünü ve biçimi, MCP uygulamasının Entra kapsam adları) bağlı; tahminle yazılmaz.

## Karar

1. **Zaman çizelgesi koşullu okumada** (C2.1): CI'ın geçmişi ve bir andaki hâli, CI'ın kendisini okuyabilen herkese
   açılır (`require_record`); Talep eden yalnız kendi CI'ının geçmişini görür.
2. **Bildirim boşlukları** (C2.2, göç 0108): eşleştirme kuyruğunda kayıt atanınca atanan kişiye ya da gruba tek
   bildirim (toplu atamada kayıt başına değil; yeni atamada yeniden). Emekliye ayırma adayı CI'ın destek grubuna da
   bilgi gider. Görev çalışanı kuyruğun yalnız atama sütunlarını okur.
3. **Olaydan CI'a bağlama** (C2.3, F4-01): `GET /api/v1/identity/resolve` olaydaki ad, FQDN, IP, seri, UUID ya da MAC'i
   uzlaştırıcının kimlik motoruyla (tanımlama kuralları, aday dizini, çelişki denetimi, müşteri kapsamı) çözer; olay bir
   kaynak kaydı gibi çözülür ama hiçbir şey yazılmaz. Sonuç: *bulundu* (güven yüksek: seri, UUID, MAC, FQDN ortak; orta:
   yalnız ad), *olası* (yalnız IP, ağ adaptörü dahil; güven düşük), *belirsiz* (adaylarla: çelişki, iki müşteride aynı
   ad) ya da *bulunamadı*. Sınıf bilinmiyorsa anahtarların bulunduğu her ailede, müşteri verilmezse her kapsamda
   çalışır; emekli adaşı elenir, emekli CI'a eşleşme ve olaydaki adın başka CI'a ait olması söylenir. Görülemeyen CI
   sezdirilmez (yalnız sayı).
4. **İlişki kurallarının uygulama kipi** (C2.4, göç 0109): `off` kural denetlenmez (bulgu yok, elle ilişki denetlenmez);
   `warn` (öntanımlı) kaynak ilişkisi yazılır ve bulgu olur, elle izinsiz ilişki girilemez; `enforce` kaynaktan gelen
   izinsiz ilişki yazılmaz, var olan izinsiz kaynak ilişkisi bildirilmediği için ilişki yaşam döngüsüyle kalkar. Kip
   değişiklik setiyle değişir (`set_relation_enforcement`): etki provası bugünkü izinsiz ilişkileri sayar (zorlada
   kaynağın bildirdiği 50 ve üstü yüksek etki), tersi önceki kip, dağıtımla yürürlükte.
5. **Replikada ilişki silme** (C2.5, göç 0110): IRE ilişki silmez. Ayar açıksa (`delete_relations`, öntanımlı kapalı)
   sn-sync Evren'de kalkan ilişkiyi Table API ile siler — yalnız Evren'in entegrasyon kullanıcısının oluşturduğu
   (`sys_created_by`), uçları eşli ve Evren'de aynı ilişki yeniden yoksa. Başkasının oluşturduğu ilişki korunur
   (işletim prosedürü). Bekleyen silme tur sınırını aşarsa hiçbiri silinmez (toplu değişiklik freni).
6. **Yetim bağlayıcı süreci** (C2.6): Linux'ta alt süreç `PR_SET_PDEATHSIG` ile başlar; çalıştırıcı ölünce SIGTERM alır.

## Sonuçlar

- ITSM'in olay modülü ve izleme araçları CI'ı Evren'in kimlik kurallarıyla bulur; ServiceNow'daki "name=" eşlemesinin
  kaçırdıkları (biçim farkı, FQDN, adaptördeki IP) yakalanır.
- Kural kipi panelden değişir; zorla kipi golden record'u kendiliğinden temizler (devre kesici OK iken).
- Replikada eski ilişki kalmaz; ServiceNow'da etki analizi Evren'le aynı olur.

## Bilinen sınırlar

- Olaydan CI'a bağlama tek olay alır; olay fırtınasında çağıran sonucu kısa süre önbelleğe almalıdır (genel istek
  sınırı uygulanır). MCP aracı olarak sunulmadı (adı konmuş tüketici yok).
- Zorla kipinde yazılmayan ilişki sayısı yalnız uzlaştırıcı günlüğündedir; ilişki silinmeden önce önizleme yoktur
  (etki provası sayı verir).
- Replikada silme Table API'de `cmdb_rel_ci` silme yetkisi ister; entegrasyon kullanıcısının rolü kurum örneğinde
  doğrulanmalı (U10). Sentetik simülatörle sınandı.
- BMC'nin ayrı `os_edition` alanı eşlenmedi: `os` alanı sürüm türünü zaten taşıyor; ayrıca eklemek bazı ailelerde değeri
  bozuyor (ör. "… (Plow) Server"). Alan Kaynak verisi gezgininde görünür; gerçek veride eksik çıkarsa eşlenir (U10).
