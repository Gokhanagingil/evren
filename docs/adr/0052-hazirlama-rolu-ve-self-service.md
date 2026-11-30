# ADR-0052: Hazırlama rolü ve self-service bağlayıcısı — talepteki niyet, "kurulum bekliyor" CI'ı, kaynak kaydının bağlamı

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.5; plan F1-31)

## Bağlam

Kurumun self-service uygulaması ve arkasındaki Atomic (UC4) iş akışları sunucuları talep üzerine hazırlar. Talep kaydı, CI'ın doğduğu andaki niyeti taşır: kim istedi, kim sahibi, hangi uygulama hizmeti için, hangi ortamda, hangi maliyet merkezine ve hangi boyutta. Bugün bu bilgi CMDB'ye ya hiç gelmiyor ya da makine kurulduktan sonra elle giriliyor. Keşif makineyi görür ama sahibini, maliyet merkezini ve amacını bilmez. Sahipsiz CI ve kapsam görevlerinin çoğu buradan doğar.

Proje sahibinin 28.11.2026 isteği: self-service uygulaması Evren'in paydaşıdır, Evren ondan veri alır (F1-31). Kural role yazılır, bağlayıcı yalnızca okur, niyet uzlaştırmadan geçer, Manual her zaman önce gelir, keşif niyet alanlarını ezemez.

Uygulama sırasında S1.4'ten kalan bir hata da bulundu. Kaynak kaydının kimlik olmayan bilgileri (ServiceNow'un son güncelleyeni ve güncellenme zamanı) `external_ids` alanına yazılıyordu. Kimlik motoru `external_ids`'i harici kimlik sayar: iki kayıtta aynı değer 9 ağırlıklı eşleşmedir. Aynı kişinin güncellediği iki farklı CI'ın olasılığı tek başına 0,9975'e çıkar. Her yeni çekme de kimlik dizinine yeni bir zaman ekliyordu. Talep durumu ("approved") ve talep eden gibi değerler aynı alana konsaydı, açık taleplerin hepsi birbirinin adayı olurdu.

## Karar

### Kaynak kaydının bağlamı

1. **Alım kaydına `context` alanı eklendi.**
   - Kaynak nesnesinin kimlik olmayan bilgisi burada durur: son güncelleyen, güncellenme zamanı, talep numarası, durumu, talep eden, otomasyon işi.
   - `context` kimlik çözümlemesine ve uzlaştırmaya girmez. Kaynak kaydında ayrı sütunda saklanır (göç 0051) ve içerik özetine yalnızca doluysa katılır; mevcut kayıtların özeti değişmez.
   - Eşleme dosyalarında `context:` bölümü vardır. `external_ids` yalnızca nesnenin kaynaklardaki kimlikleridir (ör. `zabbix_hostid`, `sn_sys_id`).
2. **ServiceNow bağlamı taşındı.**
   - `sn_updated_on` ve `sn_updated_by` artık bağlamdadır. Göç 0051 var olan kayıtları taşır, kimlik dizininden (`ingest.identity_key`) ve profillerden siler.
   - sn-sync son çekilen zamanı bağlamdan okur. Bunun için yalnızca bu sütunda okuma yetkisi verilir.

### Hazırlama rolü

3. **Yeni rol türü `provisioning`, rol `Provisioning` ("Hazırlama (talep ve otomasyon)").**
   - Gözlemci değildir: CI'ı "canlı" tutmaz, eskime kararına ve kapsam kanıtına katılmaz (ADR-0028, ADR-0046).
   - Yönetişim alanlarını yazabilen türlere eklendi (kural 5). Sahip, maliyet merkezi, destek grubu, konum, ortam ve kurulum durumu talepte doğar.
   - Veritabanındaki tür kısıtı genişletildi (göç 0051).
4. **Öncelikler (uzlaştırma kuralları, ürün adı yok):**
   - Yönetişim alanları: Manual 10 → ITSM 50 → **Provisioning 60**. Geçiş döneminde ServiceNow'daki insan kararı ve Evren'de elle düzeltme, talepteki ilk niyetin önündedir.
   - Durum alanları: Manual 10 → ITSM 50 → **Provisioning 70** → Platform 90. Emekliye ayırma kararı Manual kaydına yazıldığı için talep onu ezemez.
   - Ad, FQDN, IP, işletim sistemi ve donanım kaynakları: **Provisioning 950**, en sonda (elle girişin de arkasında). Makine görülünce keşfin ve sanallaştırmanın gördüğü değer kazanır.
5. **Veri kaynağı `SelfService`, bağlayıcı `self_service`.**
   - Self-service kurum içi bir uygulamadır ve okunabilir arayüzü henüz bilinmiyor (U10). Evren salt okunur bir sözleşme önerir: `GET /api/v1/requests?category=server`, imleçli sayfalama, `updated_since` ile delta, Bearer belirteç (docs/04).
   - İstemci, ilk sayfanın toplamından az kayıt gelirse çekmeyi yarıda kalmış sayar.
   - Uygulama görünüm sunarsa yalnızca taşıma katmanı değişir.
   - Sentetik pilotta kaynak etkin; kurumdaki ilk çalışma gölge modda yapılır.

### Talepten CI'a

6. **Yalnızca onaylanmış yeni sunucu talebi CI'a dönüşür** (eşleme `require`).
   - Onaylandı veya hazırlanıyor → `install_status` 4 "Kurulum bekliyor"; tamamlandı → 1 "Kurulu".
   - Taslak, reddedilen, iptal edilen ve ad veya DNS alanı atanmamış talep kayıt üretmez. Adsız talep kimliksizdir (kural 7).
   - Kaynak artırma ve emekliye ayırma talepleri CI özniteliği değildir; onaylı değişiklik kanıtıdır (S1.5b).
7. **Kimlik.**
   - Talep numarası kaynak anahtarıdır ama CI kimliği değildir.
   - CI ile keşif kaydı FQDN kuralıyla (öncelik 280) birleşir; sıra önemli değildir. Makine önce görülürse talep o CI'a bağlanır; talep önce gelirse keşif "kurulum bekliyor" CI'ına bağlanır.
   - İşletim sistemi ailesi, seri veya sınıf çelişkisinde kayıt eşleştirme kuyruğuna gider. Örneğin Linux istenmiş makinenin adını taşıyan Windows makine başka bir makine olabilir (kural 7).
8. **Uygulama hizmeti bağı.** Talepteki uygulama hizmeti "Depends on::Used by" ile sunucuya bağlanır (CSDM; hedef ServiceNow sys_id'si, ADR-0030). Böylece öncelik (P1.4) ve etki analizi CI doğduğu anda çalışır.
9. **Görünürlük.** CI ayrıntısında "Talep" bölümü gösterilir:
   - talep numarası, türü, durumu, talep eden, tarihler, otomasyon işi ve istenen boyut;
   - "kurulum bekliyor" CI'ında makinenin henüz görülmediğini söyleyen not.

   İstenen boyut kaynak kaydında kalır. Golden record'da görülen değer önce gelir.

## Sonuçlar

- Sunucu, sahibi, maliyet merkezi, ortamı ve uygulama hizmeti bağıyla doğar. Keşif onu görünce aynı CI'a bağlanır ve gözlediği alanlarda kazanır. Sahipsiz CI ve sonradan elle doldurma azalır.
- Hazırlama gözlemci olmadığı için "kurulum bekliyor" CI'ı eskime önerisine girmez; kapsam kuralı da kanıt arar ve onu kapsam boşluğu saymaz. Talep ile keşif arasındaki boşluklar ayrı kurallardır (S1.5b).
- Kaynak kaydının bağlamı kimlikten ayrıldı. Yeni bağlayıcılarda kimlik olmayan bilgi `context`'e yazılır (`/yeni-baglayici` yönergesi).
- Sınırlar:
  - Self-service'in arayüzü, talep türleri ve form alanları kurum ortamında doğrulanacak; sözleşme Evren önerisidir. Simülatörle sınandı; gerçek self-service kabulü değildir (U10).
  - Sahip ve diğer başvurular sys_id olarak beklenir. Self-service yalnız kullanıcı adı tutuyorsa ad → sys_id çözümü canlı kabulde eklenir.
  - Onaydan sonra iptal edilen talep artık gönderilmez. "Kurulum bekliyor" CI'ı kendiliğinden emekliye ayrılmaz; S1.5b'deki "hazırlandı ama görülmüyor" kuralı bunu görev olarak açacak.
  - Atomic iş geçmişi (kaynak artırma vb.) bu adımda alınmaz (S1.5b): yetkisiz değişiklik tespitine onaylı değişiklik kanıtı olarak bağlanacak.
  - Veritabanı ve uygulama sunucusu talepleri (ör. veritabanı örneği) kapsam dışıdır. Talep türü listesi gelince eşleme eklenir.
