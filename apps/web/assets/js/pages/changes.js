// Değişiklikler (Z1.1, F3-06, ADR-0065): risk düzeyi ve gerekçesi, çakışan değişiklik, planlanan ↔ gözlenen.
// Risk tek sayı değil: düzey (Düşük, Orta, Yüksek) ve nedenleri. Evren ServiceNow'daki kaydı değiştirmez; bu sayfa okur.
// Liste yalnız CI'larından birini görebildiğiniz değişiklikleri gösterir; görülemeyen CI ve hizmetin adı yazılmaz.
import { h, append, clear, dataTable, formatDateTime, metric, pill, section } from '../lib/dom.js';
import { closeDetail, openDetail, setHeader } from '../lib/shell.js';
import { backend, changeDetail, changesView } from '../lib/data.js';

const RISK_TONE = { high: 'bad', medium: 'warn', low: 'good' };
const VERIFY_TONE = { as_planned: 'good', unplanned: 'bad', not_observed: 'neutral', in_progress: 'info',
  not_started: 'neutral', no_window: 'warn' };
const EFFECT = { base: 'Temel', up: 'Yükseltir', down: 'Düşürür', floor: 'En az', info: 'Bilgi' };
const EFFECT_TONE = { base: 'info', up: 'bad', down: 'good', floor: 'warn', info: 'neutral' };
const VIEWS = [['upcoming', 'Yaklaşan ve süren'], ['recent', 'Son 30 günde kapanan']];

const riskPill = (r) => pill(`Risk ${r.level_tr.toLocaleLowerCase('tr')}`, RISK_TONE[r.level] || 'neutral');
// Onay karşılaştırması (Z1.3, ADR-0067): Evren'in onay kuralı ↔ ServiceNow'daki onay
const APPROVAL_TONE = { missing: 'bad', waiting: 'info', rejected: 'warn', approved: 'good', not_required: 'neutral',
  preapproved: 'neutral' };

function approvalSection(a) {
  if (!a) return null;
  return section('Onay',
    h('div', { class: 'pills' }, pill(a.status_tr, APPROVAL_TONE[a.status] || 'neutral'),
      a.sn_approval_tr ? pill(`ServiceNow: ${a.sn_approval_tr}`, 'neutral') : null),
    h('p', { class: `notice ${a.status === 'missing' ? 'bad' : ''}`.trim(), id: 'changeApproval' }, a.text),
    h('p', { class: 'muted small' }, 'Onay kuralı risk düzeyine göre ', h('a', { href: '#/politikalar/change_risk' }, 'Politikalar'),
      ' sayfasındadır. Evren onay vermez; ServiceNow\'daki onayla karşılaştırır.'));
}

function factorList(factors) {
  return h('ul', { class: 'mini', id: 'changeFactors', 'aria-label': 'Riskin gerekçeleri' }, factors.map((f) => h('li', {},
    h('div', { class: 'pills' }, pill(EFFECT[f.effect] || f.effect, EFFECT_TONE[f.effect] || 'neutral')), h('span', {}, f.text))));
}

function serviceList(d) {
  if (!d.services.length && !d.services_hidden) return h('p', { class: 'muted' }, 'Etkilenen hizmet bulunamadı (CI\'lar hizmete bağlı değil).');
  return h('div', {},
    d.services.length ? h('ul', { class: 'mini', id: 'changeServices', 'aria-label': 'Etkilenen hizmetler' }, d.services.slice(0, 15).map((s) => h('li', {},
      h('div', { class: 'pills' }, s.production ? pill('Üretim', 'good') : null, s.depth > 1 ? pill(`${s.depth}. düzey`, 'neutral') : null),
      h('a', { href: `#/ci/${s.sys_id}` }, s.name),
      h('div', { class: 'cell-sub' }, `${s.class_label} · iş kritikliği ${s.criticality || 'girilmemiş'}`)))) : null,
    d.services_hidden ? h('p', { class: 'muted small' }, `${d.services_hidden} hizmet görme yetkiniz dışında; risk onları da hesaba katar.`) : null);
}

function verificationBlock(d) {
  const v = d.verification;
  if (!v) return null;
  const names = (label, list, extra = 0) => (list.length || extra ? h('p', { class: 'small' }, h('strong', {}, `${label}: `),
    [...list, ...(extra ? [`görme yetkiniz dışında ${extra} CI`] : [])].join(', ')) : null);
  return section('Planlanan ↔ gözlenen',
    h('div', { class: 'pills' }, pill(v.status_tr, VERIFY_TONE[v.status] || 'neutral')),
    h('p', { class: `notice ${v.status === 'unplanned' ? 'warn' : ''}`.trim(), id: 'changeVerification' }, v.text),
    v.window ? h('p', { class: 'muted small' }, `Karşılaştırılan pencere: ${v.window.text} (toleransla).`) : null,
    names('Planlı ve değişti', v.planned_observed), names('Planlı, izlenen öznitelik değişmedi', v.planned_silent),
    names('Planda yok, pencerede yetkisiz değişti', v.unplanned, v.unplanned_hidden),
    d.observations?.length ? h('ul', { class: 'mini', id: 'changeObservations', 'aria-label': 'Penceredeki gözlemler' }, d.observations.map((o) => h('li', {},
      h('div', { class: 'pills' }, pill(o.verdict_label, o.verdict === 'unauthorized' ? 'bad' : o.verdict === 'authorized' ? 'good' : 'neutral'),
        o.planned ? null : pill('Planda yok', 'warn')),
      h('span', {}, h('a', { href: `#/ci/${o.ci.sys_id}` }, o.ci.name), ` · ${o.label} değişti`),
      h('div', { class: 'cell-sub' }, formatDateTime(o.observed_at))))) : null);
}

export async function renderChanges(view, param) {
  setHeader({ title: 'Değişiklikler', sub: 'Risk, çakışma ve planlanan ↔ gözlenen.', crumbs: [['Değişiklikler']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Değişiklik riski ServiceNow değişiklik kayıtlarından hesaplanır; yalnız canlı API\'de görünür.'));
    return {};
  }
  const state = { view: 'upcoming', q: '' };
  let d = null;
  let selected = null;
  let table = null;
  const intro = h('p', { class: 'muted' }, 'Risk tek bir sayı değil: düzey ve nedenleri. Temel düzey, değişikliğin CI\'larının '
    + 'taşıdığı en kritik hizmetten gelir; acil tür, aynı CI\'da ya da aynı hizmette örtüşen başka değişiklik ve yakın geçmişteki '
    + 'yetkisiz değişiklikler yükseltir; dondurma dönemi ve bayat CI verisi en az düzeyi belirler. ServiceNow\'daki kayıt değişmez.');
  const switcher = h('div', { class: 'link-actions', role: 'group', 'aria-label': 'Değişiklik görünümü' },
    VIEWS.map(([value, label]) => h('button', { class: 'btn secondary small', type: 'button', 'aria-pressed': value === state.view ? 'true' : 'false',
      dataset: { view: value }, onclick: (ev) => {
        switcher.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', b === ev.currentTarget ? 'true' : 'false'));
        state.view = value;
        load();
      } }, label)));
  const search = h('input', { type: 'search', class: 'searchbar', id: 'changeSearch', placeholder: 'Numara veya açıklama',
    'aria-label': 'Değişikliklerde ara' });
  const cards = h('div', { class: 'cards five', id: 'changeCards' });
  const status = h('p', { class: 'muted small', id: 'changeStatus', 'aria-live': 'polite' });
  const listBox = h('div', { id: 'changeList' });
  const freezeBox = h('p', { class: 'muted small', id: 'changeFreeze' });
  const planLink = h('a', { class: 'btn secondary small', id: 'changePlanLink', href: '#/degisiklik-plani' }, 'Plan taslağı oluştur');
  append(view, [intro, h('div', { class: 'toolbar' }, switcher, search, planLink), cards, status, listBox, freezeBox]);

  async function open(number, opener) {
    selected = number;
    const hash = `#/degisiklikler/${encodeURIComponent(number)}`;
    if (location.hash !== hash) history.replaceState(null, '', hash);
    let x;
    try {
      x = await changeDetail(number);
    } catch (err) {
      openDetail({ kicker: 'Değişiklik', title: number, opener, body: [h('div', { class: 'notice bad', role: 'alert' }, err.message)] });
      return;
    }
    if (selected !== number) return;
    openDetail({
      kicker: `Değişiklik · ${x.type_label} · ${x.state_label}`, title: `${x.number} ${x.short_description || ''}`.trim(), opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/degisiklikler'); table?.refreshSelection(); },
      body: [
        h('div', { class: 'pills' }, riskPill(x.risk), pill(`Onay: ${x.approval_label}`, x.approval === 'approved' ? 'good' : 'neutral')),
        h('p', { class: `notice ${x.risk.level === 'high' ? 'warn' : ''}`.trim(), id: 'changeRiskText' }, x.risk.text),
        section('Riskin gerekçeleri', factorList(x.risk.factors)),
        approvalSection(x.approval),
        section('Pencere', h('p', {}, x.window ? x.window.text : 'Planlı pencere yok.')),
        section('Etkilenen hizmetler', serviceList(x)),
        x.collisions.length ? section('Çakışan değişiklikler', h('ul', { class: 'mini', id: 'changeCollisions' }, x.collisions.map((c) => h('li', {},
          h('div', { class: 'pills' }, pill(c.reason_tr, c.reason === 'ci' ? 'bad' : 'warn')),
          c.visible ? h('a', { href: `#/degisiklikler/${encodeURIComponent(c.number)}` }, c.number) : h('span', { class: 'muted' }, c.number),
          c.window ? h('div', { class: 'cell-sub' }, c.window.text) : null)))) : null,
        section('CI\'lar', x.cis.length ? h('ul', { class: 'mini', id: 'changeCis' }, x.cis.map((c) => h('li', {},
          h('div', { class: 'pills' }, c.stale ? pill('Bayat veri', 'warn') : null,
            c.unauthorized_recent ? pill(`${c.unauthorized_recent} yetkisiz değişiklik`, 'bad') : null,
            c.services ? null : pill('Hizmet bağı yok', 'neutral')),
          h('a', { href: `#/ci/${c.sys_id}` }, c.name), h('div', { class: 'cell-sub' }, c.class_label)))) : h('p', { class: 'muted' }, 'Bağlı CI yok.'),
          x.cis_hidden ? h('p', { class: 'muted small' }, `${x.cis_hidden} CI görme yetkiniz dışında.`) : null),
        verificationBlock(x),
      ],
    });
    table?.refreshSelection();
  }

  function paint() {
    const c = d.counts;
    clear(cards);
    if (d.view === 'upcoming') {
      cards.append(
        metric({ label: 'Yüksek risk', value: c.high, tone: c.high ? 'bad' : 'good', foot: 'Değişiklik kurulunun önceliği' }),
        metric({ label: 'Orta risk', value: c.medium, tone: c.medium ? 'warn' : 'good' }),
        metric({ label: 'Onay eksik', value: c.approval_missing || 0, tone: c.approval_missing ? 'bad' : 'good',
          foot: 'Onay gerekirken onaysız planlanmış' }),
        metric({ label: 'Çakışan', value: c.collisions, tone: c.collisions ? 'warn' : 'good', foot: 'Aynı CI veya hizmet, örtüşen pencere' }),
        metric({ label: 'Dondurma döneminde', value: c.freeze, tone: c.freeze ? 'bad' : 'good' }));
    } else {
      cards.append(
        metric({ label: 'Plana uygun', value: c.as_planned || 0, tone: 'good' }),
        metric({ label: 'Planda olmayan değişiklik', value: c.unplanned || 0, tone: c.unplanned ? 'bad' : 'good', foot: 'Bağlı CI\'da pencere içinde yetkisiz' }),
        metric({ label: 'Değişiklik gözlenmedi', value: c.not_observed || 0, foot: 'İzlenen öznitelikler değişmedi' }),
        metric({ label: 'Yüksek risk', value: c.high, tone: c.high ? 'warn' : 'good', foot: 'Planlanırken' }),
        metric({ label: 'Pencere yok', value: c.no_window || 0, tone: c.no_window ? 'warn' : 'good' }));
    }
    const columns = [
      { key: 'number', label: 'Değişiklik', render: (r) => h('span', {}, h('span', { class: 'cell-primary' }, r.number), h('div', { class: 'cell-sub' }, r.short_description || '—')) },
      { key: 'window', label: 'Pencere', sortValue: (r) => r.window?.start || '', render: (r) => (r.window ? r.window.text : h('span', { class: 'muted' }, 'yok')) },
      { key: 'risk', label: 'Risk', sortValue: (r) => String(['high', 'medium', 'low'].indexOf(r.risk.level)),
        render: (r) => h('div', { class: 'pills' }, riskPill(r.risk),
          r.approval?.status === 'missing' ? pill('Onay eksik', 'bad') : null) },
      d.view === 'upcoming'
        ? { key: 'collisions', label: 'Çakışma', sortValue: (r) => String(9 - r.collisions), render: (r) => (r.collisions ? pill(`${r.collisions} değişiklik`, 'warn') : '—') }
        : { key: 'verification', label: 'Planlanan ↔ gözlenen', sortValue: (r) => r.verification?.status || '', render: (r) => (r.verification ? pill(r.verification.status_tr, VERIFY_TONE[r.verification.status] || 'neutral') : '—') },
      { key: 'state', label: 'Durum', render: (r) => `${r.state_label} · ${r.type_label}` },
    ];
    table = dataTable({ label: 'Değişiklikler', rows: d.items, idOf: (r) => r.number, selectedId: () => selected,
      onOpen: (r, tr) => open(r.number, tr), empty: d.view === 'upcoming' ? 'Yaklaşan değişiklik yok.' : 'Son 30 günde kapanan değişiklik yok.', columns });
    clear(listBox).append(table);
    status.textContent = `${d.items.length} değişiklik${d.truncated ? ' (ilk 200; aramayla daraltın)' : ''}.`;
    clear(freezeBox).append(d.policy.freeze.length
      ? `Dondurma takvimi: ${d.policy.freeze.map((f) => `${f.name} (${f.text}, en az ${f.level_tr.toLocaleLowerCase('tr')})`).join('; ')}. `
      : 'Dondurma takvimi tanımlı değil. ',
    h('a', { href: '#/politikalar/change_risk', id: 'changePolicyLink' }, 'Takvimi ve onay kurallarını düzenle'));
  }

  async function load() {
    status.textContent = 'Yükleniyor…';
    d = await changesView({ view: state.view, q: state.q });
    paint();
  }
  let timer = null;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.q = search.value.trim(); load(); }, 300);
  });
  await load();
  if (param) open(decodeURIComponent(param), null);
  return {
    update(p) {
      if (!p) { if (selected) closeDetail(); return; }
      const num = decodeURIComponent(p);
      if (num !== selected) open(num, null);
    },
  };
}
