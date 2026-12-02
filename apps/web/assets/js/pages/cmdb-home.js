// CMDB karşılama sayfası (C1.3b, F1-40): envanterin özeti ve aranan CI'a en kısa yol. On binlerce satırlık liste ilk
// açılışta gelmez; arama, aile çubukları ve özet kartları süzülmüş listeye götürür (Öğeler, #/ci/<süzgeç>).
// Çubuklar tek renk (büyüklük); her satır sayıyla yazılıdır ve bağlantıdır (yalnız renkle anlam taşınmaz).
import { h, clear, formatDateTime, formatNumber, metric } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { backend, cmdbOverview, globalSearch, listViews } from '../lib/data.js';
import { readRecent } from '../lib/recent.js';

const enc = (v) => encodeURIComponent(v);
/** Öğeler listesine süzgeçle gider (#/ci/<anahtar=değer&…>; cis.js applyParam okur). */
export const listHref = (params) => `#/ci/${Object.entries(params).filter(([, v]) => v).map(([k, v]) => `${k}=${enc(v)}`).join('&')}`;

function utcStamp(date) {
  const p = (n) => String(n).padStart(2, '0');
  return `${date.getUTCFullYear()}-${p(date.getUTCMonth() + 1)}-${p(date.getUTCDate())} ${p(date.getUTCHours())}:${p(date.getUTCMinutes())}:00`;
}

function barRow({ label, count, max, href, id, sub }) {
  const fill = h('span', { class: 'hbar-fill' });
  fill.style.width = `${max ? Math.max(2, Math.round((count / max) * 100)) : 0}%`; // CSSOM: CSP ile uyumlu
  return h('a', { class: 'hbar-row', href, id, title: `${label}: ${formatNumber(count)}` },
    h('span', { class: 'hbar-label' }, label, sub ? h('span', { class: 'cell-sub' }, sub) : null),
    h('span', { class: 'hbar-track', 'aria-hidden': 'true' }, fill),
    h('span', { class: 'hbar-count' }, formatNumber(count)));
}

function familyBlock(f, max) {
  const query = f.roots.length ? f.roots.map((r, i) => `${i ? '^OR' : ''}sys_class_nameINSTANCEOF${r}`).join('') : '';
  const kids = h('div', { class: 'hbar-children', id: `fam-${f.id}-classes`, hidden: true },
    f.classes.map((c) => barRow({ label: c.label, count: c.count, max: f.count, href: listHref({ sinif: c.name }), id: `cls-${c.name}` })),
    query ? h('a', { class: 'small hbar-all', href: listHref({ sorgu: query }) }, `Bütün ${f.label.toLocaleLowerCase('tr')} (${formatNumber(f.count)}) →`) : null);
  const toggle = h('button', { class: 'hbar-toggle', type: 'button', id: `fam-${f.id}`, 'aria-expanded': 'false',
    'aria-controls': `fam-${f.id}-classes`, title: `${f.label}: ${formatNumber(f.count)}` },
  h('span', { class: 'hbar-label' }, h('span', { class: 'chev', 'aria-hidden': 'true' }, '›'), f.label,
    h('span', { class: 'cell-sub' }, `${f.classes.length} sınıf`)),
  (() => { const t = h('span', { class: 'hbar-track', 'aria-hidden': 'true' }); const fill = h('span', { class: 'hbar-fill' }); fill.style.width = `${Math.max(2, Math.round((f.count / max) * 100))}%`; t.append(fill); return t; })(),
  h('span', { class: 'hbar-count' }, formatNumber(f.count)));
  toggle.addEventListener('click', () => {
    const open = toggle.getAttribute('aria-expanded') !== 'true';
    toggle.setAttribute('aria-expanded', String(open));
    kids.hidden = !open;
  });
  return h('div', { class: 'hbar-family' }, toggle, kids);
}

function distribution(title, id, items, hrefOf) {
  if (!items?.length) return null;
  const max = Math.max(...items.map((i) => i.count));
  return h('section', { class: 'panel', 'aria-labelledby': id },
    h('h2', { id }, title),
    h('div', { class: 'hbar-list' }, items.slice(0, 8).map((i) => barRow({ label: i.label, count: i.count, max, href: hrefOf(i) }))));
}

function searchBox() {
  const input = h('input', { type: 'search', id: 'cmdbSearch', class: 'cmdb-search', autocomplete: 'off', maxlength: '200',
    placeholder: 'Ad, IP adresi, FQDN ya da seri numarası', 'aria-label': 'CI ara', role: 'combobox',
    'aria-expanded': 'false', 'aria-controls': 'cmdbSuggest', 'aria-autocomplete': 'list' });
  const list = h('ul', { class: 'cmdb-suggest', id: 'cmdbSuggest', role: 'listbox', 'aria-label': 'Öneriler', hidden: true });
  let items = [];
  let active = -1;
  let timer = null;
  let seq = 0;
  const go = (href) => { location.hash = href; };
  function paint() {
    clear(list);
    items.forEach((it, i) => list.append(h('li', { role: 'option', id: `cmdbSug-${i}`, 'aria-selected': i === active ? 'true' : 'false',
      onclick: () => go(`#/ci/${it.sys_id}`) },
    h('span', {}, h('strong', {}, it.name), h('span', { class: 'cell-sub' }, [it.class_label, it.ip_address, it.fqdn].filter(Boolean).join(' · '))))));
    if (items.length) {
      list.append(h('li', { role: 'option', id: `cmdbSug-${items.length}`, class: 'cmdb-suggest-all',
        'aria-selected': active === items.length ? 'true' : 'false', onclick: () => go(listHref({ ara: input.value.trim() })) },
      `"${input.value.trim()}" için bütün sonuçları listele →`));
    }
    list.hidden = !items.length;
    input.setAttribute('aria-expanded', items.length ? 'true' : 'false');
    input.setAttribute('aria-activedescendant', active >= 0 ? `cmdbSug-${active}` : '');
  }
  input.addEventListener('input', () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { items = []; active = -1; paint(); return; }
    timer = setTimeout(async () => {
      const my = ++seq;
      const res = await globalSearch(q, 8).catch(() => ({ items: [] }));
      if (my !== seq) return;
      items = res.items.slice(0, 8);
      active = -1;
      paint();
    }, 200);
  });
  input.addEventListener('keydown', (ev) => {
    const n = items.length ? items.length + 1 : 0;
    if (ev.key === 'ArrowDown' && n) { ev.preventDefault(); active = (active + 1) % n; paint(); }
    else if (ev.key === 'ArrowUp' && n) { ev.preventDefault(); active = (active - 1 + n) % n; paint(); }
    else if (ev.key === 'Escape') { items = []; active = -1; paint(); }
    else if (ev.key === 'Enter') {
      ev.preventDefault();
      const q = input.value.trim();
      if (active >= 0 && active < items.length) go(`#/ci/${items[active].sys_id}`);
      else if (q) go(listHref({ ara: q }));
    }
  });
  return h('div', { class: 'cmdb-hero' },
    h('div', { class: 'cmdb-search-wrap' }, input, list),
    h('p', { class: 'muted small' }, 'Bir ad yazın ya da ', h('a', { href: '#/ci' }, 'Öğeler'),
      ' listesinde koşulla süzün, doğal dille sorun ("İstanbul\'daki desteği biten Linux sunucular").'));
}

export async function renderCmdbHome(view) {
  const { mode, me } = await backend();
  setHeader({
    title: 'CMDB', sub: 'Envanterin özeti. Aradığınız CI\'a buradan ulaşın; her sayı süzülmüş listeyi açar.',
    crumbs: [['CMDB']],
    actions: [h('a', { class: 'btn secondary', href: '#/ci', id: 'cmdbListAll' }, 'Bütün öğeleri listele'),
      mode === 'api' && me?.can?.create_ci ? h('a', { class: 'btn', href: '#/ci/yeni', id: 'cmdbCreate' }, 'Yeni CI…') : null].filter(Boolean),
  });
  const [ov, views] = await Promise.all([cmdbOverview(), mode === 'api' ? listViews().catch(() => null) : null]);
  const day = utcStamp(new Date(Date.now() - 24 * 3600 * 1000));
  const strip = h('div', { class: 'grid cmdb-metrics' },
    metric({ label: 'Toplam CI', value: formatNumber(ov.total), foot: 'Görebildiğiniz bütün öğeler', href: '#/ci', id: 'cmdbTotal' }),
    metric({ label: 'Son 24 saatte değişen', value: formatNumber(ov.changed_24h), foot: 'Kaynaklardan ya da elle', href: listHref({ sorgu: `sys_updated_on>=${day}` }), id: 'cmdbChanged' }),
    metric({ label: 'Sahibi olmayan', value: formatNumber(ov.unowned), tone: ov.unowned ? 'warn' : 'good', foot: 'Emekli olanlar hariç', href: listHref({ sorgu: 'owned_byISEMPTY^install_status!=7^life_cycle_stage!=End of Life' }), id: 'cmdbUnowned' }),
    ov.queue_open !== undefined ? metric({ label: 'Eşleştirme bekleyen', value: formatNumber(ov.queue_open), tone: ov.queue_open ? 'warn' : 'good', foot: 'Kimliği belirsiz kayıtlar', href: '#/kuyruk', id: 'cmdbQueue' }) : null,
    ov.health ? metric({ label: 'CMDB sağlığı', value: Math.round(ov.health.score), foot: `Son ölçüm ${formatDateTime(ov.health.taken_at)}`, href: '#/saglik', id: 'cmdbHealth',
      tone: ov.health.score >= 80 ? 'good' : ov.health.score >= 60 ? 'warn' : 'bad' }) : null);
  const max = Math.max(1, ...ov.families.map((f) => f.count));
  const families = h('section', { class: 'panel', 'aria-labelledby': 'cmdbFamiliesTitle' },
    h('h2', { id: 'cmdbFamiliesTitle' }, 'Sınıflara göre'),
    h('p', { class: 'muted small' }, 'Bir aileye tıklayın: içindeki sınıflar açılır; sınıfa tıklamak listesini getirir.'),
    ov.families.length ? h('div', { class: 'hbar-list', id: 'cmdbFamilies' }, ov.families.map((f) => familyBlock(f, max)))
      : h('p', { class: 'muted' }, 'Henüz CI yok. Kaynaklar bağlanınca ya da elle CI eklenince burada görünür.'));
  const used = distribution('Kullanım amacı', 'cmdbUsedFor', ov.used_for, (i) => listHref({ sorgu: i.value ? `used_for=${i.value}` : 'used_forISEMPTY' }));
  const status = distribution('Kurulum durumu', 'cmdbStatus', ov.install_status, (i) => listHref({ sorgu: i.value ? `install_status=${i.value}` : 'install_statusISEMPTY' }));
  const sources = distribution('Kaynaklar', 'cmdbSources', ov.sources, (i) => listHref({ kaynak: i.name }));
  const recent = readRecent();
  const saved = views?.items?.length ? h('section', { class: 'panel', 'aria-labelledby': 'cmdbViewsTitle' },
    h('h2', { id: 'cmdbViewsTitle' }, 'Kayıtlı görünümler'),
    h('ul', { class: 'mini', id: 'cmdbViews' }, views.items.slice(0, 10).map((v) => h('li', {},
      h('a', { href: listHref({ gorunum: v.sys_id }) }, v.name), v.shared ? h('span', { class: 'cell-sub' }, ' · paylaşılan') : null)))) : null;
  const last = recent.length ? h('section', { class: 'panel', 'aria-labelledby': 'cmdbRecentTitle' },
    h('h2', { id: 'cmdbRecentTitle' }, 'Son açtıklarınız'),
    h('ul', { class: 'mini', id: 'cmdbRecent' }, recent.map((r) => h('li', {}, h('a', { href: `#/ci/${r.sys_id}` }, r.name),
      r.class_label ? h('span', { class: 'cell-sub' }, ` · ${r.class_label}`) : null)))) : null;
  view.append(searchBox(), strip,
    h('div', { class: 'grid wide-left cmdb-grid' }, h('div', {}, families),
      h('div', { class: 'stack' }, used, status, sources, saved, last)));
  document.getElementById('cmdbSearch')?.focus();
}
