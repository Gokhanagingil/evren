// Süreç kayıtları (E1.1, F4-02, ADR-0077): ServiceNow task deseninde olay, problem, değişiklik ve talep kayıtları.
// Türe göre sekme, açık/hepsi, arama; satır açılınca alanlar formun bölümleriyle (seçim ve başvurular adıyla), etkilenen
// CI'lar, günlük (iş notları ve yorumlar, yalnız eklenir). Süreç uygulaması (E1.2, ADR-0078): yeni kayıt ve düzenleme
// formu metadata'dan, durum düğmeleri izinli geçişlerden (onaylı geçiş E1.3'te, kapalı kayıt yalnız yeniden açılır).
// İş süresi hedefleri (E1.4, ADR-0080): panelde süre başına çubuk (<progress>), geçen/kalan iş süresi ve hedef anı;
// listede aşılan ve dolmak üzere olan kayıt süzgeci ve işareti. Değişiklik geçmişi (E1.5, ADR-0082): kim, ne zaman,
// hangi alan, önce → sonra (seçim ve başvurular adıyla); onaydan sonra onaylananın içeriği değiştiyse uyarı.
// Yetki: Süreç uzmanı okur ve yazar; Denetçi okur. Görülemeyen CI'ın adı yazılmaz.
import { h, append, clear, dataTable, formatDateTime, kv, metric, pill, section, tabs } from '../lib/dom.js';
import { closeDetail, openDetail, setHeader, toast } from '../lib/shell.js';
import { addRecordJournal, backend, recordDetail, recordHistory, recordList } from '../lib/data.js';
import { decideRecordApproval, moveRecord, openCreateRecord, openEditRecord } from './record-form.js';

const PRIO_TONE = { 1: 'bad', 2: 'bad', 3: 'warn', 4: 'neutral', 5: 'neutral' };
const APPR_TONE = { requested: 'warn', approved: 'ok', rejected: 'bad', not_required: 'neutral', cancelled: 'neutral' };
const SLA_MARK = { breached: ['Aşıldı', 'bad'], warning: ['Dolmak üzere', 'warn'] };
const STAGE_TONE = { in_progress: 'info', paused: 'neutral', completed: 'good', cancelled: 'neutral' };

/** Kayıt panelindeki iş süreleri: işleyenler önce; çubuk yüzdeyi, metin geçen/kalan iş süresini ve hedef anını söyler. */
function slaSection(slas) {
  if (!slas.length) return null;
  const item = (s) => {
    const mark = s.stage === 'cancelled' ? null : SLA_MARK[s.state];
    const running = s.stage === 'in_progress' || s.stage === 'paused';
    let text;
    if (s.stage === 'completed') text = `${s.elapsed} sürdü · hedef ${s.duration} · ${s.has_breached ? 'hedef aşıldı' : 'hedef tuttu'}`;
    else if (s.stage === 'cancelled') text = `${s.elapsed} işledi · iptal edildi (durum ya da öncelik değişti)`;
    else if (s.left_seconds < 0) text = `${s.elapsed} geçti · hedef ${s.duration} · ${s.left} aşım`;
    else text = `${s.elapsed} geçti · ${s.left} kaldı · hedef ${s.duration}`;
    return h('li', { dataset: { sla: s.sla, state: s.state } },
      h('div', { class: 'pills' }, h('strong', {}, s.label), pill(s.kind_label, 'neutral'),
        pill(s.stage_label, STAGE_TONE[s.stage] || 'neutral'), mark ? pill(mark[0], mark[1]) : null),
      h('progress', { class: `sla-bar ${mark ? mark[1] : ''}`.trim(), max: '100', value: String(Math.min(s.pct, 100)),
        'aria-label': `${s.label}: yüzde ${s.pct}` }),
      h('div', { class: 'cell-sub' }, text),
      running ? h('div', { class: 'cell-sub' }, s.stage === 'paused' ? `Saat durdu · ${s.schedule}`
        : `Hedef: ${formatDateTime(s.planned_end_time)} · ${s.schedule}`) : null);
  };
  return section('İş süreleri', h('ul', { class: 'mini slas', id: 'recordSlas' }, slas.map(item)));
}

const INTEGRITY = { uyuşmuyor: ['Metin değişmiş', 'bad'], bulunamadı: ['Not bulunamadı', 'bad'] };
const SHOWN = 15;

/** Geçmişte bir değer: tarih yerel biçimde; boş değer "—". */
function shown(line, which) {
  const v = line[`${which}_display`];
  if (v == null || v === '') return h('span', { class: 'muted' }, '—');
  return line.type === 'datetime' ? formatDateTime(v) : v;
}

/** Bir satır: "Alan: önce → sonra". Çok satırlı metin (açıklama, plan) açılır bölümde önce ve sonra. */
function historyLine(line) {
  const label = h('strong', {}, `${line.label}: `);
  if (line.kind === 'journal') {
    const bad = INTEGRITY[line.integrity];
    return h('li', { dataset: { kind: line.kind } }, label, 'eklendi', bad ? h('span', {}, ' ', pill(bad[0], bad[1])) : null);
  }
  if (line.type === 'multiline') {
    return h('li', { dataset: { kind: line.kind, field: line.field } }, h('details', {},
      h('summary', {}, label, line.old == null ? 'yazıldı' : line.new == null ? 'silindi' : 'değişti'),
      line.old != null ? h('div', { class: 'text-block' }, h('div', { class: 'cell-sub' }, 'Önce'), h('p', { class: 'pre' }, line.old_display)) : null,
      line.new != null ? h('div', { class: 'text-block' }, h('div', { class: 'cell-sub' }, 'Sonra'), h('p', { class: 'pre' }, line.new_display)) : null));
  }
  const old = line.old == null ? null : h('span', { class: 'hist-old' }, shown(line, 'old'));
  return h('li', { dataset: { kind: line.kind, field: line.field } }, label,
    old, old ? ' → ' : null, h('span', { class: 'hist-new' }, shown(line, 'new')));
}

function historyChange(c) {
  return h('li', {}, h('div', { class: 'hist-head' }, h('strong', {}, c.title),
    h('span', { class: 'cell-sub' }, ` ${c.user} · ${formatDateTime(c.at)}`)),
  h('ul', { class: 'hist-lines' }, c.lines.map(historyLine)));
}

/** Değişiklik geçmişi bölümü: panel açılınca ayrıca yüklenir; son değişiklikler önce, eskileri açılır bölümde. */
function historySection(number) {
  const box = h('div', { id: 'recordHistory', 'aria-busy': 'true' }, h('p', { class: 'muted small' }, 'Geçmiş yükleniyor…'));
  recordHistory(number).then((hist) => {
    box.removeAttribute('aria-busy');
    if (!hist.changes.length) { clear(box).append(h('p', { class: 'muted' }, 'Geçmiş yok.')); return; }
    const first = hist.changes.slice(0, SHOWN);
    const rest = hist.changes.slice(SHOWN);
    clear(box).append(
      h('ol', { class: 'mini history', 'aria-label': 'Değişiklikler, yeniden eskiye' }, first.map(historyChange)),
      rest.length ? h('details', {}, h('summary', {}, `Daha eski ${rest.length} değişiklik`),
        h('ol', { class: 'mini history' }, rest.map(historyChange))) : null,
      h('p', { class: 'muted small' }, 'Geçmişi sistem yazar; değiştirilemez ve silinemez, saatlik mühürlenir (Denetim izi → Süreç kayıtları).'));
  }).catch((err) => {
    box.removeAttribute('aria-busy');
    clear(box).append(h('p', { class: 'muted' }, `Geçmiş yüklenemedi: ${err.message}`));
  });
  return section('Değişiklik geçmişi', box);
}

export async function renderRecords(view, param) {
  setHeader({ title: 'Süreç kayıtları', sub: 'Olay, problem, değişiklik ve talep kayıtları (ServiceNow task deseni).', crumbs: [['Süreç kayıtları']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Süreç kayıtları canlı API ile çalışır.'));
    return {};
  }
  const state = { cls: '', view: 'active', q: '', sla: '' };
  let d = null;
  let selected = null;
  let table = null;
  const cards = h('div', { class: 'cards', id: 'recordCards' });
  const tabBox = h('div');
  const scope = h('div', { class: 'link-actions', role: 'group', 'aria-label': 'Açık ya da hepsi' },
    [['active', 'Açık'], ['all', 'Hepsi']].map(([v, l]) => h('button', { class: 'btn secondary small', type: 'button', dataset: { view: v },
      'aria-pressed': v === state.view ? 'true' : 'false', onclick: (ev) => {
        scope.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', b === ev.currentTarget ? 'true' : 'false'));
        state.view = v;
        load();
      } }, l)));
  const slaFilter = h('div', { class: 'link-actions', role: 'group', 'aria-label': 'İş süresi süzgeci', id: 'recordSlaFilter' },
    [['', 'Her süre'], ['breached', 'Aşılan'], ['warning', 'Dolmak üzere']].map(([v, l]) => h('button', { class: 'btn secondary small', type: 'button',
      dataset: { sla: v }, 'aria-pressed': v === state.sla ? 'true' : 'false', onclick: (ev) => {
        slaFilter.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', b === ev.currentTarget ? 'true' : 'false'));
        state.sla = v;
        load();
      } }, l)));
  const search = h('input', { type: 'search', class: 'searchbar', id: 'recordSearch', placeholder: 'Numara veya kısa açıklama',
    'aria-label': 'Süreç kayıtlarında ara' });
  const status = h('p', { class: 'muted small', id: 'recordStatus', 'aria-live': 'polite' });
  const listBox = h('div', { id: 'recordList' });
  const newBtn = h('button', { class: 'btn', type: 'button', id: 'recordNew', hidden: true,
    onclick: () => openCreateRecord({ classes: d.classes.map((c) => ({ name: c.name, label: c.label })), cls: state.cls || 'incident',
      onDone: async (number) => { await load(); await open(number, null); } }) }, 'Yeni kayıt');
  append(view, [h('p', { class: 'muted' }, 'Kayıtlar ServiceNow\'un task deseniyle tutulur: aynı tablo ve alan adları, sınıfa göre durumlar, '
    + 'önekli numara (INC, CHG, PRB, REQ, RITM, SCTASK). Öncelik etki ve aciliyetten hesaplanır. Kayıt silinmez; kapanır. '
    + 'İş notları ve yorumlar yalnız eklenir.'),
  cards, tabBox, h('div', { class: 'toolbar' }, scope, slaFilter, search, newBtn), status, listBox]);

  function journalForm(x) {
    if (!x.can_write) return null;
    const kind = h('select', { id: 'recordNoteKind', 'aria-label': 'Not türü' },
      h('option', { value: 'work_notes' }, 'İş notu (yalnız ekip)'), h('option', { value: 'comments' }, 'Yorum'));
    const text = h('textarea', { id: 'recordNote', rows: 3, maxlength: '4000', 'aria-label': 'Not' });
    const send = h('button', { class: 'btn small', type: 'button', id: 'recordNoteSend', onclick: async () => {
      if (!text.value.trim()) { text.setAttribute('aria-invalid', 'true'); text.focus(); toast('Not boş olamaz.'); return; }
      send.disabled = true;
      try {
        await addRecordJournal(x.number, kind.value, text.value.trim());
        toast('Not eklendi.');
        await open(x.number, null);
        document.getElementById('recordJournal')?.focus?.();
      } catch (err) {
        toast(`Not eklenemedi: ${err.message}`);
        send.disabled = false;
      }
    } }, 'Ekle');
    text.addEventListener('input', () => text.removeAttribute('aria-invalid'));
    return h('div', { class: 'journal-form' }, h('div', { class: 'toolbar' }, kind, send), text);
  }

  async function open(number, opener) {
    let x;
    try {
      x = await recordDetail(number);
    } catch (err) {
      toast(`Kayıt açılamadı: ${err.message}`);
      return;
    }
    selected = number;
    const hash = `#/kayitlar/${encodeURIComponent(number)}`;
    if (location.hash !== hash) history.replaceState(null, '', hash);
    const refresh = async (out) => {
      if (out) await load();
      await open(number, null);
    };
    const show = (f) => {
      if (f.display == null || f.display === '') return null;
      if (f.link && f.reference && ['cmdb_ci', 'cmdb_ci_service'].includes(f.reference)) return h('a', { href: `#/ci/${f.link}` }, f.display);
      if (f.link && f.reference && !['sys_user', 'sys_user_group'].includes(f.reference)) return h('a', { href: `#/kayitlar/${encodeURIComponent(f.display)}` }, f.display);
      if (f.value && /^\d{4}-\d{2}-\d{2}T/.test(String(f.value))) return formatDateTime(f.value);
      return f.multiline ? h('span', { class: 'pre' }, f.display) : f.display;
    };
    const byName = new Map(x.fields.map((f) => [f.name, f]));
    const placed = new Set(x.form.flatMap((s) => s.fields));
    const formSections = x.form.map((sec) => {
      const fs = sec.fields.map((n) => byName.get(n)).filter((f) => f && f.display != null && f.display !== '');
      if (!fs.length) return null;
      const short = fs.filter((f) => !f.multiline);
      const long = fs.filter((f) => f.multiline);
      return section(sec.title, short.length ? kv(short.map((f) => [f.label, show(f)])) : null,
        ...long.map((f) => h('div', { class: 'text-block' }, h('div', { class: 'cell-sub' }, f.label), h('p', { class: 'pre' }, f.display))));
    });
    // Formda olmayan dolu alanlar (açan, açılış…); etkinlik rozetlerde görünür
    const rest = x.fields.filter((f) => !placed.has(f.name) && !['number', 'active'].includes(f.name) && f.display != null && f.display !== '');
    const actions = x.can_write && (x.editable || x.moves.length) ? h('div', { class: 'link-actions record-actions', role: 'group',
      'aria-label': 'Kayıt işlemleri' },
      x.editable ? h('button', { class: 'btn secondary small', type: 'button', id: 'recordEdit',
        onclick: () => openEditRecord(x, refresh) }, 'Düzenle') : null,
      x.moves.map((m) => h('button', { class: `btn ${m.reopen ? 'ghost' : 'secondary'} small`, type: 'button',
        dataset: { state: String(m.state) }, disabled: m.approval,
        title: m.approval ? 'Onaylar tamamlanınca kayıt bu duruma kendiliğinden geçer.' : null,
        onclick: () => moveRecord(x, m, refresh) }, m.reopen ? 'Yeniden aç' : `→ ${m.label}`)),
      x.moves.some((m) => m.approval) ? h('span', { class: 'muted small' }, 'Kilitli geçiş onaylar tamamlanınca kendiliğinden yapılır.') : null) : null;
    // Onaylar (E1.3): son tur önce; eski turlar kapalı bölümde
    const latest = x.approvals.filter((a) => a.current);
    const older = x.approvals.filter((a) => !a.current);
    const apprItem = (a) => h('li', { dataset: { line: a.sys_id } },
      h('div', { class: 'pills' }, h('strong', {}, a.group), pill(a.state_tr, APPR_TONE[a.state] || 'neutral'),
        a.level_tr ? pill(`Risk: ${a.level_tr}`, 'neutral') : null),
      a.approver ? h('div', { class: 'cell-sub' }, `${a.approver} · ${formatDateTime(a.acted_at)}`) : null,
      a.comments ? h('p', { class: 'pre' }, a.comments) : null,
      a.can_decide ? h('div', { class: 'link-actions' },
        h('button', { class: 'btn small', type: 'button', dataset: { decide: 'approve' }, onclick: () => decideRecordApproval(x, a, 'approve', refresh) }, 'Onayla'),
        h('button', { class: 'btn secondary small', type: 'button', dataset: { decide: 'reject' }, onclick: () => decideRecordApproval(x, a, 'reject', refresh) }, 'Reddet'))
        : (a.block && a.state === 'requested' ? h('div', { class: 'cell-sub' }, `Karar veremezsiniz: ${a.block}.`) : null));
    const changed = x.after_approval || [];
    const approvals = x.approvals.length ? section('Onaylar',
      changed.length ? h('div', { class: 'notice warn', role: 'note', id: 'recordAfterApproval' },
        h('strong', {}, 'Onaydan sonra değişti: '), changed.map((c) => c.label).join(', '), '. ',
        'Onaylayanlar bu hâli görmedi; ayrıntı Değişiklik geçmişinde.') : null,
      latest[0]?.reason ? h('p', { class: 'muted small' }, latest[0].reason) : null,
      h('ul', { class: 'mini approvals', id: 'recordApprovals' }, latest.map(apprItem)),
      older.length ? h('details', {}, h('summary', {}, `Önceki turlar (${older.length})`), h('ul', { class: 'mini approvals' }, older.map(apprItem))) : null) : null;
    openDetail({
      kicker: `${x.class_label} · ${x.state_label || x.state}`, title: `${x.number} ${x.short_description}`, opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/kayitlar'); table?.refreshSelection(); },
      body: [
        h('div', { class: 'pills' }, pill(x.state_label || String(x.state), x.active ? 'info' : 'neutral'),
          x.priority_label ? pill(`Öncelik: ${x.priority_label}`, PRIO_TONE[x.priority] || 'neutral') : null,
          x.active ? null : pill('Kapalı', 'neutral')),
        actions,
        slaSection(x.slas || []),
        approvals,
        ...formSections,
        rest.length ? section('Kayıt bilgisi', kv(rest.map((f) => [f.label, show(f)]))) : null,
        section('Etkilenen CI\'lar', x.affected_cis.length
          ? h('ul', { class: 'mini', id: 'recordCis' }, x.affected_cis.map((c) => h('li', {}, h('a', { href: `#/ci/${c.sys_id}` }, c.name),
            h('span', { class: 'cell-sub' }, ` ${c.class_label}`))))
          : h('p', { class: 'muted' }, 'Bağlı CI yok.'),
        x.affected_hidden ? h('p', { class: 'muted small' }, `${x.affected_hidden} CI görme yetkiniz dışında.`) : null),
        x.children.length ? section('Alt kayıtlar', h('ul', { class: 'mini' }, x.children.map((c) => h('li', {},
          h('a', { href: `#/kayitlar/${encodeURIComponent(c.number)}` }, c.number), ` ${c.short_description}`,
          h('span', { class: 'cell-sub' }, ` ${c.class_label} · ${c.state_label || ''}`))))) : null,
        section('Günlük', journalForm(x),
          x.journal.length ? h('ol', { class: 'mini journal', id: 'recordJournal', tabindex: '-1', 'aria-label': 'İş notları ve yorumlar, yeniden eskiye' },
            x.journal.map((j) => h('li', {}, h('div', { class: 'pills' }, pill(j.label, j.element === 'work_notes' ? 'info' : 'neutral')),
              h('p', { class: 'pre' }, j.value), h('div', { class: 'cell-sub' }, `${j.by} · ${formatDateTime(j.at)}`))))
            : h('p', { class: 'muted', id: 'recordJournal', tabindex: '-1' }, 'Henüz not yok.')),
        historySection(number),
      ],
    });
    table?.refreshSelection();
  }

  function paint() {
    const total = d.classes.reduce((n, c) => n + c.open, 0);
    clear(cards).append(
      metric({ label: 'Açık kayıt', value: total, foot: 'Bütün türler' }),
      ...d.classes.filter((c) => ['incident', 'change_request', 'problem', 'sc_req_item'].includes(c.name))
        .map((c) => metric({ label: c.label, value: c.open, foot: 'Açık' })));
    clear(tabBox).append(tabs([{ id: '', label: 'Hepsi' }, ...d.classes.map((c) => ({ id: c.name, label: c.label, count: c.open || undefined }))],
      state.cls, (id) => { state.cls = id; load(); }, 'Kayıt türleri'));
    table = dataTable({
      label: 'Süreç kayıtları', rows: d.items, idOf: (r) => r.number, selectedId: () => selected, onOpen: (r, tr) => open(r.number, tr),
      empty: state.sla ? 'Bu süzgece uyan kayıt yok.' : state.view === 'active' ? 'Açık kayıt yok.' : 'Kayıt yok.',
      columns: [
        { key: 'number', label: 'Numara', render: (r) => h('span', {}, h('span', { class: 'cell-primary' }, r.number), h('div', { class: 'cell-sub' }, r.class_label)) },
        { key: 'short_description', label: 'Kısa açıklama', render: (r) => r.short_description },
        { key: 'priority', label: 'Öncelik', sortValue: (r) => String(r.priority || 9), render: (r) => (r.priority_label ? pill(r.priority_label, PRIO_TONE[r.priority] || 'neutral') : '—') },
        { key: 'state', label: 'Durum', render: (r) => r.state_label || r.state },
        { key: 'sla_mark', label: 'İş süresi', sortValue: (r) => ({ breached: '0', warning: '1' })[r.sla_mark] || '2',
          render: (r) => (r.sla_mark ? pill(...SLA_MARK[r.sla_mark]) : '—') },
        { key: 'assignment_group', label: 'Atama grubu', render: (r) => r.assignment_group || '—' },
        { key: 'cmdb_ci', label: 'CI', sortValue: (r) => r.cmdb_ci?.name || '', render: (r) => (r.cmdb_ci ? (r.cmdb_ci.sys_id ? h('a', { href: `#/ci/${r.cmdb_ci.sys_id}` }, r.cmdb_ci.name) : h('span', { class: 'muted' }, r.cmdb_ci.name)) : '—') },
        { key: 'opened_at', label: 'Açılış', render: (r) => formatDateTime(r.opened_at) },
      ],
    });
    clear(listBox).append(table);
    status.textContent = `${d.items.length} kayıt${state.sla ? ` (iş süresi: ${state.sla === 'breached' ? 'aşılan' : 'dolmak üzere'})` : ''}.`;
    newBtn.hidden = !d.can_write;
  }

  async function load() {
    status.textContent = 'Yükleniyor…';
    d = await recordList({ cls: state.cls, view: state.view, q: state.q, sla: state.sla });
    paint();
  }
  let timer = null;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.q = search.value.trim(); load(); }, 300);
  });
  await load();
  if (param) await open(decodeURIComponent(param), null);
  return {
    update(p) {
      if (!p) { if (selected) closeDetail(); return; }
      const n = decodeURIComponent(p);
      if (n !== selected) open(n, null);
    },
  };
}
