// İşletim sistemleri (C1.4, F1-35, ADR-0085): normalleştirme kataloğunun CMDB'deki karşılığı. ServiceNow işletim sistemini
// serbest metin tutar; Evren kataloğa okuma anında eşler: aile → sürüm, makine sayısı, sürüm türü, destek bitişi (yaşam
// sonu kataloğundan). Kataloğa eşlenmeyen yazımlar ve şirket kaydına çözülemeyen üretici adları bakım için ayrı
// bölümlerde. Her sayı süzülmüş Öğeler listesini açar. Çubuklar tek renk (büyüklük); destek durumu yazıyla da söylenir.
import { h, dataTable, formatDate, formatNumber, metric, pill, section } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { operatingSystems } from '../lib/data.js';
import { listHref } from './cmdb-home.js';

const TONE = { ended: 'bad', ending: 'warn', extended: 'info', supported: 'good', unknown: 'neutral' };
const scopeHref = (scope) => `#/ci/kapsam=${encodeURIComponent(scope)}`;

function bar(count, max) {
  const fill = h('span', { class: 'hbar-fill' });
  fill.style.width = `${max ? Math.max(2, Math.round((count / max) * 100)) : 0}%`; // CSSOM: CSP ile uyumlu
  return h('span', { class: 'hbar-track', 'aria-hidden': 'true' }, fill);
}

function supportText(s) {
  if (s.state === 'unknown') return s.state_tr;
  return s.end ? `${s.state_tr} · ${formatDate(s.end)}` : s.state_tr;
}

function entryRow(e, max) {
  const subs = [
    e.editions.length ? e.editions.map((x) => `${x.edition} ${formatNumber(x.count)}`).join(' · ') : null,
    e.spellings > 1 ? `${e.spellings} farklı yazım` : null,
  ].filter(Boolean).join(' · ');
  return h('div', { class: 'os-row', id: `os-${e.id}` },
    h('a', { class: 'hbar-row', href: scopeHref(e.scope), title: `${e.label}: ${formatNumber(e.count)} makineyi listele` },
      h('span', { class: 'hbar-label' }, e.label, subs ? h('span', { class: 'cell-sub' }, subs) : null),
      bar(e.count, max),
      h('span', { class: 'hbar-count' }, formatNumber(e.count))),
    h('span', { class: 'os-support' }, pill(supportText(e.support), TONE[e.support.state])));
}

function familyPanel(f, max) {
  const used = f.entries.filter((e) => e.count);
  return h('section', { class: 'panel os-family', 'aria-labelledby': `osf-${f.family.replace(/\W+/g, '-')}` },
    h('div', { class: 'os-family-head' },
      h('h2', { id: `osf-${f.family.replace(/\W+/g, '-')}` }, f.family),
      h('span', { class: 'muted small' }, `${f.publisher} · ${f.type_tr} · ${formatNumber(f.count)} makine`)),
    h('div', { class: 'hbar-list' }, used.map((e) => entryRow(e, max))));
}

function unmatchedTable(d) {
  return dataTable({
    label: 'Kataloğa eşlenmeyen işletim sistemi yazımları',
    idOf: (u) => `${u.os}|${u.os_version}`,
    rows: d.unmatched,
    empty: 'Bütün yazımlar kataloğa eşlendi.',
    columns: [
      { key: 'os', label: 'Kaynağın yazdığı', render: (u) => u.os || h('span', { class: 'muted' }, '(ad yok)') },
      { key: 'os_version', label: 'Sürüm', render: (u) => u.os_version || '—' },
      { key: 'count', label: 'Makine', num: true,
        render: (u) => (u.os ? h('a', { href: listHref({ sinif: 'cmdb_ci_computer', sorgu: `os=${u.os}` }),
          'aria-label': `${u.os}: ${u.count} makineyi listele` }, formatNumber(u.count)) : formatNumber(u.count)) },
    ],
  });
}

function manufacturers(m, can) {
  const unresolved = m.unresolved.length ? dataTable({
    label: 'Şirket kaydına çözülemeyen üretici adları',
    idOf: (u) => u.value,
    rows: m.unresolved,
    columns: [
      { key: 'value', label: 'Kaynağın yazdığı', render: (u) => [u.value, u.suggestion ? h('div', { class: 'cell-sub' }, `Öneri: "${u.suggestion}" kaydına takma ad`) : null] },
      { key: 'count', label: 'CI', num: true, render: (u) => formatNumber(u.count) },
    ],
  }) : h('p', { class: 'muted small' }, 'Bütün üretici adları şirket kaydına çözüldü.');
  return section('Üretici adları',
    h('p', { class: 'muted small' }, 'Keşif üreticiyi metin olarak gönderir ("HPE", "Dell Inc."). Evren bunu ServiceNow\'daki gibi şirket kaydına bağlar: '
      + 'adı uyan kayda ya da takma ada göre. Yanlış bağ kurmaktansa çözülemeyen ad boş bırakılır ve burada sayılır.'),
    h('div', { class: 'grid two' },
      h('div', {}, h('h3', {}, `Çözülemeyen (${formatNumber(m.unresolved_total)} CI)`), unresolved,
        m.unresolved.length ? h('p', { class: 'small' }, h('a', { href: scopeHref('uretici-cozulemedi'), id: 'osMakerList' }, 'Bu CI\'ları listele →')) : null),
      h('div', {}, h('h3', {}, 'Çözülen'),
        m.resolved.length ? h('ul', { class: 'mini', id: 'osMakers' }, m.resolved.map((r) => h('li', {}, `${r.name} · ${formatNumber(r.count)} CI`)))
          : h('p', { class: 'muted small' }, 'Henüz yok.'))),
    m.unresolved.length ? h('p', { class: 'small' }, can.policy
      ? ['Takma ad ekleyin: ', h('a', { href: '#/politikalar/normalization', id: 'osAliasLink' }, 'Politikalar → Normalleştirme → Üretici takma adları'),
        '. Yayınlanınca bu CI\'lar hemen yeniden uzlaştırılır.']
      : 'Takma adı Politika yöneticisi ekler (Politikalar → Normalleştirme).') : null);
}

export async function renderOsCatalog(view) {
  setHeader({ title: 'İşletim sistemleri', sub: 'Hangi işletim sisteminde kaç makine çalışıyor, hangilerinin desteği bitiyor.',
    crumbs: [['CMDB', '#/cmdb'], ['İşletim sistemleri']] });
  let d;
  try {
    d = await operatingSystems();
  } catch (err) {
    view.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    return {};
  }
  const c = d.counts;
  const risky = d.support.ended + d.support.ending;
  const pct = c.total ? Math.round((100 * c.matched) / c.total) : 0;
  const strip = h('div', { class: 'grid cmdb-metrics', id: 'osMetrics' },
    metric({ label: 'Makine', value: formatNumber(c.total), foot: 'Sunucular, iş istasyonları, sanallaştırma sunucuları', href: listHref({ sinif: 'cmdb_ci_computer' }), id: 'osTotal' }),
    metric({ label: 'Kataloğa eşlenen', value: `%${pct}`, foot: `${formatNumber(c.matched)} makine`, tone: pct >= 95 ? 'good' : pct >= 80 ? 'warn' : 'bad', id: 'osMatched' }),
    metric({ label: 'Desteği biten ya da bitiyor', value: formatNumber(risky), tone: d.support.ended ? 'bad' : risky ? 'warn' : 'good',
      foot: 'Yaşam sonu kataloğuna göre', href: '#/yasam-sonu', id: 'osRisky' }),
    metric({ label: 'Eşlenmeyen', value: formatNumber(c.unmatched), tone: c.unmatched ? 'warn' : 'good', foot: 'Katalogda olmayan yazım',
      href: scopeHref('isletim-sistemi-eslenmemis'), id: 'osUnmatched' }),
    metric({ label: 'Adı ile sürümü çelişen', value: formatNumber(c.conflicts), tone: c.conflicts ? 'warn' : 'good', foot: 'Kaynaklar farklı sürüm bildiriyor',
      href: scopeHref('isletim-sistemi-celiskili'), id: 'osConflicts' }),
    c.empty ? metric({ label: 'Girilmemiş', value: formatNumber(c.empty), tone: 'warn', foot: 'İşletim sistemi bilinmiyor',
      href: scopeHref('isletim-sistemi-bos'), id: 'osEmpty' }) : null);
  const used = d.families.filter((f) => f.count);
  const max = Math.max(1, ...used.flatMap((f) => f.entries.map((e) => e.count)));
  const fams = used.length ? h('div', { class: 'grid two', id: 'osFamilies' }, used.map((f) => familyPanel(f, max)))
    : h('p', { class: 'muted' }, 'Kataloğa eşlenen makine yok.');
  view.append(
    h('p', { class: 'lead os-summary', id: 'osSummary' }, d.summary),
    strip,
    fams,
    section(`Kataloğa eşlenmeyen yazımlar${d.unmatched_more ? ` (ilk ${d.unmatched.length})` : ''}`,
      h('p', { class: 'muted small' }, 'Kaynağın yazdığı ad kataloğun hiçbir satırına uymuyor. Ya yeni bir işletim sistemidir ya da aynı sürümün başka yazımıdır; Politikalar → Normalleştirme\'de satır ekleyin.'),
      d.unmatched.length ? unmatchedTable(d) : h('p', { class: 'small', id: 'osNoUnmatched' }, 'Bütün yazımlar kataloğa eşlendi.')),
    manufacturers(d.manufacturers, d.can),
    h('p', { class: 'muted small', id: 'osNote' }, d.note || '',
      d.can.policy ? [' ', h('a', { href: '#/politikalar/normalization', id: 'osPolicy' }, 'Kataloğu düzenle →')] : null));
  return {};
}
