// Liste araçları (C1.3, F1-34, ADR-0084): koşul kurucu, sütun seçici, kayıtlı görünümler. Bütün listeler için ortak.
//
// Süzgeç ServiceNow encoded query olarak saklanır ve sunucuda derlenir (alan adları sözlükten, değerler parametre);
// kurucu yalnız onu üretir ve geri okur. Evren eki: IP alanında "şu ağda / şu ağda değil" (INSUBNET, NOTINSUBNET).
import { h, clear } from './dom.js';
import { closeOverlay, dialog } from './shell.js';

export const OPS = {
  '=': 'eşittir', '!=': 'eşit değil', LIKE: 'içerir', 'NOT LIKE': 'içermez', STARTSWITH: 'ile başlar', ENDSWITH: 'ile biter',
  IN: 'şunlardan biri', 'NOT IN': 'şunlardan biri değil', ISEMPTY: 'boş', ISNOTEMPTY: 'boş değil',
  '>': 'büyüktür', '>=': 'en az', '<': 'küçüktür', '<=': 'en çok', BETWEEN: 'arasında',
  INSUBNET: 'şu ağda', NOTINSUBNET: 'şu ağda değil', INSTANCEOF: 'şu sınıf (alt sınıflarıyla)',
};
// Ayrıştırmada uzun işleç önce (INSUBNET, IN'den önce)
const PARSE_ORDER = ['NOTINSUBNET', 'INSUBNET', 'ISNOTEMPTY', 'ISEMPTY', 'INSTANCEOF', 'NOT LIKE', 'NOT IN', 'STARTSWITH',
  'ENDSWITH', 'BETWEEN', 'ANYTHING', 'LIKE', 'IN', '!=', '>=', '<=', '=', '>', '<'];
const NO_VALUE = new Set(['ISEMPTY', 'ISNOTEMPTY']);
// Görünen adı olan başvuru hedefleri: başvuru alanı "ad" ile süzülebilir (tek düzey dot-walk)
const NAMED_TARGETS = new Set(['sys_user', 'sys_user_group', 'cmn_location', 'cmn_department', 'core_company', 'cmn_cost_center']);

/** Kurucuda seçilebilen alanlar: sözlük alanları + başvuru alanlarının "ad" karşılığı. */
export function filterFields(fields) {
  const out = [];
  for (const f of fields) {
    out.push(f);
    if (f.type === 'reference' && NAMED_TARGETS.has(f.reference)) {
      out.push({ name: `${f.name}.name`, label: `${f.label} (ad)`, type: 'string' });
    }
  }
  return out;
}

export function opsFor(f) {
  if (!f) return ['='];
  if (/(^|_)ip_address$/.test(f.name)) return ['=', '!=', 'INSUBNET', 'NOTINSUBNET', 'STARTSWITH', 'LIKE', 'ISEMPTY', 'ISNOTEMPTY'];
  if (f.type === 'sys_class_name') return ['INSTANCEOF', '=', '!=', 'IN', 'NOT IN'];
  if (f.choices?.length) return ['=', '!=', 'IN', 'NOT IN', 'ISEMPTY', 'ISNOTEMPTY'];
  if (f.type === 'integer' || f.type === 'decimal') return ['=', '!=', '>', '>=', '<', '<=', 'BETWEEN', 'ISEMPTY', 'ISNOTEMPTY'];
  if (f.type === 'boolean') return ['='];
  if (f.type === 'glide_date_time') return ['>=', '<=', 'BETWEEN', 'ISEMPTY', 'ISNOTEMPTY'];
  if (f.type === 'reference') return ['ISEMPTY', 'ISNOTEMPTY'];
  return ['=', '!=', 'LIKE', 'NOT LIKE', 'STARTSWITH', 'ENDSWITH', 'IN', 'ISEMPTY', 'ISNOTEMPTY'];
}

const esc = (v) => String(v).replaceAll('^', '^^');

/** Model → encoded query. Model: { groups: [{ rows: [{ join: 'and'|'or', field, op, value }] }] } */
export function buildQuery(model) {
  const groups = [];
  for (const g of model.groups) {
    const parts = [];
    g.rows.filter((r) => r.field && r.op && (NO_VALUE.has(r.op) || String(r.value ?? '').trim() !== '')).forEach((r) => {
      const cond = `${r.field}${r.op}${NO_VALUE.has(r.op) ? '' : esc(String(r.value).trim())}`;
      parts.push(parts.length && r.join === 'or' ? `OR${cond}` : cond);
    });
    if (parts.length) groups.push(parts.join('^'));
  }
  return groups.join('^NQ');
}

/** Encoded query → model (sıralama parçaları atlanır; okunamayan parça `raw` olarak korunur). */
export function parseQuery(text) {
  const model = { groups: [{ rows: [] }], raw: [] };
  if (!text) return model;
  const tokens = text.replaceAll('^^', '\u0000').split('^').map((t) => t.replaceAll('\u0000', '^'));
  for (const token of tokens) {
    if (!token || token === 'EQ' || token.startsWith('ORDERBY')) continue;
    let body = token;
    let join = 'and';
    if (body.startsWith('NQ')) {
      body = body.slice(2);
      if (model.groups.at(-1).rows.length) model.groups.push({ rows: [] });
    } else if (body.startsWith('OR')) {
      body = body.slice(2);
      join = 'or';
    }
    const m = /^([a-z0-9_.]+?)([A-Z!=<>][A-Z !=<>]*?)(.*)$/s.exec(body);
    const op = m && PARSE_ORDER.find((o) => body.startsWith(m[1] + o));
    if (!op) { model.raw.push(token); continue; }
    const field = m[1];
    model.groups.at(-1).rows.push({ join, field, op, value: body.slice(field.length + op.length) });
  }
  return model;
}

function valueText(r, f) {
  if (NO_VALUE.has(r.op)) return '';
  const label = (v) => f?.choices?.find((c) => c.value === v)?.label || v;
  if (r.op === 'IN' || r.op === 'NOT IN') return String(r.value).split(',').map(label).join(', ');
  if (r.op === 'BETWEEN') return String(r.value).split('@').join(' ile ');
  if (f?.type === 'boolean') return r.value === 'true' ? 'evet' : 'hayır';
  return label(r.value);
}

// Koşulun Türkçe cümlesi: {f} alan, {v} değer
const PHRASE = {
  '=': '{f}: {v}', '!=': '{f}: {v} değil', LIKE: '{f} “{v}” içerir', 'NOT LIKE': '{f} “{v}” içermez',
  STARTSWITH: '{f} “{v}” ile başlar', ENDSWITH: '{f} “{v}” ile biter', IN: '{f}: {v} (biri)', 'NOT IN': '{f}: {v} dışında',
  ISEMPTY: '{f} boş', ISNOTEMPTY: '{f} dolu', '>': '{f} > {v}', '>=': '{f} ≥ {v}', '<': '{f} < {v}', '<=': '{f} ≤ {v}',
  BETWEEN: '{f} {v} arasında', INSUBNET: '{f} {v} ağında', NOTINSUBNET: '{f} {v} ağında değil (boş olanlar dahil)',
  INSTANCEOF: '{f}: {v} (alt sınıflarıyla)',
};

/** Süzgecin Türkçe okunuşu: "Kullanım amacı: Üretim değil ve IP adresi 10.20 ağında değil". */
export function describeQuery(text, fields) {
  const byName = Object.fromEntries(filterFields(fields).map((f) => [f.name, f]));
  const model = parseQuery(text);
  const groups = model.groups.filter((g) => g.rows.length).map((g) => g.rows.map((r, i) => {
    const f = byName[r.field];
    const phrase = (PHRASE[r.op] || '{f} {v}').replace('{f}', f?.label || r.field).replace('{v}', valueText(r, f));
    return i === 0 ? phrase : `${r.join === 'or' ? 'veya' : 've'} ${phrase}`;
  }).join(' '));
  const out = groups.length > 1 ? groups.map((g) => `(${g})`).join(' veya ') : groups[0] || '';
  return model.raw.length ? `${out}${out ? ' · ' : ''}okunamayan: ${model.raw.join(', ')}` : out;
}

export const conditionCount = (text) => parseQuery(text).groups.reduce((n, g) => n + g.rows.length, 0);

// ---------------------------------------------------------------------------------------------------- koşul kurucu
export function openConditionBuilder({ fields, query, onApply, title = 'Süzgeç' }) {
  const all = filterFields(fields);
  const byName = Object.fromEntries(all.map((f) => [f.name, f]));
  const model = parseQuery(query);
  if (!model.groups[0].rows.length) model.groups[0].rows.push({ join: 'and', field: '', op: '', value: '' });
  const box = h('div', { class: 'qb', id: 'qbGroups' });
  const preview = h('p', { class: 'qb-preview', id: 'qbPreview', 'aria-live': 'polite' });
  const code = h('code', { id: 'qbCode' });

  function valueInput(r, f, gi, ri) {
    const id = `qbValue-${gi}-${ri}`;
    const set = (v) => { r.value = v; refresh(); };
    if (NO_VALUE.has(r.op)) return h('span', { class: 'qb-novalue muted small' }, '—');
    if (r.op === 'BETWEEN') {
      const [a = '', b = ''] = String(r.value || '').split('@');
      const type = f?.type === 'glide_date_time' ? 'date' : 'text';
      const lo = h('input', { type, id, value: a, 'aria-label': 'Alt sınır', class: 'qb-half' });
      const hi = h('input', { type, id: `${id}-b`, value: b, 'aria-label': 'Üst sınır', class: 'qb-half' });
      const upd = () => set(`${lo.value}@${hi.value}`);
      lo.addEventListener('input', upd); hi.addEventListener('input', upd);
      return h('span', { class: 'qb-between' }, lo, h('span', { class: 'muted small' }, 've'), hi);
    }
    if (f?.type === 'boolean') {
      const s = h('select', { id, 'aria-label': 'Değer' }, h('option', { value: 'true' }, 'Evet'), h('option', { value: 'false' }, 'Hayır'));
      s.value = r.value || 'true';
      if (!r.value) r.value = 'true';
      s.addEventListener('change', () => set(s.value));
      return s;
    }
    if (f?.choices?.length) {
      const multi = r.op === 'IN' || r.op === 'NOT IN';
      const chosen = new Set(String(r.value || '').split(',').filter(Boolean));
      const s = h('select', { id, 'aria-label': 'Değer', multiple: multi || null, class: multi ? 'qb-multi' : null },
        multi ? null : h('option', { value: '' }, 'Seçin…'),
        f.choices.map((c) => h('option', { value: c.value, selected: chosen.has(c.value) }, c.label)));
      if (!multi) s.value = r.value || '';
      s.addEventListener('change', () => set(multi ? [...s.selectedOptions].map((o) => o.value).join(',') : s.value));
      return s;
    }
    const placeholder = r.op === 'INSUBNET' || r.op === 'NOTINSUBNET' ? '10.20 ya da 10.20.0.0/16 (virgülle birden çok)'
      : r.op === 'IN' || r.op === 'NOT IN' ? 'virgülle ayırın' : f?.type === 'glide_date_time' ? '' : 'değer';
    const inp = h('input', { type: f?.type === 'glide_date_time' ? 'date' : 'text', id, value: r.value || '', placeholder,
      'aria-label': 'Değer', maxlength: '500' });
    inp.addEventListener('input', () => { r.value = inp.value; refresh(false); });
    return inp;
  }

  function rowEl(r, gi, ri, g) {
    const f = byName[r.field];
    const fieldSel = h('select', { id: `qbField-${gi}-${ri}`, 'aria-label': 'Alan' }, h('option', { value: '' }, 'Alan seçin…'),
      all.map((x) => h('option', { value: x.name, selected: x.name === r.field }, x.label)));
    fieldSel.addEventListener('change', () => {
      r.field = fieldSel.value;
      r.op = opsFor(byName[r.field])[0];
      r.value = '';
      render();
      document.getElementById(`qbValue-${gi}-${ri}`)?.focus();
    });
    const ops = opsFor(f);
    if (r.field && !ops.includes(r.op)) r.op = ops[0];
    const opSel = h('select', { id: `qbOp-${gi}-${ri}`, 'aria-label': 'İşlem', disabled: !r.field || null },
      ops.map((o) => h('option', { value: o, selected: o === r.op }, OPS[o])));
    opSel.addEventListener('change', () => { r.op = opSel.value; if (NO_VALUE.has(r.op)) r.value = ''; render(); });
    const join = ri === 0 ? h('span', { class: 'qb-join muted small' }, 'Koşul') : (() => {
      const s = h('select', { class: 'qb-join', 'aria-label': 'Bağlaç', id: `qbJoin-${gi}-${ri}` },
        h('option', { value: 'and' }, 've'), h('option', { value: 'or' }, 'veya'));
      s.value = r.join;
      s.addEventListener('change', () => { r.join = s.value; refresh(); });
      return s;
    })();
    const del = h('button', { class: 'btn ghost small', type: 'button', 'aria-label': 'Koşulu kaldır', title: 'Koşulu kaldır',
      onclick: () => {
        g.rows.splice(ri, 1);
        if (!g.rows.length && model.groups.length > 1) model.groups.splice(gi, 1);
        if (!model.groups[0].rows.length) model.groups[0].rows.push({ join: 'and', field: '', op: '', value: '' });
        render();
      } }, '✕');
    return h('div', { class: 'qb-row' }, join, fieldSel, opSel, r.field ? valueInput(r, f, gi, ri) : h('span'), del);
  }

  function render() {
    clear(box);
    model.groups.forEach((g, gi) => {
      if (gi > 0) box.append(h('div', { class: 'qb-or' }, 'veya şunlar:'));
      box.append(h('div', { class: 'qb-group' }, g.rows.map((r, ri) => rowEl(r, gi, ri, g)),
        h('button', { class: 'btn ghost small', type: 'button', id: `qbAdd-${gi}`, onclick: () => {
          g.rows.push({ join: 'and', field: '', op: '', value: '' });
          render();
          document.getElementById(`qbField-${gi}-${g.rows.length - 1}`)?.focus();
        } }, '+ Koşul ekle')));
    });
    refresh();
  }

  function refresh() {
    const q = buildQuery(model);
    preview.textContent = q ? `Gösterilecek: ${describeQuery(q, fields)}.` : 'Koşul yok: bütün kayıtlar gösterilir.';
    code.textContent = q || '—';
  }

  const addGroup = h('button', { class: 'btn ghost small', type: 'button', id: 'qbAddGroup', onclick: () => {
    model.groups.push({ rows: [{ join: 'and', field: '', op: '', value: '' }] });
    render();
    document.getElementById(`qbField-${model.groups.length - 1}-0`)?.focus();
  } }, '+ Başka koşul grubu (veya)');
  const apply = h('button', { class: 'btn', type: 'button', id: 'qbApply', onclick: () => { const q = buildQuery(model); closeOverlay(); onApply(q); } }, 'Uygula');
  const reset = h('button', { class: 'btn secondary', type: 'button', id: 'qbClear', onclick: () => { closeOverlay(); onApply(''); } }, 'Süzgeci kaldır');
  render();
  dialog({
    title, wide: true,
    body: [
      h('p', { class: 'muted small' }, 'Aynı gruptaki koşullar "ve" ya da "veya" ile bağlanır; gruplar birbirine "veya" ile bağlanır. Göremediğiniz alanlar listede yoktur.'),
      box, addGroup, preview,
      h('details', { class: 'qb-sn' }, h('summary', {}, 'ServiceNow sorgusu'), h('p', { class: 'small' }, code),
        h('p', { class: 'muted small' }, 'Aynı sorgu ServiceNow uyumlu Table API\'de de çalışır (ağ işleçleri Evren ekidir).')),
    ],
    footer: [reset, h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), apply],
    focus: box.querySelector('select'),
  });
}

// ---------------------------------------------------------------------------------------------------- sütun seçici
/** ``fixed``: kaldırılamayan ilk sütun (ör. ad). ``extra``: sözlükte olmayan sütunlar ({name, label}). */
export function openColumnChooser({ fields, chosen, defaults, fixed = 'name', extra = [], max = 20, onApply }) {
  const all = [...extra, ...fields.filter((f) => f.name !== fixed)];
  const byName = Object.fromEntries([...extra, ...fields].map((f) => [f.name, f]));
  let cols = chosen.filter((c) => c !== fixed && byName[c]);
  const search = h('input', { type: 'search', id: 'colSearch', placeholder: 'Alan ara…', 'aria-label': 'Alan ara' });
  const chosenList = h('ol', { class: 'col-chosen', id: 'colChosen', 'aria-label': 'Seçili sütunlar' });
  const avail = h('div', { class: 'col-avail', id: 'colAvail', role: 'group', 'aria-label': 'Eklenebilecek alanlar' });
  const note = h('p', { class: 'muted small', id: 'colNote', 'aria-live': 'polite' });

  function move(i, d) {
    const j = i + d;
    if (j < 0 || j >= cols.length) return;
    [cols[i], cols[j]] = [cols[j], cols[i]];
    paint();
    document.getElementById(`colMove-${j}-${d < 0 ? 'up' : 'down'}`)?.focus();
  }
  function paint() {
    clear(chosenList).append(h('li', { class: 'col-fixed' }, h('span', {}, byName[fixed]?.label || 'Ad'), h('span', { class: 'muted small' }, 'sabit')),
      ...cols.map((c, i) => h('li', {}, h('span', {}, byName[c]?.label || c),
        h('span', { class: 'col-actions' },
          h('button', { class: 'btn ghost small', type: 'button', id: `colMove-${i}-up`, 'aria-label': `${byName[c]?.label || c} yukarı`, disabled: i === 0 || null, onclick: () => move(i, -1) }, '↑'),
          h('button', { class: 'btn ghost small', type: 'button', id: `colMove-${i}-down`, 'aria-label': `${byName[c]?.label || c} aşağı`, disabled: i === cols.length - 1 || null, onclick: () => move(i, 1) }, '↓'),
          h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `${byName[c]?.label || c} sütununu kaldır`, onclick: () => { cols.splice(i, 1); paint(); } }, '✕')))));
    const term = search.value.trim().toLocaleLowerCase('tr');
    clear(avail).append(...all.filter((f) => !term || f.label.toLocaleLowerCase('tr').includes(term) || f.name.includes(term)).slice(0, 200)
      .map((f) => {
        const cb = h('input', { type: 'checkbox', id: `colPick-${f.name}`, checked: cols.includes(f.name) });
        cb.addEventListener('change', () => {
          if (cb.checked) {
            if (cols.length >= max) { cb.checked = false; note.textContent = `En çok ${max} sütun seçilebilir.`; return; }
            cols.push(f.name);
          } else cols = cols.filter((c) => c !== f.name);
          note.textContent = '';
          paint();
          document.getElementById(`colPick-${f.name}`)?.focus();
        });
        return h('label', { class: 'choice', for: `colPick-${f.name}` }, cb, h('span', {}, f.label));
      }));
  }
  search.addEventListener('input', paint);
  paint();
  dialog({
    title: 'Sütunlar', wide: true,
    body: [h('div', { class: 'col-chooser' },
      h('div', {}, h('h3', { class: 'small' }, 'Listede (sırasıyla)'), chosenList),
      h('div', {}, h('h3', { class: 'small' }, 'Alan ekle'), search, avail, note))],
    footer: [
      h('button', { class: 'btn secondary', type: 'button', id: 'colDefault', onclick: () => { cols = defaults.filter((c) => c !== fixed); paint(); } }, 'Varsayılana dön'),
      h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'),
      h('button', { class: 'btn', type: 'button', id: 'colApply', onclick: () => { closeOverlay(); onApply([fixed, ...cols]); } }, 'Uygula'),
    ],
    focus: search,
  });
}

// ---------------------------------------------------------------------------------------------------- görünüm kaydı
export function openSaveView({ current, canShare, onSave }) {
  const name = h('input', { type: 'text', id: 'viewName', maxlength: '80', value: current?.can_edit ? current.name : '',
    placeholder: 'Ör. Üretim dışı Linux sunucular', 'aria-describedby': 'viewNameHelp' });
  const shared = canShare ? h('input', { type: 'checkbox', id: 'viewShared', checked: !!current?.shared && current?.can_edit }) : null;
  const overwrite = current?.can_edit ? h('input', { type: 'checkbox', id: 'viewOverwrite', checked: true }) : null;
  const error = h('p', { class: 'notice bad', id: 'viewError', role: 'alert', hidden: true });
  const save = h('button', { class: 'btn', type: 'button', id: 'viewSave' }, 'Kaydet');
  save.addEventListener('click', async () => {
    if (!name.value.trim()) { error.textContent = 'Görünüme bir ad verin.'; error.hidden = false; name.focus(); return; }
    save.disabled = true;
    try {
      await onSave({ name: name.value.trim(), shared: !!shared?.checked, overwrite: !!overwrite?.checked });
      closeOverlay();
    } catch (err) {
      error.textContent = err.message; error.hidden = false; save.disabled = false;
    }
  });
  name.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); save.click(); } });
  dialog({
    title: 'Görünümü kaydet',
    body: [
      h('label', { class: 'field', for: 'viewName' }, 'Ad'), name,
      h('p', { class: 'muted small', id: 'viewNameHelp' }, 'Sütunlar, süzgeç, sınıf, kapsam ve sıra birlikte kaydedilir.'),
      overwrite ? h('label', { class: 'choice', for: 'viewOverwrite' }, overwrite, h('span', {}, `"${current.name}" görünümünün üzerine yaz`)) : null,
      shared ? h('label', { class: 'choice', for: 'viewShared' }, shared, h('span', {}, 'Herkes görsün (paylaşılan görünüm)')) : null,
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
    focus: name,
  });
}
