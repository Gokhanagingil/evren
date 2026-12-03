# Kurum politikaları

[Politikalar](#/politikalar) sayfası kurumun karar verdiği bütün eşik, süre ve katalogları tek yerde gösterir. Politikaları **Politika yöneticisi** değiştirir; değişikliği bir kişi hazırlar, başka biri onaylar. CMDB okuyabilen herkes politikaları görür.

## Hangi politikalar var?

| Politika | Ne belirler |
| --- | --- |
| Değişiklik politikası | Dondurma takvimi, risk eşikleri, hangi riskte kimin onaylayacağı |
| Görev önceliği | Hizmet kritikliği × kural önemi → öncelik ve görev süresi |
| Maruziyet | Güvenlik bakımı görevinin eşiği ve süreleri |
| Öznitelik güveni | Değerin ne zaman doğrulanmış, zayıf ya da çelişkili sayılacağı |
| Yedeklilik | Küme ve grupların en az kaç üyeyle çalışacağı |
| Sahiplik onayı | Onayın ne sıklıkla isteneceği |
| Saklama | Değişim geçmişinin çevrimiçi ve arşivde ne kadar tutulacağı |
| Yaşam sonu kataloğu | Ürünlerin destek bitişleri, kurumun ek sözleşmeleri |
| Normalleştirme | İşletim sistemi kataloğu ve üretici takma adları |
| CMDB'ye alma | Kaynaktan gelen hangi kayıtların CI olmayacağı ya da ancak belli bir süre görülmeye devam ederse CI olacağı ([Kural merkezi](kilavuz:kurallar)) |
| Maliyet | Para birimi ve maliyetin anlamı |
| Yapay zekâ yönetişimi | Kullanımların durumu, onaylı modeller, etki değerlendirmesi |
| Lisans kataloğu | Ürünün CMDB'de nasıl tanınacağı ve ölçütü |
| Eğilim anomalileri | Sağlık düşüşü ve kaynak azalması eşikleri |
| İş süresi hedefleri | Yanıt ve çözüm süreleri, mesai takvimi, resmî tatiller |
| Platform uyarıları | Uyarıların önemi, eşiği ve süresi |

## Bir politikayı değiştirmek

1. Politikayı açın, bölümün yanındaki **Düzenle…** düğmesine basın.
2. **Etkiyi gör** iki şey gösterir: değişen değerleri önce ve sonra yan yana, ve neyin etkileneceğini (açık görev, CI, değişiklik, uyarı sayısı).
3. **Taslak oluştur** ile değişiklik seti açın ve onaya gönderin.
4. Başka bir Politika yöneticisi onaylayıp yayınlayınca değer bütün servislerde hemen geçerli olur.

Saklama süresini kısaltmak geri alınamaz: eski dönemler daha erken arşivlenip kaldırılır. Bu yüzden onaylayan gerekçe yazar.

Sınıf eşlemesi, onay kapsamı ve hukuki dayanak gibi yapısal alanlar panelde **Dosyada düzenlenir** diye görünür. Onlar dosyada, sürüm kontrolüyle değişir.

## Dondurma takvimi ve onay kuralları

[Değişiklik politikası](#/politikalar/change_risk) sayfasında dondurma dönemi ekler, değiştirir veya kaldırırsınız; risk düzeyine göre onay gerekip gerekmediğini ve hangi grubun onaylayacağını, risk eşiklerini belirlersiniz. **Etkiyi gör** yaklaşan değişikliklerin riskinin nasıl değişeceğini gösterir.

Bu kurallar iki yerde kullanılır: ServiceNow'daki değişikliklerin onayı karşılaştırılır ([Değişiklik ve risk](kilavuz:degisiklikler)), Evren'deki değişiklik kayıtları ise Yetkilendirme'ye girince bu kurala göre onaya gider ([Süreç kayıtları](kilavuz:kayitlar)).

## Teknik ayrıntı

- [Politikaların panelden yönetimi (karar kaydı)](belge:adr/0067-politikalarin-panelden-yonetimi)
- [Değişiklik setleri (karar kaydı)](belge:adr/0015-degisiklik-setleri-git-ile-yayin)
