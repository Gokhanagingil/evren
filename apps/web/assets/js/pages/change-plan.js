// Değişiklik planı taslağı (Z1.10, F3-09, ADR-0075): henüz açılmamış bir değişiklik için CI'lar, pencere ve tür seçilir;
// Evren etki, risk, onay, zamanlama, uygulama sırası, ön kontroller, bildirim, doğrulama ve bilmediklerini kurallı olarak
// yazar. Hiçbir kayıt değişmez, ServiceNow'a yazılmaz; ServiceNow planlama alanlarına kopyalanacak metin de verilir.
// Uygulama adımlarını ve geri dönüşü değişikliği yapan ekip yazar: Evren uydurmaz. Yapay zekâ kullanılmaz.
import { h, append, clear, fromIstanbulInput, pill, section } from '../lib/dom.js';
import { setHeader, toast } from '../lib/shell.js';
import { backend, changePlan, ciDetail, ciSearch } from '../lib/data.js';

const TONE = { bad: 'bad', warn: 'warn', good: 'good', info: 'info', neutral: 'neutral' };
const RISK_TONE = { high: 'bad', medium: 'warn', low: 'good' };
const TYPES = [['normal', 'Normal'], ['standard', 'Standart (önceden onaylı)'], ['emergency', 'Acil']];
const MAX = 20;

function itemList(s) {
  return h('ul', { class: 'mini plan-list', id: `plan-${s.id}`, 'aria-label': s.title }, s.items.map((i) => h('li', {},
    i.check ? h('div', { class: 'pills' }, pill('Yapılacak', 'info')) : null,
    h('span', { class: `plan-text tone-${TONE[i.tone] || 'neutral'}` }, i.text))));
}

async function copy(text, field) {
  try {
    await navigator.clipboard.writeText(text);
    toast('Metin panoya kopyalandı.');
  } catch {
    if (field) { field.focus(); field.select(); }
    toast('Kopyalanamadı; seçili metni kopyalayın.');
  }
}

export async function renderChangePlan(view, param) {
  setHeader({ title: 'Değişiklik planı taslağı', sub: 'Açmadan önce: etki, risk, onay, zamanlama ve kontroller.',
    crumbs: [['Değişiklikler', '#/degisiklikler'], ['Plan taslağı']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Plan taslağı canlı ilişki grafından ve değişiklik politikasından hesaplanır; yalnız canlı API\'de çalışır.'));
    return {};
  }
  const chosen = new Map();
  const intro = h('p', { class: 'muted' }, 'Değişikliğin CI\'larını, planlanan pencereyi ve türünü seçin. Evren kesilecek ve kapasite '
    + 'kaybıyla çalışacak hizmetleri (değişiklik sırasında CI\'lar erişilemez varsayımıyla), riski ve gerekçesini, gereken onayı, '
    + 'dondurma dönemi ve çakışan değişiklikleri, kümelerde uygulama sırasını ve ön kontrolleri yazar. Hiçbir kayıt değişmez. '
    + 'Uygulama adımlarını ve geri dönüşü değişikliği yapan ekip yazar.');
  const input = h('input', { type: 'search', class: 'searchbar', id: 'planSearch', placeholder: 'CI adı (en az 2 harf)',
    'aria-label': 'Değişikliğe CI ekle', autocomplete: 'off' });
  const results = h('ul', { class: 'mini', id: 'planSearchResults', 'aria-label': 'Arama sonuçları' });
  const chips = h('div', { class: 'pills', id: 'planChosen', 'aria-live': 'polite', 'aria-label': 'Değişikliğin CI\'ları' });
  const start = h('input', { type: 'datetime-local', id: 'planStart', 'aria-label': 'Pencere başlangıcı' });
  const end = h('input', { type: 'datetime-local', id: 'planEnd', 'aria-label': 'Pencere bitişi' });
  const kind = h('select', { id: 'planType', 'aria-label': 'Değişiklik türü' }, TYPES.map(([v, l]) => h('option', { value: v }, l)));
  const title = h('input', { type: 'text', id: 'planTitle', maxlength: 120, placeholder: 'Kısa açıklama (isteğe bağlı)',
    'aria-label': 'Değişikliğin kısa açıklaması' });
  const run = h('button', { class: 'btn primary', type: 'button', id: 'planRun' }, 'Taslak oluştur');
  const reset = h('button', { class: 'btn ghost', type: 'button', id: 'planClear' }, 'Temizle');
  const status = h('p', { class: 'muted small', id: 'planStatus', 'aria-live': 'polite' });
  const out = h('div', { id: 'planResult' });
  const field = (label, el) => h('div', { class: 'field-block' }, h('label', { class: 'field', for: el.id }, label), el);
  append(view, [intro,
    h('div', { class: 'toolbar' }, input),
    results, chips,
    h('div', { class: 'form-grid plan-form' }, field('Başlangıç', start), field('Bitiş', end), field('Tür', kind), field('Açıklama', title)),
    h('div', { class: 'link-actions' }, run, reset),
    status, out]);

  function paintChips() {
    clear(chips);
    if (!chosen.size) { chips.append(h('span', { class: 'muted small' }, 'Henüz CI seçilmedi.')); return; }
    chosen.forEach((name, id) => chips.append(h('button', { class: 'btn secondary small', type: 'button',
      'aria-label': `${name} değişiklikten çıkar`, onclick: () => { chosen.delete(id); paintChips(); input.focus(); } }, `${name} ×`)));
  }
  function add(id, name) {
    if (chosen.size >= MAX) { status.textContent = `Bir taslakta en çok ${MAX} CI olabilir.`; return; }
    chosen.set(id, name);
    paintChips();
    input.value = '';
    clear(results);
    input.focus();
  }
  let typing = null;
  input.addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(async () => {
      const q = input.value.trim();
      if (q.length < 2) { clear(results); return; }
      const items = await ciSearch({ q, limit: 8 }).then((r) => r.items).catch(() => null);
      if (items === null) { clear(results).append(h('li', { class: 'muted' }, 'Arama yapılamadı.')); return; }
      clear(results).append(...items.map((c) => h('li', {},
        h('button', { class: 'btn ghost small', type: 'button', disabled: chosen.has(c.sys_id), onclick: () => add(c.sys_id, c.name) }, c.name),
        h('span', { class: 'cell-sub' }, ` ${c.class_label}`))));
      if (!items.length) results.append(h('li', { class: 'muted' }, 'Eşleşen kayıt yok.'));
    }, 250);
  });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') { input.value = ''; clear(results); }
    if (ev.key === 'Enter') { ev.preventDefault(); results.querySelector('button:not([disabled])')?.click(); }
  });

  function paint(d) {
    const sn = Object.entries(d.servicenow_fields).map(([key, label]) => {
      const area = h('textarea', { class: 'plan-copy', rows: 6, readonly: true, id: `planSn-${key}`,
        'aria-label': `ServiceNow ${label} (${key})` });
      area.value = d.servicenow[key];
      return h('div', { class: 'plan-sn' },
        h('div', { class: 'plan-sn-head' }, h('strong', {}, label), h('code', {}, key),
          h('button', { class: 'btn ghost small', type: 'button', onclick: () => copy(area.value, area) }, 'Kopyala')),
        area);
    });
    const all = h('textarea', { class: 'plan-copy', rows: 12, readonly: true, id: 'planText', 'aria-label': 'Taslağın tamamı (düz metin)' });
    all.value = d.text;
    append(clear(out), [
      h('h2', { class: 'plan-title', id: 'planTitleOut', tabindex: '-1' }, d.title),
      h('div', { class: 'pills' }, pill(`Risk ${d.risk.level_tr.toLocaleLowerCase('tr')}`, RISK_TONE[d.risk.level] || 'neutral'),
        pill(d.type_label, 'neutral'), d.approval.required ? pill('Onay gerekir', 'warn') : pill('Onay gerekmez', 'good'),
        d.suggested_window ? pill('Pencere önerisi var', 'info') : null),
      h('div', { class: `notice ${d.risk.level === 'high' ? 'warn' : ''}`.trim(), id: 'planSummary', role: 'status' }, d.summary),
      ...d.sections.map((s) => section(s.title, itemList(s))),
      d.notify.length ? null : h('p', { class: 'muted small' }, 'Bildirilecek grup bulunamadı: destek grubu ve sahip alanları boş.'),
      section('ServiceNow\'a aktarım',
        h('p', { class: 'muted small' }, 'Evren ServiceNow\'a yazmaz. Değişikliği açarken bu metinleri planlama alanlarına kopyalayın; '
          + 'köşeli parantezli yerleri ekip doldurur.'),
        ...sn,
        h('details', { class: 'inherited' }, h('summary', {}, 'Taslağın tamamı (düz metin)'), all,
          h('button', { class: 'btn secondary small', type: 'button', id: 'planCopyAll', onclick: () => copy(all.value, all) }, 'Tamamını kopyala'))),
      h('p', { class: 'muted small' }, d.message),
    ]);
  }

  reset.addEventListener('click', () => {
    chosen.clear();
    start.value = '';
    end.value = '';
    kind.value = 'normal';
    title.value = '';
    clear(out);
    paintChips();
    status.textContent = 'Taslak temizlendi.';
    if (location.hash !== '#/degisiklik-plani') history.replaceState(null, '', '#/degisiklik-plani');
    input.focus();
  });

  run.addEventListener('click', async () => {
    if (!chosen.size) { status.textContent = 'En az bir CI seçin.'; input.focus(); return; }
    // Arayüz bütün saatleri İstanbul saatiyle gösterir ve girdiyi öyle okur
    const s = start.value ? fromIstanbulInput(start.value) : null;
    const e = end.value ? fromIstanbulInput(end.value) : null;
    if ((s === null) !== (e === null)) { status.textContent = 'Başlangıç ve bitişi birlikte girin ya da ikisini de boş bırakın.'; return; }
    run.disabled = true;
    status.textContent = 'Taslak hazırlanıyor…';
    try {
      const d = await changePlan({ cis: [...chosen.keys()], start: s, end: e, type: kind.value, title: title.value.trim() });
      status.textContent = '';
      paint(d);
      out.querySelector('#planTitleOut')?.focus();
    } catch (err) {
      clear(out).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      status.textContent = '';
    } finally {
      run.disabled = false;
    }
  });

  paintChips();
  if (param && /^[0-9a-f]{32}$/.test(param)) {
    const c = await ciDetail(param).catch(() => null);
    if (c) add(c.sys_id, c.name);
  }
  return {};
}
