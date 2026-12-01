# ADR-0071: Lisans yönetimi — hak kaydı, CMDB'den kullanım, dürüst uyum ve GRC köprüsü

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.6 ve Z1.6b; plan F3-11, proje sahibinin isteği)

## Bağlam

Proje sahibi şunları görmek istiyor:

- hangi tedarikçiden hangi lisansı aldığını;
- lisansın hangi sunucuda, sanal makinede ve uygulamada kullanıldığını;
- lisans aşımı olup olmadığını.

İlk örnek işletim sistemi lisansları. Konunun GRC Platformu'yla da bağı var.

ADR-0068 lisans hakkını "veri yok" diye kapsam dışı bırakmıştı: Evren'in hiçbir kaynağı hak vermiyordu. Hak verisi kurumun kendi girdisidir; sözleşme ve fatura insanda ya da finans sistemindedir. Kullanım tarafı ise zaten CMDB'de:

- işletim sistemi bilgisayar CI'ında;
- veritabanı ve ara katman örnekleri ilgili CI'larda;
- "Runs on" ve "Virtualized by" ilişkileri de orada.

ServiceNow'da lisans hakkı **Software Entitlement [alm_license]** tablosundadır. Belgede görünenler:

- form etiketleri: "Purchased rights", "License metric", "License type", "Start date", "End date";
- `purchased_rights` ve `license_metric` alan adları bir topluluk iletisindeki iş kuralından görülüyor (ikincil kaynak).

Belgede yalnız ServiceNow sürümüne bağlı sayfalar var; sözlük kaydı yayımlanmıyor. Karar `partial`: kurum örneğinin `sys_dictionary` kaydıyla U10'da denetlenir. Kaynaklar:

- [Software entitlement fields](https://www.servicenow.com/docs/r/1zMxrAxr2iK81FYv03BwFA/2ns5x~3CwG8nq~2eD9CNKA)
- [Software license metrics](https://www.servicenow.com/docs/r/xanadu/it-asset-management/software-asset-management/c_SAMLicenseMetrics.html)
- [Community: alm_license business rule](https://www.servicenow.com/community/employee-slate-and-employee/need-to-get-the-value-of-the-license-allocated-on-the-alm/m-p/2819404)

## Karar

### 1. Hak: `sam.alm_license` (göç 0069)

Bir hak satırının alanları şunlardır.

**ServiceNow adları:**

- `display_name`
- `license_metric`
- `license_type` (`perpetual` | `subscription`)
- `purchased_rights` (0–10 milyon)
- `start_date`, `end_date`
- `po_number`

**Evren uzantıları:**

- `product`: katalog kimliği.
- `supplier`, `contract`: GRC Platformu'ndaki tedarikçi ve sözleşme kodu. Z1.6b'de GRC'den doğrulanır.
- `note`, `state`.

Numara `LIS0000001` biçimindedir.

Veritabanı şu kuralları zorlar:

- Abonelikte bitiş tarihi zorunludur.
- Bitiş başlangıçtan önce olamaz.
- Emekli satır gerekçe taşır.

Hak **silinmez**: API'nin silme izni yoktur, hak emekliye ayrılır. Her ekleme, değişiklik ve emeklilik `sam.alm_license_history` tablosuna önce → sonra olarak yazılır. Geçmiş yalnız eklenir; tetikleyici güncellemeyi ve silmeyi reddeder. Değişiklik gerekçe ister (en az 10 karakter); gerekçe geçmişte saklanır. Denetim izine `license_create`, `license_update`, `license_retire` ve `license_import` yazılır.

Hak golden record değildir, CI de değildir. Kural 1 (golden record'a tek yazan uzlaştırıcı) bu tabloyu kapsamaz. Lisans yöneticisinin elle girdiği bir kurum kaydıdır, GRC'deki sözleşme kaydına benzer.

### 2. Katalog: on ikinci politika (`metadata/licensing.yaml`)

Katalog, ürünün CMDB'de nasıl tanınacağını ve kullanımın hangi ölçütle sayılacağını söyler. Bir ürün satırı:

- kimlik, ad, yayıncı;
- tür: `os` (bilgisayar sınıfının `os` alanı) ya da `software` (yazılım sınıfının adı);
- sınıflar;
- aranan metinler (`contains`; hepsi geçmeli);
- ölçüt.

Eşleme düzenli ifade almaz. Değer normalleştirilir (küçük harf, yalnız harf ve rakam) ve aranan metinler içinde aranır. Python ve SQL aynı anlamdadır; alan adı sözlükten çözülür (`metadata_field_resolver`), değerler parametredir.

Panelden değişiklik setiyle düzenlenir (ADR-0067): hazırlayan onaylayamaz. Yayından hemen sonra yürürlüktedir. "Etkiyi gör" şunları söyler:

- her ürünün uyum durumunun ve kullanımının nasıl değişeceği;
- katalogdan çıkan ürünün kaç etkin hakkı uyum dışında kalacağı.

Tohum katalog sentetiktir: Windows Server Datacenter ve Standard, RHEL, SQL Server, Oracle Database, Microsoft 365. Ölçütleri kurumun sözleşmesine göre düzeltilmelidir (U10).

### 3. Kullanım okuma anında CMDB'den sayılır

Kullanım saklanmaz. Ölçütler:

| Ölçüt | Ne sayılır |
| --- | --- |
| `installation` | eşleşen CI |
| `core` | taşıyan bilgisayarın çekirdekleri (yazılımda "Runs on" ile çalıştığı sunucu); bilgisayar bir kez |
| `host` | farklı sanallaştırma sunucusu ("Virtualized by"); fiziksel sunucu kendisi |
| `host_core` | bu hostların çekirdekleri; host bir kez |
| `user`, `subscription` | CMDB'den sayılamaz |

Emekli CI sayılmaz.

### 4. Uyum dürüsttür

| Durum | Koşul |
| --- | --- |
| **Aşım** | Bilinen kullanım hakkı aşıyor. Kesindir: eksik veri ancak kullanımı artırır. |
| **Hakkı yok** | Hak 0, kullanım var. |
| **Sonuçsuz** | Kullanım hakkı aşmıyor, ama çekirdek bilgisi eksik ya da keşif kaynağının son çalışması sağlıklı değil (devre kesici; host ölçütünde sanallaştırma rolü de). Evren yanlış güvence vermez. |
| **Uyumlu** | Kullanım hakkı aşmıyor ve veri tam. Artan hak atıldır. |
| **CMDB'den ölçülemez** | Kullanıcı ve abonelik ölçütleri. |
| **Kullanım yok** | Hak da kullanım da yok. |

Hak sayımı için şu üçü birlikte gerekir:

- etkin durum;
- geçerlilik penceresi;
- kataloğun ölçütüyle aynı ölçüt.

Başka ölçütle girilmiş hak sayılmaz ve gerekçede söylenir.

### 5. Yetki

**Lisans yöneticisi** (`evren_license_manager`) okuyucuyu içerir. Entra uygulama rolü `Evren.LicenseManager`. İzinler `license/read` ve `license/write`.

Denetçi ve Konfigürasyon yöneticisi `license/read` ile okur. Okuyucu sekmeyi görmez.

Uyum sayıları kurum geneli bir hesaptır; ürün adı, sayı ve fark verir, CI adı vermez. `lisans.<ürün>` kapsamıyla CI listesine iniş kişinin okuma süzgeciyle yapılır.

### 6. Ekran ve API

**Ekran:** CMDB → Lisanslar.

- Tek cümle özet ve dört kart: hak yetmiyor, sonuç kesin değil, atıl hakkı olan ürün, süresi yaklaşan hak.
- Ürünler en büyük açık önce. Ürün paneli gerekçeyi, hakları ve kullanan CI'lara bağlantıyı gösterir.
- Haklar tablosu. Hak paneli geçmişi, düzenlemeyi ve emekliye ayırmayı gösterir.
- Haklar "Hak ekle…" ya da "CSV ile yükle…" ile girilir. CSV önce önizlenir.

**API:** `/api/v1/licenses` ve `/licenses/entitlements[/import[/preview]]`. Ayrıntı `docs/08`.

## İtirazlar ve yapılmayanlar

- **ServiceNow SAM'in tamamı kopyalanmadı.** Şunlar yapılmadı: yazılım modeli, `cmdb_sam_sw_install`, ayırma (allocation), sürüme göre değişen uzlaştırma tabloları ve yayıncı paketleri. Evren'de kurulum verisi zaten CI ve ilişkidir; ürün tanıma kurumun kataloğudur. Bu ayrıntının bakımı kurumda SAM uzmanı ister; ihtiyaç doğarsa ServiceNow SAM ya da ayrı bir SAM ürünü veri kaynağı olur (kural 8, kaynak rolü).
- **Yayıncı lisans kuralları birebir uygulanmadı.** Örneğin işlemci başına en az 8 ve sunucu başına en az 16 çekirdek gibi asgari sayılar ya da lisans hareketliliği uygulanmadı. Evren gerçek çekirdeği sayar. Asgari kurallı ürünlerde gerçek ihtiyaç daha yüksek olabilir; bu, ekranda ve kılavuzda yazar. Kurala ihtiyaç doğarsa katalog satırına "asgari çekirdek" alanı eklenir.
- **Soket ve sanal makine başı ölçüt yok.** Tohum sözlükte soket alanı yok; sanal makine başı ölçüt kurulum ölçütüyle karşılanır.
- **Kullanıcı ölçütü CMDB'den sayılmadı.** Kullanıcı ve abonelik sayısı Entra ve yayıncı portalındadır; Evren bunu tahmin etmez.
- **Lisans tutarı tutulmadı.** Maliyet ADR-0069'da CI maliyetidir. Sözleşme bedeli GRC Platformu ve finanstadır.
- **Kapsam (birim, ortam) ayrımı yapılmadı.** Haklar kurum genelidir. Birim bazında hak gerekirse katalog satırına kapsam eklenir.

## Sonuçlar

- Lisans uyumu CMDB'nin bugünkü verisiyle her açılışta yeniden hesaplanır. Çekirdek bilgisi eksik CI'lar "sonuçsuz" olarak görünür. Bu, kapsam ve kalite kurallarına iş çıkarır; istenen sonuçtur.
- Hak tablosu silinmez ve geçmişi değişmez; denetim kanıtıdır.

## 2. bölüm: GRC Platformu köprüsü (Z1.6b, göç 0070)

### Tedarikçi ve sözleşme kodları GRC'den doğrulanır

GRC Platformu'nda tedarikçi (`TED-…`) ve sözleşme (`SOZ-…`; tedarikçi, başlangıç, bitiş, ihbar süresi, durum) kayıtları
makine anahtarıyla okunabilir (`GET /api/tdr/suppliers`, `/api/tdr/contracts`; `tedarik/modules/core.py`).

- **Yansıma:** görev çalışanı bu listeleri saatte bir okur ve `sam.grc_supplier`, `sam.grc_contract` tablolarına yazar.
  Bu ikinci bir tedarikçi kütüğü değildir: Evren'de düzenlenmez, yalnız görev çalışanı yazar (makine anahtarı yalnız
  onda). API ve denetçi okur.
- **Bozulmaya karşı:** GRC boş liste döndürürse ya da okuma başarısız olursa önceki yansıma korunur ve hata
  `sam.grc_sync`'te görünür. Geçersiz kodlu kayıt atlanır.
- **Hak girişinde denetim (yansıma varsa):** GRC'de olmayan tedarikçi ya da sözleşme kodu reddedilir. Başka bir
  tedarikçinin sözleşmesi de reddedilir. Bu kurallar tek tek girişte de CSV ile yüklemede de geçerlidir.
- **Uyarı (engellemez):** şu durumlar hakta "GRC ile uyuşmuyor" olarak görünür:
  - tedarikçi askıda ya da ilişkisi bitmiş;
  - sözleşme süresi dolmuş, feshedilmiş ya da taslak;
  - hakkın bitişi sözleşmenin bitişinden sonra;
  - sözleşme kodu girilmemiş.
- **GRC bağlı değilse** denetim yapılmaz. Sayfa bunu açıkça yazar.

### LIS-01 kontrolü GRC'ye kanıt olarak gider

LIS-01, "hakkı kullanımı karşılamayan lisanslı ürün" kontrolüdür. Hazır kontrollere eklendi (CMDB-01…07, YZ-01/02
yanında). GRC kontrolüne bağlanınca sonucu, var olan aktarım akışıyla GRC'ye gider (ADR-0061).

- **Örnek kümesi:** hakkı ya da kullanımı olan ölçülebilir ürünler.
- **İstisna:** aşım ya da hakkı yok.
- **Kanıt:** ürün, ölçüt, hak, kullanım ve açık. CI adı yoktur.
- **Sonuç:**
  - Aşım varsa sonuç kesindir (`fail`).
  - Aşım yoksa ve veri eksik ürün varsa `inconclusive` (GRC ilkesi).
  - İkisi de yoksa `pass`; örnek kümesi boşsa `not_applicable`.

### Aşım ve süresi yaklaşan hak için görev

Politika (lisans kataloğu, "Görevler" bölümü; panelden): açık/kapalı, atanacak grup (destek grubu adı) ve süre.

Görev çalışanı iki tür görev açar. Aynı nedenle yalnız bir açık görev olur.

**Ürün görevi:** "aşım" ya da "hakkı yok" durumundaki ürün için.
- Hak yetince kendiliğinden kapanır.
- Veri eksikken ("sonuçsuz") kapanmaz: eksik veriyle "giderildi" denmez.

**Yenileme görevi:** bitişi uyarı süresine giren etkin hak için. Süresi ya politikadaki süredir ya da bitişe kalan gün
sayısı; hangisi kısaysa.
- Bitiş tarihi uyarı süresinin dışına çıkınca (yenilendi) kapanır.
- Hak emekliye ayrılınca iptal olur.

**Kapanış ve atama:**
- Görev çalışanı görevi yalnız `gov.close_license_task` işleviyle kapatır. Görev kararı sütunlarına yazma yetkisi
  yoktur.
- Yenileme görevinde kararı işlev kendisi verir.
- Ürün görevinde kullanım CMDB'den Python'da hesaplanır. İşlev, görev çalışanının "giderildi" kararını sabit notla
  uygular. Bu, maruziyet görevinden (ADR-0062) zayıf bir güvencedir. Lisans verisi kısıtlı değildir ve hesabın SQL'e
  taşınması bakım yükünü ikiye katlardı.
- Grup bulunamazsa görev atanmamış açılır.

### Table API'de `alm_license`

ServiceNow adlarıyla okunur (`/api/now/table/alm_license`). Okumak için lisans izni gerekir (Lisans yöneticisi, Denetçi,
Konfigürasyon yöneticisi). GRC Platformu'nun tedarikçi sayfası, bir tedarikçinin haklarını
`supplier=TED-…` süzgeciyle buradan okuyabilir.

Kullanım ve uyum Table API'de yoktur. Bunlar türetilmiş değerdir; LIS-01 kanıtı ya da `/api/v1/licenses` ile alınır.

### İtirazlar

- **GRC'ye yazılmaz.** Evren GRC'deki tedarikçi ya da sözleşme kaydını değiştirmez. Eksik kod GRC'de açılır.
- **Sözleşme bitişi Evren'de görev açmaz.** Sözleşmenin yenilenmesi GRC'nin sürecidir. Evren yalnız hakkın bitişi için
  görev açar ve hak sözleşmeden sonra bitiyorsa uyarır.
- **Bildirim ayrı bir kanal değil.** Görev, görev kanalıyla (Evren ya da ServiceNow) ve var olan bildirim merkezinden
  gider.
