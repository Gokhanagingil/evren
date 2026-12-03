# CI bulmak ve incelemek

CI (konfigürasyon öğesi), Evren'de kaydı tutulan her şeydir: sunucu, sanal makine, ağ cihazı, uygulama, hizmet.

## Hızlıca

**CMDB → Başlangıç** envanterin özetidir: arama kutusu, toplam ve son 24 saatte değişen CI'lar, sahibi olmayanlar,
sınıf aileleri (sunucular, sanal makineler, ağ cihazları…), kullanım amacı ve kaynaklar. Her sayı ve çubuk
süzülmüş listeyi açar; bir aileye tıklamak içindeki sınıfları gösterir. Kayıtlı görünümleriniz ve son açtığınız
CI'lar da buradadır.

1. Üst çubuktaki arama kutusuna (Ctrl+K) adın, IP adresinin veya FQDN'in bir parçasını yazın.
2. Sonuçlardan birini seçin; sağda CI paneli açılır.
3. Panelde bir özniteliğe tıklayın: değeri hangi kaynağın verdiğini ve hangi kuralın seçtiğini görürsünüz.

Daha ayrıntılı süzmek için [Konfigürasyon Öğeleri](#/ci) sayfasında sınıf, kaynak ve kapsama göre süzün. Kapsam süzgeçleri hazır sorular sunar: izlenmeyen sunucular, korunmayan sunucular, ServiceNow'da kaydı olmayanlar.

## Doğal dille sormak

[Konfigürasyon Öğeleri](#/ci) sayfasının üstündeki kutuya sorunuzu yazıp Enter'a basın. Örnek: "İstanbul'daki desteği biten Linux sunucular".

Evren önce sorunuzu nasıl anladığını gösterir:
- sınıf, konum, kapsam ve koşullar;
- anlamadığı sözcükler;
- eşdeğer ServiceNow sorgusu.

**Listele** deyince liste bu süzgeçlerle, sizin yetkinizle gelir; **Süzgeci kaldır** geri alır. Onaylı bir model varsa anlaşılmayan soruda **Yapay zekâya sor** görünür. Onun planı da önce gösterilir.

## Listeyi düzenlemek, süzmek, kaydetmek

Listenin üstündeki araç çubuğu:

- **Süzgeç:** koşulları tek tek kurarsınız: alan, işlem, değer. Aynı gruptaki koşullar "ve" ya da "veya" ile bağlanır.
  "Başka koşul grubu" ikinci bir seçenek ekler. IP adresinde **şu ağda / şu ağda değil** vardır: `10.20` yazmak
  10.20.x.x bloğunun tamamıdır.
  Örnek: *Kullanım amacı: Üretim değil* ve *IP adresi 10.20 ağında değil*.
- **Sütunlar:** alan ekleyin, çıkarın, ↑ ↓ ile sıralayın. Sütun başlığına tıklamak listeyi o alana göre sıralar.
- **Görünümü kaydet:** sütunlar, süzgeç, sınıf ve sıra birlikte saklanır; açılır listeden tek tıkla geri gelir.
  Konfigürasyon yöneticisi görünümü herkesle paylaşabilir.
- **Müşteri:** yalnız bir müşterinin CI'ları ya da **Sağlayıcı ve paylaşılan** (şirketi boş ya da müşteri olmayan CI'lar).
  Yalnız müşteri tanımlıysa görünür. Şirketi müşterinin eski adıyla (takma ad) girilmiş CI'lar da o müşteride sayılır.
- **Dışa aktar (CSV):** listenin o anki hâli Excel'de açılır (en çok 10.000 satır).

Göremediğiniz alanlar ne sütun ne süzgeç olarak listede çıkar.

## CI panelinde neler var?

En üstte sınıf, kullanım amacı ve durumun yanında işletim sistemi, ağ, sertifika, lisans ve yaşam sonu satırları; sunucularda kapsam dosyası (hangi rol bu sunucuyu en son ne zaman gördü). Altında:

- **Öznitelikler ve kaynakları:** her değerin kaynağı ve güveni. **Doğrulanmış:** başka bir kaynak aynı değeri bildiriyor veya sahibi onayladı. **Zayıf:** değer eski ya da kuralsız. **Çelişkili:** yetkili başka bir kaynak farklı değer bildiriyor. Satırı açınca nedeni yazar.
- **Değişiklik denetimi** ve **Ne değişti? (son 72 saat):** onaylı ve yetkisiz değişiklikler; CI'da ve bağımlılıklarında son değişenler.
- **Kalite bulguları**, **Talep**, **ServiceNow'da elle değişiklikler** (varsa).
- **Etki:** bu CI düşerse hangi hizmetlerin etkileneceği ve bunların en kritiği. Hizmetlerde **Tek hata noktaları**.
- **Eskime**, **Sahiplik onayı**, **İlişkiler**, **Bağımlı CI'lar**.
- **Mükerrer giderme:** aynı nesnenin öteki kaydı olabilecek CI'lar; **Birleştir…** ve birleştirme geçmişi ([Eşleştirme kararları](kilavuz:eslestirme)).
- **Kaynak kayıtları ve kimlik kararı:** CI'ı oluşturan kaynak kayıtları; yanlış birleştirmede **Ayır…**.
- **Geçmiş bir an** ve **Zaman çizelgesi:** CI'ın seçtiğiniz tarihteki hâli; ne zaman, hangi kaynaktan, neyin değiştiği.

## İlişki haritası

Paneldeki **İlişki haritası** bağlantısı CI'ın çevresini çizer: ona bağımlı olanlar üstte, bağımlılıkları altta. Bir kutuyu seçip **Merkeze al** ile haritayı o CI'a taşıyabilir, **An** ile geçmiş bir tarihteki ilişkileri görebilirsiniz.

> **İpucu:** Bir sunucunun bakımı planlanıyorsa önce Etki bölümüne bakın; etkilenen üretim hizmetleri orada sayılır.

## Teknik ayrıntı

- [Kimlik çözümleme ve uzlaştırma](belge:03-kimlik-ve-uzlastirma)
- [Veri modeli](belge:02-veri-modeli)
- [İlişki yaşam döngüsü ve zaman içinde sorgu (karar kaydı)](belge:adr/0031-iliski-yasam-dongusu-ve-zaman-icinde-sorgu)
- [Öznitelik güveni (karar kaydı)](belge:adr/0063-oznitelik-guveni)
- [Doğal dille CI sorgulama (karar kaydı)](belge:adr/0074-dogal-dille-ci-sorgulama)
