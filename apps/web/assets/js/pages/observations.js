// Kaynak verisi gezgini (V2, F1-51, F1-52, ADR-0106): kaynak → tür → alanlar ya da kayıtlar → kayıt ayrıntısı.
// Aşamalı açıklama: önce kaynaklar ve "kaç alanı almıyoruz", sonra türün alan tablosu, en sonda tek kaydın değerleri.
// Doğrulanmamış kaynak verisidir; golden record değildir ve buradan hiçbir şey yazılmaz. Her erişim denetim izindedir.
import { h, append, clear, dataTable, formatDateTime, formatNumber, pill, section, tabs } from '../lib/dom.js';
import { closeDetail, openDetail, setHeader } from '../lib/shell.js';
import { observationFields, observationRecord, observationRecords, observationsSummary } from '../lib/data.js';

const n = (v) => formatNumber(v || 0);
const NO_TYPE = '~';                 // türü olmayan kaynak (tek tür gönderir) için rotadaki yer tutucu
const typeLabel = (t) => t || 'Tek tür';
const STATUS_TONE = { unused: 'warn', used: 'good', excluded: 'neutral' };
const STATUS_FILTERS = [['unused', 'Alınmayan'], ['used', 'Alınan'], ['excluded', 'Dışlanan'], ['drift', 'Sapan'], ['', 'Hepsi']];
const PAGE = 50;

function fmt(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (Array.isArray(v)) return v.map(fmt).join(', ');
  if (typeof v === 'boolean') return v ? 'evet' : 'hayır';
  return String(v);
}

function route(ds = '', type = null, tab = '') {
  const parts = ['kaynak-verisi'];
  if (ds) parts.push(encodeURIComponent(ds));
  if (ds && type !== null) parts.push(encodeURIComponent(type || NO_TYPE));
  if (tab) parts.push(tab);
  return `#/${parts.join('/')}`;
}

function parse(param) {
  const [ds, type, tab] = (param || '').split('/').map((x) => decodeURIComponent(x));
  return { ds: ds || '', type: type === undefined ? null : (type === NO_TYPE ? '' : type), tab: tab === 'kayitlar' ? 'kayitlar' : 'alanlar' };
}

function sourcesTable(data) {
  return h('div', { id: 'obsSources' }, dataTable({
    label: 'Kaynaklar ve gönderdikleri', rows: data.sources, idOf: (s) => s.data_source,
    onOpen: (s) => { location.hash = route(s.data_source); },
    empty: 'Henüz profili olan tam çalışma yok. Bağlayıcı bir tam çalışma yapınca kaynak burada görünür.',
    columns: [
      { key: 'label', label: 'Kaynak', render: (s) => [h('span', { class: 'cell-primary' }, s.label), h('span', { class: 'cell-sub' }, s.role)] },
      { key: 'types', label: 'Tür', num: true, sortValue: (s) => String(s.types.length).padStart(4, '0'), render: (s) => n(s.types.length) },
      { key: 'objects', label: 'Nesne', num: true, sortValue: (s) => String(s.types.reduce((a, t) => a + t.objects, 0)).padStart(9, '0'),
        render: (s) => n(s.types.reduce((a, t) => a + t.objects, 0)) },
      { key: 'unused', label: 'Evren\'in almadığı alan', num: true, sortValue: (s) => String(s.types.reduce((a, t) => a + t.unused, 0)).padStart(6, '0'),
        render: (s) => n(s.types.reduce((a, t) => a + t.unused, 0)) },
      { key: 'drift', label: 'Sapan alan', num: true, render: (s) => (s.drift ? pill(n(s.drift), 'warn') : '—') },
      { key: 'run', label: 'Son tam çalışma', render: (s) => formatDateTime(s.run.started_at) },
      { key: 'values', label: 'Kayıt değerleri', sortable: false,
        render: (s) => (s.values ? 'Görünür' : pill('Yalnız profil', 'neutral')) },
    ],
  }));
}

function typesTable(src) {
  return h('div', { id: 'obsTypes' }, dataTable({
    label: `${src.label}: nesne türleri`, rows: src.types, idOf: (t) => t.type || NO_TYPE,
    onOpen: (t) => { location.hash = route(src.data_source, t.type); },
    columns: [
      { key: 'type', label: 'Tür', render: (t) => [h('span', { class: 'cell-primary' }, typeLabel(t.type)),
        Object.keys(t.classes).length ? h('span', { class: 'cell-sub' }, `Evren'de: ${(t.class_labels || Object.keys(t.classes)).join(', ')}`)
          : h('span', { class: 'cell-sub' }, 'Evren\'de karşılığı yok')] },
      { key: 'objects', label: 'Nesne', num: true, render: (t) => n(t.objects) },
      { key: 'unmapped', label: 'CI\'a dönüşmeyen', num: true, render: (t) => (t.unmapped ? pill(n(t.unmapped), 'warn') : '0') },
      { key: 'fields', label: 'Alan', num: true, render: (t) => n(t.fields) },
      { key: 'unused', label: 'Alınmayan alan', num: true, render: (t) => n(t.unused) },
      { key: 'drift', label: 'Sapan', num: true, render: (t) => (t.drift ? pill(n(t.drift), 'warn') : '—') },
    ],
  }));
}

function fieldsView(box, data, filter, setFilter) {
  const rows = data.rows.filter((r) => (filter === 'drift' ? r.drift : !filter || r.status === filter));
  const counts = { ...data.counts, drift: data.drift, '': data.rows.length };
  append(clear(box), [
    h('p', { class: 'muted small', id: 'obsFieldsNote' },
      `${n(data.objects)} nesnenin ${n(data.mapped)} tanesi CI kaydına dönüştü. Oran, alanın kaç nesnede geldiğidir; `,
      '"Alınmıyor" eşleme dosyasının okumadığı alandır. Alınması için eşleme ve gerekirse şema değişikliği gerekir.'),
    h('div', { class: 'link-actions', role: 'group', 'aria-label': 'Alan süzgeci', id: 'obsFilter' },
      STATUS_FILTERS.map(([id, label]) => h('button', { type: 'button', class: 'btn secondary small', 'aria-pressed': String(filter === id),
        dataset: { id }, onclick: () => setFilter(id) }, `${label} (${n(counts[id])})`))),
    h('div', { id: 'obsFields' }, dataTable({
      label: 'Alanlar', rows, idOf: (r) => r.path,
      empty: filter === 'unused' ? 'Kaynağın gönderdiği her alanı Evren alıyor.' : 'Bu süzgeçte alan yok.',
      columns: [
        { key: 'path', label: 'Kaynak alanı', render: (r) => h('span', { class: 'mono' }, r.path) },
        { key: 'pct', label: 'Gelen', num: true, sortValue: (r) => String(Math.round(r.pct * 10)).padStart(5, '0'),
          render: (r) => [`%${r.pct}`, h('span', { class: 'cell-sub' }, `${n(r.count)} nesne`)] },
        { key: 'before_pct', label: 'Önceki', num: true, sortValue: (r) => String(Math.round((r.before_pct ?? -1) * 10)).padStart(5, '0'),
          render: (r) => (r.before_pct === null ? '—' : [`%${r.before_pct}`, r.drift ? h('span', { class: 'cell-sub' }, pill('Sapma', 'warn')) : null]) },
        { key: 'status', label: 'Evren', render: (r) => [pill(r.status_label, STATUS_TONE[r.status]),
          r.targets.length ? h('span', { class: 'cell-sub' }, r.targets.join(', ')) : null] },
      ],
    })),
  ]);
}

function recordPanel(id, opener) {
  const body = h('div', {}, h('p', { class: 'muted small' }, 'Yükleniyor…'));
  openDetail({ kicker: 'Kaynak verisi · doğrulanmamış', title: 'Kayıt', body: [body], opener });
  observationRecord(id).then((d) => {
    if (!body.isConnected) return;
    document.getElementById('detailTitle').textContent = d.key;
    const ciList = d.cis.length ? h('ul', { class: 'mini', id: 'obsCis' }, d.cis.map((c) => h('li', {},
      h('a', { href: `#/ci/${c.sys_id}` }, c.name || c.sys_id), ` · ${c.class_label}`)))
      : h('p', { class: 'small', id: 'obsNoCi' }, d.hidden_cis ? `${n(d.hidden_cis)} CI'a bağlı (görme yetkiniz yok).` : 'CMDB\'de karşılığı yok.');
    const why = d.why.length ? h('ul', { class: 'mini', id: 'obsWhy' }, d.why.map((w) => h('li', {}, w.text,
      w.href ? [' ', h('a', { href: w.href }, 'Aç →')] : null))) : null;
    const rows = d.fields.map((f) => ({ ...f, id: f.path }));
    append(clear(body), [
      h('p', { class: 'small' }, pill(d.label, 'neutral'), ' ', typeLabel(d.type), ' · ',
        `ilk görülme ${formatDateTime(d.first_seen)}, son görülme ${formatDateTime(d.last_seen)}`),
      section('CMDB\'deki karşılığı', ciList),
      why ? section('Neden CI değil', why) : null,
      section('Kaynağın değeri ve golden record', h('p', { class: 'muted small' }, d.note),
        h('div', { id: 'obsCompare' }, dataTable({
          label: 'Alan karşılaştırması', rows, idOf: (r) => r.id,
          columns: [
            { key: 'path', label: 'Kaynak alanı → Evren', render: (r) => [h('span', { class: 'mono small' }, r.path),
              h('span', { class: 'cell-sub' }, r.label || (r.targets.length ? r.targets.join(', ') : 'Alınmıyor'))] },
            { key: 'value', label: 'Kaynağın değeri', sortable: false, render: (r) => fmt(r.value) },
            { key: 'golden', label: 'Golden record', sortable: false, render: (r) => (r.attribute ? fmt(r.golden) : '—') },
          ],
        }))),
      d.excluded.length ? section('Gözleme yazılmayan alanlar', h('p', { class: 'muted small', id: 'obsExcluded' },
        `Sır, kişisel ya da kısıtlı veri olabileceği için değeri yazılmadı: ${d.excluded.join(', ')}.`)) : null,
    ]);
  }).catch((err) => { if (body.isConnected) clear(body).append(h('p', { class: 'notice bad', role: 'alert' }, err.message)); });
}

function recordsView(box, ds, type) {
  const state = { q: '', mapped: null, offset: 0 };
  const search = h('input', { type: 'search', class: 'searchbar', id: 'obsSearch', placeholder: 'Anahtar ya da değerde ara',
    'aria-label': 'Kayıtlarda ara', maxlength: '100' });
  const mapped = h('select', { id: 'obsMapped', 'aria-label': 'CI\'a dönüşme' },
    h('option', { value: '' }, 'Hepsi'), h('option', { value: 'false' }, 'CI\'a dönüşmeyen'), h('option', { value: 'true' }, 'CI\'a dönüşen'));
  const list = h('div', { id: 'obsRecords' });
  const status = h('p', { class: 'muted small', role: 'status', id: 'obsRecordsStatus' });
  const pager = h('div', { class: 'toolbar' });
  append(clear(box), [h('div', { class: 'toolbar' }, h('div', { class: 'filters' }, search, mapped)), status, list, pager]);
  async function load() {
    let d;
    try {
      d = await observationRecords({ ds, type, mapped: state.mapped, q: state.q, offset: state.offset, limit: PAGE });
    } catch (err) {
      clear(list).append(h('p', { class: 'notice', role: 'note', id: 'obsStoreDown' }, err.message));
      return;
    }
    clear(list).append(dataTable({
      label: 'Kayıtlar', rows: d.items, idOf: (r) => r.id, onOpen: (r, tr) => recordPanel(r.id, tr),
      empty: 'Bu süzgeçte kayıt yok (saklama süresi dolan kayıt silinir).',
      columns: [
        { key: 'key', label: 'Kaynak anahtarı', render: (r) => [h('span', { class: 'cell-primary mono' }, r.key), r.name ? h('span', { class: 'cell-sub' }, fmt(r.name)) : null] },
        { key: 'mapped', label: 'CI', render: (r) => (r.mapped ? (r.class_labels || r.classes).join(', ') || 'evet' : pill('Dönüşmedi', 'warn')) },
        { key: 'field_count', label: 'Alan', num: true, render: (r) => n(r.field_count) },
        { key: 'last_seen', label: 'Son görülme', render: (r) => formatDateTime(r.last_seen) },
      ],
    }));
    status.textContent = `${n(d.total)} kayıt${d.total ? ` · ${n(state.offset + 1)}–${n(state.offset + d.items.length)}` : ''}.`;
    append(clear(pager), d.total > PAGE ? [
      h('button', { class: 'btn secondary small', type: 'button', disabled: state.offset === 0,
        onclick: () => { state.offset = Math.max(0, state.offset - PAGE); load(); } }, '← Önceki'),
      h('button', { class: 'btn secondary small', type: 'button', disabled: state.offset + d.items.length >= d.total,
        onclick: () => { state.offset += PAGE; load(); } }, 'Sonraki →')] : []);
  }
  let timer = null;
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { state.q = search.value.trim(); state.offset = 0; load(); }, 300); });
  mapped.addEventListener('change', () => { state.mapped = mapped.value === '' ? null : mapped.value === 'true'; state.offset = 0; load(); });
  load();
}

export async function renderObservations(view, param) {
  let data;
  try {
    data = await observationsSummary();
  } catch (err) {
    setHeader({ title: 'Kaynak verisi', crumbs: [['Kaynak verisi']] });
    view.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    return {};
  }
  const body = h('div', { id: 'obsBody' });
  view.append(body);
  if (!data) {
    setHeader({ title: 'Kaynak verisi', crumbs: [['Kaynak verisi']] });
    body.append(h('p', { class: 'notice', role: 'note', id: 'obsDemo' }, h('strong', {}, 'Demo modu. '),
      'Kaynak verisi gezgini canlı API ile çalışır: bağlayıcının her tam çalışması profil ve gözlem üretir.'));
    return {};
  }
  let filter = 'unused';

  async function show(p) {
    closeDetail({ silent: true });
    const { ds, type, tab } = parse(p);
    const src = data.sources.find((s) => s.data_source === ds);
    const banner = h('p', { class: 'muted small', id: 'obsBanner' }, data.note,
      data.store.available ? '' : ` ${data.store.note}`, ' Her erişim denetim izine yazılır.');
    if (!src) {
      setHeader({ title: 'Kaynak verisi', sub: 'Kaynakların gönderdiği her şey: Evren neyi alıyor, neyi almıyor.', crumbs: [['Kaynak verisi']] });
      append(clear(body), [banner, sourcesTable(data),
        h('p', { class: 'muted small' }, `Kayıt değerleri ${data.policy.retention_days} gün saklanır. Güvenlik duruşu ve kurum dizini `
          + 'kaynaklarının yalnız profili görünür (kısıtlı ve kişisel veri). Ayar: Yönetim → Politikalar → Kaynak gözlemi.')]);
      return;
    }
    if (type === null || !src.types.some((t) => t.type === type)) {
      setHeader({ title: src.label, sub: `Son tam çalışma ${formatDateTime(src.run.started_at)}`,
        crumbs: [['Kaynak verisi', route()], [src.label]] });
      append(clear(body), [banner, typesTable(src)]);
      return;
    }
    setHeader({ title: `${src.label} · ${typeLabel(type)}`, sub: 'Alanlar ve kayıtlar', crumbs: [['Kaynak verisi', route()],
      [src.label, route(ds)], [typeLabel(type)]] });
    const inner = h('div', { id: 'obsTab' });
    const items = [{ id: 'alanlar', label: 'Alanlar' }, ...(src.values && data.store.available ? [{ id: 'kayitlar', label: 'Kayıtlar' }] : [])];
    const current = items.some((i) => i.id === tab) ? tab : 'alanlar';
    append(clear(body), [banner, tabs(items, current, (id) => { location.hash = route(ds, type, id === 'kayitlar' ? 'kayitlar' : ''); }, 'Görünüm'), inner]);
    if (current === 'kayitlar') {
      recordsView(inner, ds, type);
      return;
    }
    inner.append(h('p', { class: 'muted small' }, 'Yükleniyor…'));
    try {
      const fd = await observationFields(ds, type);
      const paint = () => fieldsView(inner, fd, filter, (f) => { filter = f; paint(); document.querySelector(`#obsFilter [data-id="${f}"]`)?.focus(); });
      paint();
    } catch (err) {
      clear(inner).append(h('p', { class: 'notice bad', role: 'alert' }, err.message));
    }
  }

  await show(param);
  return { update: (p) => show(p) };
}
