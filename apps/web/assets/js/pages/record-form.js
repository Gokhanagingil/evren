// Süreç kaydı formu (E1.2, F4-06, ADR-0078): bölümler ve alanlar metadata'dan (GET /api/v1/record-forms/{sınıf}).
// Kayıt açma, düzenleme ve durum geçişi pencereleri. Başvuru alanlarında arama: kişi ve grup referans tablosundan, CI
// CMDB aramasından (okuma yetkisiyle), kayıt süreç kayıtlarından. Okunan sürüm (mod_count) gönderilir; arada başkası
// değiştirdiyse kayıt yenilenir. Sunucu son sözü söyler: geçiş kuralları ve zorunlu alanlar orada denetlenir.
import { h, clear, fromIstanbulInput, toIstanbulInput } from '../lib/dom.js';
import { dialog, closeOverlay, toast } from '../lib/shell.js';
import { ciSearch, createRecord, decideApproval, recordForm, recordList, refSearch, updateRecord } from '../lib/data.js';

const TASK_TABLES = new Set(['task', 'incident', 'problem', 'change_request', 'sc_request', 'sc_req_item']);
const forms = new Map();

/** Sınıfın formu (oturum boyunca önbellekte). */
export function loadForm(cls) {
  if (!forms.has(cls)) forms.set(cls, recordForm(cls).catch((err) => { forms.delete(cls); throw err; }));
  return forms.get(cls);
}

async function searchRef(table, q) {
  if (table === 'sys_user' || table === 'sys_user_group') {
    return (await refSearch(table, q, 20)).items.map((x) => ({ id: x.sys_id, label: x.name }));
  }
  if (table === 'cmdb_ci' || table === 'cmdb_ci_service') {
    if (q.length < 2) return [];
    const res = await ciSearch({ q, cls: table === 'cmdb_ci_service' ? 'cmdb_ci_service' : '', limit: 20 });
    return res.items.map((x) => ({ id: x.sys_id, label: x.name, sub: x.class_label }));
  }
  if (TASK_TABLES.has(table)) {
    if (q.length < 2) return [];
    const res = await recordList({ cls: table === 'task' ? '' : table, view: 'all', q });
    return res.items.map((x) => ({ id: x.sys_id, label: x.number, sub: x.short_description }));
  }
  return [];
}

/** Başvuru seçici: arama kutusu + seçim listesi. Kişi ve grup listesi açılışta gelir; CI ve kayıt en az 2 harfle. */
function refPicker(f, initial, initialLabel) {
  const sel = h('select', { id: `rec-${f.name}`, name: f.name },
    h('option', { value: '' }, '— seçilmedi —'),
    initial ? h('option', { value: initial, selected: true }, initialLabel || initial) : null);
  const needsText = !['sys_user', 'sys_user_group'].includes(f.reference);
  const search = h('input', { type: 'search', class: 'ref-search', id: `rec-${f.name}-q`, autocomplete: 'off',
    placeholder: needsText ? `${f.label} ara (en az 2 harf)` : `${f.label} ara`, 'aria-label': `${f.label} ara` });
  let timer = null;
  let ticket = 0;
  async function fill(q) {
    const mine = ++ticket;
    let items;
    try { items = await searchRef(f.reference, q); } catch { return; }
    if (mine !== ticket) return;
    const keep = sel.value;
    const keepLabel = sel.selectedOptions[0]?.textContent;
    while (sel.options.length > 1) sel.remove(1);
    if (keep && !items.some((x) => x.id === keep)) sel.append(h('option', { value: keep }, keepLabel));
    items.forEach((x) => sel.append(h('option', { value: x.id }, x.sub ? `${x.label} — ${x.sub}` : x.label)));
    sel.value = keep;
  }
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => fill(search.value.trim()), 250);
  });
  if (!needsText) fill('');
  const box = h('div', { class: 'ref-picker' }, search, sel);
  box.control = sel;
  return box;
}

/** Alan denetimi. ``initial``: kayıttaki değer; ``display``: başvurunun adı. */
function control(f, initial, display) {
  const common = { id: `rec-${f.name}`, name: f.name };
  if (f.type === 'reference') return refPicker(f, initial, display);
  if (f.choices || f.type === 'boolean') {
    const opts = f.choices || [{ value: 'true', label: 'Evet' }, { value: 'false', label: 'Hayır' }];
    const sel = h('select', common, h('option', { value: '' }, '— seçilmedi —'),
      opts.map((o) => h('option', { value: String(o.value) }, o.label)));
    sel.value = initial === null || initial === undefined ? '' : String(initial);
    if (sel.selectedIndex < 0) sel.value = '';
    return sel;
  }
  if (f.type === 'integer') return h('input', { ...common, type: 'number', step: '1', value: initial ?? '' });
  if (f.type === 'glide_date_time') return h('input', { ...common, type: 'datetime-local', value: toIstanbulInput(initial, { seconds: false }) });
  if (f.multiline || (f.max_length || 0) > 255) {
    return h('textarea', { ...common, rows: '3', maxlength: String(f.max_length || 4000) }, initial ?? '');
  }
  return h('input', { ...common, type: 'text', maxlength: String(f.max_length || 255), value: initial ?? '' });
}

const input = (el) => el.control || el;

function readValue(f, el) {
  const v = input(el).value;
  if (v === '') return null;
  if (f.type === 'boolean') return v === 'true';
  if (f.type === 'integer' && !f.choices) return Number.parseInt(v, 10);
  if (f.type === 'glide_date_time') return fromIstanbulInput(v);
  return f.type === 'string' ? v.trim() : v;
}

const same = (f, a, b) => {
  if (f.type === 'glide_date_time') return (a ? new Date(a).getTime() : null) === (b ? new Date(b).getTime() : null);
  return String(a ?? '') === String(b ?? '');
};

function fieldRow(f, el, required) {
  const id = input(el).id;
  if (required) input(el).setAttribute('aria-required', 'true');
  input(el).addEventListener('input', () => input(el).removeAttribute('aria-invalid'));
  input(el).addEventListener('change', () => input(el).removeAttribute('aria-invalid'));
  return h('div', { class: `edit-row${f.multiline || (f.max_length || 0) > 255 ? ' wide' : ''}`, dataset: { field: f.name } },
    h('label', { class: 'field', for: id }, required ? `${f.label} (zorunlu)` : f.label), el);
}

function showErrors(box, err) {
  const items = (err.details || []).map((d) => d.hata).filter(Boolean);
  clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, h('strong', {}, 'Kaydedilemedi. '),
    items.length ? h('ul', { class: 'mini' }, items.map((t) => h('li', {}, t))) : err.message));
}

function markMissing(rows, names) {
  let first = null;
  for (const n of names) {
    const r = rows.get(n);
    if (!r) continue;
    input(r.el).setAttribute('aria-invalid', 'true');
    first = first || input(r.el);
  }
  first?.focus();
  return Boolean(first);
}

/**
 * Yeni kayıt penceresi. ``classes``: [{name, label}]; ``onDone(number)``: açılan kaydı gösterir.
 */
export function openCreateRecord({ classes, cls, onDone }) {
  const pick = h('select', { id: 'recClass', 'aria-label': 'Kayıt türü' }, classes.map((c) => h('option', { value: c.name }, c.label)));
  pick.value = classes.some((c) => c.name === cls) ? cls : classes[0].name;
  const box = h('div', { id: 'recFormBody', 'aria-live': 'polite' });
  const errors = h('div', { 'aria-live': 'assertive' });
  const note = h('textarea', { id: 'recCreateNote', rows: '2', maxlength: '4000', placeholder: 'İsteğe bağlı: ilk iş notu' });
  const save = h('button', { class: 'btn', type: 'button', id: 'recCreateSave' }, 'Kaydı aç');
  let form = null;
  let rows = new Map();

  function required(names) {
    const st = form.states.find((s) => String(s.value) === rows.get('state')?.el.value);
    return new Set([...names, ...(st?.requires || []).map((x) => x.name)]);
  }
  function paintRequired() {
    const need = required(form.sections.flatMap((s) => s.fields).filter((f) => f.mandatory).map((f) => f.name));
    rows.forEach(({ f, row }) => {
      const label = row.querySelector('label');
      label.textContent = need.has(f.name) ? `${f.label} (zorunlu)` : f.label;
    });
  }
  async function load() {
    clear(errors);
    box.setAttribute('aria-busy', 'true');
    try {
      form = await loadForm(pick.value);
    } catch (err) {
      clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    rows = new Map();
    const sections = form.sections.map((sec) => {
      const editable = sec.fields.filter((f) => !f.read_only);
      if (!editable.length) return null;
      return h('fieldset', {}, h('legend', {}, sec.title), h('div', { class: 'edit-grid' }, editable.map((f) => {
        let el;
        if (f.name === 'state') {
          el = h('select', { id: 'rec-state', name: 'state' }, f.choices.filter((c) => form.create_states.includes(c.value))
            .map((c) => h('option', { value: String(c.value) }, c.label)));
          el.value = String(form.initial_state);
          el.addEventListener('change', paintRequired);
        } else {
          el = control(f, null, null);
        }
        const row = fieldRow(f, el, f.mandatory);
        rows.set(f.name, { f, el, row });
        return row;
      })));
    });
    clear(box).append(h('form', { class: 'edit-form', onsubmit: (ev) => { ev.preventDefault(); submit(); } }, sections,
      h('button', { type: 'submit', class: 'sr-only', tabindex: '-1' }, 'Kaydı aç')));
    paintRequired();
    box.removeAttribute('aria-busy');
    box.dataset.class = pick.value;
  }
  async function submit() {
    if (!form) return;
    const values = {};
    rows.forEach(({ f, el }) => {
      const v = readValue(f, el);
      if (v !== null) values[f.name] = f.name === 'state' ? Number(v) : v;
    });
    const need = required(form.sections.flatMap((s) => s.fields).filter((f) => f.mandatory).map((f) => f.name));
    const missing = [...need].filter((n) => values[n] === undefined);
    if (markMissing(rows, missing)) { clear(errors).append(h('p', { class: 'notice bad', role: 'alert' }, 'Zorunlu alanları doldurun.')); return; }
    save.disabled = true;
    try {
      const rec = await createRecord({ class: pick.value, values, work_note: note.value.trim() || null });
      closeOverlay();
      toast([`${rec.number} açıldı.`, ...(rec.sla_events || [])].join(' '));
      onDone(rec.number);
    } catch (err) {
      showErrors(errors, err);
      save.disabled = false;
    }
  }
  save.addEventListener('click', submit);
  pick.addEventListener('change', load);
  dialog({
    title: 'Yeni süreç kaydı', wide: true, focus: pick,
    body: [h('div', { class: 'edit-row' }, h('label', { class: 'field', for: 'recClass' }, 'Kayıt türü'), pick),
      h('p', { class: 'muted small' }, 'Alanlar ve bölümler kayıt türünün tanımından gelir. Numara, öncelik ve açılış bilgisini Evren yazar.'),
      box, h('div', { class: 'edit-row wide' }, h('label', { class: 'field', for: 'recCreateNote' }, 'İş notu'), note), errors],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
  });
  load();
}

/** Kayıttaki değerler: alan adı → {value, display}. */
const currentValues = (rec) => new Map(rec.fields.map((f) => [f.name, f]));

/**
 * Düzenleme penceresi: formun yazılabilir alanları (durum hariç; durum geçiş düğmeleriyle değişir). Yalnız değişen
 * alanlar gönderilir.
 */
export async function openEditRecord(rec, onDone) {
  const form = await loadForm(rec.class);
  const cur = currentValues(rec);
  const errors = h('div', { 'aria-live': 'assertive' });
  const rows = new Map();
  const sections = form.sections.map((sec) => {
    const editable = sec.fields.filter((f) => !f.read_only && f.name !== 'state');
    if (!editable.length) return null;
    return h('fieldset', {}, h('legend', {}, sec.title), h('div', { class: 'edit-grid' }, editable.map((f) => {
      const c = cur.get(f.name) || {};
      const el = control(f, c.value ?? null, c.display);
      const row = fieldRow(f, el, f.mandatory);
      rows.set(f.name, { f, el, initial: c.value ?? null });
      return row;
    })));
  });
  const note = h('textarea', { id: 'recEditNote', rows: '2', maxlength: '4000', placeholder: 'İsteğe bağlı: değişikliğin nedeni' });
  const save = h('button', { class: 'btn', type: 'button', id: 'recEditSave' }, 'Kaydet');
  async function submit() {
    const values = {};
    rows.forEach(({ f, el, initial }) => {
      const v = readValue(f, el);
      if (!same(f, v, initial)) values[f.name] = v;
    });
    if (!Object.keys(values).length) { clear(errors).append(h('p', { class: 'muted', role: 'status' }, 'Değişen alan yok.')); return; }
    save.disabled = true;
    try {
      const out = await updateRecord(rec.number, { values, mod_count: rec.mod_count, work_note: note.value.trim() || null });
      closeOverlay();
      toast([`${rec.number} güncellendi.`, ...(out.sla_events || [])].join(' '));
      onDone(out);
    } catch (err) {
      if (err.code === 'kayit_degisti') { closeOverlay(); toast(err.message); onDone(null); return; }
      showErrors(errors, err);
      save.disabled = false;
    }
  }
  save.addEventListener('click', submit);
  const first = rows.values().next().value;
  dialog({
    title: `${rec.number} düzenle`, wide: true, focus: first ? input(first.el) : note,
    body: [h('form', { class: 'edit-form', onsubmit: (ev) => { ev.preventDefault(); submit(); } }, sections,
      h('div', { class: 'edit-row wide' }, h('label', { class: 'field', for: 'recEditNote' }, 'İş notu'), note),
      h('button', { type: 'submit', class: 'sr-only', tabindex: '-1' }, 'Kaydet')), errors],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
  });
}

/**
 * Durum geçişi. Zorunlu alanı olmayan ileri geçiş tek tıkla yapılır; zorunlu alanı olan, kapatan ya da yeniden açan
 * geçişte pencere açılır (zorunlu alanlar ve iş notu).
 */
export async function moveRecord(rec, move, onDone) {
  const run = async (values, workNote) => {
    try {
      const out = await updateRecord(rec.number, { values: { state: move.state, ...values }, mod_count: rec.mod_count,
        work_note: workNote || null });
      toast([`${rec.number}: ${move.reopen ? 'yeniden açıldı' : move.label}.`, ...(out.sla_events || [])].join(' '));
      onDone(out);
      return null;
    } catch (err) {
      if (err.code === 'kayit_degisti') { toast(err.message); onDone(null); return null; }
      return err;
    }
  };
  if (!move.requires.length && !move.inactive && !move.reopen) {
    const err = await run({}, null);
    if (err) toast(`Durum değişmedi: ${err.message}`);
    return;
  }
  const form = await loadForm(rec.class);
  const specs = new Map(form.sections.flatMap((s) => s.fields).map((f) => [f.name, f]));
  const cur = currentValues(rec);
  const rows = new Map();
  const fields = move.requires.map((r) => specs.get(r.name)).filter(Boolean).map((f) => {
    const c = cur.get(f.name) || {};
    const el = control(f, c.value ?? null, c.display);
    rows.set(f.name, { f, el });
    return fieldRow(f, el, true);
  });
  const note = h('textarea', { id: 'recMoveNote', rows: '2', maxlength: '4000',
    placeholder: move.reopen ? 'Neden yeniden açılıyor?' : 'İsteğe bağlı: iş notu' });
  const errors = h('div', { 'aria-live': 'assertive' });
  const go = h('button', { class: 'btn', type: 'button', id: 'recMoveSave' }, move.reopen ? 'Yeniden aç' : `${move.label} olarak kaydet`);
  go.addEventListener('click', async () => {
    const values = {};
    const missing = [];
    rows.forEach(({ f, el }) => {
      const v = readValue(f, el);
      if (v === null) missing.push(f.name);
      else if (!same(f, v, cur.get(f.name)?.value)) values[f.name] = v;
    });
    if (markMissing(rows, missing)) { clear(errors).append(h('p', { class: 'notice bad', role: 'alert' }, 'Zorunlu alanları doldurun.')); return; }
    go.disabled = true;
    const err = await run(values, note.value.trim());
    if (err) { showErrors(errors, err); go.disabled = false; } else closeOverlay();
  });
  const intro = move.reopen ? 'Kayıt yeniden açılır; çözülme bilgisi temizlenir, yeniden açılma sayısı artar.'
    : move.inactive ? 'Kayıt kapanır; kapanış anı ve kapatan yazılır. Kapalı kayıt değiştirilemez.'
      : 'Bu duruma geçmek için aşağıdaki alanlar dolu olmalı.';
  dialog({
    title: `${rec.number}: ${move.reopen ? 'yeniden aç' : move.label}`, focus: fields.length ? input(rows.values().next().value.el) : note,
    body: [h('p', { class: 'muted' }, intro), fields.length ? h('div', { class: 'edit-grid' }, fields) : null,
      h('div', { class: 'edit-row wide' }, h('label', { class: 'field', for: 'recMoveNote' }, 'İş notu'), note), errors],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
  });
}

/**
 * Onay kararı (E1.3, ADR-0079): Onayla (yorum isteğe bağlı) ya da Reddet (gerekçe en az 10 karakter). Hepsi onaylayınca
 * kayıt kendiliğinden ilerler; ret kaydı onaya göndermeden önceki duruma döndürür.
 */
export function decideRecordApproval(rec, line, decision, onDone) {
  const reject = decision === 'reject';
  const text = h('textarea', { id: 'apprComment', rows: '3', maxlength: '4000',
    placeholder: reject ? 'Neden reddediyorsunuz? (en az 10 karakter)' : 'İsteğe bağlı: not' });
  const errors = h('div', { 'aria-live': 'assertive' });
  const go = h('button', { class: reject ? 'btn danger' : 'btn', type: 'button', id: 'apprSave' }, reject ? 'Reddet' : 'Onayla');
  go.addEventListener('click', async () => {
    const value = text.value.trim();
    if (reject && value.length < 10) {
      text.setAttribute('aria-invalid', 'true');
      text.focus();
      clear(errors).append(h('p', { class: 'notice bad', role: 'alert' }, 'Ret gerekçesi en az 10 karakter olmalı.'));
      return;
    }
    go.disabled = true;
    try {
      const out = await decideApproval(rec.number, line.sys_id, decision, value);
      closeOverlay();
      toast(reject ? `${rec.number}: onay reddedildi.` : `${rec.number}: onaylandı.`);
      onDone(out);
    } catch (err) {
      showErrors(errors, err);
      go.disabled = false;
    }
  });
  text.addEventListener('input', () => text.removeAttribute('aria-invalid'));
  dialog({
    title: `${rec.number}: ${reject ? 'reddet' : 'onayla'} (${line.group})`, focus: text,
    body: [h('p', { class: 'muted' }, line.reason || ''),
      h('p', { class: 'muted small' }, reject ? 'Ret kaydı Yeni durumuna döndürür; bekleyen öbür onaylar artık gerekmez.'
        : 'Bütün gruplar onaylayınca kayıt kendiliğinden ilerler.'),
      h('div', { class: 'edit-row wide' }, h('label', { class: 'field', for: 'apprComment' }, reject ? 'Gerekçe (zorunlu)' : 'Not'), text),
      errors],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
  });
}
