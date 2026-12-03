// Seçim listesi yönetimi (C1.8b, F1-41, ADR-0090): Veri modeli → Değerler'den değer ekleme, Türkçe etiket ve sıra,
// kullanımdan kaldırma ve eşlenen eski değerler. Kod (ServiceNow'da saklanan değer) ve üst değer değişmez; anlamı aynı
// kalır. Akış ilişki ve kural değişikliğiyle aynı: "Etkiyi gör" (doğrulama + CMDB'de sayım, yazmaz) → "Taslak oluştur"
// (değişiklik seti) → başka biri onaylar ve yayımlar (kural 6). Liste dışı değerler penceresi kaynakların gönderdiği
// serbest metni listeye eşler ya da yeni değer olarak ekler. Evren'in serbest metin alanı (u_) seçim listesine çevrilir
// (M1.5, F1-48): bugünkü yazımlar listeye değer olur ya da bir değere eşlenir; boş bırakılan yazım liste dışı kalır.
import { h, clear, fold, formatNumber } from '../lib/dom.js';
import { choiceUnlisted, validateChangeSet } from '../lib/data.js';
import { openFlow } from './rule-edit.js';
import { slug } from './schema-wizard.js';

function impactBox(res) {
  if (!res.ok) {
    return h('div', { class: 'notice bad', role: 'alert', id: 'rulePreviewErrors' },
      h('strong', {}, 'Bu değişiklik kurallara uymuyor. '), h('ul', {}, res.errors.map((e) => h('li', {}, e))));
  }
  const items = res.impact || [];
  const high = items.some((i) => i.high);
  return h('div', { class: high ? 'notice warn' : 'notice', id: 'rulePreviewResult', role: 'status' },
    h('ul', { class: 'mini', id: 'rulePreviewNotes' }, items.flatMap((i) => [i.change, ...(i.notes || [])].filter(Boolean))
      .map((n) => h('li', {}, n))),
    high ? h('p', { class: 'small' }, h('strong', {}, 'Yüksek etki: '), 'onaylayan kişi gerekçe yazmadan onaylayamaz.') : null);
}

const flow = (spec, opener) => openFlow({ preview: validateChangeSet, render: impactBox,
  done: 'Seçim listesi değişikliği taslak olarak kaydedildi.', ...spec }, {}, opener);

function field(label, input, hint) {
  return h('label', { class: 'field' }, h('span', {}, label), input, hint ? h('span', { class: 'cell-sub' }, hint) : null);
}

const lines = (text) => [...new Set(text.split('\n').map((x) => x.trim()).filter(Boolean))];

/** Listeye yeni değer: kod, Türkçe etiket, (bağımlı listede) üst değer, sıra. */
export function addChoice({ list, parent, opener }) {
  const value = h('input', { type: 'text', id: 'chValue', maxlength: '100', autocomplete: 'off', 'aria-label': 'Değer (kod)',
    placeholder: 'Ör. Rack' });
  const label = h('input', { type: 'text', id: 'chLabel', maxlength: '80', 'aria-label': 'Türkçe etiket', placeholder: 'Ör. Kabin' });
  const parentSel = parent ? h('select', { id: 'chParent', 'aria-label': parent.label_tr },
    h('option', { value: '' }, 'Seçin…'),
    parent.values.filter((v) => !v.inactive).map((v) => h('option', { value: v.value }, v.label_tr))) : null;
  flow({
    title: `Değer ekle: ${list.label_tr}`,
    intro: 'Kod kayıtlarda ve ServiceNow\'da saklanan değerdir; sonradan değişmez. Etiket ve sıra sonra değiştirilebilir.',
    fields: [field('Değer (kod)', value, 'ServiceNow\'daki değerle aynı yazın (ör. Rack).'), field('Türkçe etiket', label),
      parentSel ? field(`Üst değer (${parent.label_tr})`, parentSel) : null].filter(Boolean),
    read: () => {
      const v = value.value.trim();
      const l = label.value.trim();
      if (!v || !l) return { error: 'Değer ve Türkçe etiket zorunlu.' };
      if (parentSel && !parentSel.value) return { error: `${parent.label_tr} seçin.` };
      const payload = { value: v, label_tr: l };
      if (parentSel) payload.dependent_value = parentSel.value;
      return { change: { op: 'add_choice', table: list.table, element: list.element, payload },
        name: `${list.label_tr}: "${v}" ekle`.slice(0, 120) };
    },
    focus: value,
  }, opener);
}

/** Değeri düzenle: Türkçe etiket, sıra, kullanımdan kaldır / yeniden aç, eşlenen eski değerler. */
export function editChoice({ list, value: v, opener }) {
  const label = h('input', { type: 'text', id: 'chLabel', maxlength: '80', value: v.label_tr, 'aria-label': 'Türkçe etiket' });
  const seq = h('input', { type: 'number', id: 'chSeq', min: '0', max: '100000', step: '10', inputmode: 'numeric',
    value: String(v.sequence ?? ''), 'aria-label': 'Sıra' });
  const inactive = h('input', { type: 'checkbox', id: 'chInactive', checked: !!v.inactive });
  const aliases = h('textarea', { id: 'chAliases', rows: '3', 'aria-label': 'Eşlenen eski değerler' }, (v.aliases || []).join('\n'));
  flow({
    title: `Değeri düzenle: ${v.label_tr} (${v.value})`,
    intro: 'Kod değişmez: kayıtlarda, ServiceNow replikasında ve kurallarda anlamı aynı kalır.',
    fields: [field('Türkçe etiket', label), field('Sıra', seq, 'Küçük sayı önce gösterilir.'),
      h('label', { class: 'check', for: 'chInactive' }, inactive,
        ' Kullanımdan kaldır (kayıtlarda kalır, yeni seçimde sunulmaz)'),
      field('Eşlenen eski değerler', aliases, 'Her satıra bir yazım. Kaynak bu metni gönderirse bu değere çevrilir.')],
    read: () => {
      const payload = { value: v.value };
      const l = label.value.trim();
      if (!l) return { error: 'Türkçe etiket boş olamaz.' };
      if (l !== v.label_tr) payload.label_tr = l;
      if (seq.value !== '' && Number(seq.value) !== Number(v.sequence)) {
        const n = Number(seq.value);
        if (!Number.isInteger(n) || n < 0 || n > 100000) return { error: 'Sıra 0–100000 arası tam sayı olmalı.' };
        payload.sequence = n;
      }
      if (inactive.checked !== !!v.inactive) payload.inactive = inactive.checked;
      const al = lines(aliases.value);
      if (JSON.stringify(al) !== JSON.stringify(v.aliases || [])) payload.aliases = al;
      if (Object.keys(payload).length === 1) return { error: 'Değişiklik yok.' };
      return { change: { op: 'modify_choice', table: list.table, element: list.element, payload },
        name: `${list.label_tr}: "${v.value}" değişikliği`.slice(0, 120) };
    },
    focus: label,
  }, opener);
}

/** Liste dışı değerler: kaynakların gönderdiği serbest metni bir liste değerine eşle ya da yeni değer olarak ekle. */
export async function mapUnlisted({ list, parent, opener }) {
  const data = await choiceUnlisted(list.table, list.element);
  if (!data) return;
  const byValue = Object.fromEntries(list.values.map((x) => [x.value, x]));
  const pLabel = (pv) => parent?.values.find((x) => x.value === pv)?.label_tr || pv;
  const NEW = '__yeni__';
  const rows = data.values.map((u, i) => {
    const opts = list.values.filter((x) => !x.inactive)
      .map((x) => h('option', { value: x.value }, parent ? `${pLabel(x.dependent_value)} › ${x.label_tr}` : x.label_tr));
    const canAdd = !parent || (u.parent && parent.values.some((p) => p.value === u.parent));
    const sel = h('select', { id: `chMap-${i}`, 'aria-label': `"${u.value}" için eşleme` },
      h('option', { value: '' }, 'Dokunma'), opts,
      canAdd ? h('option', { value: NEW }, parent ? `Yeni değer olarak ekle (${pLabel(u.parent)} altında)` : 'Yeni değer olarak ekle') : null);
    if (u.suggestion && byValue[u.suggestion]) sel.value = u.suggestion;
    return { u, sel };
  });
  const table = rows.length
    ? h('div', { class: 'tablewrap' }, h('table', { class: 'table compact', 'aria-label': 'Liste dışı değerler', id: 'chUnlisted' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Kaynaktaki yazım'), h('th', { class: 'num' }, 'CI'),
        parent ? h('th', {}, parent.label_tr) : null, h('th', {}, 'Ne yapılsın?'))),
      h('tbody', {}, rows.map(({ u, sel }) => h('tr', {}, h('td', { class: 'mono' }, u.value), h('td', { class: 'num' }, formatNumber(u.count)),
        parent ? h('td', {}, u.parent ? pLabel(u.parent) : '—') : null, h('td', {}, sel))))))
    : h('p', { class: 'notice good' }, 'Liste dışı değer yok: CMDB\'deki bütün değerler listede.');
  const inUse = data.inactive_in_use.length
    ? h('p', { class: 'small muted' }, 'Kullanımdan kaldırılmış ama CI\'da duran: ',
      data.inactive_in_use.map((x) => `${x.label} (${formatNumber(x.count)})`).join(', '), '.')
    : null;
  flow({
    title: `Liste dışı değerler: ${list.label_tr}`,
    intro: `${formatNumber(data.unlisted_cis)} CI'da listede olmayan ${formatNumber(data.total_values)} yazım var. `
      + 'Eşlediğiniz yazım dağıtımdan sonra liste değerine çevrilir; kaynak aynı yazımı gönderdikçe çevrilmeye devam eder.',
    fields: [table, inUse].filter(Boolean),
    read: () => {
      const add = new Map();
      const changes = [];
      for (const { u, sel } of rows) {
        if (!sel.value) continue;
        if (sel.value === NEW) {
          const payload = { value: u.value, label_tr: u.value };
          if (parent) payload.dependent_value = u.parent;
          changes.push({ op: 'add_choice', table: list.table, element: list.element, payload });
        } else {
          add.set(sel.value, [...(add.get(sel.value) || []), u.value]);
        }
      }
      for (const [target, raw] of add) {
        const cur = byValue[target].aliases || [];
        changes.push({ op: 'modify_choice', table: list.table, element: list.element,
          payload: { value: target, aliases: [...new Set([...cur, ...raw])] } });
      }
      if (!changes.length) return { error: 'Eşlenecek ya da eklenecek değer seçin.' };
      return { changes, name: `${list.label_tr}: liste dışı değerlerin eşlenmesi`.slice(0, 120) };
    },
    focus: rows[0]?.sel,
  }, opener);
}

/** Seçim listesine çevrilebilen alanlar: Evren'in u_ önekli metin alanı (JSONB), seçim listesi değil, kullanımda. */
export function convertibleFields(classes) {
  return classes.flatMap((c) => (c.fields || []).filter((f) => f.name.startsWith('u_') && (f.type || 'string') === 'string'
    && f.storage === 'jsonb' && !f.choice && !f.deprecated)
    .map((f) => ({ table: c.name, element: f.name, label_tr: f.label_tr, class_label: c.label_tr })));
}

/** Serbest metni seçim listesine çevir: alan → bugünkü yazımlar → her yazımın liste değeri (aynı yazılanlar birleşir). */
export function convertToChoice({ fields, opener }) {
  const sel = h('select', { id: 'chConvField', 'aria-label': 'Çevrilecek alan' }, h('option', { value: '' }, 'Alan seçin…'),
    fields.map((f, i) => h('option', { value: String(i) }, `${f.class_label} › ${f.label_tr} (${f.element})`)));
  const box = h('div', { id: 'chConvValues', 'aria-live': 'polite' });
  let rows = [];
  let current = null;
  sel.addEventListener('change', async () => {
    rows = [];
    current = fields[Number(sel.value)] || null;
    clear(box);
    if (!current) return;
    box.append(h('p', { class: 'muted small' }, 'Bugünkü yazımlar okunuyor…'));
    const data = await choiceUnlisted(current.table, current.element);
    clear(box);
    if (!data || !data.values.length) {
      box.append(h('p', { class: 'notice', id: 'chConvEmpty' }, 'Bu alanda henüz değer yok. Çevirdikten sonra değerleri Değer listeleri\'nden ekleyin.'));
      return;
    }
    const first = new Map(); // aynı yazım (büyük/küçük harf, Türkçe harf) ilk görülen biçimiyle önerilir
    rows = data.values.map((u, i) => {
      const k = fold(u.value);
      if (!first.has(k)) first.set(k, u.value);
      const inp = h('input', { type: 'text', id: `chConv-${i}`, maxlength: '80', value: first.get(k), autocomplete: 'off',
        'aria-label': `"${u.value}" hangi liste değeri olsun?` });
      return { u, inp };
    });
    box.append(...[
      h('p', { class: 'small', id: 'chConvSummary' }, `${formatNumber(data.unlisted_cis)} CI'da ${formatNumber(data.total_values)} farklı yazım var. `
        + 'Aynı değeri yazdığınız yazımlar tek liste değeri olur; boş bıraktığınız yazım liste dışı kalır (silinmez).'),
      h('div', { class: 'tablewrap' }, h('table', { class: 'table compact', 'aria-label': 'Bugünkü yazımlar', id: 'chConvTable' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Bugünkü yazım'), h('th', { class: 'num' }, 'CI'), h('th', {}, 'Liste değeri'))),
        h('tbody', {}, rows.map(({ u, inp }) => h('tr', {}, h('td', { class: 'mono' }, u.value),
          h('td', { class: 'num' }, formatNumber(u.count)), h('td', {}, inp)))))),
      data.total_values > data.values.length
        ? h('p', { class: 'muted small' }, `En sık ${formatNumber(data.values.length)} yazım gösteriliyor; kalanlar liste dışı kalır, sonra eşlenir.`) : null,
    ].filter(Boolean));
  });
  flow({
    title: 'Metin alanını seçim listesine çevir',
    intro: 'Yalnız Evren\'in kendi alanları (u_) çevrilir; ServiceNow alanının tipi değişmez. Yazımlar silinmez: listeye alınanlar '
      + 've eşlenenler dağıtımdan sonra liste değerine çevrilir. Seçim listesi sonradan kaldırılamaz.',
    fields: [field('Alan', sel, 'Serbest metin olarak tutulan, tekrar eden değerler (ör. bulunduğu yer, kullanım şekli).'), box],
    read: () => {
      if (!current) return { error: 'Çevrilecek alanı seçin.' };
      const groups = new Map();
      for (const { u, inp } of rows) {
        const t = inp.value.trim();
        if (!t) continue;
        const k = fold(t);
        if (!groups.has(k)) groups.set(k, { label: t, raws: [] });
        groups.get(k).raws.push(u.value);
      }
      const changes = [{ op: 'modify_field', table: current.table, element: current.element, payload: { choice: true } }];
      const used = new Set();
      for (const { label, raws } of groups.values()) {
        const base = slug(label, 40) || label;
        let code = base;
        for (let n = 2; used.has(code); n += 1) code = `${base}_${n}`;
        used.add(code);
        changes.push({ op: 'add_choice', table: current.table, element: current.element, payload: { value: code, label_tr: label } });
        const aliases = [...new Set(raws.filter((r) => r !== code))];
        if (aliases.length) {
          changes.push({ op: 'modify_choice', table: current.table, element: current.element, payload: { value: code, aliases } });
        }
      }
      return { changes, name: `${current.label_tr}: seçim listesine çevir`.slice(0, 120) };
    },
    focus: sel,
  }, opener);
}
