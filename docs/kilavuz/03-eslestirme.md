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

**Farklı müşteri** gerekçesi: kaydın seri numarası, UUID'si ya da MAC'i başka bir müşterinin CI'ına uyuyor. Evren iki müşterinin verisini kendiliğinden birleştirmez. Çoğu zaman bağlayıcı örneğinin müşterisi yanlış yazılmıştır ya da CI'ın şirketi yanlıştır; önce onu düzeltin. Ad ve IP müşteri içinde aranır: iki müşterinin aynı adlı sunucusu iki ayrı CI'dır.

**Bağ askıya alındı** gerekçesi: daha önce bir CI'a bağlı kayıt artık o CI ile çelişiyor (ör. seri numarası değişti). Evren kaydın yeni değerlerini CI'a yazmaz; CI'ın son doğru hâli korunur ve CI panelinde **Askıdaki kaynak** uyarısı görünür. Kaynak düzelince kayıt kendiliğinden aynı CI'a döner. Değişiklik gerçekse (ör. anakart değişimi) aynı CI ile birleştirin. Aynı CI'ı başka bir kaynak hâlâ eski seriyle bildiriyorsa Evren bu birleştirmeyi gerekçesiyle reddeder; yeni CI açın ya da kaynakta düzeltilecek olarak işaretleyin.

**Yapay zekâya sor** düğmesi, bu kurulumda onaylı bir model varsa görünür. Model kararı **Öneriler**'e yazar; siz kabul ya da ret edersiniz. Model emin değilse öneri açılmaz.

## Çok kayıt birden

Aynı nedenle bekleyen birçok kayıt için:

1. Kayıtları soldaki kutularla seçin ya da bir kaydı açıp **Benzerlerini seç**'e basın.
2. **Toplu karar…** → kararı seçin → **Önizle**. Evren her kayıt için ne olacağını gösterir. Adaylar zayıfsa veya birbirine çok yakınsa kayıt atlanır; bunlara tek tek karar verin.
3. Gerekçe yazın ve **Uygula**.

**Ata…** ile kayıtları bir kişiye veya gruba verebilirsiniz. Size atananlar süzgeçteki **Atama → Bana atananlar** seçeneğinde ve Yönetim Paneli'nin **Size düşen işler** kutusunda görünür.

## Yanlış karar verdiyseniz

Verilen kararlar **Karar verilenler** sekmesinde kim, ne zaman ve gerekçesiyle durur.

- **Yanlış birleştirme:** CI panelinin **Kaynak kayıtları ve kimlik kararı** bölümünde kaydın yanındaki **Ayır…** ile geri alınır. Kayıt **yeni bir CI'a** ya da kaydın asıl ait olduğu **var olan bir CI'a** taşınır. Kaydın getirdiği yazılım ve dosya sistemleri gibi bağımlı CI'lar da onunla birlikte geçer.
- **Yanlışlıkla yeni CI açıldıysa:** iki CI aynı şeydir; aşağıdaki gibi birleştirin.

## Mükerrer CI'ı gidermek

Aynı sunucu iki CI olarak kayıtlıysa (ör. vCenter eski adla ikinci kayıt açmış) iki CI'ı birleştirirsiniz. Mükerrer adayları CI listesinin **Mükerrer adayı** kapsamında, sağlık panosunda ve gölge mod raporunda görünür.

1. CI panelinde **Mükerrer giderme** bölümünü açın. **Olası mükerrerler** aynı seri, UUID, FQDN, MAC veya dış kimliği taşıyan ya da kuyrukta aynı kaydın adayı olan CI'lardır. Listede olmayan bir CI için **Başka bir CI ile birleştir…**.
2. **Birleştir…** önizlemeyi açar. **Ana CI** kalır; öteki mükerrer olur. Evren birini önerir ve nedenini yazar: ServiceNow'da kaydı olan, en çok ilişkisi olan ya da en eski CI. Öneriyi değiştirebilirsiniz.
3. **Ne olacak** listesini okuyun: hangi kaynak kayıtları, ilişkiler, bağımlı kayıtlar ve açık süreç kayıtları (olay, problem, değişiklik, talep) ana CI'a taşınır, hangi elle girilmiş alanlar aktarılır. Kapanmış süreç kayıtları olduğu gibi kalır.
4. Gerekçe yazın ve **Birleştir**.

Değerler alan alan seçilmez. Mükerrerin kaynak kayıtları ana CI'a taşınır, değeri kaynak önceliği belirler. Mükerrerde elle girilmiş bir değer yalnız ana CI'da o alan boşsa aktarılır. Mükerrer **silinmez**: emekliye ayrılır ve panelinde ana CI'ı gösteren bir şerit görünür.

Evren şu durumlarda birleştirmez ve nedenini yazar: iki CI farklı türde (fiziksel sunucu ile sanal makine), seri numaraları ya da UUID'ler farklı (bunlar iki ayrı nesnedir; yanlış bağlanmış kaydı önce **Ayır…** ile ayırın), iki CI farklı müşterilerin, ana CI emekli ya da bir birleştirme yasağı istisnası var.

**Geri almak için:** birleştirme geçmişinde ya da mükerrerin şeridinde **Geri al…**. Taşınan kayıtlar ve hâlâ açık süreç kayıtları mükerrere döner, mükerrer yeniden etkin olur. Birleştirmeden sonra başka bir CI'a taşınmış kayda dokunulmaz.

> ServiceNow'da mükerrerin kaydı varsa orada da emekliye ayrılır. Ona bağlı olay ve değişiklik kayıtları ServiceNow'da kalır; gerekirse orada ana CI'a taşıyın.

> **İpucu:** Ad tek başına kanıt değildir. Seri numarası, UUID veya işletim sistemi çelişiyorsa birleştirmeyin.

## Teknik ayrıntı

- [Kimlik çözümleme](belge:03-kimlik-ve-uzlastirma)
- [Birleştirmeyi ayırma (karar kaydı)](belge:adr/0011-birlestirmeyi-ayirma)
- [Mükerrer CI giderme (karar kaydı)](belge:adr/0094-mukerrer-ci-giderme)
- [Bağımlı CI kapsamı ve ayırmada taşınması (karar kaydı)](belge:adr/0050-bagimli-ci-kapsami)
- [Toplu karar ve atama (karar kaydı)](belge:adr/0049-toplu-kuyruk-karari-ve-iliski-modeli)
- [Eşleşme açıklama asistanı (karar kaydı)](belge:adr/0072-eslesme-aciklama-asistani)
