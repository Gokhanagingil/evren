# Yönetişim görevleri

> Taslak. Tek seferlik görev, zamanlanmış kampanyalar, kurala bağlı görevler ([CMDB sağlığı](kilavuz:saglik)), görevleri izleme ve görev kanalı hazır. Kılavuz içeriği ekranlar oturduktan sonra tamamlanacak (F1-27).

Evren, verinin güncel kalması için sorumlulara görev açar:

- **Zamanlanmış görevler (kampanyalar):** örneğin uygulama sahiplerine her çeyrek veri güncelliği teyidi veya erişim gözden geçirme.
- **Kural görevleri:** örneğin hiçbir uygulama veya sunucuyla ilişkisi olmayan bir veritabanı bulunduğunda, veritabanının sahibine görev.

Görevler ServiceNow'da veya Evren'in kendi görev ekranında açılır; karar her durumda Evren'de verilir. Tanımlar [yönetim panelinden](kilavuz:yonetim-paneli) yapılır.

Görev listesi önce önceliğe, sonra son tarihe göre sıralanır. Kural görevinin önceliği, CI'ın taşıdığı hizmetin kritikliğinden gelir ([CMDB sağlığı](kilavuz:saglik)); kampanya ve elle açılan görevlerin önceliği yoktur.

## Zamanlanmış kampanyalar

Konfigürasyon yöneticisi **Görevler → Kampanyalar** sekmesinden kampanya tanımlar: ne istenecek, hangi CI'lar için, ne sıklıkla ve kaç günde. Kapsamdaki her CI için sorumlusuna (sahip → yöneten → destek grubu) bir görev açılır; aynı CI için açık görev varsa yenisi açılmaz.

Kampanyaya **kontrol listesi** eklenirse görev, sorumlunun gözden geçirme ekranında maddeler tek tek işaretlenerek teyit edilir ve kanıt saklanır: [Uygulama sahibinin gözden geçirmesi](kilavuz:gozden-gecirme).

### Koşul örnekleri

| Ne istiyorsunuz? | Sınıf | Koşul |
|---|---|---|
| Üretimdeki bütün uygulamalar | Uygulama | `used_for=Production` |
| Çalışır durumdaki sunucular | Sunucu | `operational_status=1` |
| Adı "ist-" ile başlayan CI'lar | Konfigürasyon Öğesi | `nameSTARTSWITHist-` |

## Birden çok görevi birlikte kapatmak

**Görevler → Bana atanan** listesinde görevlerin solundaki kutuları işaretleyin ve **Doğrulandı olarak kapat** deyin. Örneğin bir çeyreklik veri teyidinin bütün görevleri tek seferde kapanır. Düzeltme, "geçerli değil" veya red gibi açıklama isteyen kararları görevi açıp tek tek verin. Bulgu görevleri de tek tek kapatılır.

## Görev kanalını Evren'e devretmek

Konfigürasyon yöneticisi **Görevler → Kanallar** sekmesindeki devir kartını izler. Kart önce hazırlığı gösterir:

- Görevini Evren'de göremeyecek sorumlu var mı?
- E-posta alamayacak sorumlu var mı?
- Son 30 günde ServiceNow'da kararsız kapatılan görev var mı?

Ardından üç adım gelir; her adım bir gerekçe ister:

1. **Yeni görevleri Evren'de açın.** ServiceNow'daki açık görevler orada kalır. Bu adım geri alınabilir.
2. **Açık görevleri taşıyın.** Her görevin ServiceNow kaydı "atlandı" olarak kapanır, görev Evren'e geçer. Görevin numarası ve geçmişi değişmez; sorumluya "göreviniz Evren'e taşındı" bildirimi gider.
3. **Kanalı emekliye ayırın.** Bu adım açık görev kalmayınca yapılır.

## Teknik ayrıntı

- [Yönetişim görevleri ve kanallar](belge:adr/0035-yonetisim-gorevleri-ve-kanallar)
- [Zamanlanmış yönetişim kampanyaları](belge:adr/0036-zamanlanmis-yonetisim-kampanyalari)
- [Görev kanalının Evren'e devri](belge:adr/0060-gorev-kanalinin-evrene-devri)
