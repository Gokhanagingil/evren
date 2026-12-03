# Maruziyet

**Devredildi (ADR-0095).** Maruziyet önceliklendirmesi ve görevleri GRC uygulamasının işidir; bu sayfa Evren'de kapalıdır. Evren GRC'ye CI'ı, iş kritikliğini, hizmet zincirini ve uç nokta kaydının CI eşlemesini verir. Aşağıdaki anlatım başvuru içindir.

[Maruziyet](#/maruziyet) sayfası güvenlik ekibinin "hangi sunucu önce" sorusunu cevaplar. Uç nokta güvenliği verisini, CI'ın taşıdığı iş hizmetinin kritikliğiyle birleştirir. Sayfadaki veriler kısıtlıdır: yalnız **Güvenlik okuyucu** ve **Denetçi** görür, her açılış denetim izine yazılır. Başka rollere sekme görünmez.

## Kademe

Her CI için uç nokta güvenliği duruşundan tek bir kademe hesaplanır:

- **Kritik:** kritik zafiyet var, maruziyet veya risk de yüksek.
- **Yüksek:** maruziyet ya da risk yüksek, ya da kritik zafiyet var.
- **Orta:** maruziyet ya da risk orta, ya da yüksek zafiyet var.
- **Düşük** ve **yok:** bilinen ve düşük ya da temiz.
- **Bilinmiyor:** veri yok. Örneğin zafiyet okuma izni verilmemiş olabilir. Bu durum "temiz" sayılmaz.

Yedi günden eski gözlem **bayat** sayılır; listede yer almaz ve karara girmez.

## Listeyi okumak

Liste önce kademeye, sonra önceliğe göre sıralanır. Öncelik, CI'ın taşıdığı en kritik iş hizmetinden gelir: ödeme hizmetini taşıyan yüksek kademeli sunucu, hizmet bağı olmayan sunucudan öndedir. **Gösterilen kademe** ile düşük kademeleri de görebilirsiniz.

Bir satıra tıklayın veya Tab ile gelip Enter'a basın. Sağda şunlar açılır:

- duruş: maruziyet, risk, kritik ve yüksek zafiyet sayısı, gözlem anı;
- iş etkisi: taşıdığı hizmet ve iş kritikliği, sahip, destek grubu;
- görev: numara, sorumlu, son tarih.

Esc paneli kapatır.

## Görevler kendiliğinden açılır ve kapanır

Kademesi **yüksek ve üstü** olan CI'ın sahibine "Güvenlik bakımı gerekiyor" görevi açılır. Görevde düzey, puan, zafiyet sayısı veya CVE yer almaz; görev ServiceNow'a, e-postaya ve Teams'e de bu genel metinle gider. Görevin süresi önceliğe göre kısalır: kritikte en çok 7, yüksekte 14 gün.

Bakım yapılınca bir sonraki taramada kademe düşer ve görev kendiliğinden kapanır. Sahip görevi "Bakım yapıldı" diye kapatır ama tarama hâlâ bakım gerektiğini gösterirse görev yeniden açılır. "Reddedildi" derse, CI'ın sorumlusu değişene kadar aynı kişiye görev açılmaz.

Uç nokta güvenliği kaynağının son çalışması sağlıklı değilse sayfanın üstünde uyarı görünür. Bu durumda görev açılmaz ve kapanmaz, çünkü eksik veriyle karar verilmez.

## Risk kabulü

Riski kabul etmek (bir zafiyeti bilerek bir süre açık bırakmak) zafiyet yönetimi aracında yapılır. Evren'de ayrı bir istisna tutulmaz. Araçtaki istisna maruziyete yansıyınca kademe düşer ve görev kapanır.

## GRC Platformu'na giden

GRC kontrolü **CMDB-07 Yüksek maruziyetli sunucu** yalnız sayıları gönderir: kaç sunucu incelendi, kaçı eşikte, kaç görev açık veya süresi geçti. CI listesi gitmez. Kaynak verisi eksikse sonuç "kesin değil" olur. Kontrol [GRC kontrolleri](#/kontroller) sayfasında GRC'deki bir otomatik kontrole bağlanır.

## Teknik ayrıntı

- [Maruziyet yönetimi (karar kaydı)](belge:adr/0062-maruziyet-yonetimi)
- [API ve entegrasyon sözleşmesi](belge:08-api-ve-entegrasyon)
- [Güvenlik ve tehdit modeli](belge:06-guvenlik)
