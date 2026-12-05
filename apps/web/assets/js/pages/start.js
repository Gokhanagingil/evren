// Role göre başlangıç (X1, F1-53, ADR-0105): Ana sayfanın başında "Sizin için" bölümü. Size düşen işler (API'nin
// yetkiye göre süzdüğü liste) ve rolünüzün en sık işlerine kısayollar. Kısayol yetki vermez: sayfa ve uçlar yetkiyi
// ayrıca denetler; burada yalnız rolün işine göre sıralanır ve yetkiniz yetmeyen ya da devredilen sayfa gösterilmez.
// Rol adları veritabanındaki iam.role adlarıdır (değişmez); kurumun eklediği bir rol kısayol getirmez, Ana sayfa
// genel düzende kalır.
import { h } from '../lib/dom.js';
import { icon } from '../lib/icons.js';
import { adminAttention, frozenRoutes } from '../lib/data.js';

/** Kısayollar: başlık sade dille (uzman terimi açıklamada), ``cap`` /me yeteneği (yoksa herkes görür). */
const SHORTCUTS = {
  'benim-ci': { title: 'Sorumlu olduğum CI\'lar', desc: 'Sahibi ya da yöneteni olduğunuz kayıtlar', href: '#/ci/kapsam=benim', route: 'ci', icon: 'server' },
  sahiplik: { title: 'Kayıtlarımı onayla', desc: 'Sahiplik onayı: bilgiler hâlâ doğru mu?', href: '#/sahiplik-onayi', route: 'sahiplik-onayi', icon: 'check' },
  gorevlerim: { title: 'Görevlerim', desc: 'Size ve grubunuza atanan görevler', href: '#/gorevler', route: 'gorevler', icon: 'inbox' },
  'ci-ara': { title: 'CI ara', desc: 'Ad, IP, FQDN ya da seri numarasıyla', href: '#/cmdb', route: 'cmdb', icon: 'search' },
  harita: { title: 'İlişki haritası', desc: 'Bir CI neye bağlı, ona ne bağlı', href: '#/iliski-haritasi', route: 'iliski-haritasi', icon: 'graph' },
  etki: { title: 'Bir CI düşerse ne olur?', desc: 'Senaryo: etkilenen hizmetler', href: '#/senaryo', route: 'senaryo', icon: 'graph' },
  kuyruk: { title: 'Eşleştirme kararları', desc: 'Evren\'in emin olamadığı eşleşmeler', href: '#/kuyruk', route: 'kuyruk', icon: 'inbox', cap: 'review_match' },
  yetersiz: { title: 'Kimliği yetersiz kayıtlar', desc: 'CI açılmayan, kimliği eksik kaynak kayıtları', href: '#/kuyruk/yetersiz', route: 'kuyruk', icon: 'inbox', cap: 'review_match' },
  mukerrer: { title: 'Mükerrer adayları', desc: 'Aynı nesne için açılmış olası iki CI', href: '#/ci/kapsam=mukerrer-adayi', route: 'ci', icon: 'layers' },
  anomaliler: { title: 'Anomaliler', desc: 'Yetkisiz değişiklik, hacim sapması ve öteki bulgular', href: '#/anomaliler', route: 'anomaliler', icon: 'flag' },
  saglik: { title: 'CMDB sağlığı', desc: 'Tamlık, doğruluk, uyum, kapsam ve bulgular', href: '#/saglik', route: 'saglik', icon: 'heart' },
  taban: { title: 'Taban çizgileri', desc: 'Onaylı hâl ve bugünden sapma', href: '#/taban', route: 'taban', icon: 'layers' },
  'ana-veriler': { title: 'Ana veriler', desc: 'Konumlar, gruplar, şirketler, seçim listeleri', href: '#/ana-veriler', route: 'ana-veriler', icon: 'layers' },
  kurallar: { title: 'Kural merkezi', desc: 'Kimlik, uzlaştırma, tazeleme, eskime ve alma kuralları', href: '#/kurallar', route: 'kurallar', icon: 'sliders' },
  panel: { title: 'Yönetim paneli', desc: 'Bütün yönetim işleri ve teslim denetimi', href: '#/yonetim', route: 'yonetim', icon: 'gear' },
  eskime: { title: 'Uzun süredir görülmeyen CI\'lar', desc: 'Eskime: emekliye ayır ya da koru', href: '#/eskime', route: 'eskime', icon: 'clock' },
  sahipsiz: { title: 'Onayı geçersiz CI\'lar', desc: 'Sahipsiz, onaylanmamış ya da süresi dolmuş', href: '#/ci/kapsam=onay-gecersiz', route: 'ci', icon: 'check' },
  kaynaklar: { title: 'Veri kaynakları', desc: 'Son çalışmalar, devre kesici ve kapsam', href: '#/kaynaklar', route: 'kaynaklar', icon: 'plug' },
  'kaynak-verisi': { title: 'Kaynağın gönderip almadıklarımız', desc: 'Kaynak verisi: alan kapsamı ve kayıtlar', href: '#/kaynak-verisi', route: 'kaynak-verisi', icon: 'layers', cap: 'observation' },
  denetim: { title: 'Denetim izi', desc: 'Kim, ne zaman, neyi yaptı', href: '#/denetim', route: 'denetim', icon: 'shield', cap: 'audit_read' },
  kontroller: { title: 'GRC kontrolleri', desc: 'GRC Platformu\'na giden sonuçlar ve kanıt', href: '#/kontroller', route: 'kontroller', icon: 'shield' },
  kullanicilar: { title: 'Kullanıcılar ve roller', desc: 'Rol verme, geri alma ve yetki geçmişi', href: '#/kullanicilar', route: 'kullanicilar', icon: 'key', cap: 'iam_read' },
  sistem: { title: 'Sistem durumu', desc: 'Servisler, veri akışı ve uyarılar', href: '#/sistem-durumu', route: 'sistem-durumu', icon: 'heart', cap: 'system' },
  abonelik: { title: 'Olay abonelikleri', desc: 'Dış sistemlere imzalı CI olayları', href: '#/olay-abonelikleri', route: 'olay-abonelikleri', icon: 'bell', cap: 'ops_admin' },
  model: { title: 'Veri modeli', desc: 'Sınıflar, alanlar ve kimlik kuralları', href: '#/veri-modeli', route: 'veri-modeli', icon: 'tree' },
  sema: { title: 'Şema değişiklikleri', desc: 'Taslak, onay ve yayın', href: '#/sema', route: 'sema', icon: 'key' },
  politikalar: { title: 'Politikalar', desc: 'Kurumun karar verdiği değerler ve kataloglar', href: '#/politikalar', route: 'politikalar', icon: 'flag' },
  lisanslar: { title: 'Lisanslar', desc: 'Haklar, kullanım ve uyum', href: '#/lisanslar', route: 'lisanslar', icon: 'license', cap: 'license' },
  'yasam-sonu': { title: 'Desteği biten sürümler', desc: 'Yaşam sonu: dayanan hizmetlerle', href: '#/yasam-sonu', route: 'yasam-sonu', icon: 'clock' },
};

/** Rol → kısayollar (öncelik sırasıyla). Birden çok rolde birleşir, tekrar edenler bir kez, en çok MAX. */
const ROLE_START = [
  ['evren_admin', ['panel', 'sistem', 'kullanicilar', 'kaynaklar']],
  ['evren_config_manager', ['saglik', 'taban', 'ana-veriler', 'kaynak-verisi', 'kurallar', 'panel']],
  ['evren_data_steward', ['eskime', 'sahipsiz', 'kaynaklar', 'mukerrer', 'saglik']],
  ['evren_match_reviewer', ['kuyruk', 'yetersiz', 'mukerrer', 'anomaliler']],
  ['evren_ci_owner', ['benim-ci', 'sahiplik', 'gorevlerim', 'etki']],
  ['evren_cmdb_editor', ['ci-ara', 'benim-ci', 'harita', 'mukerrer']],
  ['evren_auditor', ['denetim', 'kontroller', 'taban', 'saglik']],
  ['evren_iam_admin', ['kullanicilar', 'denetim']],
  ['evren_operator', ['sistem', 'kaynaklar', 'abonelik']],
  ['evren_schema_designer', ['model', 'ana-veriler', 'sema']],
  ['evren_schema_approver', ['sema', 'model']],
  ['evren_policy_manager', ['politikalar', 'ana-veriler']],
  ['evren_license_manager', ['lisanslar', 'yasam-sonu']],
  ['evren_security_reader', ['ci-ara', 'yasam-sonu', 'etki']],
  ['evren_reader', ['ci-ara', 'harita', 'etki', 'yasam-sonu']],
  ['evren_requester', ['ci-ara']],
  ['evren_approver', ['gorevlerim']],
];
const MAX = 8;
const TODO_FIRST = 4;
// Platformun durumu (kuyruk, kaynak sağlığı, GRC kontrolleri) bu rollerin işidir; öteki rollerde kapalı gelir
const PLATFORM_ROLES = new Set(['evren_admin', 'evren_config_manager', 'evren_data_steward', 'evren_match_reviewer', 'evren_operator', 'evren_auditor']);
// Demoda oturum yoktur: Konfigürasyon yöneticisinin başlangıcı gösterilir
const DEMO_ROLES = ['evren_config_manager'];

/** Rollerin kısayolları: rol sırası tablodaki sıradır (yönetici rolleri önce), görünmeyen sayfa çıkar. */
export function shortcutsFor(roleNames, can, frozen) {
  const mine = new Set(roleNames);
  const out = [];
  for (const [role, ids] of ROLE_START) {
    if (!mine.has(role)) continue;
    for (const id of ids) {
      const s = SHORTCUTS[id];
      // Yetki isteyen kısayol yalnız yetenek biliniyorsa (demoda oturum yok: gösterilmez, sekmesi de görünmez)
      if (out.some((x) => x.id === id) || frozen.has(s.route) || (s.cap && !can?.[s.cap])) continue;
      out.push({ id, ...s });
    }
  }
  return out.slice(0, MAX);
}

/** Bu rollerle platformun durumu açık mı gelsin? Rolü tanınmayan (ör. kurumun eklediği) kişide açık gelir. */
export function platformFirst(roleNames) {
  const known = roleNames.filter((r) => ROLE_START.some(([x]) => x === r));
  return !known.length || known.some((r) => PLATFORM_ROLES.has(r));
}

function shortcutList(items) {
  return h('ul', { class: 'start-list', id: 'startShortcuts' }, items.map((s) => h('li', {},
    h('a', { class: 'start-item', href: s.href, dataset: { id: s.id } },
      h('span', { class: 'start-icon', 'aria-hidden': 'true' }, icon(s.icon)),
      h('span', { class: 'start-text' }, h('strong', {}, s.title), h('span', { class: 'cell-sub' }, s.desc)),
      h('span', { class: 'todo-go', 'aria-hidden': 'true' }, '→')))));
}

/** "Size düşen işler" (X1): yalnız Ana sayfada (Q3; Yönetim Paneli görev kataloğudur, listeyi yinelemez). */
function attentionBox(items) {
  const ids = { box: 'startAttention', head: 'startAttH', list: 'startTodo', more: 'startTodoMore' };
  const box = h('section', { class: 'panel todo-panel', id: ids.box, 'aria-labelledby': ids.head },
    h('h2', { id: ids.head }, 'Size düşen işler'));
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

/** "Sizin için" bölümü. ``me`` /me yanıtı (demoda null). */
export async function startSection(mode, me) {
  const roles = mode === 'api' ? (me?.roles || []).map((r) => r.name) : DEMO_ROLES;
  const frozen = await frozenRoutes().catch(() => new Set());
  const items = shortcutsFor(roles, mode === 'api' ? me?.can : null, frozen);
  const labels = mode === 'api' ? (me?.roles || []).map((r) => r.label_tr) : ['Konfigürasyon yöneticisi (demo)'];
  const attention = mode === 'api' ? await adminAttention().catch(() => []) : null;
  const shortcuts = h('section', { class: 'panel', id: 'startPanel', 'aria-labelledby': 'startH' },
    h('div', { class: 'panel-title' }, h('h2', { id: 'startH' }, 'Kısayollarınız')),
    h('p', { class: 'muted small', id: 'startRoles' }, labels.length ? `Rolünüze göre: ${labels.join(', ')}.` : 'Henüz rolünüz yok; yetki yöneticisinden isteyin.'),
    items.length ? shortcutList(items) : h('p', { class: 'muted small' }, 'Rolünüz için önerilen kısayol yok. Ctrl+K ile sayfa ya da eylem arayın.'),
    h('p', { class: 'muted small start-hint' }, 'Aradığınız burada yoksa Ctrl+K ile sayfa, CI ya da yapmak istediğiniz işi yazın.'));
  return h('div', { class: `grid start-grid${attention === null ? '' : ' two'}`, id: 'startSection' },
    attention === null ? null : attentionBox(attention),
    shortcuts);
}
