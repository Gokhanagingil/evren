# Eşleştirme kararları

Evren gelen bir kaydı mevcut bir CI ile eşleştirmekten emin değilse kendisi karar vermez, [Eşleştirme Kuyruğu](#/kuyruk)'na koyar. Örneğin ad aynıdır ama seri numarası farklıdır.

## Hızlıca

1. Kuyrukta bir kayda tıklayın. Kaynak kaydı ve adaylar yan yana açılır; her kanıtın ağırlığı yazar.
2. Karar verin:
   - **Adayla birleştir:** ikisi aynı şey.
   - **Ret: yeni CI aç:** ikisi farklı şeyler.
   - **Kaynakta düzeltilsin:** kaynak hatalı bilgi gönderiyor.
   - **Ertele:** şimdilik karar verilemiyor.
3. Karar uzlaştırıcı tarafından uygulanır.

## Neden kuyrukta?

Kaydı açınca en üstte **Neden kuyrukta?** bölümü bulunur. Burada şunlar yazar:
- uyuşan bilgiler;
- çelişen bilgiler (kayıttaki ↔ CI'daki);
- Evren'in önerdiği karar, güveni ve gerekçesi.

Öneri birleştirmeyse aday seçili gelir. Karar yine sizindir.

**Yapay zekâya sor** düğmesi, bu kurulumda onaylı bir model varsa görünür. Model kararı **Öneriler**'e yazar; siz kabul ya da ret edersiniz. Model emin değilse öneri açılmaz.

## Çok kayıt birden

Aynı nedenle bekleyen birçok kayıt için:

1. Kayıtları soldaki kutularla seçin ya da bir kaydı açıp **Benzerlerini seç**'e basın.
2. **Toplu karar…** → kararı seçin → **Önizle**. Evren her kayıt için ne olacağını gösterir. Adaylar zayıfsa veya birbirine çok yakınsa kayıt atlanır; bunlara tek tek karar verin.
3. Gerekçe yazın ve **Uygula**.

**Ata…** ile kayıtları bir kişiye veya gruba verebilirsiniz. Size atananlar süzgeçteki **Atama → Bana atananlar** seçeneğinde ve Yönetim Paneli'nin **Size düşen işler** kutusunda görünür.

## Yanlış karar verdiyseniz

Verilen kararlar **Karar verilenler** sekmesinde kim, ne zaman ve gerekçesiyle durur.

- **Yanlış birleştirme:** CI panelinin **Kaynak kayıtları ve kimlik kararı** bölümünde kaydın yanındaki **Ayır…** ile geri alınır; kaynak kaydı ayrı bir CI'a taşınır. Kaydın getirdiği yazılım ve dosya sistemleri gibi bağımlı CI'lar da onunla birlikte yeni CI'a geçer.
- **Yanlışlıkla yeni CI açıldıysa:** iki CI aynı şeyse CI listesinin **Mükerrer adayı** kapsamında görünür. Bugün iki CI birleştirilemez ve bir kaynak kaydı var olan başka bir CI'a taşınamaz; ikisi de silinmez. Hiçbir kaynağın görmediği kopya eskimeyle emekliye ayırma adayı olur. Mükerrer CI'ı gidermek plandadır.

> **İpucu:** Ad tek başına kanıt değildir. Seri numarası, UUID veya işletim sistemi çelişiyorsa birleştirmeyin.

## Teknik ayrıntı

- [Kimlik çözümleme](belge:03-kimlik-ve-uzlastirma)
- [Birleştirmeyi ayırma (karar kaydı)](belge:adr/0011-birlestirmeyi-ayirma)
- [Bağımlı CI kapsamı ve ayırmada taşınması (karar kaydı)](belge:adr/0050-bagimli-ci-kapsami)
- [Toplu karar ve atama (karar kaydı)](belge:adr/0049-toplu-kuyruk-karari-ve-iliski-modeli)
- [Eşleşme açıklama asistanı (karar kaydı)](belge:adr/0072-eslesme-aciklama-asistani)
