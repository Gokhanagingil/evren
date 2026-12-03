# ServiceNow ile birlikte çalışmak

Geçiş döneminde Evren ana kayıttır, ServiceNow CMDB'si onun kopyasıdır (replika). ServiceNow'daki iş akışları, iş kuralları ve formlar değişmez; Evren ServiceNow'a yalnız standart yollardan yazar.

## ServiceNow Replikası

[ServiceNow Replikası](#/replika) Evren'in kayıtlarını ServiceNow'a gönderir. Replika, yeni bir ürün gibi önce **gölge** modda çalışır: ServiceNow'a yazılmaz, eşleşme denenir. Çelişki yoksa Konfigürasyon yöneticisi **Modu değiştir…** ile **etkin** moda geçer.

- **Karar bekleyen:** ServiceNow bir kaydı beklenenden başka bir kayıtla eşleştirirse yazılmaz. Satırı açın: **Kabul et…** (ServiceNow kaydı doğru, CI ona bağlanır), **Dışarıda tut…** (bu CI ServiceNow'a gönderilmez) ya da **Yeniden dene…**.
- **Toplu değişiklik freni:** bir turda çok sayıda değişiklik gidecekse Evren durur ve **Onayla…** ister. Sınır sayfadaki "Tur başına en çok değişiklik" ayarıdır.
- **Son replika çalışmaları:** her turda kaç kaydın gittiği, kaçının eşit olduğu ve hatalar.

## ServiceNow'da elle yapılan değişiklikler

Geçiş döneminde ServiceNow'da elle yapılan değişiklikleri Evren çeker:

- Alanı ServiceNow yönetiyorsa (ör. destek grubu) değer Evren'e alınır.
- Alanı başka bir kaynak yönetiyorsa (ör. keşfin bildirdiği işletim sistemi) Evren'in değeri ServiceNow'a yeniden yazılır.

İkisi de CI panelinde **ServiceNow'da elle değişiklikler** bölümünde ve replika sayfasının özetinde görünür. Evren, henüz çekmediği bir değişikliğin üzerine yazmaz.

## ServiceNow'dan okunanlar

- **Referans verileri:** departman, şirket ve maliyet merkezi ServiceNow'dan gelir. Kişi, destek grubu ve grup üyeliği kurum dizini bağlanana kadar ServiceNow'dan gelir; bağlanınca dizinden gelir ve ServiceNow'un kişisi aynı kimlikle dizine devralınır. Evren'de girilmez; konum tek istisnadır: yetkili kaynağı Evren'dir, [Referans verileri](kilavuz:referans-verileri) sayfasında girilir ve onaylanır.
- **Replikada kişi ve grup:** ServiceNow'a giden CI'da kişi ve grup alanı ServiceNow'daki karşılıkla yazılır. Dizinde doğan kişinin karşılığı aynı kullanıcı adlı ServiceNow kaydıdır; eşlenmiş grubun karşılığı ServiceNow'daki takma adıdır. Karşılık yoksa alan gönderilmez ve CI'ın atlanan alanlarında görünür.
- **Değişiklik kayıtları:** onaylı değişiklikler okunur; keşfin gördüğü bir değişikliğin kaydı yoksa [yetkisiz değişiklik](kilavuz:anomaliler) açılır.
- **Görevler:** yönetişim görevleri ServiceNow'da açılabilir; kanalın Evren'e devri: [Yönetişim görevleri](kilavuz:gorevler).

## ServiceNow'u okuyan ve ServiceNow'a yazan eski araçlar

ServiceNow CMDB'sini Table API ile okuyan betikler Evren'i aynı biçimle okuyabilir. Betiğin adresi ve kimliği değişir; sorgu ve yanıt aynı kalır. Betik yalnızca kendi kimliğine verilen yetkiyle görür; "yalnız doğrulanmış veri" süzgeci de vardır.

ServiceNow'a IRE ile veri yazan araçlar aynı yükü Evren'e gönderebilir. Araç önce bir veri kaynağı olarak tanımlanır ve verisi diğer kaynaklar gibi uzlaştırmadan geçer.

## Teknik ayrıntı

- [ServiceNow geçişi](belge:05-servicenow-gecisi)
- [ServiceNow replikası (karar kaydı)](belge:adr/0042-servicenow-replikasi)
- [ServiceNow'da elle değişiklikler (karar kaydı)](belge:adr/0051-servicenow-elle-degisiklikler)
- [ServiceNow uyumlu Table API (karar kaydı)](belge:adr/0044-servicenow-uyumlu-table-api)
- [IRE uyumlu alım ucu (karar kaydı)](belge:adr/0045-ire-uyumlu-alim-ucu)
