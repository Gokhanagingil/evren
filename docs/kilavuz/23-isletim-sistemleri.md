# İşletim sistemleri

[Ana veriler → İşletim sistemleri](#/ana-veriler/isletim-sistemleri) sekmesi hangi işletim sisteminde kaç makine çalıştığını ve hangilerinin desteğinin bittiğini gösterir. CMDB okuyabilen herkes görür; yalnız görme yetkiniz olan makineler sayılır.

## Neden katalog?

ServiceNow işletim sistemini serbest metin tutar. Kaynaklar aynı sürümü farklı yazar: "Microsoft Windows Server 2019 Datacenter", "WindowsServer2019". Evren kaynağın yazdığını değiştirmez; bir kataloğa eşler: yayıncı, aile, sürüm ve sürüm türü (Datacenter, Standard…). Destek bitişi yaşam sonu kataloğundan gelir.

## Sekmeyi okumak

- **Aileler:** her sürümün makine sayısı ve destek durumu. Sürüme tıklayın: o makinelerin listesi açılır.
- **Eşlenmeyen:** katalogda olmayan yazım. Ya yeni bir işletim sistemidir ya da bilinen sürümün başka yazımı.
- **Adı ile sürümü çelişen:** adda bir sürüm, sürüm alanında başka bir sürüm var. Kaynağı düzeltin; Evren adı esas alır.
- **Girilmemiş:** işletim sistemi bilinmiyor; keşif kapsamını denetleyin.

CI panelinde de işletim sisteminin katalogdaki adı, sürüm türü ve varsa çelişki görünür.

## Kataloğa satır eklemek

Politika yöneticisi: **Yönetim → Politikalar → Normalleştirme → İşletim sistemleri → Ekle**.

- Adda sürüm yazıyorsa ("Rocky Linux 9.3") aranan metin "rocky linux 9" olur.
- Ad yalnız aileyse ("Rocky Linux") aranan metin "rocky linux", sürüm öneki "9" olur.
- Destek bitişi için yaşam sonu kataloğundaki ürünü seçin.

Değişiklik onaylanıp yayınlanınca hemen geçerlidir.

## Üretici adları

Keşif üreticiyi metin olarak gönderir ("HPE", "Dell Inc."). Evren bunu şirket kaydına bağlar: adı uyan kayda ya da takma ada göre. Çözülemeyen ad boş kalır ve bu sekmede, varsa öneriyle sayılır. **Üretici takma adları**'na ekleyin ("Hewlett-Packard" → "Hewlett Packard Enterprise"). Yayınlanınca bu CI'lar hemen yeniden uzlaştırılır.
