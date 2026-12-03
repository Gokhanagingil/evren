# Değişiklik, risk ve "ya şöyle olursa?"

Bu konu değişiklikten önce ve sonra kullanılan üç ekranı anlatır: [Değişiklikler](#/degisiklikler), değişiklik planı taslağı ve [Senaryo](#/senaryo). Hepsi CMDB'deki ilişkilerden ve hizmetlerin iş kritikliğinden hesaplanır; hiçbiri ServiceNow'a yazmaz.

**Değişiklikler ve plan taslağı devredildi (ADR-0095).** Değişikliğin riskine, onayına ve planına ITSM karar verir; bu iki ekran Evren'de kapalıdır. CI panelindeki son değişiklikler ("ne değişti?"), yetkisiz değişiklik tespiti ve [Senaryo](#/senaryo) Evren'de kalır.

## Değişiklikler ve riskleri

[Değişiklikler](#/degisiklikler) sekmesi yaklaşan değişiklikleri risk düzeyiyle gösterir. Bir satırı açın: riskin nedenleri, etkilenen hizmetler ve çakışan değişiklikler görünür.

- Risk, değişikliğin dokunduğu en kritik hizmetten başlar.
- Acil değişiklik, aynı CI'da veya aynı hizmette aynı saatte başka bir değişiklik ve yakın zamandaki yetkisiz değişiklikler riski yükseltir.
- Dondurma döneminde risk en az Yüksek olur.
- Onay gerekirken onaysız planlanan değişiklik **Onay eksik** olarak görünür. Evren değişikliği onaylamaz; ServiceNow'daki onay kurum kurallarıyla karşılaştırılır.

**Son 30 günde kapanan** görünümünde Evren planla gözlemi karşılaştırır: keşfin gördüğü değişiklikler planlı CI'larda mı, yoksa plana bağlı başka bir CI'da da yetkisiz bir değişiklik mi var?

Bir olayı incelerken CI panelindeki **Ne değişti? (son 72 saat)** bölümüne bakın: CI'da ve bağımlı olduğu CI'larda son 72 saatte ne değiştiği orada.

Dondurma takvimi, risk eşikleri ve onay kuralları kurum politikasıdır: [Kurum politikaları](kilavuz:politikalar).

## Değişiklik planı taslağı

Değişikliği açmadan önce Değişiklikler sekmesindeki **Plan taslağı oluştur**'a ya da CI panelindeki **Değişiklik planı**'na basın. CI'ları, pencereyi ve türü seçin. Evren şunları yazar:

- kesilecek ve kapasite kaybıyla çalışacak hizmetler;
- risk, onay, dondurma ve çakışmalar; örtüşme varsa en yakın uygun pencere;
- kümede aynı anda en çok kaç üyenin bakımda olabileceği (uygulama sırası);
- ön kontroller, bildirim ve doğrulama;
- bilinmeyenler: hizmete bağlı olmayan CI gibi.

**ServiceNow'a aktarım** bölümündeki metinleri değişiklik formuna kopyalayın; Evren ServiceNow'a yazmaz. Uygulama ve geri dönüş adımlarını ekibiniz yazar.

## Ya şöyle olursa?

[Senaryo](#/senaryo) sekmesinde bir veya birkaç CI ya da bir konum seçip **Simüle et**'e basın. Evren hangi hizmetlerin kesileceğini, hangilerinin yalnız kapasite kaybedeceğini gösterir. Bir kümenin bir düğümü düşerse küme ve ona bağlı hizmet çalışmaya devam eder; kümenin bütün düğümleri düşerse hizmet kesilir.

- Her hizmetin altında **Neden** satırı ve zincir vardır: hangi CI düştü, hizmete hangi yoldan ulaştı.
- **Güvenilirlik** sonucun ne kadar sağlam olduğunu söyler. Senaryodaki CI'ların çoğu hiçbir hizmete bağlı değilse güvenilirlik düşüktür, çünkü onların etkisi bilinmez.
- **Ne yapmalı?** kime haber vereceğinizi ve hangi veri eksiğini gidereceğinizi gösterir.
- **Temizle** ekranı sıfırlar.

Bir hizmetin panelinde **Tek hata noktaları** bölümü, tek başına düştüğünde hizmeti kesen CI'ları gösterir. Bölüm "yedeklilik modellenmemiş olabilir" diyorsa CMDB'de küme bilgisi eksik olabilir. Hangi grubun en az kaç üyeyle çalışacağı [yedeklilik politikasındadır](#/politikalar/redundancy).

## Teknik ayrıntı

- [Değişiklik zekâsı (karar kaydı)](belge:adr/0065-degisiklik-zekasi)
- [Ya şöyle olursa? (karar kaydı)](belge:adr/0066-ya-soyle-olursa)
- [Operasyon yardımcısı ve değişiklik planı taslağı (karar kaydı)](belge:adr/0075-operasyon-yardimcisi)
- [Yetkisiz değişiklik tespiti (karar kaydı)](belge:adr/0025-yetkisiz-degisiklik-tespiti)
