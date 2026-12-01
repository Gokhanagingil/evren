# ADR-0066: "Ya şöyle olursa?" — kesinti senaryosu, yedekli grup ve tek hata noktaları

- Durum: Kabul edildi
- Tarih: 01.12.2026
- Karar verenler: Mimari (Z1.2; plan F3-08)

## Bağlam

F3-08 şu soruyu sorar: planlı bir kesintide ya da felakette hangi hizmetler ve kullanıcılar etkilenir, hangi hizmetlerin yedeği yoktur? Plan bunun ilişki grafiği ve zaman içinde sorgu üzerine kurulmasını öngörür.

Var olanlar:

- **Etki analizi** (ADR-0030): tek CI'dan yukarı ve aşağı yürüyüş. Yön ilişki tipinden gelir (`metadata/relationship_types.yaml` → `impact`).
- **Hizmet katmanı ve iş kritikliği** (P1.4, A1.8): etkilenen hizmetlerin en kritiği.
- **Geçmiş bir an** (ADR-0031): CI'ın ve ilişkilerinin geçmiş bir andaki hâli.

Eksikler:

1. **Senaryo tek CI ile sınırlıydı.** "Bu veri merkezi düşerse?" ya da "şu iki sunucu aynı anda bakıma girerse?" sorulamıyordu.
2. **Yedeklilik yoktu.** Etki analizi her bağımlılığı zorunlu sayıyordu. İki düğümlü bir kümenin bir düğümü düşünce hizmet "etkilenir" görünüyordu, oysa hizmet kesilmez, yalnız kapasite kaybeder. Bu, felaket senaryosunda gereksiz alarm, tek hata noktası aramasında da yanlış sonuç demektir.

## Karar

### 1. Yayılım (`evren_core.scenario`)

Yayılım bağımlılık yönünde yukarı doğrudur ve sabit noktaya kadar sürer. Durumlar yalnız kötüleşir (çalışıyor → kapasite kaybıyla çalışıyor → kesilir); bu yüzden döngülü grafta da sonlanır.

- **Sıradan CI:** bağımlılıklarından biri kesilirse kesilir. Biri kapasite kaybıyla çalışıyorsa o da kapasite kaybıyla çalışır. Bu, tek yol varsayımıdır: CMDB'de yedeklilik kayıtlı değilse her bağımlılık zorunlu sayılır.
- **Yedekli grup** (`metadata/redundancy.yaml`): bağımlı olduğu üyelerden en az `min_up` tanesi çalıştıkça çalışır. Daha azı kalırsa kesilir. Bir kısmı düşerse kapasite kaybıyla çalışır. Varsayılan gruplar işletim sistemi kümesi (`cmdb_ci_cluster`) ve sanallaştırma kümesidir (`cmdb_ci_host_cluster`); alt sınıflar dahildir. Üyeler grubun etki yönündeki bağımlılıklarıdır: sunucu "Kümesi" küme, sanallaştırma kümesi "Üyeleri" ESXi. Bu, ServiceNow'un kümeleri modelleme biçimidir.
- **Üye sayısı yayılımda görülenlerle sınırlı değildir.** Kümenin emekli olmayan bütün üyeleri ayrıca sayılır. Senaryoda yer almayan üye çalışıyor kabul edilir.
- **Emekli CI** senaryoya adıyla eklenmedikçe yayılıma girmez.

Sınırlar dosyadadır: senaryoda en çok 2000 CI, yayılımda en çok 5000 CI ve 10 adım. Sınıra ulaşılırsa sonuç "eksik olabilir" diye işaretlenir.

### 2. Senaryo: CI'lar ve konum

`GET /api/v1/scenario?ci=…&ci=…&location=…` bir veya birkaç CI ile ve/veya bir konumla çalışır. Konum seçilince konumdaki bütün çalışan CI'lar düşmüş sayılır. Yanıt şunları içerir:

- tek cümle özet;
- kesilen ve kapasite kaybıyla çalışan hizmetler (iş kritikliği, üretim, sahip, destek grubu);
- yedekli grupların durumu (kaç üyeden kaçı düşüyor, en az kaç gerekir);
- hiçbir hizmete ulaşmayan senaryo CI'larının sayısı ("etkisi bilinmiyor").

### 3. Tek hata noktaları

`GET /api/v1/ci/{sys_id}/spof`, bir hizmetin ya da iş uygulamasının bağımlılıkları arasından tek başına düştüğünde hizmeti kesenleri verir. Arama en çok 300 bağımlılığa iner.

Hizmetin altında hiç yedekli grup yoksa sonuç "yedeksiz" diye sunulmaz. "Yedeklilik CMDB'de modellenmemiş olabilir" denir, çünkü her bağımlılığın tek hata noktası çıkması büyük olasılıkla eksik veridir, gerçek mimari değildir.

### 4. Görme yetkisi

- Senaryoya adıyla eklenen CI okunabilir olmalıdır (kayda göre, koşullu izin dahil). Okunamıyorsa 403.
- Konum senaryosunda konumdaki bütün CI'lar sayılır.
- Sonuç bütün graftan hesaplanır: gizli bir ara katman etkilenen hizmeti saklamamalıdır. Görülemeyen CI'ın, hizmetin ve grubun adı yazılmaz, sayısı söylenir. En kritik kesilen hizmet görülemiyorsa "görme yetkiniz dışındaki bir hizmet" denir. Bu, ADR-0065'teki takasla aynıdır.
- Tek hata noktaları için hizmeti okuyabilmek gerekir. Görülemeyen tek hata noktası sayıyla söylenir.

### 5. Arayüz

- CMDB bölümünde **Senaryo** sekmesi: CI ve konum aranarak seçilir; **Simüle et** sonucu özet, kartlar, etkilenen hizmetler ve yedekli gruplar olarak gösterir. `#/senaryo/<sys_id>` CI'ı önceden ekler.
- CI panelinde **Ya şöyle olursa?** bağlantısı. Hizmet ve iş uygulamalarında **Tek hata noktaları** bölümü.

### 6. Gerekçe, güvenilirlik ve öneriler (Z1.2b, 01.12.2026)

Proje sahibinin değerlendirmesiyle güçlendirildi. İlk sürüm yalnız sonucu söylüyordu; neyin analiz edildiği, sonucun neden çıktığı ve ne kadar güvenilir olduğu görünmüyordu. Analiz CMDB ilişkileri kadar iyidir. Senaryodaki CI'ların çoğu hiçbir hizmete bağlı değilse "2 hizmet kesilir" sonucu iyimser ve yanıltıcıdır.

- **Varsayım ve yöntem:** kaç CI'ın düştüğü varsayıldı (sınıf dağılımıyla, konumla) ve yayılımın nasıl hesaplandığı yanıtta ve ekranda yazılıdır.
- **Neden:** yayılım her düğümün durumunu belirleyen bağımlılığı kaydeder (durumlar yalnız kötüleştiği için gerekçe sonuna kadar geçerlidir). Her etkilenen hizmet için senaryodaki CI'dan hizmete gerekçe zinciri ve kısa cümle verilir. Örnek: "küme 2 üyeden 1'i düşüyor; en az 1 üye çalıştığı için kesilmiyor". Zincirdeki görülemeyen halkanın adı yazılmaz.
- **Güvenilirlik:** Yüksek, Orta ya da Düşük, nedenleriyle (A1.7 güven düzeyiyle aynı dil).
  - Düşük: senaryodaki hizmet olmayan CI'ların en az yarısı hiçbir hizmete bağlı değilse ya da yayılım sınıra ulaştıysa.
  - Orta: bağsız CI varsa, CI verisi `stale_days`'ten (30 gün) eskiyse, etkilenen hizmetin iş kritikliği girilmemişse ya da kesilen hizmetin zincirinde küme kaydı yoksa.
- **Ne yapmalı?:**
  - kesilecek hizmetlerin sahiplerine ve destek gruplarına haber vermek;
  - kapasite kaybında kalan üyelerin yükü taşıyıp taşımayacağını doğrulamak;
  - bağsız CI'ların ilişkilerini tamamlamak, kritikliği girmek;
  - küme kaydı eksikse işlemek.
- **Döküm:** etkilenen öteki CI'lar ve hizmete bağlı olmayan CI'lar adlarıyla (açılır liste; görülebilenler).
- **Tek hata noktası:** hizmetten tek hata noktasına giden yol gösterilir ("Üzerinden: CRM Uygulaması").
- Ekranda **Temizle** senaryoyu, sonucu ve konumu sıfırlar.

## Değerlendirilen ve reddedilen seçenekler

- **Etkilenen kullanıcı sayısı:** CMDB'de kullanıcı sayısı yok. Tahmin (ör. hizmet başına sabit bir sayı) yanıltıcı olurdu. Yerine etkilenen hizmetin sahibi ve destek grubu gösterilir, yani kime haber verileceği. Olay ve kullanıcı verisi ESM omurgasıyla gelince (E1) eklenebilir.
- **Geçmiş bir anda senaryo** ("geçen salı bu veri merkezi düşseydi"): Geçmiş an sorgusu tek CI için var (ADR-0031). Bütün grafı geçmiş bir anda kurmak pahalıdır, sorulan soru da çoğunlukla gelecektir (planlı kesinti, felaket). İhtiyaç doğrulanınca eklenir.
- **Her bağımlılığı zorunlu saymak (eski etki analizi gibi):** Felaket senaryosunda kümesi olan her hizmeti "kesilir" gösterirdi. Ekip bu yüzden sonuca güvenmezdi.
- **Yedekliliği kümelere ek olarak yük dengeleyici havuzundan ve aktif/pasif ilişkilerinden çıkarmak:** Bu bilgi kurumdan kuruma farklı modellenir. Grup sınıfları dosyadadır; yük dengeleyici havuzu gibi bir sınıf gruba eklenebilir. Panelden yönetim F3-10'dadır.
- **Senaryoyu kaydedip paylaşmak:** İlk sürümde senaryo bağlantıyla (`#/senaryo/<sys_id>`) paylaşılır. Kayıtlı senaryo ve felaket tatbikatı planı ihtiyaç doğrulanınca eklenir.

## Sonuçlar

- Felaket ve bakım planlamasında "neler kesilir, neler yalnız yavaşlar?" sorusu tek ekranda cevaplanır.
- Hizmet sahibi tek hata noktalarını görür. Yedeklilik modellenmemişse bunu da görür, ki bu bir veri kalitesi işaretidir.
- Self-service ve kurum MCP uygulaması aynı uçları belirteçle okuyabilir (ADR-0064).

## Sınırlar

- Testler sentetik verilerle yapıldı. Kurumun küme ve sanallaştırma verisiyle canlı kabul U10'dadır. Küme üyeliğinin keşiften doğru gelmesi bu sonucun ön koşuludur.
- Küme çoğunluk (quorum) kuralı sınıf başına tek sayıdır (`min_up`). Küme başına farklı eşik yok.
- Yalnız bağımlılık ilişkileri sayılır. Fiziksel bağlantı (L2) ve sahiplik etki taşımaz (ADR-0030).
- Kapasite kaybının ölçüsü (yüzde kaç) verilmez. Yalnız "kapasite kaybıyla çalışır" denir.
