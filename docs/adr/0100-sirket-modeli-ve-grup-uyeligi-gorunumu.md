# ADR-0100: Şirket modeli (müşteri bayrağı, üst şirket) ve grup üyeliği görünümü

- Durum: Kabul edildi
- Tarih: 03.12.2026
- Karar verenler: Mimari (M1.3, F1-46; ADR-0095 eki: şirket bugün ServiceNow'dan, müşteri bayrağıyla)

## Bağlam

- **Şirket tablosunda müşteri bilgisi yoktu.** Proje sahibi müşterilerin dış müşteri olduğunu ve müşteri personelinin
  Evren'e gireceğini söyledi. Müşteri ayrımı (T1) "bu CI hangi müşterinin?" sorusunu şirket kaydından yanıtlayacak.
  Bunun için şirketin müşteri olup olmadığı ve hangi şirket grubuna ait olduğu bilinmeli.
- **Grup üyeliği görünmüyordu.** C1.9d'den beri ServiceNow'dan alınıyordu ama yalnız Kullanıcılar ekranında sayı olarak
  görünüyordu. Proje sahibi bir grubun kimlerden oluştuğunu göremedi.

## Karar

### 1. Şirkette `customer` ve `parent`

ServiceNow `core_company` tablosundaki iki alan, adları değişmeden alınır:

- `customer`: evet/hayır.
- `parent`: aynı tabloya başvuru, yani üst şirket.

Alan adları herkese açık kaynaklarla karşılaştırıldı:

- [Companies alan açıklaması](https://www.servicenow.com/community/sam-forum/companies-table-fields-clarification/m-p/3018711)
- [customer alanının kullanımı](https://www.servicenow.com/community/now-platform-forum/company-customer-field-intended-use-and-other-quandries/m-p/1073100)
- [core_company parent alanı](https://www.servicenow.com/community/itsm-forum/difference-between-quot-parent-quot-field-in-core-company-and/td-p/647408/page/2)

Kurum örneğinin sözlüğünden ayrıca doğrulanacaklar listesine (F0-07) girer.

- **Kaynak ve yazım.** Şirketin yetkili kaynağı bugün ServiceNow'dur; ileride CRM olacaktır. Evren bu alanları alır,
  değiştirmez (kural 13).
- **Eski kayıtlar.** Müşteri bayrağı öntanımla "hayır"dır; ServiceNow'da da öyledir. Referans alımında boş gelen
  evet/hayır alanı yazılmaz: bayrağı göndermeyen eski kayıt sütunu boşaltmaz.
- **Kısıt.** Şirket kendi üst şirketi olamaz (tablo kısıtı).
- **Görünürlük.** Table API alanları ServiceNow biçimiyle döner (`parent` başvuru bağlantısıyla). Referans verileri
  ekranında şirket sütunlarında görünür.

### 2. Grup → üyeler

Referans verileri ekranında grup panelinde üyeler listelenir. Her satırda ad, kullanıcı adı, etkinlik ve üyeliğin kaynağı
yer alır. Uç: `GET /api/v1/refdata/sys_user_group/{id}/members`.

- ServiceNow üyeliği iş yönlendirmesi içindir ve rol vermez (C1.9d); ekranda bu ayrım görünür.
- Kişisel veri en azda tutulur: e-posta dönmez.
- Okuma, referans verisi okumasıyla aynı izne bağlıdır.

Kişi → gruplar yönü Kullanıcılar ve Roller'deki kişi panelinde zaten vardı.

## Değerlendirilen seçenekler

1. **Müşteriyi ayrı bir Evren tablosunda tutmak.** Ana veri Evren'de oluşturulmaz (kural 13); müşteri bilgisi şirket
   kaydının bayrağıdır. Reddedildi.
2. **Müşteri hesabı (`customer_account`, CSM).** Müşteri hizmetleri modülüne ait bir tablodur ve kurumda kullanımı
   belli değildir. Proje sahibi şirketin ServiceNow'dan geleceğini söyledi. CRM gelince ADR-0009 deseniyle kaynak
   değişir. Şimdilik reddedildi.

## Sonuçlar

- T1 müşteri ayrımı CI'ın `company` alanını, şirketin müşteri bayrağını ve üst şirket zincirini kullanabilir.
- Grup üyeliği görünür olur; atama, sahiplik ve yetki koşullarındaki grup kararları denetlenebilir.

## Bilinen sınırlar

- Üst şirket zinciri derinliği ve döngüsü (A → B → A) alımda denetlenmez; yalnız kendine başvuru engellenir. T1 zinciri
  okurken döngüyü sınırlar.
- Müşteri bayrağı ServiceNow'da girilmemişse Evren'de "hayır" görünür. Müşteri listesi kurumdan doğrulanmalıdır (docs/14).
- Üyelik listesi 1000 kişiyle sınırlıdır.
