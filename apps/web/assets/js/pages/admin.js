// Yönetim paneli (U8.2, ADR-0033): bütün yönetim işlerinin tek başlangıç noktası. Görev odaklıdır ("Ne yapmak
// istiyorsunuz?"): her görev ilgili akışı açar (pencere veya sayfa), kılavuzdaki konusuna bağlanır. Yetki yoksa görev
// gri görünür ve hangi rolün gerektiği yazar; hazırlanmakta olan görev açıkça işaretlidir. Üstte kişiye düşen
// bekleyen işler. Derin bağlantı: #/yonetim/<görev> görevi bulur, odaklar ve yetki varsa başlatır.
import { h, clear, fold, pill } from '../lib/dom.js';
import { icon } from '../lib/icons.js';
import { closeOverlay, dialog, setHeader, toast } from '../lib/shell.js';
import { adminAttention, adminReadiness, backend, ciDetail, ciSearch, frozenRoutes } from '../lib/data.js';
import { openCreateDialog } from './ci-create.js';
import { openImportDialog } from './ci-import.js';
import { openAddRelationDialog } from './ci-relations.js';
import { openChangeSetFor } from './schema.js';
import { openClassWizard, openFieldWizard } from './schema-wizard.js';
import { openIntegrationWizard } from './integration-wizard.js';

/** Yetenek → bu işi yapabilen rol (yetkisiz kullanıcıya yol gösterir). */
const ROLE_FOR = {
  create_ci: 'Konfigürasyon analisti', relate: 'Konfigürasyon analisti', review_match: 'Eşleştirme analisti',
  schema_draft: 'Şema tasarımcısı', schema_approve: 'Şema onaylayıcı', connector_admin: 'Veri sorumlusu',
  retire: 'Veri sorumlusu', anomaly_review: 'Veri sorumlusu', attest: 'CI sahibi', system: 'Platform operatörü',
  ops_admin: 'Platform operatörü',
  iam_admin: 'Yetki yöneticisi', audit_read: 'Denetçi', audit_review: 'Denetçi', iam_read: 'Yetki yöneticisi veya Denetçi',
  task_admin: 'Konfigürasyon yöneticisi', replica_admin: 'Konfigürasyon yöneticisi veya Platform yöneticisi',
  policy_draft: 'Politika yöneticisi veya Konfigürasyon yöneticisi',
  rules_admin: 'Veri sorumlusu', license_write: 'Lisans yöneticisi', list_view: 'Konfigürasyon yöneticisi',
  reference: 'Konfigürasyon yöneticisi',
};

/** CI seçici: ilişki eklemek gibi bir CI üzerinde yapılan işler için. */
function pickCi(title, onPick) {
  const input = h('input', { type: 'search', id: 'pickCiSearch', class: 'searchbar', placeholder: 'Ad, IP veya FQDN yazın',
    'aria-label': 'CI ara', autocomplete: 'off', 'aria-controls': 'pickCiResults' });
  const list = h('ul', { class: 'pick-list', id: 'pickCiResults', 'aria-label': 'Sonuçlar', 'aria-live': 'polite' });
  let timer = null;
  input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = input.value.trim();
      if (q.length < 2) { clear(list); return; }
      const res = await ciSearch({ q, limit: 8 });
      clear(list).append(...res.items.map((c) => h('li', {}, h('button', { class: 'pick-item', type: 'button',
        dataset: { id: c.sys_id }, onclick: () => { closeOverlay(); onPick(c.sys_id); } },
      h('strong', {}, c.name), h('span', { class: 'cell-sub' }, c.class_label)))));
      if (!res.items.length) list.append(h('li', { class: 'muted small' }, 'Eşleşen CI yok.'));
    }, 250);
  });
  dialog({ title, body: [h('p', { class: 'muted small' }, 'Önce işlem yapılacak CI\'ı seçin.'),
    h('label', { class: 'field', for: 'pickCiSearch' }, 'CI'), input, list], focus: input });
}

/** Görevler: grup → [{ id, title, desc, icon, cap?, run?|href?, soon?, guide }]. */
function tasks(goCi) {
  return [
    { group: 'CMDB kayıtları', desc: 'Kayıt eklemek, bulmak, düzeltmek ve ilişkilendirmek.', items: [
      { id: 'yeni-ci', title: 'Yeni CI ekle', icon: 'server', cap: 'create_ci', guide: 'ci-ekleme',
        desc: 'Tek bir kaydı elle girin; Evren önce var olan bir kayıtla eşleşip eşleşmediğine bakar.',
        run: () => openCreateDialog(async (id) => { location.hash = `#/ci/${id}`; }) },
      { id: 'csv', title: 'CSV ile toplu içe aktar', icon: 'layers', cap: 'create_ci', guide: 'ci-ekleme',
        desc: 'Bir dosyadaki kayıtları önce önizleyin, sonra onaylayın. Önizleme hiçbir şey yazmaz.',
        run: () => openImportDialog(() => { location.hash = '#/ci'; }) },
      { id: 'ci-bul', title: 'CI bul ve düzenle', icon: 'search', guide: 'ci-bulma', href: '#/ci',
        desc: 'Ara, süz, bir CI açıp değerlerinin nereden geldiğini gör ve düzelt.' },
      { id: 'liste-gorunumu', title: 'Herkesin göreceği liste görünümü kaydet', icon: 'layers', cap: 'list_view', guide: 'ci-bulma',
        href: '#/ci', desc: 'Sütunları, koşulları ve sırayı seçin; "Görünümü kaydet"te paylaşımı açın. Görünüm yetki vermez.' },
      { id: 'iliski', title: 'İlişki ekle', icon: 'graph', cap: 'relate', guide: 'ci-ekleme',
        desc: 'Bir CI seçin ve başka bir CI ile ilişkilendirin; izin verilmeyen ilişki reddedilir.',
        run: () => pickCi('İlişki ekle: CI seçin', async (id) => {
          const c = await ciDetail(id);
          if (c) openAddRelationDialog(c, () => goCi(id));
        }) },
      { id: 'referans', title: 'Konum gir; ana veri isteklerini onayla', icon: 'layers', cap: 'reference',
        guide: 'referans-verileri', href: '#/ana-veriler/konumlar',
        desc: 'Konumun yetkili kaynağı Evren\'dir: elle ya da CSV ile girin, başka bir yönetici onaylar. Grup, şirket, departman ve maliyet merkezi kaynağından gelir; burada görülür.' },
      { id: 'harita', title: 'İlişki haritasını görüntüle', icon: 'graph', guide: 'ci-bulma', href: '#/iliski-haritasi',
        desc: 'Bir CI\'ın çevresi: ona bağımlı olanlar ve bağımlılıkları, istenirse geçmiş bir anda.' },
      { id: 'kuyruk', title: 'Eşleştirme kararlarını ver', icon: 'inbox', cap: 'review_match', guide: 'eslestirme',
        href: '#/kuyruk', desc: 'Evren\'in emin olamadığı eşleşmeleri karara bağlayın.' },
    ] },
    { group: 'Veri modeli', desc: 'Sınıf ve alanlar değişiklik setiyle eklenir: taslak, başka birinin onayı, yayın.', items: [
      { id: 'sinif', title: 'Yeni sınıf ekle', icon: 'tree', cap: 'schema_draft', guide: 'veri-modeli',
        desc: 'Adım adım: üst sınıf, ad ve öznitelikler; doğrulanır ve onaya gönderilir (ör. yeni bir cihaz tipi).',
        run: () => openClassWizard() },
      { id: 'alan', title: 'Sınıfa alan ekle', icon: 'tree', cap: 'schema_draft', guide: 'veri-modeli',
        desc: 'Adım adım: sınıf, alanlar (seçim değerleriyle); alt sınıflar devralır.',
        run: () => openFieldWizard() },
      { id: 'secim', title: 'Seçim listelerini yönet', icon: 'sliders', cap: 'schema_draft', guide: 'referans-verileri',
        href: '#/ana-veriler/secim-listeleri',
        desc: 'Değer ekleyin, etiketini ya da sırasını değiştirin, kullanımdan kaldırın; kaynakların liste dışı yazımlarını bir değere eşleyin.' },
      { id: 'degisiklik-seti', title: 'Değişiklik seti hazırla (gelişmiş)', icon: 'layers', cap: 'schema_draft', guide: 'veri-modeli',
        desc: 'Birden çok işlemi (alan değiştirme, kullanımdan kaldırma…) tek sette elle hazırlayın.',
        run: (opener) => openChangeSetFor({ op: 'modify_field' }, opener) },
      { id: 'sema-onay', title: 'Değişiklikleri onayla ve yayımla', icon: 'check', cap: 'schema_approve', guide: 'veri-modeli',
        href: '#/sema', desc: 'Başkasının hazırladığı değişiklik setini inceleyin, onaylayın veya reddedin.' },
      { id: 'model', title: 'Veri modelini incele', icon: 'tree', guide: 'veri-modeli', href: '#/veri-modeli',
        desc: 'Sınıf ağacı, alanlar, kimlik kuralları ve izinli ilişkiler.' },
    ] },
    { group: 'Kurallar', desc: 'Kimlik, uzlaştırma, tazeleme ve eskime kuralları; değişiklik setiyle, etki provasıyla.', items: [
      { id: 'kural-tanimlama', title: 'Tanımlama (kimlik) kuralını değiştir', icon: 'sliders', cap: 'schema_draft',
        guide: 'entegrasyonlar', href: '#/kurallar/tanimlama',
        desc: 'Bir sınıfın kaydı hangi alanlarla tanınır (seri, UUID, FQDN…); bağımlı CI\'lar (disk, arayüz) üst CI içinde. Yeniden çözme provası gösterilir.' },
      { id: 'kural-uzlastirma', title: 'Uzlaştırma önceliğini değiştir', icon: 'sliders', cap: 'schema_draft',
        guide: 'entegrasyonlar', href: '#/kurallar/uzlastirma',
        desc: 'Hangi alanda hangi kaynak rolü öncelikli; keşif yönetişim alanlarını ezemez. Değişecek değerler önceden sayılır.' },
      { id: 'kural-tazeleme', title: 'Veri tazeleme ve eskime sürelerini değiştir', icon: 'clock', cap: 'schema_draft',
        guide: 'yasam-dongusu', href: '#/kurallar/tazeleme',
        desc: 'Öncelikli kaynağın verisi ne zaman eskimiş sayılır; görülmeyen CI ne zaman emeklilik önerisine düşer.' },
      { id: 'kural-istisna', title: 'Kural istisnalarını karara bağla', icon: 'shield', cap: 'rules_admin',
        guide: 'entegrasyonlar', href: '#/kurallar/istisnalar',
        desc: 'Öznitelik engeli, kaydı yok sayma, birleştirme yasağı: talepleri onaylayın, süresini ve gerekçesini görün.' },
      { id: 'iliski-kurali', title: 'İlişki tipi veya izinli ilişki ekle', icon: 'graph', cap: 'schema_draft', guide: 'veri-modeli',
        href: '#/veri-modeli/iliskiler',
        desc: 'Yeni ilişki tipi ya da hangi sınıfın hangisine hangi ilişkiyle bağlanabileceği; alt sınıflar devralır.' },
      { id: 'surec-tanimi', title: 'Süreç tanımını düzenle', icon: 'sliders', cap: 'schema_draft', guide: 'surec-tanimi',
        href: '#/surec-tanimi', desc: 'Kayıt formları, izinli durum geçişleri, duruma girerken zorunlu alanlar ve iş süresi davranışı.' },
    ] },
    { group: 'Kataloglar', desc: 'Evren\'in okuma anında kullandığı kurum katalogları; değişiklik setiyle, dört gözle.', items: [
      { id: 'katalog-yasam-sonu', title: 'Yaşam sonu kataloğunu düzenle', icon: 'clock', cap: 'policy_draft', guide: 'raporlar',
        href: '#/politikalar/lifecycle', desc: 'Ürün ve sürümlerin destek bitişleri, ek sözleşmeler; radar, kalite kuralı ve GRC sütunları buradan.' },
      { id: 'katalog-isletim-sistemi', title: 'İşletim sistemi kataloğunu ve üretici adlarını düzenle', icon: 'server', cap: 'policy_draft',
        guide: 'isletim-sistemleri', href: '#/politikalar/normalization',
        desc: 'Kaynaklardan gelen işletim sistemi adlarının aile ve sürüme eşlenmesi; üretici takma adları.' },
      { id: 'katalog-lisans', title: 'Lisans kataloğunu düzenle', icon: 'key', cap: 'policy_draft', guide: 'lisanslar',
        href: '#/politikalar/licensing', desc: 'Lisanslı ürünlerin CMDB\'de nasıl tanındığı ve ölçütü (kurulum, çekirdek, host).' },
      { id: 'lisans-hakki', title: 'Lisans hakkı gir ve cihaza ata', icon: 'key', cap: 'license_write', guide: 'lisanslar',
        href: '#/lisanslar', desc: 'Satın alınan hak, sözleşme ve tedarikçi kodu; CSV ile toplu yükleme; hakkın cihazlara atanması.' },
      { id: 'katalog-maliyet', title: 'Maliyet politikasını düzenle', icon: 'sliders', cap: 'policy_draft', guide: 'raporlar',
        href: '#/politikalar/cost', desc: 'Para birimi, maliyetin anlamı ve hangi sınıflarda beklendiği.' },
      { id: 'katalog-sla', title: 'İş süresi hedeflerini düzenle', icon: 'clock', cap: 'policy_draft', guide: 'kayitlar',
        href: '#/politikalar/sla', desc: 'Takvim, mesai ve tatiller; hangi kayıtta hangi hedefin başlayıp duracağı.' },
      { id: 'yapay-zeka', title: 'Yapay zekâ kullanımlarını yönet', icon: 'shield', cap: 'policy_draft', guide: 'raporlar',
        href: '#/yapay-zeka', desc: 'Kullanımların durumu, onaylı modeller ve etki değerlendirmeleri (ISO/IEC 42001).' },
    ] },
    { group: 'Kurum politikaları', desc: 'Kurumun karar verdiği değerler; değişiklik setiyle, dört gözle.', items: [
      { id: 'dondurma', title: 'Değişiklik dondurma takvimini düzenle', icon: 'clock', cap: 'policy_draft', guide: 'raporlar',
        href: '#/politikalar/change_risk', desc: 'Dönem ekleyin, değiştirin veya kaldırın; örtüşen değişikliklerin riski hemen yeniden hesaplanır.' },
      { id: 'onay-kurallari', title: 'Onay kurallarını ve risk eşiklerini düzenle', icon: 'shield', cap: 'policy_draft',
        guide: 'raporlar', href: '#/politikalar/change_risk',
        desc: 'Risk düzeyine göre kim onaylar; ServiceNow\'daki onayla karşılaştırılır.' },
      { id: 'oteki-politikalar', title: 'Öteki politikaları düzenle', icon: 'sliders', cap: 'policy_draft', guide: 'raporlar',
        href: '#/politikalar',
        desc: 'Görev süreleri ve önceliği, maruziyet, güven, yedeklilik, sahiplik onayı dönemi, saklama, platform uyarıları.' },
    ] },
    { group: 'Kullanıcılar ve yetkiler', desc: 'Kim ne yapabilir; roller ve görevler ayrılığı.', items: [
      { id: 'kullanici', title: 'Kişi ekle', icon: 'key', cap: 'iam_admin', guide: 'kullanicilar', href: '#/kullanicilar/yeni',
        desc: 'ServiceNow veya Entra eşitlemesinde henüz olmayan bir kişiyi kaydedin; ardından rol verin.' },
      { id: 'rol-ver', title: 'Rol ver veya geri al', icon: 'check', cap: 'iam_admin', guide: 'kullanicilar', href: '#/kullanicilar',
        desc: 'Kişiyi veya grubu seçin; rol gerekçeyle, yetkili roller süreli verilir. Hemen geçerli olur.' },
      { id: 'matris', title: 'Rol–yetki matrisini incele', icon: 'shield', cap: 'iam_read', guide: 'kullanicilar', href: '#/kullanicilar/roller',
        desc: 'Hangi rol hangi işlemi yapabilir; birleşemeyen roller ve rolü taşıyanlar.' },
      { id: 'yetki-gecmisi', title: 'Yetki geçmişini incele', icon: 'clock', cap: 'iam_read', guide: 'kullanicilar', href: '#/kullanicilar/gecmis',
        desc: 'Kim kime hangi rolü ne zaman, hangi gerekçeyle verdi veya geri aldı.' },
    ] },
    { group: 'Entegrasyonlar', desc: 'Veri kaynakları, bağlayıcılar ve çalışmalar.', items: [
      { id: 'yeni-entegrasyon', title: 'Yeni entegrasyon kur', icon: 'plug', cap: 'connector_admin', guide: 'entegrasyonlar',
        desc: 'Adım adım: kaynak türü, bağlantı, zamanlama, geçit kimliği, kurulum paketi ve deneme çalışması.',
        run: () => openIntegrationWizard() },
      { id: 'kaynaklar', title: 'Veri kaynaklarını görüntüle', icon: 'plug', guide: 'entegrasyonlar', href: '#/kaynaklar',
        desc: 'Her kaynağın rolü, son çalışması, devre kesici durumu ve kapsamı.' },
      { id: 'kimlik', title: 'Bağlayıcıya kimlik ver veya iptal et', icon: 'key', cap: 'connector_admin',
        guide: 'entegrasyonlar', href: '#/kaynaklar', desc: 'Kaynağı seçin, panelinde "Kimlik ver" deyin; belirteç bir kez gösterilir.' },
      { id: 'calistir', title: 'Bir kaynağı şimdi çalıştır', icon: 'clock', cap: 'connector_admin', guide: 'entegrasyonlar',
        href: '#/kaynaklar', desc: 'Tam liste veya yalnızca değişenler için çalışma başlatın.' },
      { id: 'yeni-kaynak', title: 'Yeni veri kaynağı ekle', icon: 'plug', cap: 'schema_draft', guide: 'entegrasyonlar',
        desc: 'Yeni bir aracı bir role bağlayın; önce gölge modda çalışır.',
        run: (opener) => openChangeSetFor({ op: 'add_data_source' }, opener) },
      { id: 'kaynak-yasam', title: 'Kaynağı gölgeye al, etkinleştir veya emekliye ayır', icon: 'layers', cap: 'schema_draft',
        guide: 'entegrasyonlar', desc: 'Ürün değişiminde yeni kaynak gölgeden etkine, eskisi emekliye geçer.',
        run: (opener) => openChangeSetFor({ op: 'set_source_lifecycle' }, opener) },
      { id: 'kaynak-verisi', title: 'Kaynağın gönderip Evren\'in almadığı alanları incele', icon: 'layers', cap: 'observation',
        guide: 'kaynak-verisi', href: '#/kaynak-verisi',
        desc: 'Her kaynak ve nesne türü için alan kapsamı, doluluğu düşen alan ve tek tek kayıt: CMDB karşılığı, neden CI olmadığı.' },
      { id: 'kurallar', title: 'Kuralları incele', icon: 'sliders', guide: 'entegrasyonlar', href: '#/kurallar',
        desc: 'Uzlaştırma, tanımlama, veri tazeleme ve eskime kuralları.' },
      { id: 'replika', title: 'ServiceNow replikasını yönet', icon: 'layers', cap: 'replica_admin', guide: 'entegrasyonlar',
        href: '#/replika', desc: 'Önce gölge, sonra etkin; kapsam, toplu itme onayı ve çelişki kararları.' },
      { id: 'olay-aboneligi', title: 'Dış sistemi CI değişikliklerine abone et', icon: 'bell', cap: 'ops_admin', guide: 'olay-abonelikleri',
        href: '#/olay-abonelikleri', desc: 'ITSM, izleme veya GRC sistemine imzalı webhook; sınama, teslim geçmişi ve yeniden gönderme.' },
      { id: 'grc-bagi', title: 'Kontrolleri GRC Platformu\'na bağla', icon: 'shield', cap: 'ops_admin', guide: 'raporlar',
        href: '#/kontroller', desc: 'Evren kontrolü ve kalite kuralını GRC\'deki otomatik kontrole bağlayın; sonuç ve kanıt saatte bir gider.' },
    ] },
    { group: 'Yönetişim görevleri', desc: 'Sorumlulara zamanlanmış ve kurala bağlı görevler; şimdilik ServiceNow, ileride Evren üzerinden.', items: [
      { id: 'zamanli-gorev', title: 'Zamanlanmış görev tanımla', icon: 'clock', cap: 'task_admin', guide: 'gorevler',
        href: '#/gorevler/kampanyalar/yeni',
        desc: 'Ör. uygulama sahiplerine her çeyrek veri güncelliği teyidi veya erişim gözden geçirme.' },
      { id: 'kampanyalar', title: 'Kampanyaları izle', icon: 'calendar', cap: 'task_admin', guide: 'gorevler',
        href: '#/gorevler/kampanyalar', desc: 'Etkin, duraklatılmış ve taslak kampanyalar; çalışmalar ve açık görev sayıları.' },
      { id: 'kontrol-listesi', title: 'Uygulama gözden geçirmesi için kontrol listesi tanımla', icon: 'check', cap: 'task_admin',
        guide: 'gozden-gecirme', href: '#/gorevler/kampanyalar/yeni',
        desc: 'Kampanyaya şablondan ya da kendi maddelerinizle kontrol listesi ekleyin; sahibin yanıtı GRC\'ye kanıt olur.' },
      { id: 'kural-gorevi', title: 'Kuraldan görev aç', icon: 'sliders', cap: 'task_admin', guide: 'saglik',
        href: '#/saglik/kurallar/yeni',
        desc: 'Ör. hiçbir uygulama veya sunucuyla ilişkisi olmayan veritabanı bulununca sahibine görev.' },
      { id: 'gorev-ac', title: 'Tek seferlik görev aç', icon: 'check', cap: 'task_admin', guide: 'gorevler', href: '#/gorevler/yeni',
        desc: 'Bir CI\'ın sorumlusuna (sahip → yöneten → destek grubu) veya seçtiğiniz kişiye görev açın.' },
      { id: 'gorev-izle', title: 'Görevleri izle', icon: 'inbox', guide: 'gorevler', href: '#/gorevler',
        desc: 'Size atanan görevler ve kararı; Konfigürasyon yöneticisi için bütün, atanmamış ve dikkat isteyen görevler.' },
      { id: 'gorev-kanali', title: 'Görev kanalını yönet', icon: 'plug', cap: 'task_admin', guide: 'gorevler', href: '#/gorevler/kanallar',
        desc: 'Görevlerin ServiceNow\'da mı Evren\'de mi açılacağı; hedef tablo, kapanış durumları ve varsayılan grup.' },
    ] },
    { group: 'Veri kalitesi', desc: 'Kayıtların güncel ve doğru kalması.', items: [
      { id: 'sahiplik', title: 'Sahiplik onaylarını yönet', icon: 'check', guide: 'yasam-dongusu', href: '#/sahiplik-onayi',
        desc: 'Sorumlu olduğunuz CI\'ları onaylayın; sahipsiz ve reddedilenleri izleyin.' },
      { id: 'eskime', title: 'Eskime önerilerini karara bağla', icon: 'clock', cap: 'retire', guide: 'yasam-dongusu',
        href: '#/eskime', desc: 'Uzun süredir görülmeyen CI\'ları emekliye ayırın veya koruyun.' },
      { id: 'yetkisiz', title: 'Yetkisiz değişiklikleri incele', icon: 'shield', guide: 'raporlar',
        href: '#/ci/kapsam=yetkisiz-degisiklik', desc: 'Onaylı değişiklik kaydı olmadan yapılan değişiklikler.' },
      { id: 'golge', title: 'Gölge mod raporu', icon: 'layers', guide: 'raporlar', href: '#/golge-mod',
        desc: 'Mevcut CMDB ile Evren\'in gözlemlerinin karşılaştırması.' },
      { id: 'saglik', title: 'CMDB sağlık panosu', icon: 'heart', guide: 'saglik', href: '#/saglik',
        desc: 'Tamlık, doğruluk, uyum ve kapsam puanları; kural bulguları ve eğilim.' },
      { id: 'bulgular', title: 'Bulguları izle', icon: 'inbox', guide: 'saglik', href: '#/saglik/bulgular',
        desc: 'Kuralların bulduğu CI\'lar, nedeni, sorumlusu ve görevi; istisnalar ve GRC\'ye bağlı kuralda istisna talepleri.' },
    ] },
    { group: 'İşletim', desc: 'Platformun sağlığı ve izlenebilirliği.', items: [
      { id: 'durum', title: 'Sistem durumunu izle', icon: 'heart', cap: 'system', guide: 'isletim', href: '#/sistem-durumu',
        desc: 'Veritabanı, Kafka, arama, servisler ve veri akışı tek ekranda.' },
      { id: 'uyarilar', title: 'Platform uyarılarını izle', icon: 'bell', cap: 'system', guide: 'bildirimler',
        href: '#/sistem-durumu/uyarilar', desc: 'Servis, Kafka, veri akışı ve denetim izi uyarıları; gerekçeli onay.' },
      { id: 'bildirim-yonlendirme', title: 'Bildirim kanallarını ayarla', icon: 'bell', cap: 'ops_admin', guide: 'bildirimler',
        href: '#/sistem-durumu/bildirimler', desc: 'Rol ve gruplara gelen bildirimleri e-postaya veya Teams\'e yönlendir; sına.' },
      { id: 'denetim', title: 'Denetim izini incele', icon: 'shield', cap: 'audit_read', guide: 'denetim-izi', href: '#/denetim',
        desc: 'Kim, ne zaman, neyi, nereden yaptı; ret olayları, dışa aktarma.' },
      { id: 'denetim-butunluk', title: 'Denetim izinin bütünlüğünü doğrula', icon: 'check', cap: 'audit_review', guide: 'denetim-izi',
        href: '#/denetim/butunluk', desc: 'Saatlik zincirli mühürler; kayıtların sonradan değişmediğini kanıtla.' },
      { id: 'denetim-inceleme', title: 'Haftalık incelemeyi kaydet', icon: 'calendar', cap: 'audit_review', guide: 'denetim-izi',
        href: '#/denetim/incelemeler', desc: 'Dönemin olaylarını gözden geçir; karar ve not kanıt olarak kalır.' },
    ] },
  ];
}

/** Ctrl+K eylemleri (X1, ADR-0105): görev kataloğunun düz listesi; yetkiniz yetmeyen ve sayfası görünmeyen görev
 * çıkar (panelde gri görünür, paletde hiç görünmez). ``isVisible`` app.js'in sekme görünürlüğüdür. */
export function actionItems(can, isVisible) {
  const goCi = (id) => { location.hash = `#/ci/${id}`; };
  const routeOf = (t) => (t.href || '').replace(/^#\//, '').split('/')[0];
  return tasks(goCi).flatMap((g) => g.items
    .filter((t) => !t.soon && (!t.cap || can[t.cap]) && (!t.href || isVisible(routeOf(t))))
    .map((t) => ({ title: t.title, group: g.group, href: t.href || null, run: t.run && !t.href ? () => t.run() : null })));
}

const TODO_FIRST = 4;

const READY = { ok: ['Hazır', 'good'], warn: ['Eksik', 'warn'], todo: ['Yapılmadı', 'bad'], info: ['Bilgi', 'neutral'] };

/** Teslim denetimi (C1.8, ADR-0089): konfigürasyon yöneticisine teslimde gereken tanımlar. Önce eksikler; hazır
 * olanlar istenince açılır. Her satır düzeltmenin yapıldığı ekrana ve düzeltecek role yol gösterir. */
function readinessBox(data) {
  if (!data) return null;
  const s = data.summary;
  const row = (r) => h('li', { class: `ready-row tone-${READY[r.status][1]}`, dataset: { id: r.id } },
    h('div', { class: 'ready-head' }, pill(READY[r.status][0], READY[r.status][1]), h('strong', {}, r.title),
      h('span', { class: 'muted small' }, ` · ${r.group}`)),
    h('p', { class: 'small' }, r.detail),
    h('p', { class: 'small muted' }, 'Kim düzeltir: ', r.role, ' · ', h('a', { href: r.href }, 'Ekranı aç')));
  const open = data.items.filter((r) => r.status === 'warn' || r.status === 'todo');
  const rest = data.items.filter((r) => !(r.status === 'warn' || r.status === 'todo'));
  const restList = h('ul', { class: 'ready-list', id: 'readyRest', hidden: true }, rest.map(row));
  const more = rest.length ? h('button', { type: 'button', class: 'btn ghost small', id: 'readyMore', 'aria-controls': 'readyRest',
    'aria-expanded': 'false' }, `Hazır ve bilgi satırlarını göster (${rest.length})`) : null;
  more?.addEventListener('click', () => {
    const show = restList.hidden;
    restList.hidden = !show;
    more.setAttribute('aria-expanded', String(show));
    more.textContent = show ? 'Hazır olanları gizle' : `Hazır ve bilgi satırlarını göster (${rest.length})`;
  });
  return h('section', { class: 'panel', id: 'adminReadiness', 'aria-labelledby': 'readyH' },
    h('h2', { id: 'readyH' }, 'Teslim denetimi'),
    h('p', { class: 'muted small', id: 'readySummary' }, `${s.total} denetimin ${s.ok} tanesi hazır`,
      s.warn ? `, ${s.warn} eksik` : '', s.todo ? `, ${s.todo} yapılmadı` : '', '. ',
      'Evren\'i konfigürasyon yöneticisine teslim etmeden önce yapılması gereken tanımlar.'),
    open.length ? h('ul', { class: 'ready-list', id: 'readyOpen' }, open.map(row))
      : h('p', { class: 'notice good' }, 'Bütün tanımlar yapılmış.'),
    more, restList);
}

/** "Size düşen işler": Yönetim Paneli ve Ana sayfa (X1, ``ids`` ile) aynı listeyi gösterir. */
export function attentionBox(items, mode, ids = { box: 'adminAttention', head: 'attH', list: 'adminTodo', more: 'adminTodoMore' }) {
  const box = h('section', { class: 'panel todo-panel', id: ids.box, 'aria-labelledby': ids.head },
    h('h2', { id: ids.head }, 'Size düşen işler'));
  if (mode !== 'api') {
    box.append(h('p', { class: 'muted small' }, 'Demo modunda bekleyen işler gösterilmez; canlı API ile size ait işler burada listelenir.'));
    return box;
  }
  if (!items.length) {
    box.append(h('p', { class: 'todo-empty' }, icon('check'), 'Şu an sizi bekleyen bir iş yok.'));
    return box;
  }
  // Önce en acil işler; ilk bakışta dört iş, gerisi isteyince (aşamalı açıklama, ADR-0041).
  const rank = { bad: 0, warn: 1, info: 2, good: 3 };
  const sorted = [...items].sort((a, b) => (rank[a.tone] ?? 9) - (rank[b.tone] ?? 9));
  const list = h('ul', { class: 'todo-list', id: ids.list }, sorted.map((i, n) => h('li', { hidden: n >= TODO_FIRST },
    h('a', { href: i.href, class: `todo-item tone-${i.tone}`, dataset: { id: i.id }, title: i.hint },
      h('span', { class: 'todo-count' }, String(i.count)),
      h('span', { class: 'todo-text' }, h('strong', {}, i.label)),
      h('span', { class: 'todo-go', 'aria-hidden': 'true' }, '→')))));
  box.append(list);
  if (sorted.length > TODO_FIRST) {
    const more = h('button', { type: 'button', class: 'btn ghost small', id: ids.more, 'aria-controls': ids.list, 'aria-expanded': 'false' },
      `Tümünü göster (${sorted.length})`);
    more.addEventListener('click', () => {
      const open = more.getAttribute('aria-expanded') !== 'true';
      list.querySelectorAll('li').forEach((li, n) => { li.hidden = !open && n >= TODO_FIRST; });
      more.setAttribute('aria-expanded', String(open));
      more.textContent = open ? 'Daha az göster' : `Tümünü göster (${sorted.length})`;
    });
    box.append(h('div', { class: 'todo-more' }, more));
  }
  return box;
}

export async function renderAdmin(view, param) {
  const { mode, me } = await backend();
  const can = (mode === 'api' && me?.can) || {};
  setHeader({
    title: 'Yönetim Paneli',
    sub: 'Ne yapmak istiyorsunuz? Bir görev seçin.',
    crumbs: [['Yönetim Paneli']],
    actions: [h('a', { class: 'btn secondary', href: '#/kilavuz/yonetim-paneli', id: 'adminGuide' }, icon('book'), 'Kullanım kılavuzu')],
  });
  const goCi = (id) => { location.hash = `#/ci/${id}`; };
  // Devredilen modüle giden görev kartı gösterilmez (O1, ADR-0096; ör. süreç tanımı ITSM'e devredildi)
  const frozen = await frozenRoutes();
  const routeOf = (t) => (t.href || '').replace(/^#\//, '').split('/')[0];
  const groups = tasks(goCi).map((g) => ({ ...g, items: g.items.filter((t) => !frozen.has(routeOf(t))) }))
    .filter((g) => g.items.length);
  const search = h('input', { type: 'search', class: 'searchbar', id: 'adminSearch', autocomplete: 'off',
    placeholder: 'Görev ara: kullanıcı, alan, kaynak, CSV…', 'aria-label': 'Görev ara', 'aria-controls': 'adminTasks' });
  const count = h('span', { class: 'count', id: 'adminCount', 'aria-live': 'polite' });
  const body = h('div', { id: 'adminTasks' });
  let attention = [];
  try {
    attention = (await adminAttention()) || [];
  } catch {
    attention = [];
  }
  let ready = null;
  try {
    ready = await adminReadiness();
  } catch {
    ready = null;
  }

  // Görevi başlatır; pencere açılamazsa (yetki, ağ) kullanıcı nedenini görür
  function start(t, opener) {
    Promise.resolve().then(() => t.run(opener)).catch((err) => toast(`Açılamadı: ${err.message}`));
  }

  function card(t) {
    const allowed = !t.cap || (mode === 'api' && can[t.cap]);
    const id = `task-${t.id}`;
    let action;
    if (t.soon) {
      action = h('span', { class: 'task-soon' }, pill('Hazırlanıyor', 'neutral'),
        h('span', { class: 'muted small' }, ' Bir sonraki adımda geliyor.'));
    } else if (!allowed) {
      action = h('p', { class: 'task-locked small' }, icon('key'),
        mode === 'api' ? h('span', {}, 'Bu iş için ', h('strong', {}, ROLE_FOR[t.cap] || 'ek yetki'), ' rolü gerekir.')
          : h('span', {}, 'Canlı API ile çalışır.'));
    } else if (t.run) {
      action = h('button', { class: 'btn small', type: 'button', id: `${id}-go`,
        onclick: (ev) => start(t, ev.currentTarget) }, 'Başlat');
    } else {
      action = h('a', { class: 'btn small secondary', href: t.href, id: `${id}-go` }, 'Aç');
    }
    return h('article', { class: `task-card${allowed && !t.soon ? '' : ' muted-card'}`, id, tabindex: '-1',
      dataset: { search: fold(`${t.title} ${t.desc}`) }, 'aria-labelledby': `${id}-h` },
    h('div', { class: 'task-icon', 'aria-hidden': 'true' }, icon(t.icon)),
    h('div', { class: 'task-body' },
      h('h3', { id: `${id}-h` }, t.title),
      h('p', { class: 'small' }, t.desc),
      h('div', { class: 'task-actions' }, action,
        h('a', { class: 'task-help small', href: `#/kilavuz/${t.guide}` }, 'Nasıl yapılır?'))));
  }

  const sections = groups.map((g) => h('section', { class: 'task-group', 'aria-labelledby': `grp-${fold(g.group).replace(/\W+/g, '-')}` },
    h('h2', { id: `grp-${fold(g.group).replace(/\W+/g, '-')}` }, g.group), h('p', { class: 'muted small' }, g.desc),
    h('div', { class: 'task-grid' }, g.items.map(card))));
  const empty = h('p', { class: 'notice', id: 'adminEmpty', hidden: true }, 'Eşleşen görev yok. ',
    h('a', { href: '#/kilavuz' }, 'Kullanım kılavuzunda arayın'), '.');
  body.append(...sections, empty);

  function filter() {
    const q = fold(search.value.trim());
    let shown = 0;
    for (const s of sections) {
      let any = false;
      for (const c of s.querySelectorAll('.task-card')) {
        const ok = !q || q.split(/\s+/).every((w) => c.dataset.search.includes(w));
        c.hidden = !ok;
        if (ok) { any = true; shown += 1; }
      }
      s.hidden = !any;
    }
    empty.hidden = shown > 0;
    count.textContent = q ? `${shown} görev` : '';
  }
  search.addEventListener('input', filter);
  search.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      const first = body.querySelector('.task-card:not([hidden]) .task-actions .btn');
      if (first) { ev.preventDefault(); first.focus(); }
    }
  });

  view.append(...[attentionBox(attention, mode), readinessBox(ready), h('div', { class: 'toolbar' }, search, count), body]
    .filter(Boolean));

  async function update(p) {
    if (!p) return;
    const all = groups.flatMap((g) => g.items);
    const t = all.find((x) => x.id === p);
    const el = t && document.getElementById(`task-${t.id}`);
    if (!el) return;
    search.value = '';
    filter();
    el.scrollIntoView({ block: 'center' });
    el.focus({ preventScroll: true });
    const allowed = !t.cap || (mode === 'api' && can[t.cap]);
    if (allowed && !t.soon && t.run) start(t, el.querySelector('.btn'));
  }
  await update(param);
  return { update };
}
