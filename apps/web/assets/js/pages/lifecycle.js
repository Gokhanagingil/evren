// Yaşam sonu radarı (Z1.4, F3-07, ADR-0068): desteği biten veya bitmek üzere olan işletim sistemi, yazılım sürümü ve
// donanım modeli; bunlara dayanan hizmetler en kritik olandan başlayarak. Önce özet ve kartlar, sonra hizmetler, ürünler;
// katalog bakımı (eşlenmeyen değerler) açılır bölümde. Destek bitişleri kurum politikasıdır (Politikalar → Yaşam sonu
// kataloğu). Yalnız okur; görülemeyen hizmetin adı yazılmaz, sayısı söylenir.
import { h, append, clear, dataTable, formatDate, metric, pill, section } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { backend, lifecycleRadar } from '../lib/data.js';

const TONE = { ended: 'bad', ending: 'warn', extended: 'info', supported: 'good', unknown: 'neutral' };

function serviceItem(s) {
  return h('li', {},
    h('div', { class: 'pills' }, pill(s.worst_tr, TONE[s.worst]),
      s.criticality ? pill(`Kritiklik ${s.criticality}`, s.impact === 1 ? 'bad' : 'neutral') : pill('Kritiklik girilmemiş', 'warn')),
    h('a', { href: `#/ci/${s.sys_id}` }, s.name),
    h('div', { class: 'cell-sub' }, `${s.class_label} · ${s.cis} CI · ${s.products.join(', ')} · en erken bitiş ${formatDate(s.end)}`));
}

function productTable(products) {
  return dataTable({
    label: 'Yaşam sonu kataloğundaki ürünler ve CI sayıları',
    idOf: (p) => p.id,
    rows: products,
    empty: 'Bu ürünlerle eşleşen CI yok.',
    columns: [
      { key: 'label', label: 'Ürün', render: (p) => [p.label, h('div', { class: 'cell-sub' }, p.kind_tr)] },
      { key: 'state', label: 'Durum', sortValue: (p) => ({ ended: 0, ending: 1, extended: 2, supported: 3 })[p.state], render: (p) => pill(p.state_tr, TONE[p.state]) },
      { key: 'end', label: 'Destek bitişi', render: (p) => [formatDate(p.end),
        p.extended_until ? h('div', { class: 'cell-sub' }, `üretici: ${formatDate(p.support_end)} · ek sözleşmeyle`) : null] },
      { key: 'cis', label: 'CI', num: true, render: (p) => (p.cis ? h('a', { href: `#/ci/kapsam=${p.scope}`, 'aria-label': `${p.label}: ${p.cis} CI'ı listele` }, String(p.cis)) : '0') },
    ],
  });
}

function ruleNotice(d) {
  if (d.rule) {
    return h('p', { class: 'small', id: 'lifecycleRule' }, 'Sahiplerine görev: ',
      h('a', { href: `#/saglik/kurallar/${d.rule.id}` }, d.rule.name), d.rule.state === 'active' ? ' (etkin)' : ' (etkin değil)', '.');
  }
  return h('div', { class: 'notice', role: 'note', id: 'lifecycleRule' }, h('strong', {}, 'Sahiplerine görev açılmıyor. '),
    'Sağlık → Kurallar\'da "Desteği biten veya bitmek üzere olan bileşen" şablonuyla kural oluşturun; öncelik, CI\'ın taşıdığı hizmetin kritikliğinden gelir. ',
    h('a', { href: '#/saglik/kurallar' }, 'Kurallara git →'));
}

export async function renderLifecycle(view) {
  setHeader({ title: 'Yaşam sonu', sub: 'Desteği biten veya bitmek üzere olan bileşenler ve onlara dayanan hizmetler.', crumbs: [['Yaşam sonu']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Yaşam sonu radarı canlı API ile çalışır.'));
    return {};
  }
  const box = h('div', { id: 'lifecyclePage' });
  view.append(box);
  let d;
  try {
    d = await lifecycleRadar();
  } catch (err) {
    box.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    return {};
  }
  const c = d.counts;
  const withCis = d.products.filter((p) => p.cis > 0);
  const without = d.products.filter((p) => p.cis === 0);
  append(clear(box), [
    h('div', { class: `notice ${c.ended ? 'bad' : c.ending ? 'warn' : ''}`.trim(), id: 'lifecycleSummary', role: 'status' }, d.summary),
    h('div', { class: 'cards five', id: 'lifecycleCards' },
      metric({ label: 'Desteği bitti', value: c.ended, tone: c.ended ? 'bad' : 'good', href: c.ended ? '#/ci/kapsam=yasam-sonu-bitti' : null, foot: 'Güvenlik güncellemesi yok' }),
      metric({ label: 'Desteği bitiyor', value: c.ending, tone: c.ending ? 'warn' : 'good', href: c.ending ? '#/ci/kapsam=yasam-sonu-bitiyor' : null, foot: `${d.warn_months} ay içinde` }),
      metric({ label: 'Yalnız güvenlik desteği', value: c.extended, foot: 'Ana destek bitti' }),
      metric({ label: 'Destekte', value: c.supported, tone: 'good' }),
      metric({ label: 'Kataloğa eşlenmedi', value: c.unknown, foot: 'Katalogda olmayan sürüm' })),
    ruleNotice(d),
    section('Risk taşıyan hizmetler',
      d.services.length ? h('ul', { class: 'mini', id: 'lifecycleServices' }, d.services.map(serviceItem))
        : h('p', { class: 'muted small', id: 'lifecycleServices' }, 'Desteği biten veya bitmek üzere olan bileşene dayanan hizmet yok.'),
      d.services_total > d.services.length ? h('p', { class: 'muted small' }, `İlk ${d.services.length} hizmet gösteriliyor (toplam ${d.services_total}).`) : null,
      d.services_hidden ? h('p', { class: 'muted small' }, `${d.services_hidden} hizmet görme yetkiniz dışında; adı yazılmaz.`) : null,
      d.risky_unlinked ? h('p', { class: 'small' }, pill('Etkisi bilinmiyor', 'warn'), ` Desteği biten veya bitmek üzere olan ${d.risky_unlinked} CI hiçbir hizmete bağlı değil.`) : null),
    section('Ürünler', productTable(withCis),
      without.length ? h('details', {}, h('summary', {}, `Katalogda olup CI'ı olmayan ürünler (${without.length})`),
        h('p', { class: 'small' }, without.map((p) => `${p.label} (${p.state_tr.toLocaleLowerCase('tr')}, ${formatDate(p.end)})`).join(' · '))) : null),
    d.unmatched.length ? h('details', { id: 'lifecycleUnmatched' }, h('summary', {}, `Kataloğa eşlenmeyen değerler (${d.unmatched.length})`),
      h('p', { class: 'muted small' }, 'Bu sürümlerin destek bitişi bilinmiyor. Kurum için önemliyse kataloğa ekleyin.'),
      h('ul', { class: 'mini' }, d.unmatched.map((u) => h('li', {}, h('strong', {}, u.value), h('span', { class: 'cell-sub' }, ` ${u.kind_tr} · ${u.cis} CI`)))),
      d.can.policy ? h('p', {}, h('a', { href: '#/politikalar/lifecycle' }, 'Yaşam sonu kataloğunu düzenle →')) : null) : null,
    h('p', { class: 'muted small' }, d.note, ' ', h('a', { href: '#/politikalar/lifecycle' }, 'Kataloğu gör')),
  ]);
  return {};
}
