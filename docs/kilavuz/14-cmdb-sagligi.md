# CMDB sağlığı ve kalite kuralları

[CMDB Sağlığı](#/saglik) sayfası CMDB'nin ne kadar eksiksiz, doğru, kurallara uygun ve kapsamlı olduğunu tek puanla ve dört boyutla gösterir: tamlık, doğruluk, uyum, kapsam.

**Ölçümler:** Her boyutun altında neyin ölçüldüğü yazar. Doğrulukta eskimemiş CI, **mükerrer şüphesi olmayan CI** (aynı seri, UUID, FQDN veya MAC başka bir CI'da; ya da eşleştirme kuyruğunda birden çok aday) ve **kopuk başvurusu olmayan CI** (sahip, destek grubu, konum gibi alandaki değer referans verisinde yok) ölçülür. Uyumda üretim sunucusunda sahip ve destek grubu, **sahiplik onayı geçerli CI** ve **onaysız yapılandırma değişikliği olmayan CI** ölçülür.

- Ölçümün altındaki **"… CI'ı göster"** bağlantısı o CI'ları listeler. Liste ile sayı aynı kuraldan gelir; liste yalnız görme yetkiniz olan CI'ları gösterir. Pano son ölçümü gösterir (saatte bir), liste ise anlıktır; arada değişen kayıtlar yüzünden sayılar biraz farklı olabilir.
- Referans verisini getiren kaynağın son biten çalışması sağlıklı değilse kopuk başvuru ölçülmez ve puana katılmaz; nedeni yazar. Referans tablosu henüz boşsa o alanlar "ölçülmeyen" diye listelenir.

**Kurallar** sekmesinde Konfigürasyon yöneticisi kalite ve uyum kuralı tanımlar. Kural, kapsamdaki CI'lardan hangilerinin **bulgu** olduğunu söyler. Örnek: hiçbir uygulama veya sunucuyla ilişkisi olmayan veritabanı.

- Bulgunun sorumlusuna (sahip → yöneten → destek grubu) tek görev açılır.
- Sorumlu düzeltince bulgu da görev de kendiliğinden kapanır.
- "Geçerli değil" kararı bulguyu süreli istisna yapar. Kural GRC kontrolüne bağlıysa karar yalnız istisna talebidir: Konfigürasyon yöneticisi GRC'deki politika istisnasının koduyla istisna verir ya da talebi reddeder ([GRC ile sıkı bağ](belge:16-grc-ile-sik-bag)).
- "Reddedildi" (sorumlusu ben değilim) kararında CI'ın sahibi düzeltilince görev yeni sorumluya gider.

**Yeni kural** → **Şablondan başla** hazır kurallar sunar: sahipsiz üretim CI'ı, izlenmeyen veya korumasız sunucu, talep ile keşif farkları, desteği biten bileşen, test ağındaki üretim sunucusu, süresi dolan sertifika, izinli olmayan ilişki. Kural türleri: ilişkisi olmayan CI, boş alan, bir kaynak rolünce görülmeyen CI, koşula uyan CI, kapsam boşluğu, talep ile keşif karşılaştırması, yaşam sonu, ağ ile kullanım amacı, süresi dolan sertifika, izinli olmayan ilişki. Kural ürüne değil role bağlıdır.

**Kapsam boşluğu** kuralı "çalışan her üretim sunucusu izlenmeli ve korunmalı" gibi bir politikayı denetler. Eksik rollerin hepsi tek bulguda ve tek görevde toplanır; bulgu, her rolün sunucuyu en son ne zaman gördüğünü yazar. Kapatılmış makine için görev açılmaz. Eksik giderilince zamanlamayı beklemeye gerek yoktur: o rolün kaynak çalışması sağlıklı bitince kural hemen yeniden değerlendirilir; bulgu ve görev kendiliğinden kapanır. Kapanış notu kanıtı yazar: CI'ı hangi kaynak, ne zaman, hangi çalışmada gördü. CI kapsamdan çıktıysa veya kapatıldıysa görev "giderildi" değil "iptal" diye kapanır; çünkü düzeltme kanıtı yoktur.

**Öncelik:** Bulgu ve görev, CI'ın taşıdığı hizmetin iş kritikliği ile kuralın önemine göre öncelik alır (1 Kritik … 5 Planlı). En kritik hizmeti taşıyan sunucunun görevi listenin başına çıkar ve daha kısa sürede kapanması beklenir. Bulgu ayrıntısındaki **Öncelik** bölümü hangi hizmetin bunu belirlediğini gösterir. Hizmet bağı yoksa öncelik tahmindir; CI'ı taşıdığı uygulama ve hizmete bağlayın. Hizmetin kritikliği değişince açık görevin önceliği de değişir; süresi kısalabilir ama uzamaz.

**Kapsam dosyası:** Bir sunucuyu açınca (veya kapsam bulgusunu) en üstte tek cümle görürsünüz: ne eksik, hangi hizmeti taşıyor ve önceliği ne, görev kimde. "Ayrıntı" açılınca her rol için hangi kaynağın en son ne zaman gördüğü, uygulanan kapsam politikası, taşıdığı hizmetler ve sorumlular listelenir. Gölge kaynak tabloda görünür ama kapsam saymaz. Kaynak sunucuyu tanıyor ama kaydı eşleştirme kuyruğunda bekliyorsa sahibine görev açılmaz; bulgu eşleştirme analistine düşer.

## Teknik ayrıntı

- [Kalite kuralları, bulgular ve sağlık panosu](belge:adr/0037-kalite-kurallari-ve-bulgular)
- [Yönetişim görevleri ve kanallar](belge:adr/0035-yonetisim-gorevleri-ve-kanallar)
- [Kapalı döngü kapsam güvencesi](belge:adr/0046-kapali-dongu-kapsam-guvencesi)
