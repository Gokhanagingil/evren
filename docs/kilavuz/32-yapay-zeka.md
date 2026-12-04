# Yapay zekâ

Evren'de yapay zekâ önerir, insan karar verir. Yapay zekâ hiçbir kayda doğrudan yazmaz; her öneri modeli, girdisi ve gerekçesiyle saklanır.

## Nerede kullanılır?

- **Eşleştirme kuyruğu:** kaydı açınca **Neden kuyrukta?** bölümündeki öneriyi Evren kuralla hesaplar. **Yapay zekâya sor** ikinci görüş ister ([Eşleştirme kararları](kilavuz:eslestirme)).
- **Anomaliler:** model yalnız listedeki olası nedenlerden birini seçer; yanlış alarm öneremez ([Anomaliler](kilavuz:anomaliler)).
- **Doğal dille sorgu:** CI listesinde anlaşılmayan soruda model bir süzgeç önerir; liste yine sizin yetkinizle gelir ([CI bulmak](kilavuz:ci-bulma)).
- **Kurumun yapay zekâ ajanları (MCP):** ajanlar Evren'i yalnız sizin yetkinizle sorgular; Evren'e yazamaz. Bir düzeltme önerirse öneri **Öneriler** sayfasına düşer.

**Yapay zekâya sor** düğmesi yalnız bu kurulumda onaylı bir model varsa görünür. Model emin değilse öneri açılmaz.

## Önerilere karar vermek

[Öneriler](#/oneriler) sayfası (İşlerim) **Karar bekleyen** ve **Karar verilen** önerileri gösterir. Her kartta önerinin konusu, **Gerekçe ve kaynak** (model, kullanım, öneren, an) bulunur.

- **Kabul et…** gerekçe ister (en az 10 karakter). Öneri sizin yetkinizle Evren'in her zamanki yolundan uygulanır: CI düzeltmesi elle giriş olarak uzlaştırmaya girer, eşleştirme kararı kuyruğa işlenir.
- **Reddet…** de gerekçe ister; Evren'de hiçbir şey değişmez.
- Kendi önerinize karar veremezsiniz.

## Yapay zekâ yönetişimi

[Yapay zekâ](#/yapay-zeka) sekmesi (Yönetim) Evren'in yapay zekâ kullanımlarını, onaylı modelleri ve GRC Platformu'na giden kontrolleri gösterir. Bir kullanım yalnız üç koşulda çalışır:

- açıktır;
- etki değerlendirmesi geçerlidir;
- öneriyi yapan model onaylıdır.

Gözden geçirme tarihi geçince kullanım kendiliğinden durur ve istekler reddedilir; reddedilen istekler denetim izine yazılır. Değerlendirmeyi yenilemek için [Politikalar → Yapay zekâ yönetişimi](#/politikalar/ai_governance)'nde satırı **Düzenle…** ile açın. **Etkiyi gör** kapının kararının nasıl değişeceğini söyler. Seti başka bir Politika yöneticisi onaylar.

Sayfadaki ISO/IEC 42001 eşlemesi Evren'in kendi özetidir; kurumun yapay zekâ politikasının yerine geçmez.

### GRC Platformu'ndaki kayıt

Yapay zekâ sistemlerinin envanteri ve risk sınıfı GRC Platformu'nun işidir. Bir kullanımı GRC'deki kaydına bağlamak için politikanın **Kullanımlar** bölümünde kullanımın GRC kodunu girin (ör. `YZS-0003`). Bundan sonra etki değerlendirmesinin yerine GRC kaydına bakılır:

- risk sınıfı belirlenmiş ve yasaklı olmamalı;
- yaşam döngüsü pilot ya da üretim olmalı;
- gözden geçirme tarihi geçmemiş olmalı;
- yüksek riskte insan gözetimi tanımlı olmalı.

Evren GRC'deki kayıtları saatte bir okur. Okuyamıyorsa (GRC bu kaydı henüz açmadıysa ya da yedi günden uzun süredir ulaşılamıyorsa) Evren'deki etki değerlendirmesine döner. Sayfa bunu kullanımın altında yazar. Ayrıntı: [GRC devri](belge:18-grc-devri).

## Teknik ayrıntı

- [Yapay zekâ ilkeleri](belge:11-yapay-zeka)
- [MCP sözleşmesi](belge:09-mcp-sozlesmesi)
- [Evren MCP sunucusu (karar kaydı)](belge:adr/0043-evren-mcp-sunucusu)
- [Yapay zekâ etki değerlendirmesi (karar kaydı)](belge:adr/0070-yapay-zeka-etki-degerlendirmesi)
- [GRC devri (karar kaydı)](belge:adr/0107-grc-devri)
