// Referans verileri (C1.8b, F1-41, ADR-0090): destek grupları, konumlar, departmanlar, maliyet merkezleri ve şirketler.
// Kayıtlar ServiceNow'dan (referans kaynağı rolü) gelir; ServiceNow'da olmayanı Konfigürasyon yöneticisi burada elle ya
// da CSV ile girer. Yazma bir istektir (gerekçe zorunlu); satırı uzlaştırıcı yazar. ServiceNow'dan gelen satır burada
// değişmez, Evren satırını ServiceNow ezemez, aynı adla ikinci kayıt açılmaz. Kayıt silinmez; grup ve maliyet merkezi
// pasifleşir.
import { h, append, clear, dataTable, formatDateTime, kv, pill, section, tabs } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import { backend, refdataCreate, refdataHistory, refdataImport, refdataRows, refdataSummary, refdataUpdate } from '../lib/data.js';

const SLUG = {
  sys_user_group: 'destek-gruplari', cmn_location: 'konumlar', cmn_department: 'departmanlar',
  cmn_cost_center: 'maliyet-merkezleri', core_company: 'sirketler',
};
const BY_SLUG = Object.fromEntries(Object.entries(SLUG).map(([t, s]) => [s, t]));
// Bu tabloya başvuran CI alanları: "kullanan CI'lar" bağlantısı encoded query ile süzülmüş listeyi açar
const CI_FIELDS = {
  sys_user_group: ['support_group', 'assignment_group'], cmn_location: ['location'], cmn_department: ['department'],
  cmn_cost_center: ['cost_center'], core_company: ['company', 'manufacturer'],
};
const ACTION_TR = { create: 'Oluşturma', update: 'Değişiklik', deactivate: 'Pasifleştirme', activate: 'Etkinleştirme' };
const STATUS = { pending: ['Bekliyor', 'warn'], applied: ['Uygulandı', 'good'], rejected: ['Reddedildi', 'bad'] };
const PLAN = {
  create: ['Yeni', 'good'], update: ['Güncellenecek', ''], unchanged: ['Değişiklik yok', 'neutral'],
  servicenow: ['ServiceNow kaydı', 'neutral'], duplicate: ['Tekrar', 'warn'], invalid: ['Hatalı', 'bad'],
};
const PAGE = 50;
const MAX_BYTES = 1_000_000;
const num = (v) => Number(v).toLocaleString('tr-TR');

function errorBox(err) {
  return h('div', { class: 'notice bad', role: 'alert' }, err.message,
    err.details?.length ? h('ul', {}, err.details.map((d) => h('li', {}, d.hata || [d.source, d.alan].filter(Boolean).join(': ')))) : null);
}

function usedHref(table, sysId) {
  const q = CI_FIELDS[table].map((f, i) => `${i ? '^OR' : ''}${f}=${sysId}`).join('');
  return `#/ci/sorgu=${encodeURIComponent(q)}`;
}

function shownValue(f, row) {
  const v = row[f.name];
  if (f.type === 'bool') return v ? 'Evet' : 'Hayır';
  if (f.type === 'ref') return row[`${f.name}_display`] || (v ? '(bulunamadı)' : '—');
  return v || '—';
}

function statePills(row) {
  return [
    row.active === false ? pill('Pasif', 'neutral') : null,
    row.pending ? pill('İstek bekliyor', 'warn') : null,
    row.conflict ? pill('ServiceNow\'da da var', 'warn') : null,
  ].filter(Boolean);
}

/** Yeni kayıt ve düzenleme penceresi. Başvurular adla (kişi kullanıcı adıyla) girilir; gerekçe zorunludur. */
function openEditDialog(spec, row, onDone) {
  const editing = Boolean(row);
  const inputs = {};
  const body = [h('p', {}, editing
    ? `${spec.singular} Evren'de girilmiş; değişiklik uzlaştırıcıdan geçer ve geçmişte gerekçesiyle kalır.`
    : `${spec.singular} ServiceNow'da yoksa burada girin. Aynı adla ikinci kayıt açılmaz; ServiceNow'dan aynı ad sonradan gelirse kayıt işaretlenir.`)];
  for (const f of spec.fields) {
    const id = `ref-${f.name}`;
    if (f.type === 'bool') {
      inputs[f.name] = h('input', { type: 'checkbox', id, checked: editing ? Boolean(row[f.name]) : false });
      body.push(h('label', { class: 'check', for: id }, inputs[f.name], ` ${f.label}`));
      continue;
    }
    const value = editing ? (f.type === 'ref' ? row[`${f.name}_display`] || '' : row[f.name] || '') : '';
    inputs[f.name] = h('input', {
      type: f.type === 'email' ? 'email' : 'text', id, value, maxlength: f.name === 'name' ? '100' : '255',
      required: f.name === 'name', autocomplete: 'off', 'aria-describedby': f.type === 'ref' ? `${id}Help` : null,
    });
    body.push(h('label', { class: 'field', for: id }, f.name === 'name' ? `${f.label} (zorunlu)` : f.label), inputs[f.name]);
    if (f.type === 'ref') {
      body.push(h('p', { class: 'muted small', id: `${id}Help` }, f.ref_table === 'sys_user'
        ? 'Kişinin kullanıcı adı (ör. ayse.kaya). Boş bırakılırsa alan temizlenir.'
        : 'Var olan kaydın adı; bulunamazsa kaydedilmez. Boş bırakılırsa alan temizlenir.'));
    }
  }
  const reason = h('textarea', { id: 'refReason', rows: '2', maxlength: '2000', 'aria-describedby': 'refReasonHelp' });
  const out = h('div', { id: 'refEditResult', 'aria-live': 'polite' });
  const save = h('button', { class: 'btn', type: 'button', id: 'refSave' }, editing ? 'Değişikliği gönder' : 'Kaydı gönder');
  body.push(h('label', { class: 'field', for: 'refReason' }, 'Gerekçe'), reason,
    h('p', { class: 'muted small', id: 'refReasonHelp' }, 'Ör. "Yeni veri merkezi; ServiceNow\'a sonra eklenecek". En az 10 karakter; geçmişte saklanır.'), out);

  save.addEventListener('click', async () => {
    clear(out);
    const values = {};
    for (const f of spec.fields) {
      const el = inputs[f.name];
      const v = f.type === 'bool' ? el.checked : el.value.trim();
      if (!editing) {
        if (f.type === 'bool' ? v : v !== '') values[f.name] = v;
      } else {
        const before = f.type === 'bool' ? Boolean(row[f.name]) : (f.type === 'ref' ? row[`${f.name}_display`] || '' : row[f.name] || '');
        if (v !== before) values[f.name] = v;
      }
    }
    if (!editing && !values.name) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Ad zorunlu.'));
      inputs.name.focus();
      return;
    }
    if (editing && !Object.keys(values).length) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Değişen bir alan yok.'));
      return;
    }
    if (reason.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçeyi yazın (en az 10 karakter).'));
      reason.focus();
      return;
    }
    save.disabled = true;
    try {
      const res = editing
        ? await refdataUpdate(spec.table, row.sys_id, { values, reason: reason.value.trim() })
        : await refdataCreate(spec.table, { values, reason: reason.value.trim() });
      toast(res.message);
      closeOverlay();
      await onDone(res.sys_id);
    } catch (err) {
      save.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: editing ? `Düzenle · ${row.name}` : `Yeni ${spec.singular.toLocaleLowerCase('tr')}`,
    body,
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
    focus: inputs.name,
  });
}

/** Pasifleştirme ya da yeniden etkinleştirme (yalnız grup ve maliyet merkezi; kayıt silinmez). */
function openActiveDialog(spec, row, onDone) {
  const activate = row.active === false;
  const reason = h('textarea', { id: 'refActiveReason', rows: '2', maxlength: '2000' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: activate ? 'btn' : 'btn danger', type: 'button', id: 'refActiveGo' }, activate ? 'Etkinleştir' : 'Pasifleştir');
  go.addEventListener('click', async () => {
    clear(out);
    if (reason.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçe en az 10 karakter olmalı.'));
      reason.focus();
      return;
    }
    go.disabled = true;
    try {
      const res = await refdataUpdate(spec.table, row.sys_id, { active: activate, reason: reason.value.trim() });
      toast(res.message);
      closeOverlay();
      await onDone(row.sys_id);
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `${activate ? 'Etkinleştir' : 'Pasifleştir'} · ${row.name}`,
    body: [
      h('p', {}, activate ? 'Kayıt yeniden seçilebilir olur.'
        : `Pasif kayıt yeni seçimde sunulmaz; silinmez, geçmişi kalır.${row.used_by ? ` Bugün ${num(row.used_by)} CI bu kayda bağlı; önce onları başka kayda taşımanız önerilir.` : ''}`),
      h('label', { class: 'field', for: 'refActiveReason' }, 'Gerekçe'), reason, out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: reason,
  });
}

/** CSV ile toplu giriş: önizleme hiçbir şey yazmaz; uygulama yeni kayıtları ve Evren kayıtlarının değişikliklerini gönderir. */
function openImportDialog(spec, onDone) {
  const header = spec.fields.map((f) => f.label).join(';');
  const file = h('input', { type: 'file', id: 'refFile', accept: '.csv,text/csv,text/plain', 'aria-describedby': 'refFileHelp' });
  const reason = h('input', { type: 'text', id: 'refImportReason', maxlength: '2000', placeholder: 'Ör. 2026 konum envanteri, tesis yönetiminden' });
  const out = h('div', { id: 'refImportResult', 'aria-live': 'polite' });
  const previewBtn = h('button', { class: 'btn secondary', type: 'button', id: 'refPreview' }, 'Önizle');
  const applyBtn = h('button', { class: 'btn', type: 'button', id: 'refApply', disabled: true }, 'Uygula');
  const template = h('a', { class: 'btn ghost small', id: 'refTemplate', href: '#', download: `${SLUG[spec.table]}.csv` }, 'Boş şablonu indir');
  template.addEventListener('click', () => {
    template.href = URL.createObjectURL(new Blob([`﻿${header}\n`], { type: 'text/csv;charset=utf-8' }));
  });
  let text = '';
  async function run(apply) {
    clear(out);
    if (reason.value.trim().length < 10) throw new Error('Gerekçeyi yazın (en az 10 karakter).');
    if (!apply) {
      const f = file.files[0];
      if (!f) throw new Error('Bir CSV dosyası seçin.');
      if (f.size > MAX_BYTES) throw new Error('Dosya en çok 1 MB olabilir.');
      text = await f.text();
    }
    return refdataImport(spec.table, { csv: text, reason: reason.value.trim(), apply });
  }
  previewBtn.addEventListener('click', async () => {
    applyBtn.disabled = true;
    try {
      const p = await run(false);
      const c = p.counts;
      const todo = (c.create || 0) + (c.update || 0);
      const rows = [...p.rows].sort((a, b) => (a.action === 'create' || a.action === 'update' ? 1 : 0)
        - (b.action === 'create' || b.action === 'update' ? 1 : 0) || a.row - b.row).slice(0, 200);
      out.append(h('div', { id: 'refPreviewBox' },
        h('p', { class: 'small', role: 'status' }, h('strong', {}, `${num(p.total_rows)} satır · ${num(c.create || 0)} yeni · ${num(c.update || 0)} güncelleme`),
          ['servicenow', 'unchanged', 'duplicate', 'invalid'].filter((k) => c[k]).map((k) => ` · ${num(c[k])} ${PLAN[k][0].toLocaleLowerCase('tr')}`).join('')),
        h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Önizleme: satır başına sonuç' },
          h('thead', {}, h('tr', {}, ['Satır', 'Ad', 'Sonuç'].map((t) => h('th', { scope: 'col' }, t)))),
          h('tbody', {}, rows.map((r) => h('tr', {},
            h('td', {}, String(r.row)), h('td', {}, r.name || '—'),
            h('td', { class: 'small' }, pill(...PLAN[r.action]), r.errors.length ? ` ${r.errors.join(' · ')}` : '',
              r.action === 'update' ? ` ${Object.keys(r.values).map((k) => spec.fields.find((f) => f.name === k)?.label || k).join(', ')}` : ''))))))));
      applyBtn.disabled = todo === 0;
      applyBtn.textContent = `Uygula (${num(todo)} istek)`;
      if (todo) applyBtn.focus();
    } catch (err) {
      out.append(errorBox(err));
    }
  });
  applyBtn.addEventListener('click', async () => {
    applyBtn.disabled = true;
    previewBtn.disabled = true;
    try {
      const res = await run(true);
      out.append(h('div', { class: 'notice', role: 'status', id: 'refImportDone' }, h('strong', {}, res.message),
        ' Uzlaştırıcı birkaç saniye içinde yazar; ServiceNow kayıtları, tekrarlar ve hatalı satırlar atlandı.'));
      toast(res.message);
      await onDone();
    } catch (err) {
      previewBtn.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `${spec.label}: CSV ile yükle`,
    body: [
      h('p', {}, 'Önizleme hiçbir şey yazmaz. Yeni adlar eklenir, Evren\'de girilmiş kayıtların değişen alanları güncellenir; ServiceNow\'dan gelen kayıtlara dokunulmaz. Dosyanın tamamı tek seferde gönderilir.'),
      h('label', { class: 'field', for: 'refFile' }, 'CSV dosyası'), file,
      h('p', { class: 'muted small', id: 'refFileHelp' }, `Başlık satırı: ${header} (alan adları da olur: ${spec.fields.map((f) => f.name).join(', ')}). `,
        'Ayraç virgül ya da noktalı virgül; UTF-8; en çok 2000 satır. Başvurular adla yazılır; aynı dosyada önce gelen yeni kayıt sonrakinin üst kaydı olabilir. ', template),
      h('label', { class: 'field', for: 'refImportReason' }, 'Gerekçe'), reason,
      out,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Kapat'), previewBtn, applyBtn],
    focus: file,
    wide: true,
  });
}

function historyList(items) {
  if (!items.length) return h('p', { class: 'muted small' }, 'Evren\'de değişiklik isteği yok (kayıt ServiceNow\'dan geliyor ya da hiç değişmedi).');
  return h('ol', { class: 'mini', id: 'refHistory' }, items.map((x) => h('li', {},
    h('strong', {}, ACTION_TR[x.action] || x.action), ' ', pill(...STATUS[x.status]),
    ` · ${formatDateTime(x.requested_at)} · ${x.requested_by}`,
    x.changes.length ? h('div', { class: 'small' }, x.changes.map((c) => `${c.label}: ${c.value}`).join(' · ')) : null,
    h('div', { class: 'muted small' }, x.reason),
    x.result_note ? h('div', { class: 'small' }, x.result_note) : null)));
}

export async function renderRefdata(view, param) {
  setHeader({ title: 'Referans verileri', sub: 'Destek grupları, konumlar, departmanlar, maliyet merkezleri ve şirketler: CI\'ların başvurduğu kayıtlar.', crumbs: [['Yönetim', '#/yonetim'], ['Referans verileri']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Referans verileri canlı API ile çalışır.'));
    return {};
  }
  const state = { table: BY_SLUG[param] || 'sys_user_group', q: '', source: '', offset: 0 };
  let summary = null;
  let d = null;
  let table = null;
  let selected = null;
  const tabBox = h('div', { id: 'refTabs' });
  const note = h('div', { id: 'refNote' });
  const search = h('input', { type: 'search', id: 'refSearch', class: 'searchbar', placeholder: 'Adla ara', 'aria-label': 'Adla ara', maxlength: '100' });
  const srcSel = h('select', { id: 'refSource', 'aria-label': 'Kaynak' },
    h('option', { value: '' }, 'Bütün kaynaklar'), h('option', { value: 'evren' }, 'Evren\'de girilenler'), h('option', { value: 'servicenow' }, 'ServiceNow\'dan gelenler'));
  const actions = h('div', { class: 'filters', id: 'refActions' });
  const listBox = h('div', { id: 'refList' });
  const pager = h('div', { class: 'toolbar', id: 'refPager' });
  const status = h('p', { class: 'muted small', role: 'status', id: 'refStatus' });
  view.append(tabBox, note, h('div', { class: 'toolbar' }, h('div', { class: 'filters' }, search, srcSel), actions), status, listBox, pager);
  const spec = () => summary.tables.find((t) => t.table === state.table);
  const route = () => { const want = `#/referans-verileri/${SLUG[state.table]}`; if (location.hash !== want) history.replaceState(null, '', want); };

  async function openRow(row, opener) {
    selected = row.sys_id;
    table?.refreshSelection();
    const s = spec();
    const hist = h('div', {}, h('p', { class: 'muted small' }, 'Yükleniyor…'));
    const canEdit = summary.can_write && row.editable;
    openDetail({
      kicker: `${s.singular} · ${row.source_label}`, title: row.name, opener,
      onClose: () => { selected = null; table?.refreshSelection(); },
      body: [
        statePills(row).length ? h('p', {}, ...statePills(row).flatMap((p) => [p, ' '])) : null,
        row.conflict ? h('div', { class: 'notice warn', role: 'note', id: 'refConflict' }, h('strong', {}, 'ServiceNow\'da da var. '),
          'Aynı ad artık ServiceNow\'dan da geliyor. Bu kayda bağlı CI\'ları ServiceNow kaydına taşıyın (CI listesinde toplu güncelleme), sonra bu kaydı ',
          s.can_deactivate ? 'pasifleştirin.' : 'kullanılmaz bırakın; bu tabloda pasifleştirme yok.') : null,
        !row.editable ? h('p', { class: 'muted small' }, 'ServiceNow\'dan gelen kayıt: değişikliği ServiceNow\'da yapın, alımla gelir.') : null,
        kv([...s.fields.map((f) => [f.label, shownValue(f, row)]), ['Kaynak', row.source_label],
          ['Kullanan CI', row.used_by ? h('a', { href: usedHref(state.table, row.sys_id), id: 'refUsed' }, `${num(row.used_by)} CI'ı listele →`) : '0'],
          ['Son güncelleme', row.sys_updated_on ? formatDateTime(row.sys_updated_on) : '—']]),
        section('Geçmiş', hist),
      ],
      footer: canEdit ? [
        h('button', { class: 'btn', type: 'button', id: 'refEdit', onclick: () => openEditDialog(s, row, reload) }, 'Düzenle…'),
        s.can_deactivate ? h('button', { class: 'btn secondary', type: 'button', id: 'refActive', onclick: () => openActiveDialog(s, row, reload) },
          row.active === false ? 'Etkinleştir…' : 'Pasifleştir…') : null,
      ] : [],
    });
    try {
      const res = await refdataHistory(state.table, row.sys_id);
      if (hist.isConnected) clear(hist).append(historyList(res.items));
    } catch (err) {
      if (hist.isConnected) clear(hist).append(h('p', { class: 'muted small' }, err.message));
    }
  }

  // Yazma uzlaştırıcıdan geçer: istek hemen, satır birkaç saniye içinde görünür
  async function reload() {
    closeDetail({ silent: true });
    await loadAll();
    setTimeout(() => { if (listBox.isConnected) loadAll(); }, 2500);
  }

  function paintSummary() {
    const s = spec();
    clear(tabBox).append(tabs(summary.tables.map((t) => ({ id: t.table, label: t.label, count: t.total })), state.table, (id) => {
      Object.assign(state, { table: id, offset: 0 });
      closeDetail({ silent: true });
      route();
      loadAll();
    }, 'Referans tabloları'));
    append(clear(note), [
      h('p', { class: 'small' }, summary.note, ' ', s.can_deactivate ? 'Kayıt silinmez; pasifleşir.' : 'Kayıt silinmez.',
        ' Kişiler: ', h('a', { href: '#/kullanicilar', id: 'refPeople' }, 'Kullanıcılar ve Roller →')),
      s.conflicts ? h('div', { class: 'notice warn', role: 'note', id: 'refConflicts' }, h('strong', {}, `${num(s.conflicts)} Evren kaydı ServiceNow'da da var. `),
        'Bağlı CI\'ları ServiceNow kaydına taşıyıp Evren kaydını bırakın; "ServiceNow\'da da var" işaretli satırlara bakın.') : null,
      s.pending ? h('p', { class: 'muted small', id: 'refPending' }, `${num(s.pending)} istek uzlaştırıcıda bekliyor.`) : null,
    ]);
    append(clear(actions), summary.can_write ? [
      h('button', { class: 'btn', type: 'button', id: 'refNew', onclick: () => openEditDialog(s, null, reload) }, `Yeni ${s.singular.toLocaleLowerCase('tr')}…`),
      h('button', { class: 'btn secondary', type: 'button', id: 'refImport', onclick: () => openImportDialog(s, reload) }, 'CSV ile yükle…'),
    ] : [h('span', { class: 'muted small' }, 'Giriş Konfigürasyon yöneticisindedir.')]);
  }

  function paintRows() {
    const s = spec();
    const cols = [
      { key: 'name', label: 'Ad', render: (r) => [h('strong', {}, r.name), r.full_name && r.full_name !== r.name ? h('div', { class: 'cell-sub' }, r.full_name) : null] },
      ...s.fields.filter((f) => !['name', 'full_name'].includes(f.name)).slice(0, 3)
        .map((f) => ({ key: f.name, label: f.label, sortValue: (r) => shownValue(f, r), render: (r) => shownValue(f, r) })),
      { key: 'source', label: 'Kaynak', render: (r) => pill(r.source_label, r.source === 'evren' ? '' : 'neutral') },
      { key: 'used_by', label: 'Kullanan CI', num: true, sortValue: (r) => String(r.used_by).padStart(9, '0'), render: (r) => num(r.used_by) },
      { key: 'state', label: 'Durum', sortable: false, render: (r) => (statePills(r).length ? statePills(r).flatMap((p) => [p, ' ']) : '—') },
    ];
    table = dataTable({
      label: s.label, rows: d.items, idOf: (r) => r.sys_id, selectedId: () => selected, onOpen: (r, tr) => openRow(r, tr),
      empty: state.q || state.source ? 'Bu süzgeçle kayıt yok.' : 'Bu tabloda kayıt yok.', columns: cols,
    });
    clear(listBox).append(table);
    const from = d.total ? state.offset + 1 : 0;
    const to = state.offset + d.items.length;
    status.textContent = `${num(d.total)} kayıt${d.total ? ` · ${num(from)}–${num(to)} gösteriliyor` : ''}.`;
    append(clear(pager), d.total > PAGE ? [
      h('button', { class: 'btn secondary small', type: 'button', id: 'refPrev', disabled: state.offset === 0,
        onclick: () => { state.offset = Math.max(0, state.offset - PAGE); loadRows(); } }, '← Önceki'),
      h('button', { class: 'btn secondary small', type: 'button', id: 'refNext', disabled: to >= d.total,
        onclick: () => { state.offset += PAGE; loadRows(); } }, 'Sonraki →'),
    ] : []);
  }

  async function loadRows() {
    try {
      d = await refdataRows(state.table, { q: state.q, source: state.source, offset: state.offset, limit: PAGE });
    } catch (err) {
      clear(listBox).append(errorBox(err));
      return;
    }
    paintRows();
  }

  async function loadAll() {
    try {
      summary = await refdataSummary();
    } catch (err) {
      clear(listBox).append(errorBox(err));
      return;
    }
    paintSummary();
    await loadRows();
  }

  let timer = null;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.q = search.value.trim(); state.offset = 0; loadRows(); }, 250);
  });
  srcSel.addEventListener('change', () => { state.source = srcSel.value; state.offset = 0; loadRows(); });
  route();
  await loadAll();
  return {};
}
