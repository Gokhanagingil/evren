// Veri akışı (R1.5, ADR-0110): kaynaktan gelen kayıt akıl katmanından sonra nereye vardı? Tek ekran, üç adım:
// kaynak başına dört sayı → sayıya tıklayınca kayıtlar → kayda tıklayınca kısa iz (ne oldu, hangi değer kullanıldı).
// Hiçbir şey yazmaz. Sayılar CMDB okuyan herkese; kayıtlar bağlayıcıları gören rollere açıktır.
import { h, append, clear, dataTable, formatDateTime, formatNumber, kv, pill } from '../lib/dom.js';
import { closeDetail, openDetail, setHeader } from '../lib/shell.js';
import { dataflowRecord, dataflowRecords, dataflowView } from '../lib/data.js';

const n = (v) => formatNumber(v || 0);
const ORDER = ['cmdb', 'waiting', 'not_admitted', 'gone'];
const TONE = { cmdb: 'good', waiting: 'warn', not_admitted: 'neutral', gone: 'neutral' };
const ATTR_TONE = { used: 'good', same: 'good', other: 'warn', blocked: 'neutral', shadow: 'neutral', dropped: 'bad', unused: 'neutral' };
const PAGE = 50;

function show(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'boolean') return v ? 'evet' : 'hayır';
  return String(v);
}

const route = (ds = '', outcome = '') => (ds ? `#/veri-akisi/${encodeURIComponent(ds)}/${outcome}` : '#/veri-akisi');

function tracePanel(ds, key, opener) {
  const body = h('div', { id: 'flowTrace' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
  openDetail({ kicker: 'Kaynak kaydı', title: key, body, opener });
  dataflowRecord(ds, key).then((d) => {
    const rows = d.attributes || [];
    const hasResult = rows.some((r) => r.status);
    append(clear(body), [
      h('p', { class: `notice ${d.outcome === 'cmdb' ? 'success' : ''}`.trim(), role: 'note', id: 'flowReason' },
        h('strong', {}, `${d.outcome_label}. `), d.reason),
      kv([
        ['Kaynak', `${d.label}${d.role ? ` (${d.role})` : ''}`],
        ['Sınıf', d.class_label],
        ['Kaynak anahtarı', h('span', { class: 'mono' }, d.source_key)],
        ['İlk görülme', formatDateTime(d.first_seen)],
        ['Son görülme', formatDateTime(d.last_seen)],
        d.ci ? ['CMDB\'deki CI', h('a', { href: `#/ci/${d.ci.sys_id}`, id: 'flowCiLink' }, d.ci.name)] : null,
        d.ci_hidden ? ['CMDB\'deki CI', 'Bir CI\'a bağlı (bu CI\'ı görme yetkiniz yok)'] : null,
      ]),
      d.used !== null && d.used !== undefined
        ? h('p', { class: 'muted small', id: 'flowUsed' }, `Bu kaynağın ${n(rows.length)} değerinden ${n(d.used)} tanesi CMDB'de kullanılıyor.`)
        : null,
      rows.length ? h('div', { class: 'tablewrap' }, h('table', { id: 'flowAttrs', 'aria-label': 'Kaynağın gönderdiği değerler' },
        h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Alan'), h('th', { scope: 'col' }, 'Kaynağın değeri'),
          hasResult ? h('th', { scope: 'col' }, 'CMDB\'deki değer') : null, hasResult ? h('th', { scope: 'col' }, 'Sonuç') : null)),
        h('tbody', {}, rows.map((r) => h('tr', {},
          h('td', {}, r.label),
          h('td', {}, r.hidden ? h('span', { class: 'muted' }, 'Gizli') : show(r.source_value)),
          hasResult ? h('td', {}, r.hidden ? h('span', { class: 'muted' }, 'Gizli') : show(r.cmdb_value)) : null,
          hasResult ? h('td', {}, r.status ? [pill(r.status_label, ATTR_TONE[r.status]), h('span', { class: 'cell-sub' }, r.note)] : '—') : null)))))
        : null,
      d.links.length ? h('div', { class: 'link-actions', id: 'flowLinks' },
        d.links.map((l) => h('a', { class: 'btn secondary small', href: l.href }, l.label))) : null,
    ]);
  }).catch((err) => {
    clear(body).append(h('p', { class: 'notice bad', role: 'alert' }, err.message));
  });
}

function recordsView(box, data, ds, outcome) {
  const src = data.sources.find((s) => s.data_source === ds);
  const state = { q: '', offset: 0 };
  const search = h('input', { type: 'search', id: 'flowSearch', placeholder: 'Ad ya da anahtar ara', 'aria-label': 'Kayıt ara' });
  const list = h('div', { id: 'flowRecords' });
  const pager = h('div', { class: 'toolbar' });
  append(clear(box), [
    h('h3', { id: 'flowListTitle' }, `${src ? src.label : ds} · ${data.labels[outcome]}`),
    h('p', { class: 'muted small' }, data.help[outcome]),
    h('div', { class: 'toolbar' }, h('div', { class: 'filters' }, search)), list, pager]);
  async function load() {
    let d;
    try {
      d = await dataflowRecords({ ds, outcome, q: state.q, offset: state.offset, limit: PAGE });
    } catch (err) {
      clear(list).append(h('p', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    clear(list).append(dataTable({
      label: `${d.label}: ${d.outcome_label}`, rows: d.items, idOf: (r) => r.source_key,
      onOpen: (r, tr) => tracePanel(ds, r.source_key, tr), empty: 'Bu grupta kayıt yok.',
      columns: [
        { key: 'name', label: 'Kayıt', render: (r) => [h('span', { class: 'cell-primary' }, r.name), h('span', { class: 'cell-sub' }, r.class_label)] },
        { key: 'reason', label: 'Ne oldu?', sortable: false, render: (r) => r.reason },
        { key: 'ci', label: 'CI', sortable: false, render: (r) => (r.ci?.sys_id ? r.ci.name : (r.ci?.hidden ? 'Görülemiyor' : '—')) },
        { key: 'last_seen', label: 'Son görülme', render: (r) => formatDateTime(r.last_seen) },
      ],
    }));
    append(clear(pager), state.offset || d.more ? [
      h('button', { class: 'btn secondary small', type: 'button', disabled: state.offset === 0,
        onclick: () => { state.offset = Math.max(0, state.offset - PAGE); load(); } }, '← Önceki'),
      h('button', { class: 'btn secondary small', type: 'button', disabled: !d.more,
        onclick: () => { state.offset += PAGE; load(); } }, 'Sonraki →')] : []);
  }
  let timer = null;
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { state.q = search.value.trim(); state.offset = 0; load(); }, 300); });
  load();
}

function funnel(data, ds, outcome) {
  const cell = (s, key) => {
    const v = s.counts[key];
    if (!data.can_list || !v) return n(v);
    const active = s.data_source === ds && key === outcome;
    return h('a', { href: route(s.data_source, key), 'aria-current': active ? 'true' : null,
      'aria-label': `${s.label}: ${n(v)} kayıt ${data.labels[key]}` }, n(v));
  };
  return h('div', { class: 'tablewrap' }, h('table', { id: 'flowFunnel', 'aria-label': 'Kaynak başına veri akışı' },
    h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Kaynak'), h('th', { scope: 'col', class: 'num' }, 'Bugün gelen'),
      ORDER.map((k) => h('th', { scope: 'col', class: 'num' }, data.labels[k])), h('th', { scope: 'col' }, 'Son çalışma'))),
    h('tbody', {}, data.sources.map((s) => h('tr', { id: `flow-${s.data_source}` },
      h('td', {}, h('span', { class: 'cell-primary' }, s.label), h('span', { class: 'cell-sub' }, s.sentence)),
      h('td', { class: 'num' }, n(s.received)),
      ORDER.map((k) => h('td', { class: 'num' }, cell(s, k))),
      h('td', {}, s.last_run ? formatDateTime(s.last_run.started_at) : '—',
        s.last_run && s.last_run.breaker && s.last_run.breaker !== 'OK' ? h('span', { class: 'cell-sub' }, pill('Devre kesici', 'warn')) : null))))));
}

export async function renderDataflow(view, param) {
  setHeader({ title: 'Veri akışı', sub: 'Kaynaktan gelen kayıt akıl katmanından sonra nereye vardı?', crumbs: [['Veri akışı']] });
  let data;
  try {
    data = await dataflowView();
  } catch (err) {
    view.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    return {};
  }
  if (!data) {
    view.append(h('p', { class: 'notice', role: 'note', id: 'flowDemo' }, h('strong', {}, 'Demo modu. '),
      'Veri akışı canlı API ile çalışır: kaynak kayıtlarının bugünkü durumundan okunur.'));
    return {};
  }
  closeDetail({ silent: true });
  const [ds, outcome] = (param || '').split('/').map((x) => decodeURIComponent(x));
  const listBox = h('div', { id: 'flowList' });
  append(view, [
    h('p', { class: 'muted small', id: 'flowHelp' },
      'Her kayıt tek gruba düşer. ', h('strong', {}, 'CMDB\'de: '), data.help.cmdb, ' ', h('strong', {}, 'Bekliyor: '), data.help.waiting, ' ',
      h('strong', {}, 'Alınmadı: '), data.help.not_admitted, ' ', h('strong', {}, 'Artık gelmiyor: '), data.help.gone, ' ', data.note),
    funnel(data, ds, outcome),
    data.can_list ? null : h('p', { class: 'muted small', id: 'flowNoList' },
      'Kayıtların listesi bağlayıcıları gören rollere (Veri sorumlusu, Denetçi) açıktır.'),
    listBox,
  ]);
  if (data.can_list && ds && ORDER.includes(outcome)) recordsView(listBox, data, ds, outcome);
  return {};
}
