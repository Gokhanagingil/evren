// Kurum politikaları (Z1.3, Z1.3b, F3-10, ADR-0067). Genel bakış: panelden düzenlenebilen politikalar (kart); ayrıntı:
// değişiklik politikası (dondurma takvimi, onay kuralları, risk eşikleri) ve öteki politikalar (görev önceliği,
// maruziyet, güven, yedeklilik, sahiplik onayı, saklama, uyarılar). Öteki politikaların düzenleme penceresi sunucunun
// form tanımından üretilir (alan, sınır, seçenek). Değişiklik değişiklik setiyle yapılır: düzenle → "Etkiyi gör" (yazmaz)
// → "Taslak oluştur" → onaya gönder; başka bir politika yöneticisi onaylar ve yayınlar. Yayınlanan politika hemen
// yürürlüğe girer. Evren değişikliği onaylamaz: ServiceNow'daki onay bu kurallarla karşılaştırılır.
import { h, append, clear, kv, pill, section, toIstanbulInput } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { backend, policyList, policyPreview, policyView, refSearch } from '../lib/data.js';
import { openFlow } from './rule-edit.js';

const LEVELS = [['high', 'Yüksek'], ['medium', 'Orta'], ['low', 'Düşük']];
const LEVEL_TONE = { high: 'bad', medium: 'warn', low: 'neutral' };
const FREEZE_STATE = { active: ['Sürüyor', 'bad'], upcoming: ['Yaklaşan', 'info'], past: ['Geçti', 'neutral'] };
const SET_TONE = { draft: 'neutral', in_review: 'info', approved: 'warn' };

/** datetime-local (İstanbul) → saat dilimli ISO; politika dosyasında yerel saatle okunur. */
const istanbulIso = (v) => (v ? `${v.length === 16 ? `${v}:00` : v}+03:00` : null);
const change = (element, value) => ({ op: 'set_policy', table: 'change_risk', element, payload: { value } });

function levelSelect(id, value, label) {
  return h('select', { id, 'aria-label': label }, LEVELS.map(([v, t]) => h('option', { value: v, selected: v === value }, t)));
}

function numberField(id, value, min, max, label) {
  return h('input', { type: 'number', id, min: String(min), max: String(max), step: '1', inputmode: 'numeric',
    value: String(value), 'aria-label': label });
}

function labelled(text, control, hint) {
  return h('div', { class: 'field-block' }, h('label', { class: 'field', for: control.id }, text), control,
    hint ? h('p', { class: 'muted small' }, hint) : null);
}

/** Etki provasının sonucu: notlar, düzey geçişleri ve örnek değişiklikler (yalnız görülebilenler). */
function policyPreviewBox(res) {
  if (!res.ok) {
    return h('div', { class: 'notice bad', role: 'alert', id: 'rulePreviewErrors' },
      h('strong', {}, 'Bu değer politikaya uymuyor. '), h('ul', {}, res.errors.map((e) => h('li', {}, e))));
  }
  const d = res.dry_run;
  const diff = d.diff?.length ? h('table', { class: 'mini-table', id: 'policyPreviewDiff' },
    h('caption', { class: 'sr-only' }, 'Değişen değerler'),
    h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Değer'), h('th', { scope: 'col' }, 'Şimdi'),
      h('th', { scope: 'col' }, 'Yeni'))),
    h('tbody', {}, d.diff.map((x) => h('tr', {}, h('td', {}, x.label, h('span', { class: 'cell-sub' }, ` ${x.section}`)),
      h('td', {}, x.before), h('td', {}, h('strong', {}, x.after)))))) : null;
  return h('div', { class: d.high ? 'notice warn' : 'notice', id: 'rulePreviewResult', role: 'status' },
    diff,
    h('ul', { class: 'mini', id: 'policyPreviewNotes' }, d.notes.map((n) => h('li', {}, n))),
    d.samples.length ? h('p', { class: 'small' }, 'Örnek: ', d.samples.map((x, i) => [i ? ', ' : '',
      h('a', { href: `#/degisiklikler/${encodeURIComponent(x.number)}` }, x.number), ` (${x.from_tr} → ${x.to_tr})`])) : null,
    d.high ? h('p', { class: 'small' }, 'Etki yüksek: onaylayan kişi gerekçe yazmalı.') : null);
}

function flow(spec, opener, reload) {
  openFlow({ preview: policyPreview, render: policyPreviewBox, after: reload,
    done: 'Politika değişikliği taslak olarak kaydedildi.', ...spec }, {}, opener);
}

// ------------------------------------------------------------------------------------------------ dondurma takvimi
function editFreeze(doc, index, opener, reload) {
  const all = doc.raw.freeze || [];
  const cur = index === null ? null : all[index];
  const name = h('input', { type: 'text', id: 'freezeName', maxlength: '80', value: cur?.name || '',
    placeholder: 'ör. Yıl sonu dondurması', autocomplete: 'off' });
  const start = h('input', { type: 'datetime-local', id: 'freezeStart', value: cur ? toIstanbulInput(cur.start, { seconds: false }) : '' });
  const end = h('input', { type: 'datetime-local', id: 'freezeEnd', value: cur ? toIstanbulInput(cur.end, { seconds: false }) : '' });
  const level = levelSelect('freezeLevel', cur?.level || 'high', 'En az risk düzeyi');
  flow({
    title: cur ? 'Dondurma dönemini düzenle' : 'Dondurma dönemi ekle',
    intro: 'Bu dönemle örtüşen her değişiklik en az seçilen risk düzeyinde olur. Saatler İstanbul saatidir.',
    fields: [labelled('Ad', name), labelled('Başlangıç', start), labelled('Bitiş', end),
      labelled('En az risk', level, 'Genellikle Yüksek: değişiklik kurulunun onayı gerekir.')],
    focus: name,
    read: () => {
      const n = name.value.trim();
      if (n.length < 3) return { error: 'Dönemin adını yazın (en az 3 karakter).' };
      if (!start.value || !end.value) return { error: 'Başlangıç ve bitişi seçin.' };
      if (end.value <= start.value) return { error: 'Bitiş başlangıçtan sonra olmalı.' };
      const item = { name: n, start: istanbulIso(start.value), end: istanbulIso(end.value), level: level.value };
      const next = cur ? all.map((f, i) => (i === index ? item : f)) : [...all, item];
      return { change: change('freeze', next), name: `Dondurma takvimi: ${n} ${cur ? 'değişir' : 'eklenir'}` };
    },
  }, opener, reload);
}

function removeFreeze(doc, index, opener, reload) {
  const all = doc.raw.freeze || [];
  const cur = all[index];
  flow({
    title: 'Dondurma dönemini kaldır',
    intro: `"${cur.name}" takvimden kaldırılır. Bu dönemle örtüşen değişikliklerin riski yeniden hesaplanır.`,
    fields: [],
    read: () => ({ change: change('freeze', all.filter((_f, i) => i !== index)), name: `Dondurma takvimi: ${cur.name} kaldırılır` }),
  }, opener, reload);
}

function freezeSection(doc, can, reload) {
  const rows = doc.freeze;
  const table = rows.length ? h('div', { class: 'tablewrap' }, h('table', { id: 'policyFreeze', 'aria-label': 'Dondurma takvimi' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Ad'), h('th', {}, 'Dönem'), h('th', {}, 'En az risk'), h('th', {}, 'Durum'),
      can ? h('th', {}, h('span', { class: 'sr-only' }, 'İşlemler')) : null)),
    h('tbody', {}, rows.map((f) => {
      const i = (doc.raw.freeze || []).findIndex((x) => x.name === f.name);
      const [st, tone] = FREEZE_STATE[f.state];
      return h('tr', {}, h('td', {}, f.name), h('td', {}, f.text), h('td', {}, pill(f.level_tr, LEVEL_TONE[f.level])),
        h('td', {}, pill(st, tone)),
        can ? h('td', { class: 'actions' },
          h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `${f.name} dönemini düzenle`,
            onclick: (ev) => editFreeze(doc, i, ev.currentTarget, reload) }, 'Düzenle…'),
          h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `${f.name} dönemini kaldır`,
            onclick: (ev) => removeFreeze(doc, i, ev.currentTarget, reload) }, 'Kaldır…')) : null);
    })))) : h('p', { class: 'muted' }, 'Takvimde dondurma dönemi yok.');
  return section('Dondurma takvimi', table,
    can ? h('p', {}, h('button', { class: 'btn secondary small', type: 'button', id: 'freezeAdd',
      onclick: (ev) => editFreeze(doc, null, ev.currentTarget, reload) }, 'Dönem ekle…')) : null);
}

// ------------------------------------------------------------------------------------------------ onay kuralları
function groupPicker(level, initial) {
  const chosen = new Map(initial.map((g) => [g.sys_id, g.name]));
  const chips = h('div', { class: 'pills', id: `approvalGroups-${level}`, 'aria-live': 'polite' });
  const input = h('input', { type: 'search', id: `approvalGroupSearch-${level}`, placeholder: 'Grup ara (en az 2 harf)',
    autocomplete: 'off', 'aria-label': `${level} risk için onaylayan grup ara` });
  const list = h('ul', { class: 'mini', id: `approvalGroupResults-${level}` });
  const paint = () => {
    clear(chips);
    chosen.forEach((name, id) => chips.append(h('button', { class: 'btn secondary small', type: 'button',
      'aria-label': `${name} grubunu çıkar`, onclick: () => { chosen.delete(id); paint(); input.focus(); } }, `${name} ×`)));
    if (!chosen.size) chips.append(h('span', { class: 'muted small' }, 'Grup seçilmedi.'));
  };
  let typing = null;
  input.addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(async () => {
      const q = input.value.trim();
      if (q.length < 2) { clear(list); return; }
      const res = await refSearch('sys_user_group', q, 8).catch(() => ({ items: [] }));
      clear(list).append(...res.items.map((g) => h('li', {}, h('button', { class: 'btn ghost small', type: 'button',
        disabled: chosen.has(g.sys_id) || chosen.size >= 5,
        onclick: () => { chosen.set(g.sys_id, g.name); clear(list); input.value = ''; paint(); input.focus(); } }, g.name))));
      if (!res.items.length) list.append(h('li', { class: 'muted' }, 'Eşleşen grup yok.'));
    }, 250);
  });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); list.querySelector('button:not([disabled])')?.click(); }
    if (ev.key === 'Escape' && input.value) { ev.stopPropagation(); input.value = ''; clear(list); }
  });
  paint();
  return { node: h('div', { class: 'group-picker' }, chips, input, list), ids: () => [...chosen.keys()] };
}

function editApproval(doc, opener, reload) {
  const rows = LEVELS.map(([lv, label]) => {
    const rule = doc.approval.levels.find((r) => r.level === lv);
    const req = h('input', { type: 'checkbox', id: `approvalRequired-${lv}`, checked: rule.required });
    const picker = groupPicker(lv, rule.groups);
    const box = h('fieldset', { class: 'approval-level' }, h('legend', {}, `${label} risk`),
      h('label', { class: 'check', for: req.id }, req, 'Onay gerekir'), picker.node);
    const sync = () => { picker.node.hidden = !req.checked; };
    req.addEventListener('change', sync);
    sync();
    return { lv, req, picker, box };
  });
  const pre = h('input', { type: 'checkbox', id: 'approvalPreapproved', checked: doc.approval.preapproved_types.includes('standard') });
  flow({
    title: 'Onay kurallarını düzenle',
    intro: 'Risk düzeyine göre onay gerekip gerekmediği ve kimin onaylayacağı. Evren onay vermez: ServiceNow\'daki onay '
      + 'bu kurallarla karşılaştırılır; onay gerekirken onaysız planlanan değişiklik "Onay eksik" olur.',
    fields: [...rows.map((r) => r.box), h('label', { class: 'check', for: pre.id }, pre,
      'Standart değişiklik önceden onaylıdır (ayrıca onay aranmaz)')],
    focus: rows[0].req,
    read: () => {
      const value = { preapproved_types: pre.checked ? ['standard'] : [] };
      for (const r of rows) {
        value[r.lv] = r.req.checked ? { required: true, ...(r.picker.ids().length ? { groups: r.picker.ids() } : {}) } : { required: false };
      }
      return { change: change('approval', value), name: 'Onay kuralları değişir' };
    },
  }, opener, reload);
}

function approvalSection(doc, can, reload) {
  const a = doc.approval;
  return section('Onay kuralları',
    h('div', { class: 'tablewrap' }, h('table', { id: 'policyApproval', 'aria-label': 'Onay kuralları' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Risk'), h('th', {}, 'Onay'), h('th', {}, 'Onaylaması gereken'))),
      h('tbody', {}, a.levels.map((r) => h('tr', {}, h('td', {}, pill(r.level_tr, LEVEL_TONE[r.level])),
        h('td', {}, r.required ? 'Gerekir' : 'Gerekmez'),
        h('td', {}, r.required ? (r.groups.map((g) => g.name).join(', ') || h('span', { class: 'muted' }, 'Grup belirtilmedi')) : '—')))))),
    h('p', { class: 'muted small' }, a.preapproved_tr.length
      ? `Önceden onaylı (onay aranmaz): ${a.preapproved_tr.join(', ')} değişiklik.` : 'Önceden onaylı değişiklik türü yok.',
    ' ServiceNow\'daki onay bu kurallarla karşılaştırılır; kimin onayladığı henüz denetlenmez.'),
    can ? h('p', {}, h('button', { class: 'btn secondary small', type: 'button', id: 'approvalEdit',
      onclick: (ev) => editApproval(doc, ev.currentTarget, reload) }, 'Onay kurallarını düzenle…')) : null);
}

// ------------------------------------------------------------------------------------------------ risk eşikleri
function editThresholds(doc, opener, reload) {
  const t = doc.thresholds;
  const raw = doc.raw;
  const f = {
    histDays: numberField('thHistoryDays', t.history_days, 1, 730, 'Yakın geçmiş (gün)'),
    histCount: numberField('thHistoryCount', t.history_unauthorized, 1, 100, 'Yetkisiz değişiklik sayısı'),
    stale: numberField('thStaleDays', t.stale_days, 1, 730, 'Bayat CI verisi (gün)'),
    tol: numberField('thTolerance', t.tolerance_minutes, 0, 1440, 'Çakışma payı (dakika)'),
    emergency: h('select', { id: 'thEmergency', 'aria-label': 'Acil değişikliğin etkisi' },
      [[0, 'Etkisiz'], [1, 'Bir düzey yukarı'], [2, 'İki düzey yukarı']].map(([v, l]) =>
        h('option', { value: String(v), selected: (t.type_shift.emergency || 0) === v }, l))),
    standard: h('select', { id: 'thStandard', 'aria-label': 'Standart değişikliğin etkisi' },
      [[0, 'Etkisiz'], [-1, 'Bir düzey aşağı'], [-2, 'İki düzey aşağı']].map(([v, l]) =>
        h('option', { value: String(v), selected: (t.type_shift.standard || 0) === v }, l))),
    unknown: levelSelect('thUnknown', t.unknown, 'Etki bilinmiyorsa düzey'),
    noWindow: levelSelect('thNoWindow', t.no_window, 'Planlı pencere yoksa en az düzey'),
  };
  const int = (el) => Number.parseInt(el.value, 10);
  flow({
    title: 'Risk eşiklerini düzenle',
    intro: 'Riskin temel düzeyi değişikliğin dokunduğu en kritik hizmetten gelir; bu eşikler düzeyi yükseltir, düşürür '
      + 'veya en az düzeyi belirler. Yalnız değiştirdiğiniz eşikler sete girer.',
    fields: [
      h('div', { class: 'form-grid' },
        labelled('Yakın geçmiş (gün)', f.histDays), labelled('Bu kadar yetkisiz değişiklik → bir düzey yukarı', f.histCount),
        labelled('Bayat CI verisi (gün)', f.stale, 'Bu süredir hiçbir kaynakta görülmeyen CI: en az Orta.'),
        labelled('Çakışma payı (dakika)', f.tol, 'Pencerelerin iki ucuna eklenir.'),
        labelled('Acil değişiklik', f.emergency), labelled('Standart değişiklik', f.standard),
        labelled('Etki bilinmiyorsa', f.unknown, 'Hizmet bağı yok ya da iş kritikliği girilmemiş.'),
        labelled('Planlı pencere yoksa en az', f.noWindow))],
    focus: f.histDays,
    read: () => {
      const nums = [f.histDays, f.histCount, f.stale, f.tol].map(int);
      if (nums.some((n) => Number.isNaN(n))) return { error: 'Sayı alanlarını doldurun.' };
      const out = [];
      const hist = { ...(raw.history || {}), days: nums[0], unauthorized: nums[1] };
      if (nums[0] !== t.history_days || nums[1] !== t.history_unauthorized) out.push(change('history', hist));
      if (nums[2] !== t.stale_days) out.push(change('stale_days', nums[2]));
      if (nums[3] !== t.tolerance_minutes) out.push(change('collision', { ...(raw.collision || {}), tolerance_minutes: nums[3] }));
      const shift = { ...(raw.type_shift || {}), emergency: int(f.emergency), standard: int(f.standard) };
      if (shift.emergency !== (t.type_shift.emergency || 0) || shift.standard !== (t.type_shift.standard || 0)) {
        out.push(change('type_shift', shift));
      }
      if (f.unknown.value !== t.unknown) out.push(change('unknown', f.unknown.value));
      if (f.noWindow.value !== t.no_window) out.push(change('no_window', f.noWindow.value));
      if (!out.length) return { error: 'Hiçbir eşik değişmedi.' };
      return { changes: out, name: 'Değişiklik riski eşikleri değişir' };
    },
  }, opener, reload);
}

function thresholdSection(doc, can, reload) {
  const t = doc.thresholds;
  const shift = (v) => (v > 0 ? `${v} düzey yukarı` : v < 0 ? `${-v} düzey aşağı` : 'etkisiz');
  return section('Risk eşikleri', kv([
    ['Temel düzey', 'Değişikliğin dokunduğu en kritik hizmetin iş kritikliği (1 Yüksek, 2 Orta, 3 Düşük)'],
    ['Yakın geçmiş', `${t.history_days} günde ${t.history_unauthorized} yetkisiz değişiklik → ${shift(t.history_shift)}`],
    ['Çakışan değişiklik', `Aynı CI'da veya hizmette, ${t.tolerance_minutes} dk payla örtüşen → ${shift(t.collision_shift)}`],
    ['Değişiklik türü', `Acil: ${shift(t.type_shift.emergency || 0)} · Standart: ${shift(t.type_shift.standard || 0)}`],
    ['Bayat CI verisi', `${t.stale_days} gündür görülmeyen CI → en az Orta`],
    ['Etki bilinmiyorsa', t.unknown_tr], ['Planlı pencere yoksa en az', t.no_window_tr],
  ]), can ? h('p', {}, h('button', { class: 'btn secondary small', type: 'button', id: 'thresholdEdit',
    onclick: (ev) => editThresholds(doc, ev.currentTarget, reload) }, 'Eşikleri düzenle…')) : null);
}

function pendingNotice(doc) {
  if (!doc.open_sets.length) return null;
  return h('div', { class: 'notice', role: 'note', id: 'policyPending' }, h('strong', {}, 'Bekleyen değişiklikler. '),
    'Onaylanıp yayınlanınca yürürlüğe girer.',
    h('ul', { class: 'mini' }, doc.open_sets.map((s) => h('li', {}, pill(s.state_label, SET_TONE[s.state] || 'neutral'), ' ',
      h('a', { href: `#/sema/${s.id}` }, s.name), h('span', { class: 'cell-sub' }, ` ${s.sections.join(', ')}${s.mine ? ' · sizin' : ''}`)))));
}

// ------------------------------------------------------------------------------------------------ öteki politikalar
const clone = (v) => JSON.parse(JSON.stringify(v ?? null));

function setPath(obj, path, value) {
  let cur = obj;
  path.slice(0, -1).forEach((k, i) => {
    if (cur[k] === undefined || cur[k] === null) cur[k] = /^\d+$/.test(String(path[i + 1])) ? [] : {};
    cur = cur[k];
  });
  const last = path[path.length - 1];
  if (value !== EMPTY) cur[last] = value;
  else if (Array.isArray(cur)) cur.splice(Number(last), 1);
  else delete cur[last];
}

const getPath = (obj, path) => path.reduce((cur, k) => (cur && typeof cur === 'object' ? cur[k] : undefined), obj);

/** Form alanından denetim öğesi; ``read`` → değer ya da { error }. */
/** Boş bırakılan isteğe bağlı alan: değer yok (anahtar kaldırılır). */
const EMPTY = Symbol('empty');

function control(f, value, id) {
  const label = `${f.label}${f.unit ? ` (${f.unit})` : ''}${f.optional ? ' (isteğe bağlı)' : ''}`;
  if (f.type === 'date') {
    const el = h('input', { type: 'date', id, value: value ? String(value).slice(0, 10) : '' });
    return { el: labelled(label, el, 'Gün.Ay.Yıl'), focus: el, read: () => {
      if (!el.value) return f.optional ? EMPTY : { error: `${f.label}: tarih seçin.` };
      return el.value;
    } };
  }
  if (f.type === 'choice') {
    const el = h('select', { id }, f.optional ? h('option', { value: '' }, '—') : null,
      f.options.map(([v, t]) => h('option', { value: String(v), selected: String(v) === String(value) }, t)));
    const opt = (raw) => f.options.find(([v]) => String(v) === raw)?.[0];
    return { el: labelled(label, el), focus: el, read: () => (el.value === '' && f.optional ? EMPTY : opt(el.value)) };
  }
  if (f.type === 'text') {
    const attrs = { id, maxlength: String(f.max), value: f.multiline ? undefined : String(value ?? '') };
    const el = f.multiline ? h('textarea', { ...attrs, rows: '4' }, String(value ?? '')) : h('input', { type: 'text', ...attrs });
    return { el: labelled(label, el, `${f.min}–${f.max} karakter.`), focus: el, read: () => {
      const v = el.value.trim().replace(/\s+/g, ' ');
      if (!v && f.optional) return EMPTY;
      return v.length < f.min ? { error: `${f.label}: en az ${f.min} karakter yazın.` } : v;
    } };
  }
  const el = numberField(id, value ?? '', f.min, f.max, label);
  return { el: labelled(label, el, `${f.min}–${f.max}${f.unit ? ` ${f.unit}` : ''}`), focus: el, read: () => {
    if (el.value === '' && f.optional) return EMPTY;
    const n = Number.parseInt(el.value, 10);
    if (Number.isNaN(n) || n < f.min || n > f.max) return { error: `${f.label}: ${f.min} ile ${f.max} arasında bir sayı girin.` };
    return n;
  } };
}

/** Bölüm düzenleme penceresi: sunucunun form tanımından (scalar | fields | rows). Yalnız değişen bölüm sete girer. */
function editSection(doc, sec, opener, reload) {
  const form = sec.form;
  const base = sec.value;
  const fid = (...parts) => `pf-${sec.id}-${parts.join('-')}`.replace(/[^A-Za-z0-9_-]/g, '_');
  const controls = [];
  let fields;
  if (form.kind === 'scalar') {
    const c = control(form.field, base, fid('value'));
    controls.push({ path: [], c });
    fields = [c.el];
  } else if (form.kind === 'fields') {
    form.fields.forEach((f) => controls.push({ path: f.path, c: control(f, getPath(base, f.path), fid(...f.path)) }));
    fields = [h('div', { class: 'form-grid' }, controls.map((x) => x.c.el))];
  } else {
    fields = (base || []).map((row, i) => {
      const label = sec.items[i]?.label || String(row[form.key]);
      const mine = form.fields.filter((f) => !f.optional || f.always || getPath(row, f.path) !== undefined)
        .map((f) => ({ path: [i, ...f.path], c: control(f, getPath(row, f.path), fid(i, ...f.path)) }));
      controls.push(...mine);
      return h('fieldset', { class: 'policy-row' }, h('legend', {}, label), h('div', { class: 'form-grid' }, mine.map((x) => x.c.el)));
    });
  }
  flow({
    title: `${sec.label} · düzenle`,
    intro: `${doc.label}: ${doc.effect} Yalnız değiştirdiğiniz değerler sete girer; etkisini kaydetmeden önce görürsünüz.`,
    fields,
    focus: controls[0]?.c.focus,
    read: () => {
      const next = form.kind === 'scalar' ? null : clone(base);
      let value = next;
      if (form.kind === 'scalar') {
        value = controls[0].c.read();
        if (value && typeof value === 'object' && value.error) return { error: value.error };
      } else {
        const err = readInto(next, controls);
        if (err) return { error: err };
      }
      if (JSON.stringify(value) === JSON.stringify(base)) return { error: 'Hiçbir değer değişmedi.' };
      return { change: { op: 'set_policy', table: doc.id, element: sec.id, payload: { value } },
        name: `${doc.label}: ${sec.label} değişir` };
    },
  }, opener, reload);
}

/** Denetimlerin değerlerini nesneye yazar; ilk hata iletisini döndürür. */
function readInto(target, controls) {
  for (const { path, c } of controls) {
    const v = c.read();
    if (v && typeof v === 'object' && v.error) return v.error;
    setPath(target, path, v);
  }
  return null;
}

/** Ad → kimlik (küçük harf, Türkçe harfler sadeleşir, tire): "SQL Server 2017" → "sql-server-2017". */
function slug(text) {
  const map = { ç: 'c', ğ: 'g', ı: 'i', ö: 'o', ş: 's', ü: 'u', â: 'a', î: 'i', û: 'u' };
  return String(text || '').toLocaleLowerCase('tr').replace(/[çğıöşüâîû]/g, (ch) => map[ch])
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60);
}

const rowFid = (sec, ...parts) => `pf-${sec.id}-${parts.join('-')}`.replace(/[^A-Za-z0-9_-]/g, '_');

/** Tek satırı düzenleme (ürün başına; per_row): yalnız bu satır değişir, değer bütün liste olarak sete girer. */
function editRow(doc, sec, index, opener, reload) {
  const form = sec.form;
  const row = sec.value[index];
  const label = sec.items[index]?.label || String(row[form.key]);
  const controls = form.fields.filter((f) => !f.optional || f.always || getPath(row, f.path) !== undefined)
    .map((f) => ({ path: [index, ...f.path], c: control(f, getPath(row, f.path), rowFid(sec, index, ...f.path)) }));
  flow({
    title: `${label} · düzenle`,
    intro: `${doc.label}: ${doc.effect} Boş bıraktığınız isteğe bağlı alan kaldırılır.`,
    fields: [h('div', { class: 'form-grid' }, controls.map((x) => x.c.el))],
    focus: controls[0]?.c.focus,
    read: () => {
      const next = clone(sec.value);
      const err = readInto(next, controls);
      if (err) return { error: err };
      if (JSON.stringify(next) === JSON.stringify(sec.value)) return { error: 'Hiçbir değer değişmedi.' };
      return { change: { op: 'set_policy', table: doc.id, element: sec.id, payload: { value: next } },
        name: `${doc.label}: ${label} değişir` };
    },
  }, opener, reload);
}

/** Yeni satır (ör. kataloğa ürün): kimlik addan üretilir; yeni satır listenin başına girer (daha özel satır önce). */
function addRow(doc, sec, opener, reload) {
  const form = sec.form;
  const controls = form.add.fields.map((f) => ({ path: f.path, c: control(f, undefined, rowFid(sec, 'yeni', ...f.path)) }));
  flow({
    title: `${sec.label} · ekle`,
    intro: `${doc.label}: ${doc.effect} Satırlar sırayla denenir; yeni satır başa eklenir.`,
    fields: [h('div', { class: 'form-grid' }, controls.map((x) => x.c.el))],
    focus: controls[0]?.c.focus,
    read: () => {
      const row = {};
      const err = readInto(row, controls);
      if (err) return { error: err };
      if (form.add.key_from) row[form.key] = slug(row[form.add.key_from]);
      if (!row[form.key] || row[form.key].length < 2) return { error: 'Adı yazın (kimlik addan üretilir).' };
      if ((sec.value || []).some((r) => r[form.key] === row[form.key])) return { error: 'Bu adla bir kayıt zaten var.' };
      return { change: { op: 'set_policy', table: doc.id, element: sec.id, payload: { value: [row, ...(sec.value || [])] } },
        name: `${doc.label}: ${row.label || row[form.key]} eklenir` };
    },
  }, opener, reload);
}

function removeRow(doc, sec, index, opener, reload) {
  const label = sec.items[index]?.label || String(sec.value[index][sec.form.key]);
  flow({
    title: `${label} · kaldır`,
    intro: `"${label}" ${doc.label.toLocaleLowerCase('tr')} içinden kaldırılır. Etkisini görmek için "Etkiyi gör".`,
    fields: [],
    read: () => ({ change: { op: 'set_policy', table: doc.id, element: sec.id,
      payload: { value: sec.value.filter((_r, i) => i !== index) } }, name: `${doc.label}: ${label} kaldırılır` }),
  }, opener, reload);
}

/** Satır başına düzenlenen bölüm (per_row): satır listesi, satır başına Düzenle ve Kaldır, Ekle. */
function perRowSection(doc, sec, can, reload) {
  const form = sec.form;
  return h('li', { class: 'policy-section', id: `policySection-${sec.id}` },
    h('div', { class: 'policy-section-head' },
      h('div', {}, h('strong', {}, sec.label), h('p', { class: 'small muted' }, `${sec.items.length} kayıt`)),
      can && form.add ? h('button', { class: 'btn secondary small', type: 'button', id: `policyAdd-${sec.id}`,
        onclick: (ev) => addRow(doc, sec, ev.currentTarget, reload) }, 'Ekle…') : null),
    h('ul', { class: 'policy-rows', id: `policyRows-${sec.id}` }, sec.items.map((it, i) => h('li', {},
      h('div', {}, h('strong', {}, it.label), h('div', { class: 'cell-sub' }, it.text)),
      can ? h('div', { class: 'row-actions' },
        h('button', { class: 'btn ghost small', type: 'button', id: `policyRowEdit-${sec.id}-${i}`, 'aria-label': `${it.label}: düzenle`,
          onclick: (ev) => editRow(doc, sec, i, ev.currentTarget, reload) }, 'Düzenle…'),
        form.removable ? h('button', { class: 'btn ghost small', type: 'button', id: `policyRowRemove-${sec.id}-${i}`, 'aria-label': `${it.label}: kaldır`,
          onclick: (ev) => removeRow(doc, sec, i, ev.currentTarget, reload) }, 'Kaldır…') : null) : null))));
}

function sectionRow(doc, sec, can, reload) {
  if (sec.form?.per_row) return perRowSection(doc, sec, can, reload);
  const many = sec.items.length > 1;
  return h('li', { class: 'policy-section', id: `policySection-${sec.id}` },
    h('div', { class: 'policy-section-head' },
      h('div', {}, h('strong', {}, sec.label), sec.default ? h('span', { class: 'cell-sub' }, ' · varsayılan') : null,
        h('p', { class: 'small muted' }, sec.text)),
      sec.editable && can ? h('button', { class: 'btn secondary small', type: 'button', id: `policyEdit-${sec.id}`,
        'aria-label': `${sec.label}: düzenle`, onclick: (ev) => editSection(doc, sec, ev.currentTarget, reload) }, 'Düzenle…')
        : (!sec.editable ? h('span', { class: 'cell-sub' }, 'Dosyada düzenlenir') : null)),
    many ? h('details', {}, h('summary', {}, `Bütün değerler (${sec.items.length})`),
      h('ul', { class: 'mini' }, sec.items.map((i) => h('li', {}, h('strong', {}, i.label), ` ${i.text}`)))) : null);
}

function genericPanel(doc, can, reload) {
  const editable = doc.sections_view.filter((x) => x.editable);
  const fixed = doc.sections_view.filter((x) => !x.editable);
  return h('section', { class: 'panel', 'aria-labelledby': 'policyTitle' },
    h('div', { class: 'panel-title' }, h('h2', { id: 'policyTitle' }, doc.label)),
    h('p', { class: 'muted' }, doc.effect),
    h('ul', { class: 'policy-sections', id: 'policySections' }, editable.map((x) => sectionRow(doc, x, can, reload))),
    fixed.length ? h('details', { id: 'policyFixed' }, h('summary', {}, `Yapısal alanlar (${fixed.length}): dosyada düzenlenir`),
      h('ul', { class: 'policy-sections' }, fixed.map((x) => sectionRow(doc, x, can, reload)))) : null);
}

// ------------------------------------------------------------------------------------------------ sayfa
function overview(list) {
  return h('div', { class: 'task-grid', id: 'policyCards' }, list.items.map((p) => h('article', {
    class: 'task-card', id: `policyCard-${p.id}`, 'aria-labelledby': `policyCard-${p.id}-h` },
  h('div', { class: 'task-body' },
    h('h3', { id: `policyCard-${p.id}-h` }, p.label),
    h('p', { class: 'small' }, p.effect),
    h('div', { class: 'task-actions' },
      h('a', { class: 'btn small secondary', href: `#/politikalar/${p.id}`, id: `policyOpen-${p.id}`,
        'aria-label': `${p.label}: aç` }, 'Aç'),
      p.open_sets ? pill(`${p.open_sets} bekleyen set`, 'info') : null,
      p.in_force_undeployed ? pill('Yürürlükteki değer dosyadan farklı · PR bekliyor', 'warn') : null)))));
}

export async function renderPolicies(view, param) {
  const { mode } = await backend();
  if (mode !== 'api') {
    setHeader({ title: 'Politikalar', sub: 'Kurumun karar verdiği değerler.', crumbs: [['Politikalar']] });
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Politikalar canlı API\'de değişiklik setiyle yönetilir.'));
    return {};
  }
  const intro = h('p', { class: 'muted', id: 'policyIntro' });
  const box = h('div', { id: 'policyPage' });
  append(view, [intro, box]);
  let currentId = null;

  async function show(id) {
    currentId = id || null;
    clear(box);
    if (!currentId) {
      setHeader({ title: 'Politikalar', sub: 'Kurumun karar verdiği değerler; değişiklik setiyle, dört gözle.', crumbs: [['Politikalar']] });
      intro.textContent = 'Bir politikayı açın. Değiştirdiğinizde taslak açılır; başka bir politika yöneticisi onaylayıp '
        + 'yayınlayınca hemen geçerli olur. Etkisini kaydetmeden önce görürsünüz.';
      try {
        const list = await policyList();
        append(box, [list.can.draft ? null : h('p', { class: 'muted small' }, 'Değiştirmek için Politika yöneticisi rolü gerekir.'),
          overview(list)]);
      } catch (err) {
        box.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      }
      return;
    }
    let doc;
    try {
      doc = await policyView(currentId);
    } catch (err) {
      setHeader({ title: 'Politikalar', crumbs: [['Politikalar', '#/politikalar'], ['Bulunamadı']] });
      box.append(h('div', { class: 'notice bad', role: 'alert' }, err.message), h('p', {}, h('a', { href: '#/politikalar' }, '← Politikalar')));
      return;
    }
    const reload = () => show(currentId);
    const can = doc.can.draft;
    setHeader({ title: doc.label, sub: 'Kurum politikası', crumbs: [['Politikalar', '#/politikalar'], [doc.label]] });
    intro.textContent = '';
    append(box, [pendingNotice(doc),
      doc.in_force_undeployed.length ? h('p', { class: 'muted small', id: 'policyInForce' },
        `Yayınlanmış ${doc.in_force_undeployed.length} set yürürlükte; değişiklik dosyası dağıtım bekliyor (PR).`) : null,
      can ? null : h('p', { class: 'muted small' }, 'Değiştirmek için Politika yöneticisi rolü gerekir.'),
      doc.id === 'change_risk'
        ? h('section', { class: 'panel', 'aria-labelledby': 'policyTitle' },
          h('div', { class: 'panel-title' }, h('h2', { id: 'policyTitle' }, doc.label),
            h('a', { class: 'small', href: '#/degisiklikler' }, 'Değişiklikler ve riskleri →')),
          freezeSection(doc, can, reload), approvalSection(doc, can, reload), thresholdSection(doc, can, reload))
        : genericPanel(doc, can, reload),
      h('p', {}, h('a', { href: '#/politikalar', id: 'policyBack' }, '← Bütün politikalar'))]);
  }
  await show(param);
  return { update: (next) => show(next) };
}
