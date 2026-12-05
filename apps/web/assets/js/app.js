// Evren arayüzü — derlemesiz ES modülleri, hash tabanlı yönlendirme. Kabuk GRC Platformu (tedarik) düzenindedir.
import { h, append, clear, errorBox, fold } from './lib/dom.js';
import { icon } from './lib/icons.js';
import { setupNotifications } from './lib/notifications.js';
import { backend, frozenModules, globalSearch, guide, overview, queueCounts, queueView, sourcesView } from './lib/data.js';
import { closeDetail, closeOverlay, dialog, isDetailOpen, isOverlayOpen, palette, setHeader, toast } from './lib/shell.js';
import { renderChanges } from './pages/changes.js';
import { renderChangePlan } from './pages/change-plan.js';
import { renderRecords } from './pages/records.js';
import { renderApprovals } from './pages/approvals.js';
import { renderScenario } from './pages/scenario.js';
import { renderLifecycle } from './pages/lifecycle.js';
import { renderCost } from './pages/cost.js';
import { renderLicenses } from './pages/licenses.js';
import { renderAiGovernance } from './pages/ai-governance.js';
import { renderPolicies } from './pages/policies.js';
import { renderProcess } from './pages/process.js';
import { renderOverview } from './pages/overview.js';
import { renderQueue } from './pages/queue.js';
import { renderAnomalies } from './pages/anomalies.js';
import { renderCis } from './pages/cis.js';
import { renderCmdbHome } from './pages/cmdb-home.js';
import { renderControls } from './pages/controls.js';
import { renderAttestation } from './pages/attestation.js';
import { renderHealth } from './pages/health.js';
import { renderStaleness } from './pages/staleness.js';
import { renderBaselines } from './pages/baselines.js';
import { renderGraph } from './pages/graph.js';
import { renderSystem } from './pages/system.js';
import { renderAdmin } from './pages/admin.js';
import { renderAudit } from './pages/audit.js';
import { renderUsers } from './pages/users.js';
import { renderTasks } from './pages/tasks.js';
import { renderDoc, renderGuide } from './pages/guide.js';
import { renderShadow } from './pages/shadow.js';
import { renderSchema } from './pages/schema.js';
import { renderModel } from './pages/model.js';
import { renderSources } from './pages/sources.js';
import { renderRules } from './pages/rules.js';
import { renderBigPicture } from './pages/bigpicture.js';
import { renderArchitecture } from './pages/architecture.js';
import { renderRoadmap } from './pages/roadmap.js';
import { renderReplica } from './pages/replica.js';
import { renderProposals } from './pages/proposals.js';
import { renderWebhooks } from './pages/webhooks.js';
import { renderExposure } from './pages/exposure.js';
import { renderReview } from './pages/review.js';
import { renderMasterData } from './pages/master-data.js';
import { renderObservations } from './pages/observations.js';
import { renderDataflow } from './pages/dataflow.js';
import { actionItems } from './pages/admin.js';

const ROUTES = {
  'genel-bakis': { title: 'Genel Bakış', icon: 'home', render: renderOverview,
    help: 'Karar bekleyen işler, kaynak kapsamı ve kaynak sağlığı tek ekranda. Kartlar ilgili listeyi filtreli açar.' },
  kuyruk: { title: 'Eşleştirme Kuyruğu', tab: 'Eşleştirme', icon: 'inbox', render: renderQueue,
    help: 'Otomatik birleştirilmeyen kaynak kayıtları. Bir kayda tıklayın: kaynak kaydı ve adaylar yan yana, her kanıt ağırlığıyla açıklanır. Kararlar geri alınabilir.' },
  kayitlar: { title: 'Süreç kayıtları', tab: 'Kayıtlar', icon: 'inbox', render: renderRecords, need: 'task',
    help: 'Olay, problem, değişiklik ve talep kayıtları ServiceNow\'un task deseniyle: aynı tablo ve alan adları, sınıfa göre durumlar, önekli numara (INC, CHG, PRB, REQ, RITM, SCTASK). Yeni kayıt ve Düzenle formları kayıt türünün tanımından gelir; durum düğmeleri yalnız izinli geçişleri gösterir, gereken alanları sorar (ör. olayı çözmek için çözüm kodu ve notu). Değişiklik Yetkilendirme\'ye girince risk düzeyine göre onay istenir; onay gelince Planlandı\'ya geçer. İş notu yalnız ekibe, yorum kayıttaki herkese açıktır; ikisi de yalnız eklenir. Kayıt silinmez; kapanır.' },
  onaylar: { title: 'Onaylar', tab: 'Onaylar', icon: 'check', render: renderApprovals, need: 'approve',
    help: 'Kararınızı bekleyen değişiklik onayları. Onaylayan her grup için bir satır açılır; grubun bir üyesi karar verir. Kaydı açan, onaya gönderen ve kayda atanan kişi onaylayamaz (dört göz). Satıra tıklayın: kayıt açılır, Onaylar bölümünde Onayla ya da gerekçeli Reddet. Hepsi onaylayınca değişiklik Planlandı\'ya geçer; ret Yeni\'ye döndürür.' },
  anomaliler: { title: 'Anomaliler', icon: 'flag', render: renderAnomalies,
    help: 'Evren\'in açtığı ve incelemenizi bekleyen bulgular: yetkisiz değişiklik, kaynak hacmi sapması, emekli CI\'ın yeniden görülmesi, reddedilen sahiplik onayı. Bir anomaliye tıklayın: ne olduğu, olası nedenler (güçlüden zayıfa; her birinin kanıtı ve ne yapılacağı) ve isteğe bağlı yapay zekâ görüşü. Olası nedenler kurallarla, anomalinin kanıtı ve çevresindeki kayıtlardan çıkarılır (ör. aynı saatlerde başka CI\'larda da aynı değişiklik). Karar Veri sorumlusunundur: İncelendi, gerekçeli Yanlış alarm ya da Yeniden aç.' },
  cmdb: { title: 'CMDB', tab: 'Başlangıç', icon: 'server', render: renderCmdbHome,
    help: 'Envanterin özeti: arama, sınıf aileleri, kullanım amacı, kaynaklar, kayıtlı görünümler ve son açtığınız CI\'lar. Her sayı ve çubuk süzülmüş listeyi açar; on binlerce satırlık liste yalnız istenince gelir.' },
  ci: { title: 'Konfigürasyon Öğeleri', tab: 'Öğeler', icon: 'server', render: renderCis,
    help: 'Golden record. Bir CI açıldığında her özniteliğin hangi kaynaktan, hangi kuralla geldiği ve hangi değerlerin ezildiği görünür.' },
  'iliski-haritasi': { title: 'İlişki Haritası', tab: 'İlişki haritası', icon: 'graph', render: renderGraph,
    help: 'Bir CI\'ın çevresi: bu CI\'a bağımlı olanlar üstte, bağımlılıkları altta, fiziksel bağlantılar aynı düzeyde kesikli. Bir düğüme tıklayın veya Tab ile gelip Enter\'a basın: ilişkileri ve bildiren kaynaklar sağda görünür; "Merkeze al" haritayı o CI\'a taşır. "An" ile geçmiş bir tarihteki ilişkiler gösterilir.' },
  'veri-modeli': { title: 'Veri Modeli', tab: 'Veri modeli', icon: 'tree', render: renderModel,
    help: 'ServiceNow uyumlu sınıf ağacı. Bir sınıfa tıklayın veya Tab ile gelip Enter\'a basın: alanları (kalıtılanlar dahil), kimlik kuralı, izinli ilişkiler ve SQL görünümü açılır. Değişiklik yalnızca değişiklik setiyle yapılır.' },
  'gozden-gecir': { title: 'Gözden geçirme', icon: 'check', render: renderReview,
    help: 'Kontrol listeli bir kampanya görevi (ör. uygulama sahibinin çeyrek gözden geçirmesi). Kaydın bilgilerini ve ilişkilerini aynı ekranda düzeltin; değişiklik gerekmiyorsa da maddeleri işaretleyip beyanı onaylayarak teyit edin. Teyit kanıttır: adınız, an, maddeler ve kaydın o anki bilgilerinin özeti saklanır, değiştirilemez ve GRC Platformu\'na gider. Kayıt sizin değilse ya da artık yoksa görevden "Geçerli değil / reddet" deyin.' },
  'sahiplik-onayi': { title: 'Sahiplik Onayı', tab: 'Sahiplik onayı', icon: 'check', render: renderAttestation,
    help: 'CI sahibi kaydı dönemsel olarak onaylar veya gerekçeyle reddeder. "Bende" görünümünde toplu onay; sahipsiz ve reddedilen CI\'lar Veri sorumlusu içindir. Onay uzlaştırıcıdan geçer.' },
  eskime: { title: 'Eskime', icon: 'clock', render: renderStaleness,
    help: 'Gözlemci kaynakların (keşif, sanallaştırma, ağ, izleme, uç nokta) hiçbirinin uzun süredir görmediği CI\'lar. Kaynakların son çalışması sağlıklı değilse öneri ilerlemez. Emekliye ayırma veya koruma Veri sorumlusunun gerekçeli kararıdır; CI silinmez.' },
  saglik: { title: 'CMDB Sağlığı', tab: 'Sağlık', icon: 'heart', render: renderHealth,
    help: 'Genel puan ve dört boyut: tamlık, doğruluk, uyum, kapsam. Kurallar sekmesinde Konfigürasyon yöneticisi kural tanımlar (şablondan başlayarak) ve bulguları önizler; görev çalışanı kuralı düzenli değerlendirir, bulgunun sorumlusuna görev açar, düzeltilince görev kendiliğinden kapanır. Bulgular sekmesinde neden, sorumlu ve istisna.' },
  taban: { title: 'Taban çizgileri', tab: 'Taban', icon: 'layers', render: renderBaselines,
    help: 'Bir kapsamın (sınıf, hizmet ya da sorgu) onaylanmış hâli ve bugünden sapması. Değişiklikten önce taban alın; başka bir Konfigürasyon yöneticisi onaylar. Karşılaştırma eklenen ve çıkan CI\'ları, değişen alanları ve her değişikliğin nedenini (onaylı değişiklik numarası, yetkisiz değişiklik, elle düzenleme) gösterir. İçerik değişim geçmişinden kurulur ve özetle doğrulanır; bütün CMDB taban olmaz.' },
  degisiklikler: { title: 'Değişiklikler', icon: 'flag', render: renderChanges,
    help: 'ServiceNow değişiklik kayıtları için risk düzeyi ve gerekçesi. Temel düzey, değişikliğin CI\'larının etki zinciriyle taşıdığı en kritik hizmetten gelir; acil tür, aynı CI\'da ya da aynı hizmette penceresi örtüşen başka değişiklik ve CI\'lardaki yakın geçmiş yetkisiz değişiklikler yükseltir; standart tür düşürür; dondurma dönemi, bayat CI verisi ve planlı pencerenin olmaması en az düzeyi belirler. Son 30 günde kapanan değişikliklerde planlanan ↔ gözlenen: keşfin penceredeki gözlemleri planlı CI\'larda mı, planda olmayan bağlı bir CI\'da yetkisiz değişiklik var mı. Bir satıra tıklayın: gerekçeler, etkilenen hizmetler, çakışmalar, CI\'lar. Evren ServiceNow kaydını değiştirmez.' },
  'degisiklik-plani': { title: 'Değişiklik planı taslağı', tab: 'Plan taslağı', icon: 'flag', render: renderChangePlan,
    help: 'Henüz açılmamış bir değişiklik için plan taslağı. CI\'ları, pencereyi ve türü seçin; Evren kurallı olarak yazar: değişiklik sırasında CI\'lar erişilemez olursa kesilen ve kapasite kaybıyla çalışan hizmetler (yedekli gruplar dahil), risk düzeyi ve gerekçesi, gereken onay, dondurma dönemi ve çakışan değişiklikler (örtüşüyorsa en yakın uygun pencere), kümede aynı anda en çok kaç üyenin bakımda olabileceği (uygulama sırası), ön kontroller, kime bildirileceği, değişiklikten sonra neyin doğrulanacağı ve Evren\'in bilmedikleri. ServiceNow planlama alanlarına (gerekçe, uygulama, risk ve etki, geri dönüş, test planı) kopyalanacak metin de verilir; Evren ServiceNow\'a yazmaz. Uygulama adımlarını ve geri dönüşü değişikliği yapan ekip yazar. Yapay zekâ kullanılmaz; kurum asistanı aynı taslağı MCP aracıyla alır.' },
  'yasam-sonu': { title: 'Yaşam sonu', tab: 'Yaşam sonu', icon: 'clock', render: renderLifecycle,
    help: 'Desteği biten veya bitmek üzere olan işletim sistemi, veritabanı, ara katman sürümü ve donanım modeli; bunlara dayanan hizmetler en kritik olandan başlayarak. Destek bitişleri yaşam sonu kataloğundadır (Politikalar → Yaşam sonu kataloğu): üreticinin tarihi kurumun ek destek sözleşmesiyle değişebilir. "Kataloğa eşlenmedi" sayısı katalogda olmayan ürünleri gösterir. Sahibine görev açmak için Sağlık → Kurallar\'da "Desteği biten veya bitmek üzere olan bileşen" şablonuyla kural oluşturun. Hiçbir kayıt değişmez.' },
  maliyet: { title: 'Maliyet', icon: 'coin', render: renderCost,
    help: 'Hizmet ve birim bazında maliyet. Maliyet CI\'ın Maliyet alanındadır (ServiceNow ilk yüklemesi, elle düzenleme ya da toplu güncelleme dosyası); keşif araçları bu alanı ezemez. Her hizmetten bağımlılık zinciri boyunca aşağı inilir, başka bir hizmete ulaşınca durulur; zincirdeki her CI\'ın maliyeti ona dayanan hizmetlere eşit paylaştırılır, hizmetin kendi maliyeti kendisinde kalır. Kapsama, zincirde maliyeti beklenen CI\'ların kaçında maliyet olduğunu söyler; düşükse toplam eksiktir. "Eksik maliyet dosyasını indir" ile maliyeti eksik CI\'ları alın, doldurun ve "Toplu güncelle…" ile yükleyin: önizleme önce → sonra gösterir, onay uzlaştırmadan geçer. Para birimi, maliyetin anlamı (aylık ya da yıllık) ve beklenen sınıflar kurum politikasıdır (Politikalar → Maliyet). Başka para birimindeki değerler toplamlara girmez.' },
  lisanslar: { title: 'Lisanslar', icon: 'license', render: renderLicenses, need: 'license',
    help: 'Lisans hakları ve CMDB\'den sayılan kullanım. Hak, kurumun satın aldığı lisanstır: ürün, ölçüt (kurulum, çekirdek, sanallaştırma sunucusu, host çekirdeği), adet, geçerlilik, tedarikçi ve sözleşme (GRC Platformu kodları). Kullanım okuma anında CMDB\'den sayılır: işletim sisteminde bilgisayarın kendisi, yazılımda çalıştığı sunucu (Runs on), host ölçütünde sanallaştırma sunucusu (Virtualized by); her bilgisayar ve host bir kez sayılır. Bilinen kullanım hakkı aşıyorsa Aşım kesindir. Çekirdek bilgisi eksikse ya da keşif kaynağının son çalışması sağlıklı değilse sonuç kesin değildir; Evren yanlış güvence vermez. Kullanıcı ve abonelik ölçütleri CMDB\'den sayılamaz. Ürünün CMDB\'de nasıl tanınacağı ve ölçütü kurum politikasıdır (Politikalar → Lisans kataloğu). Hak girişi, değişikliği (gerekçeli) ve emekliliği Lisans yöneticisindedir; hak silinmez, her değişiklik geçmişte kalır. Bir ürüne tıklayın: gerekçe, haklar ve kullanan CI\'lar.' },
  senaryo: { title: 'Ya şöyle olursa?', tab: 'Senaryo', icon: 'graph', render: renderScenario,
    help: 'Kesinti senaryosu: bir veya birkaç CI ya da bir konumdaki bütün CI\'lar düşerse hangi hizmetler kesilir, hangileri kapasite kaybıyla çalışır. Etki ilişki tiplerinin yönünden yukarı yayılır (İlişki haritasıyla aynı yön). Küme gibi yedekli bir grupta en az gereken sayıda üye kalıyorsa grup ve ona bağlı hizmet kesilmez, kapasite kaybıyla çalışır; yedekli grup tanımları metadata/redundancy.yaml dosyasındadır. CMDB\'de yedeklilik modellenmemişse her bağımlılık zorunlu sayılır ve bu açıkça yazılır. Kullanıcı sayısı CMDB\'de olmadığından tahmin edilmez; etkilenen hizmetin sahibi ve destek grubu gösterilir. Bir hizmetin panelinde "Tek hata noktaları": tek başına düştüğünde hizmeti kesen CI\'lar. Hiçbir kayıt değişmez.' },
  maruziyet: { title: 'Maruziyet', icon: 'shield', render: renderExposure, need: 'exposure',
    help: 'Zafiyet × CI kritikliği × etkilediği iş hizmeti. Uç nokta güvenliği verisinden her CI için bir kademe (kritik, yüksek, orta, düşük) hesaplanır; liste kademeye, sonra taşıdığı hizmetin iş kritikliğine göre önceliğe sıralıdır. Bir satıra tıklayın: duruş, iş etkisi, sahip ve görev. Görev eşiğin üstündeki CI\'ın sahibine "Güvenlik bakımı gerekiyor" başlığıyla, ayrıntısız açılır; kademe düşünce kendiliğinden kapanır. Kaynağın son çalışması sağlıklı değilse görev açılmaz ve kapanmaz. Kısıtlı veridir: yalnız Güvenlik okuyucu ve Denetçi görür, her açılış denetim izine yazılır.' },
  kontroller: { title: 'GRC Kontrolleri', tab: 'GRC kontrolleri', icon: 'shield', render: renderControls,
    help: 'GRC Platformu\'na giden CMDB tabanlı kontrol sonuçları. Kaynak verisi kısmi toplandıysa sonuç "kesin değil" olur.' },
  'golge-mod': { title: 'Gölge Mod Raporu', tab: 'Gölge mod', icon: 'layers', render: renderShadow,
    help: 'Mevcut CMDB (ServiceNow) ile Evren gözlemlerinin karşılaştırması: keşfin görmediği kayıtlar, CMDB\'de olmayan keşif kayıtları, mükerrer adayları ve değer farkları. Rapor GRC Platformu için değiştirilemez kanıt olarak kaydedilebilir.' },
  oneriler: { title: 'Yapay Zekâ Önerileri', tab: 'Öneriler', icon: 'check', render: renderProposals,
    help: 'MCP ajanlarının veya kurum MCP uygulamasının önerileri: CI değişikliği ve eşleştirme kararı. Yapay zekâ Evren\'e yazamaz; öneriyi yetkili bir kişi gerekçesini okuyup kabul eder veya reddeder. Kabul, sizin yetkinizle her zamanki yoldan uygulanır (elle düzenleme Manual kaynağı olarak uzlaştırmaya girer). Kendi önerinize karar veremezsiniz.' },
  replika: { title: 'ServiceNow Replikası', tab: 'SN replikası', icon: 'layers', render: renderReplica, need: 'replica',
    help: 'Evren ana kaynaktır, ServiceNow CMDB replikadır. Kapsamdaki CI\'lar ServiceNow\'a kimlik ve uzlaştırma API\'siyle (IRE) yazılır. Önce gölge modda çalışır: ServiceNow\'a yazılmaz, kayıtların nasıl tanınacağı denenir. Etkin modda bir CI\'ın ilk itmesi yine önce denenir; ServiceNow beklenenden başka bir kayıt bulursa yazılmaz, "Karar bekleyenler"e düşer. Tur sınırını aşan toplu değişiklik onay bekler. Konfigürasyon yöneticisi ve Platform yöneticisi yönetir.' },
  'olay-abonelikleri': { title: 'Olay Abonelikleri', tab: 'Olay abonelikleri', icon: 'bell', render: renderWebhooks, need: 'system',
    help: 'Dış sistemleri (ITSM, izleme, GRC) CI değişikliklerine abone edin: CI oluşturuldu, değişti, birleştirme ayrıldı. Her teslim imzalıdır (HMAC-SHA256); alıcı imzayı abonelik sırrıyla doğrular, olay kimliğiyle tekrarı ayıklar. Alıcı yalnız bağlı makine rolünün okuyabildiği sınıfları ve alanları alır. Alıcı hata verirse üstel aralıklarla yeniden denenir; 10 başarısızlıktan sonra abonelik askıya alınır ve uyarı açılır. Bir aboneliğe tıklayın: sınama, duraklatma, sır yenileme ve teslim geçmişi. Platform operatörü yönetir.' },
  'veri-akisi': { title: 'Veri akışı', tab: 'Veri akışı', icon: 'graph', render: renderDataflow,
    help: 'Kaynaktan gelen her kaydın akıl katmanından sonra nereye vardığı. Kaynak başına dört sayı: CMDB\'de (bir CI\'a bağlandı), Bekliyor (eşleştirme kararı ya da sıradaki tur), Alınmadı (CMDB\'ye alma politikası, kayıt istisnası, devre kesici) ve Artık gelmiyor. Sayıya tıklayın: kayıtlar ve kısa nedeni. Kayda tıklayın: kaynağın değerleri, CMDB\'de hangisinin kullanıldığı ve hangisinde başka kaynağın öne geçtiği. Buradan hiçbir şey yazılmaz.' },
  'kaynak-verisi': { title: 'Kaynak verisi', tab: 'Kaynak verisi', icon: 'layers', render: renderObservations, need: 'observation',
    help: 'Kaynakların gönderdiği her şey: Evren neyi alıyor, neyi almıyor. Bir kaynağa, sonra nesne türüne tıklayın: Alanlar her alanın kaç nesnede geldiğini ve Evren\'in alıp almadığını (eşleme dosyasıyla), önceki tam çalışmaya göre doluluğu düşen alanı gösterir. Kayıtlar tek tek nesneyi açar: CMDB\'deki karşılığı, neden CI olmadığı ve kaynağın değeri ile golden record yan yana. Doğrulanmamış kaynak verisidir; buradan hiçbir şey yazılmaz. Sır, kişisel ve kısıtlı veri gözleme girmez; her erişim denetim izine yazılır.' },
  kaynaklar: { title: 'Veri Kaynakları', tab: 'Veri kaynakları', icon: 'plug', render: renderSources,
    help: 'Her veri kaynağı bir rolü doldurur. Kurallar role bağlı olduğu için ürün değiştiğinde kurallar değişmez. Devre kesici kısmi çalışmada yıkıcı işlemleri durdurur.' },
  politikalar: { title: 'Politikalar', icon: 'flag', render: renderPolicies, need: 'policy_view',
    help: 'Kurumun karar verdiği değerler: değişiklik dondurma takvimi, risk düzeyine göre onay kuralları ve risk eşikleri; görev önceliği ve süreleri, maruziyet görevleri, öznitelik güveni, yedeklilik, sahiplik onayı dönemi, değişim geçmişinin saklanması ve platform uyarıları. Bir değeri değiştirdiğinizde "Etkiyi gör" neyin nasıl değişeceğini gösterir (önce → sonra, etkilenen görev, CI veya değişiklik sayısı; hiçbir şey kaydetmez); "Taslak oluştur" değişiklik seti açar. Seti onaya gönderin; başka bir Politika yöneticisi onaylayıp yayınlayınca hemen yürürlüğe girer. Evren değişikliği onaylamaz: ServiceNow\'daki onay bu kurallarla karşılaştırılır, onay gerekirken onaysız planlanan değişiklik Değişiklikler sekmesinde "Onay eksik" olur.' },
  'surec-tanimi': { title: 'Süreç tanımı', tab: 'Süreç tanımı', icon: 'sliders', render: renderProcess, need: 'process',
    help: 'Kayıt türlerinin (olay, problem, değişiklik, talep) durum kuralları, geçişleri ve formu. Durumlar tablosu her durumda kaç açık kayıt olduğunu, duruma girerken hangi alanların zorunlu olduğunu ve durumun iş süresine etkisini (saat işler, durur, tamamlanır, iptal olur) gösterir. "Düzenle…" ile değiştirin; "Etkiyi gör" açık kayıtlara etkisini gösterir (geçişi kalkan, yeni zorunlu alanı boş, iş süresi değişen kayıtlar; hiçbir şey kaydetmez), "Taslak oluştur" şema değişiklik seti açar. Şema tasarımcısı hazırlar, başkası onaylar ve yayınlar; değişiklik dağıtımla yürürlüğe girer. Durum eklenip kaldırılmaz; açık bir durumdan hiçbir geçiş kalmazsa değişiklik reddedilir. Geri almak için Şema → seti açın → "Geri al".' },
  'yapay-zeka': { title: 'Yapay zekâ', icon: 'shield', render: renderAiGovernance, need: 'policy_view',
    help: 'Yapay zekâ yönetişimi (ISO/IEC 42001): Evren\'in yapay zekâ kullanımları, her birinin etki değerlendirmesi ve onaylı modeller. Bir kullanım yalnız açıksa, etki değerlendirmesi geçerliyse (gözden geçirme tarihi geçmemiş, kalan risk kabul edilen düzeyde) ve öneriyi yapan model onaylıysa çalışır; kapı her istekte bakar, reddedilen istek denetim izine yazılır. Yapay zekâ önerir, insan karar verir: öneriyi yapan kabul edemez. YZ-01 ve YZ-02 kontrolleri GRC Platformu\'na kanıt olarak gider. Değiştirmek için Politikalar → Yapay zekâ yönetişimi (değişiklik seti, dört göz). ISO/IEC 42001 madde numaraları ve Evren\'deki karşılıkları açılır bölümdedir; standardın metni lisanslıdır, GRC Platformu\'nda tutulur.' },
  sema: { title: 'Şema ve Değişiklikler', tab: 'Şema', icon: 'key', render: renderSchema, need: 'read_ci',
    help: 'Sınıf, alan, seçim listesi ve veri kaynağı yaşam döngüsü değişiklikleri taslak → onay → yayın akışıyla yapılır. Hazırlayan onaylayamaz. Yayınlanan set metadata/changes/ altına değişiklik dosyası olarak PR ile eklenir.' },
  kurallar: { title: 'Kural merkezi', tab: 'Kural merkezi', icon: 'sliders', render: renderRules,
    help: 'Akıl katmanının bütün kuralları tek yerde: tanımlama (IRE), uzlaştırma (rol önceliği), veri tazeleme, eskime, CMDB\'ye alma (kaynak kaydının CI olup olmayacağı; alınmayan kayıtlar nedenleriyle); ilişki, kalite ve kapsam, yetkisiz değişiklik kurallarına bağlantı. Her kuralın son 7 günde ne yaptığı ve "bu değer nereden geldi?" (bugünkü kayıtlarda kazanan rol). Kurallar metadata dosyalarındadır ve değişiklik setiyle yayınlanır; kalite ve kapsam kuralları panelden tanımlanır.' },
  yonetim: { title: 'Yönetim Paneli', tab: 'Panel', icon: 'gear', render: renderAdmin,
    help: 'Bütün yönetim işlerinin başlangıç noktası. Bir görev seçin: Evren ilgili pencereyi veya sayfayı açar. Yetkiniz olmayan görev gri görünür ve hangi rolün gerektiğini söyler. "Size düşen işler" sizin karar vermeniz gereken bekleyen işlerdir.' },
  gorevler: { title: 'Görevler', icon: 'check', render: renderTasks,
    help: 'Size ve grubunuza atanan yönetişim görevleri. Bir göreve tıklayın: ne yapılacağı, CI, son tarih ve "Kararı ver". Görev ServiceNow\'da açıldıysa da karar burada verilir; Evren ServiceNow kaydını kararla kapatır. Konfigürasyon yöneticisi görev açar, iptal eder, atanmamış ve dikkat isteyen görevleri ve kanalları yönetir.' },
  'ana-veriler': { title: 'Ana veriler', tab: 'Ana veriler', icon: 'layers', render: renderMasterData,
    help: 'CI\'ların başvurduğu kayıtlar ve değer listeleri tek yerde: konumlar, destek grupları, departmanlar, maliyet merkezleri, şirketler, seçim listeleri ve işletim sistemi kataloğu. Özet her türün yetkili kaynağını söyler. Ana veri Evren\'de yaratılmaz: grup, departman, maliyet merkezi ve şirket kaynağından gelir ve burada salt okunurdur; kişiler kurum dizininden gelir. Tek istisna konumdur: Konfigürasyon yöneticisi girer, başka bir yönetici onaylar. Seçim listeleri değişiklik setiyle, işletim sistemi kataloğu politika setiyle değişir.' },
  kullanicilar: { title: 'Kullanıcılar ve Roller', tab: 'Kullanıcılar', icon: 'key', render: renderUsers,
    help: 'Kişiler, gruplar, rol–yetki matrisi ve yetki geçmişi. Bir kişiye tıklayın: rolleri, kimin ne zaman hangi gerekçeyle verdiği ve "Rol ver" / "Geri al". Yetkili roller süreli verilir; kimse kendine rol veremez; birleşemeyen roller (görevler ayrılığı) önceden uyarılır. Yetki yöneticisi yönetir, Denetçi görür.' },
  kilavuz: { title: 'Kullanım Kılavuzu', tab: 'Kılavuz', icon: 'book', render: renderGuide,
    help: 'Önce genel bilgi, ayrıntı konu sayfalarında, teknik belgeler bağlantıyla. Soldaki aramayla konu bulun; her sayfanın sonunda önceki ve sonraki konuya geçin.' },
  belge: { title: 'Teknik Belge', icon: 'book', render: renderDoc,
    help: 'Mimari, güvenlik, API ve karar kayıtları. Oturum açılmış canlı kurulumda uygulama içinde açılır.' },
  denetim: { title: 'Denetim İzi', tab: 'Denetim izi', icon: 'shield', render: renderAudit,
    help: 'Kim, ne zaman, neyi, nereden ve hangi sonuçla yaptı. Olaylar sekmesinde dönem, akış, kategori ve sonuçla süzün; bir olaya tıklayın: ayrıntı, kaynak IP, istek kimliği ve mührü. "Bu kişinin olayları" ve "Aynı istekteki olaylar" ile iz sürün; CSV veya NDJSON indirin (aktarma da kaydedilir). Bütünlük sekmesinde saatlik zincirli mühürler ve doğrulama; İncelemeler sekmesinde dönemi gözden geçirip kaydedin. Yalnızca Denetçi görür.' },
  'sistem-durumu': { title: 'Sistem Durumu', tab: 'Sistem durumu', icon: 'heart', render: renderSystem, need: 'system',
    help: 'Veritabanı, göçler, Kafka, OpenSearch, servis nabızları (uzlaştırıcı, alım tüketicisi, dizinleyici, bağlayıcı çalıştırıcı, alım geçidi), olay yayını, istek kuyrukları ve kaynak çalışmaları. "Bu kurulumda yok": servis veya bileşen bu ortamda çalışmıyor. Yalnızca Platform operatörü, Veri sorumlusu ve Denetçi görür. Uyarılar bölümünde görev çalışanının kurallarla açtığı platform uyarıları; Platform operatörü gerekçeyle onaylar, koşul kalkınca uyarı kendiliğinden çözülür. Bildirimler bölümünde e-posta ve Teams kanallarının durumu, rol ve grup yönlendirmeleri ve sınama bildirimi.' },
  'buyuk-resim': { title: 'Büyük Resim', tab: 'Büyük resim', icon: 'orbit', render: renderBigPicture,
    help: 'Tek sayfalık mimari özet: kaynak rolleri, alım, ara katman, kayıt sistemi, tüketim, ServiceNow geçişi, güvenlik ve fazlar.' },
  mimari: { title: 'Mimari Harita', tab: 'Mimari', icon: 'map', render: renderArchitecture,
    help: 'Bileşen düzeyinde harita. Bir kutuya tıklayın veya Tab ile gelip Enter\'a basın; ayrıntı ve yol haritası bağlantısı açılır. Esc kapatır.' },
  'yol-haritasi': { title: 'Yol Haritası', tab: 'Yol haritası', icon: 'flag', render: renderRoadmap,
    help: 'Fazlar, adımlar, çıkış kriterleri ve sizden gereken karar/erişimler. Aynı plan docs/PROJE-PLANI.md dosyasındadır.' },
};

// Gezinme (U8.10): altı bölüm uygulama çubuğunda (ikon + kısa ad); bölümün sayfaları üst çubukta sekme.
// Bir bölüme dönülünce o bölümde en son açılan sekme açılır.
// Sade arayüz (X1, ADR-0105): bölümde en çok MAX_TABS sekme; ``more`` listesindekiler "Daha fazla" menüsündedir.
// Açık sayfa menüdeyse sekme olarak görünür (nerede olduğunuz hep görünür). Yetkisi az olana menüye gerek kalmazsa
// sekmeler düz gösterilir; menü en az iki öğe için açılır.
const HUBS = [
  { id: 'ana', label: 'Ana sayfa', icon: 'home', routes: ['genel-bakis'] },
  { id: 'islerim', label: 'İşlerim', icon: 'inbox', routes: ['gorevler', 'kayitlar', 'onaylar', 'kuyruk', 'anomaliler', 'sahiplik-onayi', 'oneriler'], also: ['gozden-gecir'] },
  { id: 'cmdb', label: 'CMDB', icon: 'server', routes: ['cmdb', 'ci', 'iliski-haritasi', 'saglik', 'ana-veriler', 'veri-modeli', 'senaryo', 'taban', 'eskime', 'yasam-sonu', 'lisanslar', 'degisiklikler', 'maliyet', 'maruziyet'],
    more: ['senaryo', 'taban', 'eskime', 'yasam-sonu', 'lisanslar', 'degisiklikler', 'maliyet', 'maruziyet'], also: ['degisiklik-plani'] },
  { id: 'kaynaklar', label: 'Kaynaklar', icon: 'plug', routes: ['kaynaklar', 'veri-akisi', 'kaynak-verisi', 'kurallar', 'replika', 'kontroller', 'golge-mod', 'olay-abonelikleri'],
    more: ['golge-mod', 'olay-abonelikleri'] },
  { id: 'yonetim', label: 'Yönetim', icon: 'gear', routes: ['yonetim', 'kullanicilar', 'politikalar', 'denetim', 'sistem-durumu', 'sema', 'yapay-zeka', 'surec-tanimi'],
    more: ['sema', 'yapay-zeka', 'surec-tanimi'] },
  { id: 'kilavuz', label: 'Kılavuz', icon: 'book', routes: ['kilavuz', 'buyuk-resim', 'mimari', 'yol-haritasi'], also: ['belge'] },
];
const MAX_TABS = 6;
// Taşınan ekranlar (X1, ADR-0105): eski bağlantı ve yer imleri yeni yere yönlenir
const MOVED = {
  'referans-verileri': (p) => `ana-veriler/${p || 'konumlar'}`,
  'isletim-sistemleri': () => 'ana-veriler/isletim-sistemleri',
  'veri-modeli': (p) => (p === 'degerler' ? 'ana-veriler/secim-listeleri' : null),
};
/** Sekmenin kısa açıklaması: yardım metninin ilk cümlesi (sekme ipucu ve menü satırı); kısaltmada ("ör.") bölmez. */
function shortHelp(r) {
  const text = ROUTES[r]?.help || '';
  for (const m of text.matchAll(/[.?!](?=\s|$)/g)) {
    if (/\b(ör|vb|bkz|vs)$/i.test(text.slice(0, m.index))) continue;
    const first = text.slice(0, m.index + 1);
    return first.length > 160 ? `${first.slice(0, 157).trimEnd()}…` : first;
  }
  return text.length > 160 ? `${text.slice(0, 157).trimEnd()}…` : text;
}
let closeMoreMenu = null;
let moveMoreMenu = null;
const HUB_OF = Object.fromEntries(HUBS.flatMap((hb) => [...hb.routes, ...(hb.also || [])].map((r) => [r, hb])));
const lastRoute = {};
let queuePending = 0;
let caps = null; // /me yetenekleri; yalnız yetkisi olana görünen sekmeler (ör. kısıtlı veri: Maruziyet)
// Devredilen modüller (O1, ADR-0096): rota → modül. Sekmesi görünmez; doğrudan açılırsa devir notu gösterilir.
let frozen = new Map();
const frozenReady = frozenModules()
  .then((mods) => { frozen = new Map(mods.flatMap((m) => m.routes.map((r) => [r, m]))); markNav(parseHash().route); })
  .catch(() => {});
// Müşteri personeli (T1.6, ADR-0102): yalnız kendi CI'ları, ilişki haritası ve CMDB başlangıcı. Öteki ekranlar
// gösterilmez ve çağrılmaz (API onlara 403 musteri_kapsami_disi verir).
const CUSTOMER_ROUTES = new Set(['cmdb', 'ci', 'iliski-haritasi']);
let customer = false;
const identityReady = backend().then((b) => { customer = Boolean(b.me?.customer); }).catch(() => {});
// Veri bölümlerinin (İşlerim, CMDB, Kaynaklar) sekmeleri CI okuma yetkisi ister: yalnız platform rolü taşıyan kişi
// (operatör, yetki yöneticisi; Okuyucu verilmemiş) açınca "yetkiniz yok" görmesin diye onları hiç görmez (Q1).
// Kendi yetkisini söyleyen sekme (need) onu kullanır; görevler herkese açıktır.
const DATA_HUBS = new Set(['islerim', 'cmdb', 'kaynaklar']);
// CMDB'yi yalnız koşullu okuyan kişi (ör. Talep eden) müşteri ekranlarının karşılığını görür: CMDB başlangıcı, CI listesi
// ve ilişki haritası satır süzgeciyle çalışır; öteki veri sekmeleri tam okuma ister (API de öyle yanıtlar; Q1)
const needOf = (r) => ROUTES[r].need || (caps && r !== 'gorevler' && DATA_HUBS.has(HUB_OF[r]?.id)
  ? (CUSTOMER_ROUTES.has(r) ? 'see_ci' : 'read_ci') : null);
const visible = (r) => (customer ? CUSTOMER_ROUTES.has(r)
  : !frozen.has(r) && (!needOf(r) || Boolean(caps?.[needOf(r)])));

function buildNav(queueCount = queuePending) {
  queuePending = queueCount;
  const nav = clear(document.getElementById('nav'));
  for (const hub of HUBS) {
    if (!hub.routes.some(visible)) continue;  // görünür sekmesi olmayan bölüm menüde yer almaz (müşteri, platform rolü)
    nav.append(h('a', { class: 'hub', href: `#/${lastRoute[hub.id] || hub.routes.find(visible)}`, dataset: { hub: hub.id } },
      h('span', { class: 'hub-icon' }, icon(hub.icon),
        hub.id === 'islerim' && queueCount ? h('span', { class: 'nav-count', 'aria-label': `${queueCount} bekleyen` }, String(queueCount)) : null),
      h('span', { class: 'hub-label' }, hub.label)));
  }
  markNav(parseHash().route);
}

function markNav(route) {
  const hub = HUB_OF[route];
  if (hub) lastRoute[hub.id] = hub.routes.includes(route) ? route : lastRoute[hub.id];
  document.querySelectorAll('#nav a.hub').forEach((a) => {
    if (a.dataset.hub === hub?.id) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
    const h0 = HUBS.find((x) => x.id === a.dataset.hub);
    a.setAttribute('href', `#/${lastRoute[h0.id] || h0.routes.find(visible) || h0.routes[0]}`);
  });
  const sub = clear(document.getElementById('subnav'));
  const shown = hub ? hub.routes.filter((r) => visible(r) || (r === route && !frozen.has(r))) : [];
  sub.hidden = !hub || shown.length < 2;
  if (sub.hidden) return;
  const moreSet = new Set(hub.more || []);
  let extra = shown.filter((r) => moreSet.has(r));
  let tabs = shown.filter((r) => !moreSet.has(r));
  if (shown.length <= MAX_TABS || extra.length < 2) { tabs = shown; extra = []; } else if (extra.includes(route)) {
    tabs = [...tabs, route];
    extra = extra.filter((r) => r !== route);
  }
  for (const r of tabs) {
    sub.append(h('a', { class: 'subtab', href: `#/${r}`, dataset: { route: r }, 'aria-current': r === route ? 'page' : null, title: shortHelp(r) },
      ROUTES[r].tab || ROUTES[r].title,
      r === 'kuyruk' && queuePending ? h('span', { class: 'nav-count', 'aria-label': `${queuePending} bekleyen` }, String(queuePending)) : null));
  }
  if (extra.length) sub.append(moreMenu(extra));
}

/** "Daha fazla" menüsü (X1): açılır bağlantı listesi (menü rolü değil, açılır bölüm deseni). Ok tuşlarıyla gezilir,
 * Esc kapatır ve odağı düğmeye döndürür. Alt çubuk yatay kaydığı için liste sabit konumla düğmenin altına açılır. */
function moreMenu(routes) {
  const button = h('button', { type: 'button', class: 'subtab subtab-more', id: 'subnavMore', 'aria-expanded': 'false',
    'aria-controls': 'subnavMenu' }, 'Daha fazla', icon('chev'));
  const links = routes.map((r) => h('a', { class: 'subnav-item', href: `#/${r}`, dataset: { route: r } },
    h('strong', {}, ROUTES[r].tab || ROUTES[r].title), h('span', { class: 'cell-sub' }, shortHelp(r))));
  const menu = h('div', { class: 'subnav-menu', id: 'subnavMenu', hidden: true, role: 'group', 'aria-label': 'Öteki sayfalar' }, links);
  const close = (focus) => {
    if (menu.hidden) return;
    menu.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    if (focus) button.focus();
  };
  // CSSOM ile konum (CSP: satır içi stil özniteliği değil). Üst çubuk (backdrop-filter) sabit konumun kapsayıcısı
  // olabildiği için önce kapsayıcının başlangıcı ölçülür; dar ekranda sağ kenara taşmaz.
  const position = () => {
    const r = button.getBoundingClientRect();
    const place = (top, left) => { menu.style.top = `${Math.round(top)}px`; menu.style.left = `${Math.round(left)}px`; };
    place(0, 0);
    const origin = menu.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.left, window.innerWidth - menu.offsetWidth - 8));
    place(r.bottom + 4 - origin.top, left - origin.left);
  };
  const open = () => {
    menu.hidden = false;
    position();
    button.setAttribute('aria-expanded', 'true');
    links[0]?.focus();
  };
  button.addEventListener('click', (ev) => { ev.stopPropagation(); if (menu.hidden) open(); else close(false); });
  button.addEventListener('keydown', (ev) => { if (ev.key === 'ArrowDown') { ev.preventDefault(); open(); } });
  menu.addEventListener('keydown', (ev) => {
    const i = links.indexOf(document.activeElement);
    if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(true); }
    if (ev.key === 'ArrowDown') { ev.preventDefault(); links[(i + 1) % links.length].focus(); }
    if (ev.key === 'ArrowUp') { ev.preventDefault(); links[(i - 1 + links.length) % links.length].focus(); }
    if (ev.key === 'Home') { ev.preventDefault(); links[0].focus(); }
    if (ev.key === 'End') { ev.preventDefault(); links[links.length - 1].focus(); }
  });
  menu.addEventListener('focusout', (ev) => { if (!menu.contains(ev.relatedTarget) && ev.relatedTarget !== button) close(false); });
  menu.addEventListener('click', () => close(false));
  closeMoreMenu = () => close(false);
  moveMoreMenu = () => { if (!menu.hidden) position(); };
  return h('span', { class: 'subnav-more' }, button, menu);
}

function setupAccount() {
  const button = document.getElementById('meButton');
  const panel = document.getElementById('mePanel');
  const close = () => { panel.hidden = true; button.setAttribute('aria-expanded', 'false'); };
  button.addEventListener('click', (ev) => {
    ev.stopPropagation();
    panel.hidden = !panel.hidden;
    button.setAttribute('aria-expanded', panel.hidden ? 'false' : 'true');
  });
  document.addEventListener('click', (ev) => { if (!panel.hidden && !panel.contains(ev.target)) close(); });
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !panel.hidden) { close(); button.focus(); } });
}

/** Taşınan bir ekranın eski adresi ise yeni adres (``#/`` olmadan); değilse ``null``. */
function movedHash() {
  const [route, ...rest] = decodeURIComponent(location.hash.replace(/^#\/?/, '')).split('/').filter(Boolean);
  return MOVED[route]?.(rest.join('/') || null) || null;
}

function parseHash() {
  const raw = movedHash() || decodeURIComponent(location.hash.replace(/^#\/?/, ''));
  const home = customer ? 'cmdb' : 'genel-bakis';
  const [route = home, ...rest] = raw.split('/').filter(Boolean);
  return { route: ROUTES[route] ? route : home, param: rest.join('/') || null };
}

/** Müşteri personeline açık olmayan ekran (T1.6): sayfa yüklenmez, uç çağrılmaz. */
function customerNote(view, route) {
  view.append(h('section', { class: 'panel', id: 'customerNotice', 'aria-labelledby': 'customerNoticeTitle' },
    h('div', { class: 'panel-title' }, h('h2', { id: 'customerNoticeTitle' }, `${ROUTES[route].title}: size açık değil`)),
    h('p', {}, 'Müşteri personeli şirketinin CI\'larını, ilişkilerini ve etkisini görür. Bu ekran kurum içi bir iştir.'),
    h('p', {}, h('a', { href: '#/ci', id: 'customerBack' }, 'CI\'larıma dön'))));
}

let current = null;

/** Devredilen modülün sayfası: ne olduğu, nereye gittiği ve Evren'de neyin kaldığı (O1, ADR-0096). */
function frozenNote(view, route, m) {
  const title = ROUTES[route].title;
  view.append(h('section', { class: 'panel', id: 'frozenNotice', 'aria-labelledby': 'frozenTitle' },
    h('div', { class: 'panel-title' }, h('h2', { id: 'frozenTitle' }, `${title}: ${m.to} uygulamasına devredildi`)),
    h('p', {}, `${m.label}.`),
    h('p', {}, m.reason),
    h('p', { class: 'muted small' }, 'Evren yalnız CMDB\'nin görevini üstlenir (ADR-0095). Bu bölüm alan uygulama canlıya geçene kadar dondurulmuştur; kayıtlar ve geçmiş silinmedi.'),
    h('p', {}, h('a', { href: '#/cmdb', id: 'frozenBack' }, 'CMDB başlangıcına dön'))));
}

let navSeq = 0;

async function navigate() {
  // Açılışta kimlik ve devir listesi beklenirken adres yeniden değişirse (ör. bağlantıya hemen tıklama) yalnız son
  // gezinme sayfayı kurar; yoksa iki çağrı aynı sayfayı iki kez çizer.
  const my = ++navSeq;
  await identityReady;
  await frozenReady;
  if (my !== navSeq) return;
  const moved = movedHash();
  if (moved) history.replaceState(null, '', `#/${moved}`);
  const { route, param } = parseHash();
  const view = document.getElementById('view');
  markNav(route);
  if (current && current.route === route && current.update) {
    current.update(param);
    return;
  }
  closeDetail({ silent: true });
  clear(view);
  setHeader({ title: ROUTES[route].title, crumbs: [[ROUTES[route].title]] });
  if (frozen.has(route) || (customer && !visible(route))) {
    current = { route };
    if (customer) customerNote(view, route);
    else frozenNote(view, route, frozen.get(route));
    document.getElementById('main').focus({ preventScroll: true });
    return;
  }
  try {
    const instance = (await ROUTES[route].render(view, param)) || {};
    current = { route, update: instance.update };
  } catch (err) {
    current = null;
    clear(view).append(errorBox(`Sayfa yüklenemedi: ${err.message}`));
    console.error(err);
  }
  // Sayfa bir paneli veya pencereyi açtıysa (ör. #/ci/<sys_id> doğrudan bağlantısı) odak orada kalır; geç biten
  // bir istekten sonra odağı ana alana çekmek, kullanıcının o arada odakladığı düğmeyi elinden alırdı.
  // Sayfa kendi içinde bir öğeye odak verdiyse (ör. #/sistem-durumu/uyarilar bölümü) odak orada kalır.
  if (!isDetailOpen() && !isOverlayOpen() && !view.contains(document.activeElement)) {
    document.getElementById('main').focus({ preventScroll: true });
  }
}

async function searchItems(query = '') {
  const items = Object.entries(ROUTES).filter(([id]) => visible(id))
    .map(([id, r]) => ({ group: 'Sayfalar', label: r.title, kind: 'Sayfa', href: `#/${id}`, keywords: shortHelp(id) }));
  // Eylemler (X1, ADR-0105): Yönetim Paneli'nin görev kataloğundan, yetkinizin yettikleri; yalnız yazınca görünür
  if (query && !customer) {
    for (const a of actionItems(caps || {}, (r) => Boolean(ROUTES[r]) && visible(r))) {
      items.push({ group: 'Eylemler', label: a.title, sub: a.group, kind: 'Eylem', href: a.href, run: a.run });
    }
  }
  try {
    const [cis, src, queue] = await Promise.all([
      query ? globalSearch(query, 25) : Promise.resolve({ items: [] }),
      customer ? { sources: [] } : sourcesView(), customer ? { items: [] } : queueView('open')]);
    const group = cis.degraded ? 'Konfigürasyon öğeleri (yedek arama)' : 'Konfigürasyon öğeleri';
    for (const c of cis.items) {
      items.push({ group, label: c.name, sub: [c.class_label, c.ip_address, c.fqdn].filter(Boolean).join(' · '),
        kind: c.class_label, href: `#/ci/${c.sys_id}`, keywords: `${c.sys_id} ${c.os || ''} ${c.sources.join(' ')}`,
        matched: cis.engine === 'opensearch' });
    }
    for (const s of src.sources) {
      items.push({ group: 'Veri kaynakları', label: s.label_tr, sub: `${s.name} · ${s.role_label}`, kind: 'Kaynak', href: `#/kaynaklar/${s.name}`,
        keywords: `${s.product?.name || ''} ${s.product?.vendor || ''} ${s.connector || ''}` });
    }
    for (const q of queue.items) {
      items.push({ group: 'Eşleştirme kuyruğu', label: `${q.code || q.id} · ${q.record.name || q.source_key}`, sub: q.summary, kind: q.data_source,
        href: `#/kuyruk/${q.id}` });
    }
  } catch { /* veri alınamazsa yalnızca sayfalar */ }
  return items;
}

async function openHelp() {
  const { route, param } = parseHash();
  const r = ROUTES[route];
  // Ekranın kılavuzdaki konusu (docs/kilavuz/kilavuz.yaml → routes; önce alt sekme, ör. ana-veriler/isletim-sistemleri);
  // yoksa kılavuz başlangıcı
  const g = customer ? null : await guide().catch(() => null);
  const topicId = (param && g?.route_topics?.[`${route}/${param.split('/')[0]}`]) || g?.route_topics?.[route];
  const topic = topicId && g.topics.find((x) => x.id === topicId);
  const guideLink = customer ? null : h('p', { class: 'help-guide' }, icon('book'), ' ', topic
    ? h('a', { href: `#/kilavuz/${topic.id}`, id: 'helpGuideLink', onclick: () => closeOverlay() }, `Kılavuzda aç: ${topic.title}`)
    : h('a', { href: '#/kilavuz', id: 'helpGuideLink', onclick: () => closeOverlay() }, 'Kullanım kılavuzunu aç'));
  dialog({
    title: `${r.title} · yardım`,
    body: [
      h('p', {}, frozen.has(route) ? `${frozen.get(route).to} uygulamasına devredildi. ${frozen.get(route).reason}` : r.help),
      guideLink,
      h('p', {}, 'Klavye: Ctrl+K hızlı arama · ? bu yardım · Esc paneli veya pencereyi kapatır · Tab ile satırlara gelip Enter ile açın.'),
      h('p', { class: 'muted' }, document.body.dataset.mode === 'api'
        ? 'Veriler Evren API\'sinden gelir; yazma işlemleri yetkinize göre açılır.'
        : 'Demo modu: CI, çalışma ve kuyruk kayıtları sentetiktir; kurallar, roller ve eşleme dosyaları gerçek metadata\'dır.'),
    ],
  });
}

function setupShell() {
  append(document.getElementById('brandMark'), icon('orbit'));
  append(document.getElementById('helpOpen'), icon('help'));
  document.getElementById('searchOpen').prepend(icon('search'));
  document.getElementById('searchOpen').addEventListener('click', () => palette(searchItems));
  document.getElementById('helpOpen').addEventListener('click', openHelp);
  document.getElementById('closeDetail').addEventListener('click', () => closeDetail());
  setupAccount();
  // "Daha fazla" menüsü dışarı tıklanınca ya da pencere boyutu değişince kapanır; alt çubuk kayınca düğmeyi izler
  document.addEventListener('click', (ev) => { if (!ev.target.closest?.('.subnav-more')) closeMoreMenu?.(); });
  window.addEventListener('resize', () => closeMoreMenu?.());
  document.getElementById('subnav').addEventListener('scroll', () => moveMoreMenu?.());
  document.addEventListener('keydown', (ev) => {
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || '');
    if ((ev.ctrlKey || ev.metaKey) && fold(ev.key) === 'k') { ev.preventDefault(); palette(searchItems); return; }
    if (ev.key === 'Escape') {
      if (closeOverlay()) { ev.preventDefault(); return; }
      if (isDetailOpen()) { ev.preventDefault(); closeDetail(); return; }
    }
    if (ev.key === '?' && !typing && !isOverlayOpen()) { ev.preventDefault(); openHelp(); }
  });
}

/** Yerel hesabın parola değişimi (ADR-0083): eski parola zorunlu; öteki oturumlar kapanır. */
function changePassword() {
  const field = (id, label, auto) => [h('label', { for: id }, label),
    h('input', { id, type: 'password', autocomplete: auto, maxlength: 128, required: true })];
  const msg = h('p', { class: 'notice bad', id: 'pwError', role: 'alert', hidden: true });
  const save = h('button', { class: 'btn', type: 'submit', id: 'pwSave', form: 'pwForm' }, 'Parolayı değiştir');
  const form = h('form', { id: 'pwForm', class: 'pw-form', novalidate: true, onsubmit: async (ev) => {
    ev.preventDefault();
    const cur = document.getElementById('pwCurrent').value;
    const a = document.getElementById('pwNew').value;
    const fail = (text) => { msg.textContent = text; msg.hidden = false; };
    if (!cur) { fail('Şu anki parolanızı yazın.'); return; }
    if (a.length < 12) { fail('Yeni parola en az 12 karakter olmalı.'); return; }
    if (a !== document.getElementById('pwNew2').value) { fail('Yeni parolalar aynı değil.'); return; }
    save.disabled = true;
    try {
      const res = await fetch('/auth/local/password', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-Evren-Request': '1' },
        body: JSON.stringify({ current_password: cur, new_password: a }) });
      const data = await res.json().catch(() => null);
      if (!res.ok) { fail(data?.error?.message || `Parola değişmedi (HTTP ${res.status}).`); return; }
      closeOverlay();
      toast(data.message);
    } finally { save.disabled = false; }
  } },
  field('pwCurrent', 'Şu anki parola', 'current-password'),
  field('pwNew', 'Yeni parola (en az 12 karakter)', 'new-password'),
  field('pwNew2', 'Yeni parola (tekrar)', 'new-password'), msg);
  dialog({ title: 'Parolamı değiştir', body: [
    h('p', { class: 'muted' }, 'Adınızı ya da kullanıcı adınızı içermeyen, uzun bir parola seçin. Değişince başka cihazlardaki oturumlarınız kapanır.'),
    form], footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
  focus: form.querySelector('#pwCurrent') });
}

async function setupIdentity() {
  const { mode, me } = await backend();
  document.body.dataset.mode = mode;
  caps = me?.can || null;
  markNav(parseHash().route);
  const flag = document.querySelector('.demo-flag');
  const box = document.querySelector('.identity');
  if (mode === 'api') {
    // Müşteri personeli kurum özetini çağırmaz (T1.6); sentetik veri bayrağı da kurum içi bilgidir. CI okuyamayan
    // platform rolü de çağırmaz; çağrı beklenmez ki hata olursa ad, bildirim ve çıkış yine kurulsun (Q1)
    flag.hidden = true;
    if (!me.customer && caps?.read_ci) overview().then((d) => { flag.hidden = !d.summary.synthetic; }).catch(() => {});
    clear(box).append(h('strong', {}, me.name), h('span', {}, me.roles.map((r) => r.label_tr).join(', ') || 'Rol yok'));
    const avatar = document.getElementById('meButton');
    avatar.textContent = (me.name || '?').trim().charAt(0).toLocaleUpperCase('tr');
    avatar.setAttribute('aria-label', `Hesabım: ${me.name}`);
    avatar.title = me.name;
    setupNotifications();
    if (me.mode === 'local') {
      box.append(h('button', { class: 'btn ghost small', type: 'button', id: 'changePassword', onclick: changePassword },
        'Parolamı değiştir'));
    }
    if (me.mode === 'entra' || me.mode === 'local') {
      box.append(h('button', { class: 'btn ghost small', type: 'button', id: 'signOut', onclick: async () => {
        await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin', headers: { 'X-Evren-Request': '1' } });
        location.assign(me.mode === 'local' ? '/giris.html' : '/auth/login');
      } }, 'Çıkış'));
    }
  }
}

setupShell();
buildNav(0);
setupIdentity().catch(() => {});
identityReady.then(() => {
  buildNav(0);
  if (!customer && (!caps || caps.read_ci)) queueCounts().then((n) => buildNav(n)).catch(() => {});
  if (!location.hash) history.replaceState(null, '', customer ? '#/cmdb' : '#/genel-bakis');
  navigate();
});
window.addEventListener('hashchange', navigate);
