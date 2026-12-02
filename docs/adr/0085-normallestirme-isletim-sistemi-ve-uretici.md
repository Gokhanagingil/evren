# ADR-0085: Normalleştirme — işletim sistemi kataloğu ve üretici adının şirket kaydına çözülmesi

- Durum: Kabul edildi
- Tarih: 02.12.2026
- Karar verenler: Mimari (C1.4; plan F1-35)

## Bağlam

Proje sahibinin tespiti: ServiceNow işletim sistemini bilgisayar kaydında serbest metin olarak tutar (`cmdb_ci_computer.os`,
`os_version`, `os_service_pack`). Ayrı bir işletim sistemi tablosu yoktur. Bu nedenle "hangi işletim sisteminde kaç makine
var, hangilerinin desteği bitiyor" sorusu yazım farklarına takılır. ServiceNow'da bu sorunun karşılığı SAM'deki keşif
modeli normalleştirmesidir: kaynağın yazdığı model tabloda kalır, yanına yayıncı, ürün, sürüm ve sürüm türü yazılır.
Kaynak: [Discovery models and software installations](https://www.servicenow.com/docs/r/zurich/it-asset-management/software-asset-management/c_DiscoveryModels.html).

İncelemede benzer bir eksik bulundu. `manufacturer`, ServiceNow'da şirket tablosuna (`core_company`) başvurudur, ama keşif
araçları üreticiyi metin olarak gönderir ("HPE", "VMware, Inc.", "Dell Inc."). Uzlaştırıcı bu metni tip uyumsuzluğu
sayıp düşürüyordu. Sonuç olarak demo verisinde hiçbir CI'ın üreticisi yoktu.

## Karar

1. **Kurum politikası:** `metadata/normalization.yaml` (Politikalar → Normalleştirme; değişiklik setiyle, ADR-0067).
   - **İşletim sistemleri:** yayıncı, aile, sürüm, tür (sunucu, istemci, sanallaştırma) ve yaşam sonu ürünüyle bağ.
     Eşleme düzenli ifadesizdir: aranan metin harf ve rakamlarla karşılaştırılır; sürüm öneki isteğe bağlıdır.
   - **Sürüm türleri:** aile başına (Windows Server: Datacenter, Standard, Essentials).
   - **Üretici takma adları:** kaynağın yazdığı ad → şirket kaydının adı.
2. **İşletim sistemi okuma anında eşlenir** (`evren_core.normalization`). Golden record'daki alan kaynağın yazdığı gibi
   kalır (ServiceNow ile aynı). Katalog değişince hemen bütün CI'lara yansır. Python ve SQL eşlemesi aynı anlamdadır.
   Eşleme üç kademelidir:
   - Adda sürüm yazan koşul kazanır.
   - Yoksa sürüm alanına bakılır.
   - O da yoksa yalnız aile tanınır ("sürüm belirsiz").
   Ad ile sürüm alanı farklı sürüm gösteriyorsa kayıt ayrıca "çelişen" sayılır.
3. **Üretici adı uzlaştırıcıda çözülür.** Sıra: takma ad, sonra şirket adının karşılaştırma anahtarı (küçük harf, yalnız
   harf ve rakam, sondaki şirket türü eki atılır: "Dell Inc." = "Dell"). Üretici işaretli kayıt önceliklidir.
   - Birden çok kayda uyan ad çözülmez: yanlış bağ kurmaktansa boş bırakılır.
   - Çözülemeyen değer gerekçesiyle `_dropped` altında kalır.
   - Kaynağın yazdığı ad, kazananın kaydında `normalized_from` olarak tutulur ("bu değer nereden geldi?").
4. **Yeni eşleme var olan CI'lara yansır.** Takma ad ya da şirket kaydı değişince (iz `norm:manufacturer`) uzlaştırıcı
   yalnız üreticisi çözülemeyen CI'ları yeniden uzlaştırır. Bunun için K1.5'in yeniden uzlaştırma işi "düşürülen alan"
   kapsamını taşır (göç 0082: `meta.rule_rollout.dropped_attr`).
5. **Arayüz ve API:**
   - CMDB → İşletim sistemleri (`/api/v1/operating-systems`): aile → sürüm, makine sayısı, sürüm türü, destek, eşlenmeyen
     yazımlar, çözülemeyen üreticiler (en yakın şirket kaydı önerisiyle).
   - CI listesinde ayrıntıya iniş kapsamları: `isletim-sistemi.<satır>`, `-eslenmemis`, `-celiskili`, `-bos`,
     `uretici-cozulemedi`.
   - CI panelinde işletim sistemi satırı.
   - Öznitelik güveni üreticiyi ad anahtarıyla karşılaştırır: kimlik ile ad farkı çelişki sayılmaz.

## Değerlendirilen seçenekler

- **Golden record'a normalleştirilmiş işletim sistemi alanı (başvuru) yazmak:** sorgu kolaylaşırdı. Ancak katalog her
  değiştiğinde bütün bilgisayarların yeniden uzlaştırılması gerekirdi. Üstelik ServiceNow replikasında karşılığı olmayan
  bir alan oluşurdu. Okuma anında eşleme on binlerce makinede de hızlı (gruplanmış sayım); bu seçenek reddedildi.
- **İşletim sistemini ayrı CI sınıfı ve ilişki olarak modellemek:** ServiceNow'da yok, replikayla eşlenemez; reddedildi.
- **Üretici için yalnız ad eşleşmesi (takma adsız):** "HPE" gibi kısaltmalar çözülmezdi; takma ad kataloğu eklendi.
- **Yaşam sonu kataloğunun eşlemesini işletim sistemi kataloğuna taşımak:** iki katalog bugün ayrı tutuluyor; bağ, yaşam
  sonu ürün kimliğiyle kuruluyor. Birleştirme ileride değerlendirilir.

## Sonuçlar

- Konfigürasyon yöneticisi yeni bir yazımı ya da işletim sistemini panelden ekler; kod değişmez.
- Demo verisinde Ankara'daki eski sunucular "Hewlett-Packard" yazar. Takma ad eklenene kadar çözülemeyen örnek olarak
  görünür.
- Yaşam sonu kataloğu ile işletim sistemi kataloğu iki ayrı politikadır. İşletim sistemi satırına yaşam sonu ürünü
  bağlanmazsa destek durumu "bilinmiyor" görünür.
- Bilinen sınır: sürüm türü yalnız adda geçen sözcükten anlaşılır. Kaynak türü ayrı alanda gönderiyorsa (BMC
  `os_edition`) eşlemesi ileride eklenir. Gerçek kaynak verisiyle kabul U10'dadır.
