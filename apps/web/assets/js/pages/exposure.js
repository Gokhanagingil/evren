// Maruziyet (A1.6, F2-12, ADR-0062): zafiyet × CI kritikliği × etkilediği iş hizmeti. Yalnız kısıtlı veri okuyucuları
// (Güvenlik okuyucu, Denetçi) görür; her açılış denetim izine yazılır. Liste kademeye, sonra önceliğe göre sıralıdır.
// Görevi görev çalışanı açar ve kapatır (sahibine genel metinle); bu sayfa yazmaz.
import { h, append, clear, dataTable, formatDateTime, kv, metric, pill, priorityPill, section } from '../lib/dom.js';
import { closeDetail, openDetail, setHeader } from '../lib/shell.js';
import { backend, exposureView } from '../lib/data.js';

const TONE = { critical: 'bad', high: 'bad', medium: 'warn', low: 'neutral', none: 'good' };
const HEALTH = {
  ok: ['Uç nokta güvenliği kaynağının son çalışması sağlıklı: görevler açılır ve kademe düşünce kendiliğinden kapanır.', 'success'],
  'kesin değil': ['Uç nokta güvenliği kaynağının son çalışması sağlıklı değil: yeni görev açılmaz, açık görevler kapanmaz. Liste son sağlıklı gözlemi gösterir.', 'warn'],
};
const bandPill = (b, label) => pill(label, TONE[b] || 'neutral');

function postureText(p) {
  const parts = [p.exposure_level && `maruziyet ${p.exposure_level}`, p.risk_score && `risk ${p.risk_score}`];
  const vulns = p.vulnerabilities_critical == null && p.vulnerabilities_high == null ? 'zafiyet sayısı bilinmiyor'
    : `${p.vulnerabilities_critical ?? '?'} kritik · ${p.vulnerabilities_high ?? '?'} yüksek zafiyet`;
  return [...parts.filter(Boolean), vulns].join(' · ');
}

function taskCell(t) {
  if (!t) return h('span', { class: 'muted' }, 'Görev yok');
  const tone = t.state !== 'open' ? 'neutral' : t.overdue ? 'bad' : 'warn';
  const label = t.state !== 'open' ? 'Kapandı' : t.overdue ? 'Süresi geçti' : 'Açık';
  return h('span', {}, h('a', { href: `#/gorevler/${t.sys_id}` }, t.number), ' ', pill(label, tone));
}

export async function renderExposure(view, param) {
  setHeader({ title: 'Maruziyet', sub: 'Zafiyet × CI kritikliği × etkilediği iş hizmeti.', crumbs: [['Maruziyet']] });
  const { mode, me } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Maruziyet listesi kısıtlı veridir; yalnız canlı API\'de, Güvenlik okuyucu veya Denetçi rolüyle görünür.'));
    return {};
  }
  if (!me?.can?.exposure) {
    view.append(h('div', { class: 'notice', role: 'note', id: 'exposureDenied' },
      'Bu sayfa kısıtlı veri içerir (uç nokta güvenliği duruşu). Yalnız Güvenlik okuyucu ve Denetçi rolleri görür. ',
      'CI sahipleri kendi CI\'larındaki bakım işini Görevler\'de "Güvenlik bakımı gerekiyor" başlığıyla görür.'));
    return {};
  }
  const state = { band: 'medium', q: '' };
  let d = null;
  let selected = null;
  let table = null;
  const intro = h('p', { class: 'muted' }, 'Bu listedeki düzey, puan ve zafiyet sayıları kısıtlı veridir: yalnız bu sayfada '
    + 've CI ayrıntısının güvenlik bölümünde görünür, açılışınız denetim izine yazılır. Görev, bildirim, ServiceNow kaydı ve '
    + 'GRC kanıtı bunları taşımaz; sahibe yalnız "Güvenlik bakımı gerekiyor" gider.');
  const healthBox = h('div', { id: 'exposureHealth' });
  const cards = h('div', { class: 'cards five', id: 'exposureCards' });
  const bandSel = h('select', { id: 'exposureBand', 'aria-label': 'En düşük kademe' });
  const search = h('input', { type: 'search', class: 'searchbar', id: 'exposureSearch', placeholder: 'CI adı veya FQDN',
    'aria-label': 'Maruziyet listesinde ara' });
  const status = h('p', { class: 'muted small', id: 'exposureStatus', 'aria-live': 'polite' });
  const listBox = h('div', { id: 'exposureList' });
  append(view, [intro, healthBox, cards,
    h('div', { class: 'toolbar' }, h('label', { class: 'field-inline', for: 'exposureBand' }, 'Gösterilen kademe'), bandSel, search),
    status, listBox]);

  function open(id, opener) {
    const it = d?.items.find((x) => x.sys_id === id);
    if (!it) return;
    selected = id;
    const hash = `#/maruziyet/${id}`;
    if (location.hash !== hash) history.replaceState(null, '', hash);
    const p = it.posture;
    openDetail({
      kicker: `Maruziyet · ${it.class_label}`, title: it.name, opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/maruziyet'); table?.refreshSelection(); },
      body: [
        h('div', { class: 'pills' }, bandPill(it.band, it.band_label),
          it.priority ? priorityPill(it.priority.priority, `Öncelik ${it.priority.priority_tr}`) : null),
        it.priority ? h('p', { class: 'notice' }, it.priority.text) : null,
        section('Uç nokta güvenliği (kısıtlı)', kv([
          ['Duruş', postureText(p)],
          ['Kaynak', p.data_source],
          ['Gözlem', formatDateTime(p.observed_at)],
        ])),
        section('İş etkisi', kv([
          ['Taşıdığı hizmet', it.service ? h('span', {}, h('a', { href: `#/ci/${it.service.sys_id}` }, it.service.name),
            h('span', { class: 'cell-sub' }, ` iş kritikliği ${it.service.criticality || 'girilmemiş'}`))
            : (it.services ? `${it.services} hizmet (iş kritikliği girilmemiş)` : 'Hizmet bağı yok')],
          ['Kullanım', it.used_for || '—'],
          ['Sahip', it.owned_by ? it.owned_by.name : h('span', { class: 'muted' }, 'Sahip yok (görev destek grubuna veya atanmamış açılır)')],
          ['Destek grubu', it.support_group ? it.support_group.name : '—'],
        ])),
        section('Görev', it.task ? kv([
          ['Görev', taskCell(it.task)],
          ['Sorumlu', it.task.assignee || '—'],
          ['Son tarih', it.task.due_at ? formatDateTime(it.task.due_at) : '—'],
        ]) : h('p', { class: 'muted' }, d.policy.enabled
          ? `Görev ${d.policy.task_band_label.toLocaleLowerCase('tr')} ve üstü kademede, kaynak sağlıklıyken açılır.`
          : 'Maruziyet görevleri kapalı (metadata/exposure.yaml yok).')),
        h('p', {}, h('a', { href: `#/ci/${it.sys_id}`, class: 'btn secondary' }, 'CI\'ı aç')),
      ],
    });
    table?.refreshSelection();
  }

  function paint() {
    const c = d.counts;
    const [msg, tone] = HEALTH[d.health.state] || HEALTH['kesin değil'];
    clear(healthBox).append(h('p', { class: `notice ${tone}`, role: 'status' }, msg,
      d.health.sources.length ? ` (${d.health.sources.map((s) => `${s.name}: ${s.breaker}`).join(', ')})` : ''));
    clear(cards).append(
      metric({ label: 'Kritik', value: c.critical, tone: c.critical ? 'bad' : 'good', foot: `Görev süresi en çok ${d.policy.due_days.critical ?? '—'} gün` }),
      metric({ label: 'Yüksek', value: c.high, tone: c.high ? 'bad' : 'good', foot: `Görev süresi en çok ${d.policy.due_days.high ?? '—'} gün` }),
      metric({ label: 'Orta', value: c.medium, tone: c.medium ? 'warn' : 'good',
        foot: d.policy.task_band === 'medium' ? 'Görev açılır' : 'İzlenir; görev açılmaz' }),
      metric({ label: 'Düşük veya yok', value: c.low + c.none, foot: 'Taze gözlemle' }),
      metric({ label: 'Bilinmiyor veya bayat', value: c.unknown + c.stale, tone: c.unknown + c.stale ? 'warn' : 'good',
        foot: `${d.policy.max_age_days} günden eski gözlem karara girmez` }));
    if (!bandSel.options.length) {
      append(bandSel, d.bands.filter((b) => b.value !== 'none').map((b) => h('option', { value: b.value, selected: b.value === state.band },
        b.value === 'low' ? 'Düşük ve üstü' : `${b.label} ve üstü`)));
      bandSel.append(h('option', { value: 'none' }, 'Hepsi (taze gözlem)'));
    }
    table = dataTable({
      label: 'Maruziyet listesi', rows: d.items, idOf: (r) => r.sys_id, selectedId: () => selected, onOpen: (r, tr) => open(r.sys_id, tr),
      empty: 'Bu kademede CI yok.',
      columns: [
        { key: 'name', label: 'CI', render: (r) => h('span', {}, h('span', { class: 'cell-primary' }, r.name), h('div', { class: 'cell-sub' }, r.class_label)) },
        { key: 'band', label: 'Kademe', sortValue: (r) => String(['critical', 'high', 'medium', 'low', 'none'].indexOf(r.band)), render: (r) => bandPill(r.band, r.band_label) },
        { key: 'priority', label: 'Öncelik', sortValue: (r) => String(r.priority?.priority ?? 9), render: (r) => (r.priority ? priorityPill(r.priority.priority, r.priority.priority_tr) : '—') },
        { key: 'service', label: 'Taşıdığı hizmet', sortValue: (r) => r.service?.name || '', render: (r) => (r.service ? r.service.name : h('span', { class: 'muted' }, r.services ? 'kritiklik yok' : '—')) },
        { key: 'owner', label: 'Sahip', sortValue: (r) => r.owned_by?.name || '', render: (r) => (r.owned_by ? r.owned_by.name : h('span', { class: 'muted' }, 'yok')) },
        { key: 'task', label: 'Görev', sortable: false, render: (r) => taskCell(r.task) },
      ],
    });
    clear(listBox).append(table);
    status.textContent = `${d.items.length} CI${d.truncated ? ' (ilk sayfa; aramayla daraltın)' : ''}.`;
  }

  async function load() {
    status.textContent = 'Yükleniyor…';
    d = await exposureView({ band: state.band, q: state.q });
    paint();
  }
  bandSel.addEventListener('change', () => { state.band = bandSel.value; load(); });
  let timer = null;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.q = search.value.trim(); load(); }, 300);
  });
  await load();
  if (param) open(param, null);
  return {
    update(p) {
      if (!p) { if (selected) closeDetail(); return; }
      if (p !== selected) open(p, null);
    },
  };
}
