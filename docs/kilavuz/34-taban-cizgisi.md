# Taban çizgileri

[Taban çizgileri](#/taban) bir kapsamın onaylanmış hâlini saklar ve bugünle karşılaştırır. Örnek: bordro hizmetinin sunucuları değişiklik penceresinden önce nasıldı, pencereden sonra ne değişti, her değişiklik onaylı mıydı?

## Taban almak

Tabanı Konfigürasyon yöneticisi ya da Veri sorumlusu alır.

1. **Yeni taban…** düğmesine basın ve bir ad verin.
2. Kapsamı seçin:
   - **Sınıf:** bir sınıf ve bütün alt sınıfları (ör. Linux sunucuları).
   - **Hizmet:** bir hizmet ve ona dayanan bütün CI'lar (aşağı zincir).
   - **Sorgu:** ServiceNow sorgusu (ör. `used_for=Production`), isteğe bağlı bir sınıf içinde.
3. **Kapsamı denetle** kaç CI'ın gireceğini söyler. Ardından **Tabanı al** düğmesine basın.

Bütün CMDB taban olmaz. Bir taban en çok 10.000 CI içerir; daha geniş kapsamı parçalara bölün. Emekli CI'lar tabana girmez.

## Onay

Tabanı alan kişi onaylayamaz. Başka bir Konfigürasyon yöneticisi tabanı açar ve **Onayla…** düğmesine basar. Onay değişmez. Taban gerekmediğinde **Emekliye ayır…** ile listeden kalkar; silinmez.

## Karşılaştırmak

Tabanı açın, **Bugün** ya da başka bir taban seçin ve **Karşılaştır** düğmesine basın. Sonuçta şunlar görünür:

- Kapsama eklenen ve kapsamdan çıkan CI'lar.
- Değişen alanlar: tabandaki değer, şimdiki değer ve **neden**.
- Eklenen ve kalkan ilişkiler.

Neden sütunu değişikliğin nereden geldiğini söyler:

- **Onaylı değişiklik CHG…:** değişiklik denetimi bu değişikliği onaylı bir değişiklik kaydıyla eşledi.
- **Yetkisiz değişiklik:** onaylı kaydı olmayan değişiklik; [Anomaliler](#/anomaliler) ekranında da görünür.
- **Elle düzenleme:** kimin yaptığıyla.
- **Kaynak bildirdi:** keşif kaynağı yeni değeri getirdi; bu alan değişiklik denetiminde izlenmiyor.

Sonucu **CSV olarak indir** ile denetçiye ya da değişiklik kaydına ekleyebilirsiniz. Okuma yetkiniz dışındaki CI ve alanlar gösterilmez, yalnız sayılır.

## İçerik nasıl doğrulanır?

Taban az yer kaplar: yalnız an, kapsam, üyeler ve içeriğin özeti saklanır. İçerik gerektiğinde değişim geçmişinden kurulur ve özetle karşılaştırılır. Özet tutmazsa ekran açıkça uyarır: geçmişte kaydı olmayan bir değişiklik var demektir (ör. veritabanında elle yapılmış). Bu durumda fark yine gösterilir ama kanıt olarak kullanılmamalı.

Değişim geçmişi belli bir süre çevrimiçi tutulur. Bu sınıra yaklaşan tabanın sıkıştırılmış kopyasını sistem kendiliğinden alır; bir şey yapmanız gerekmez.

## Teknik ayrıntı

- [Taban çizgisi (karar kaydı)](belge:adr/0104-taban-cizgisi)
- [Zaman içinde sorgu (karar kaydı)](belge:adr/0031-iliski-yasam-dongusu-ve-zaman-icinde-sorgu)
