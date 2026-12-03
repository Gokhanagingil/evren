# Kaynak verisi

[Kaynak verisi](#/kaynak-verisi) kaynağın gönderdiği veriyi CMDB'ye dönüşmeden önceki hâliyle gösterir. Üç soruyu yanıtlar:

- Kaynak ne gönderiyor, Evren neyi almıyor?
- Bir alan eskisi kadar dolu geliyor mu?
- Bu kayıt neden CMDB'de yok ya da neden farklı görünüyor?

Ekranı Konfigürasyon yöneticisi açar; denetçi de görür. Kaynak verisi doğrulanmamıştır, golden record değildir. Her açılış denetim izine yazılır.

## Kaynaklar ve türler

Ekran her kaynağın son tam çalışmasını özetler: kaç nesne geldi, kaçı CI kaydına dönüştü, kaç alan geliyor, kaçını Evren almıyor, kaç alanda sapma var. Bir kaynağa basınca nesne türlerine inersiniz (ör. vCenter'da VirtualMachine ve HostSystem).

## Alanlar

Bir türü açınca **Alanlar** sekmesi kaynağın gönderdiği her alanı listeler:

- **Gelen:** alan nesnelerin yüzde kaçında geldi.
- **Önceki:** bir önceki tam çalışmada yüzde kaçında geliyordu.
- **Evren:** **Alınıyor** (hangi Evren alanına yazıldığıyla), **Alınmıyor** ya da **Dışlandı**.

Süzgeç düğmeleri: Alınmayan, Alınan, Dışlanan, Sapan, Hepsi. Ekran **Alınmayan** ile açılır: kaynağın gönderdiği ama eşleme dosyasının okumadığı alanlar. **Artık gelmiyor** yazan alan önceki çalışmada gelip bu çalışmada hiç gelmemiştir.

Alınmayan bir alan işinize yarıyorsa iki adım gerekir:

1. Alan Evren'de yoksa [veri modeline](kilavuz:veri-modeli) eklenir.
2. Bağlayıcının eşleme dosyası güncellenir. Eşleme dosyası kod deposundadır; geliştirme ekibinden istenir.

## Sapma

Bir alanın doluluğu önceki tam çalışmaya göre eşik kadar düşerse alan **sapan** sayılır. Öntanımlı eşik 30 puandır (ör. %95'ten %60'a). Az nesneli türlerde (öntanımlı 20'den az) sapma hesaplanmaz.

Sapma varsa sistem kaynak ve çalışma başına bir anomali açar: [Anomaliler](#/anomaliler) ekranında **Alan sapması**. Olası nedenler:

- Kaynakta alan kaldırıldı ya da yeniden adlandırıldı (ör. sürüm yükseltmesi).
- Kaynak hesabının yetkisi daraldı.
- Toplama yarım kaldı ya da kaynak o gün eksik yanıt verdi.

## Kayıtlar

**Kayıtlar** sekmesi türün nesnelerini listeler. Anahtarla ya da değerle arayabilir, yalnız CI'a dönüşmeyenleri seçebilirsiniz. Bir kayda basınca sağdaki panel şunları gösterir:

- **CMDB'deki karşılığı:** kaydın bağlı olduğu CI. Okuma yetkiniz olmayan CI'lar adıyla gösterilmez, yalnız sayılır.
- **Neden CI değil:** [CMDB'ye alma politikası](kilavuz:kurallar) almadı ya da bekletiyor, eşleştirme kararı bekliyor, eşleme dosyası bu türü almıyor ya da kayıt henüz uzlaştırılmadı.
- **Kaynağın değeri ve golden record:** her alanda kaynağın gönderdiği değer, Evren'de hangi alana yazıldığı ve golden record'daki değer. İkisi farklıysa uzlaştırma başka bir kaynağın değerini seçmiştir; CI panelinde değerin nereden geldiği görünür.

Kayıtlar arama altyapısındaki gözlem deposundadır. Depo yoksa alanlar ve sapma yine görünür; kayıtlar görünmez.

## Ne saklanır, ne saklanmaz

- **Alan kapsamı değer taşımaz.** Her çalışmanın profili yalnız alan adını ve kaç nesnede geldiğini saklar.
- **Kayıtların değeri** her nesnenin son hâliyle tutulur. Öntanımlı 60 gün görülmeyen kayıt silinir. Değer yazımı politikadan kapatılırsa bütün kayıtlar silinir; alanlar ve sapma yine görünür.
- **Hiç yazılmayanlar:** parola, belirteç, anahtar gibi sır alanları ve sır gibi görünen değerler; e-posta ve telefon; zafiyet ve maruziyet bilgisi; güvenlik duruşu kaynağının ve kurum dizininin değerleri; kişi ve üyelik kayıtları. Bunların yalnız alan adı ve sayısı görünür.

## Politika

[Politikalar](#/politikalar) ekranındaki **Kaynak gözlemi** politikası şunları belirler: kaynak değerleri yazılsın mı, saklama süresi, sapma eşikleri, ek dışlanacak alan, tür ya da kaynak rolü. Değişiklik taslak, onay ve yayın adımlarından geçer ([kurum politikaları](kilavuz:politikalar)). Ek dışlama yalnız ekler; temel dışlamalar kaldırılamaz. Yeni dışlama yayınlandığı an geçerlidir: o alan bundan sonra depoya yazılmaz.

## Teknik ayrıntı

- [Kaynak gözlem katmanı (karar kaydı)](belge:adr/0106-kaynak-gozlem-katmani)
- [CMDB'ye alma politikası (karar kaydı)](belge:adr/0103-cmdbye-alma-politikasi)
