// Hizmet ve birim bazında maliyet (Z1.4b, F3-07, ADR-0069). Önce tek cümle özet ve dört kart (toplam, hizmetlere
// dağıtılan, hiçbir hizmete bağlı olmayan, kapsama), sonra hizmetler (büyükten küçüğe), birimler ve maliyet merkezleri.
// Ortak altyapının maliyeti ona dayanan hizmetlere eşit paylaştırılır; hizmetten hizmete dağıtım yapılmaz. Maliyeti eksik
// CI'ların dosyası indirilir, doldurulur ve "Toplu güncelle…" ile yüklenir (uzlaştırmadan geçer). Para birimi ve
// maliyetin anlamı kurum politikasıdır (Politikalar → Maliyet). Görülemeyen hizmetin adı yazılmaz.
import { h, append, clear, dataTable, metric, pill, section } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { backend, costTemplateUrl, costView } from '../lib/data.js';
import { openBulkEditDialog } from './bulk-edit.js';

const money = (v, cur) => `${Number(v).toLocaleString('tr-TR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${cur}`;

function coverageCell(s) {
  if (s.coverage === null) return h('span', { class: 'muted small' }, 'Beklenen CI yok');
  const tone = s.coverage >= 90 ? 'good' : s.coverage >= 50 ? 'warn' : 'bad';
  return [pill(`%${s.coverage}`, tone),
    s.missing ? h('div', { class: 'cell-sub' }, h('a', { href: `#/ci/kapsam=maliyet-eksik.${s.sys_id}`, 'aria-label': `${s.name}: maliyeti eksik ${s.missing} CI'ı listele` },
      `${s.missing} CI'da eksik`)) : null];
}

function serviceTable(d) {
  return dataTable({
    label: 'Hizmetlerin maliyeti',
    idOf: (s) => s.sys_id,
    rows: d.services,
    empty: 'Hizmet yok.',
    columns: [
      { key: 'name', label: 'Hizmet', render: (s) => [h('a', { href: `#/ci/${s.sys_id}` }, s.name),
        h('div', { class: 'cell-sub' }, [s.class_label, s.department_name].filter(Boolean).join(' · '))] },
      { key: 'impact', label: 'Kritiklik', sortValue: (s) => s.impact || 9,
        render: (s) => (s.criticality ? pill(s.criticality, s.impact === 1 ? 'bad' : 'neutral') : pill('Girilmemiş', 'warn')) },
      { key: 'own', label: 'Kendi', num: true, render: (s) => money(s.own, d.currency) },
      { key: 'shared', label: 'Altyapı payı', num: true, render: (s) => [money(s.shared, d.currency),
        s.top.length ? h('div', { class: 'cell-sub' }, s.top.slice(0, 2).map((t) => `${t.name} ${money(t.amount, d.currency)}`).join(' · ')) : null] },
      { key: 'total', label: 'Toplam', num: true, render: (s) => h('strong', {}, money(s.total, d.currency)) },
      { key: 'coverage', label: 'Kapsama', sortValue: (s) => (s.coverage === null ? 101 : s.coverage), render: coverageCell },
    ],
  });
}

function groupTable(label, rows, cur, countLabel, countKey, emptyName) {
  return dataTable({
    label,
    idOf: (g) => g.id || 'yok',
    rows,
    empty: 'Kayıt yok.',
    columns: [
      { key: 'name', label: 'Ad', render: (g) => g.name || h('span', { class: 'muted' }, emptyName) },
      { key: countKey, label: countLabel, num: true, render: (g) => String(g[countKey]) },
      { key: 'amount', label: 'Tutar', num: true, render: (g) => money(g.amount, cur) },
    ],
  });
}

export async function renderCost(view) {
  setHeader({ title: 'Maliyet', sub: 'Hizmet ve birim bazında maliyet; ortak altyapının maliyeti ona dayanan hizmetlere eşit paylaştırılır.', crumbs: [['Maliyet']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Maliyet görünümü canlı API ile çalışır.'));
    return {};
  }
  const box = h('div', { id: 'costPage' });
  view.append(box);

  async function load() {
    // Yeniden çizimde odak kaybolmasın: odaktaki öğe aynı kimlikle yeniden odaklanır
    const focusedId = box.contains(document.activeElement) ? document.activeElement.id : '';
    let d;
    try {
      d = await costView();
    } catch (err) {
      clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    const t = d.totals;
    const cov = d.coverage;
    const covTone = cov.pct === null ? '' : cov.pct >= 90 ? 'good' : cov.pct >= 50 ? 'warn' : 'bad';
    const actions = h('div', { class: 'toolbar', id: 'costActions' },
      cov.missing ? h('a', { class: 'btn secondary', href: costTemplateUrl('maliyet-eksik'), download: '', id: 'costTemplate' },
        `Eksik maliyet dosyasını indir (${cov.missing} CI)`) : null,
      d.can.edit ? h('button', { class: 'btn', type: 'button', id: 'costBulk', onclick: () => openBulkEditDialog(load, {
        templateHref: cov.missing ? costTemplateUrl('maliyet-eksik') : undefined, templateLabel: `Eksik maliyet dosyasını indir (${cov.missing} CI)` }) },
      'Toplu güncelle…') : null,
      h('a', { class: 'btn ghost', href: '#/politikalar/cost' }, 'Para birimi ve anlamı →'));
    append(clear(box), [
      h('div', { class: `notice ${t.costed_cis === 0 || (cov.pct !== null && cov.pct < 50) ? 'warn' : ''}`.trim(), id: 'costSummary', role: 'status' }, d.summary),
      h('div', { class: 'cards', id: 'costCards' },
        metric({ label: `${d.period_tr} toplam`, value: money(t.total, d.currency), foot: `${t.costed_cis} CI'ın maliyeti` }),
        metric({ label: 'Hizmetlere dağıtılan', value: money(t.allocated, d.currency), tone: 'good',
          foot: t.hidden ? `+ ${money(t.hidden, d.currency)} görme yetkiniz dışındaki hizmetlerde` : `${d.services_total} hizmet` }),
        metric({ label: 'Hizmete bağlı değil', value: money(t.unallocated, d.currency), tone: t.unallocated ? 'warn' : '',
          href: t.unallocated_cis ? '#/ci/kapsam=maliyet-dagitilmayan' : null, foot: `${t.unallocated_cis} CI · etkisi bilinmiyor` }),
        metric({ label: 'Kapsama', value: cov.pct === null ? '—' : `%${cov.pct}`, tone: covTone,
          href: cov.missing ? '#/ci/kapsam=maliyet-eksik' : null, foot: cov.missing ? `${cov.missing} CI'da maliyet eksik` : `Beklenen: ${cov.classes.join(', ')}` })),
      actions,
      d.other_currency.length ? h('div', { class: 'notice', role: 'note', id: 'costOtherCurrency' }, h('strong', {}, 'Toplamlara girmeyen değerler: '),
        d.other_currency.map((o) => `${o.cis} CI ${o.currency}`).join(', '),
        `. Kurumun para birimi ${d.currency}; çevrim kuru Evren'de tutulmaz. Değeri ${d.currency} olarak girin ya da para birimini politikadan değiştirin.`) : null,
      section('Hizmetler', serviceTable(d),
        d.services_total > d.services.length ? h('p', { class: 'muted small' }, `En yüksek ${d.services.length} hizmet gösteriliyor (toplam ${d.services_total}).`) : null,
        d.services_hidden ? h('p', { class: 'muted small' }, `${d.services_hidden} hizmet görme yetkiniz dışında; adı yazılmaz.`) : null),
      h('div', { class: 'grid two' },
        section('Birimler (hizmetin departmanı)', groupTable('Birimlere göre maliyet', d.departments, d.currency, 'Hizmet', 'services', 'Birimi girilmemiş')),
        section('Maliyet merkezleri (CI\'ın maliyet merkezi)', groupTable('Maliyet merkezlerine göre maliyet', d.cost_centers, d.currency, 'CI', 'cis', 'Maliyet merkezi girilmemiş'))),
      h('p', { class: 'muted small' }, d.note),
    ]);
    if (focusedId) document.getElementById(focusedId)?.focus();
  }

  await load();
  return {};
}
