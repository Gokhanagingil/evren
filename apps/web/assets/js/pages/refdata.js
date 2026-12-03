// Referans verileri (C1.8b, ADR-0090; M1.1, ADR-0098): destek grupları, konumlar, departmanlar, maliyet merkezleri ve
// şirketler. Ana veri Evren'de oluşturulmaz ve değiştirilmez (kural 13): grup, şirket, departman ve maliyet merkezi
// yetkili kaynağından gelir, burada salt okunurdur. Tek istisna konumdur: Konfigürasyon yöneticisi elle ya da CSV ile
// girer, isteği açan değil başka bir yönetici onaylar (dört göz), satırı uzlaştırıcı yazar. ServiceNow'dan gelen konum
// onaylı ilk düzenlemede Evren'e devralınır. ADR-0090 döneminden kalan Evren satırı yalnız pasifleşir. Kayıt silinmez.
import { h, append, clear, dataTable, formatDateTime, kv, pill, section, tabs } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import {
  backend, refdataAlias, refdataCreate, refdataDecide, refdataDuplicates, refdataDuplicatesCsvUrl, refdataHistory, refdataImport,
  refdataMembers, refdataRequests, refdataRows, refdataSummary, refdataUnalias, refdataUpdate,
} from '../lib/data.js';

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
const ACTION_TR = {
  create: 'Oluşturma', update: 'Değişiklik', deactivate: 'Pasifleştirme', activate: 'Etkinleştirme',
  alias: 'Kanonik kayda eşleme', unalias: 'Eşlemeyi kaldırma',
};
const STATUS_TONE = { proposed: 'warn', pending: 'warn', applied: 'good', rejected: 'bad', declined: 'bad' };
const PLAN = {
  create: ['Yeni', 'good'], update: ['Güncellenecek', ''], unchanged: ['Değişiklik yok', 'neutral'],
  servicenow: ['Kaynaktaki kayıt', 'neutral'], duplicate: ['Tekrar', 'warn'], invalid: ['Hatalı', 'bad'],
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
    row.request === 'proposed' ? pill('Onay bekliyor', 'warn') : null,
    row.request === 'pending' ? pill('Uygulanıyor', 'warn') : null,
    row.legacy ? pill('Eski Evren kaydı', 'neutral') : null,
    row.alias ? pill(`Takma ad → ${row.canonical_display || 'kanonik kayıt'}`, 'neutral') : null,
    row.conflict ? pill('ServiceNow\'da da var', 'warn') : null,
  ].filter(Boolean);
}

/** Yeni kayıt ve düzenleme penceresi. Başvurular adla (kişi kullanıcı adıyla) girilir; gerekçe zorunludur. */
function openEditDialog(spec, row, onDone) {
  const editing = Boolean(row);
  const inputs = {};
  const body = [h('p', {}, `${spec.singular} kaydının yetkili kaynağı Evren'dir. İstek başka bir Konfigürasyon yöneticisi onaylayınca uzlaştırıcıdan geçer ve geçmişte gerekçesiyle kalır.`,
    editing && row.source !== 'evren' ? ' Bu kayıt ServiceNow\'dan ilk yüklemeyle geldi: onaylanınca Evren\'e devralınır, ServiceNow alımı artık ezmez.' : '',
    editing ? '' : ' Aynı adla ikinci kayıt açılmaz; onay bekleyen istek de sayılır.')];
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
  const save = h('button', { class: 'btn', type: 'button', id: 'refSave' }, 'Onaya gönder');
  body.push(h('label', { class: 'field', for: 'refReason' }, 'Gerekçe'), reason,
    h('p', { class: 'muted small', id: 'refReasonHelp' }, 'Ör. "Yeni veri merkezi, tesis yönetiminin açılış yazısı". En az 10 karakter; onaylayan görür, geçmişte saklanır.'), out);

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

/** Pasifleştirme ya da yeniden etkinleştirme: yalnız ADR-0090 döneminden kalan Evren grubu ve maliyet merkezi; kayıt
 *  silinmez, istek dört gözle onaylanır. */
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
        : `Pasif kayıt yeni seçimde sunulmaz; silinmez, geçmişi kalır.${row.used_by ? ` Bugün ${num(row.used_by)} CI bu kayda bağlı; önce onları yetkili kaynaktan gelen kayda taşıyın.` : ''}`,
        ' İstek başka bir Konfigürasyon yöneticisi onaylayınca uygulanır.'),
      h('label', { class: 'field', for: 'refActiveReason' }, 'Gerekçe'), reason, out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: reason,
  });
}

/** CSV ile toplu giriş (yalnız konum): önizleme hiçbir şey yazmaz; uygulama yeni kayıtları ve değişen kayıtları onaya
 *  gönderir. ServiceNow'dan gelen konum onaylanınca devralınır. */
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
            h('td', { class: 'small' }, pill(...PLAN[r.action]), r.adopt ? [' ', pill('Evren\'e devralınır', 'warn')] : '',
              r.errors.length ? ` ${r.errors.join(' · ')}` : '',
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
        ' Başka bir Konfigürasyon yöneticisi onaylayınca uzlaştırıcı yazar; tekrarlar ve hatalı satırlar atlandı.'));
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
      h('p', {}, 'Önizleme hiçbir şey yazmaz. Yeni adlar eklenir, var olan kayıtların değişen alanları güncellenir; ServiceNow\'dan ilk yüklemeyle gelmiş konum onaylanınca Evren\'e devralınır. Dosyanın tamamı tek seferde onaya gönderilir.'),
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
  if (!items.length) return h('p', { class: 'muted small' }, 'Evren\'de değişiklik isteği yok (kayıt yetkili kaynağından geliyor ya da hiç değişmedi).');
  return h('ol', { class: 'mini', id: 'refHistory' }, items.map((x) => h('li', {},
    h('strong', {}, ACTION_TR[x.action] || x.action), ' ', pill(x.status_label, STATUS_TONE[x.status]),
    ` · ${formatDateTime(x.requested_at)} · ${x.requested_by}`,
    x.changes.length ? h('div', { class: 'small' }, x.changes.map((c) => `${c.label}: ${c.value}`).join(' · ')) : null,
    h('div', { class: 'muted small' }, x.reason),
    x.decided_by ? h('div', { class: 'small' }, `Karar: ${x.decided_by} · ${formatDateTime(x.decided_at)}${x.decision_note ? ` · ${x.decision_note}` : ''}`) : null,
    x.result_note ? h('div', { class: 'small' }, x.result_note) : null)));
}

/** Ret penceresi: gerekçe zorunlu (en az 10 karakter); isteği açan görür. */
function openDeclineDialog(item, onDone) {
  const note = h('textarea', { id: 'refDeclineNote', rows: '2', maxlength: '2000', 'aria-describedby': 'refDeclineHelp' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn danger', type: 'button', id: 'refDeclineGo' }, 'Onaylama');
  go.addEventListener('click', async () => {
    clear(out);
    if (note.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçe en az 10 karakter olmalı.'));
      note.focus();
      return;
    }
    go.disabled = true;
    try {
      const res = await refdataDecide(item.id, { approve: false, note: note.value.trim() });
      toast(res.message);
      closeOverlay();
      await onDone();
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `Onaylama · ${item.name}`,
    body: [h('p', {}, `${item.table_label}: ${item.action_label.toLocaleLowerCase('tr')} isteği kapanır, kayıt değişmez. İsteği açan gerekçenizi geçmişte görür.`),
      h('label', { class: 'field', for: 'refDeclineNote' }, 'Gerekçe'), note,
      h('p', { class: 'muted small', id: 'refDeclineHelp' }, 'En az 10 karakter.'), out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: note,
  });
}

/** Kanonik kayda eşleme (ADR-0099): gruptan kanonik kaydı seçin; öteki satırlar ona eşlenir. Kaynak satırı değişmez;
 *  istek başka bir Konfigürasyon yöneticisi onaylayınca uygulanır. */
function openAliasDialog(table, group, onDone) {
  const name = `canonical-${group.key.replace(/[^a-z0-9]/g, '')}`;
  const radios = group.rows.map((r, i) => {
    const input = h('input', { type: 'radio', name, id: `${name}-${i}`, value: r.sys_id, checked: r.sys_id === group.suggested });
    return h('label', { class: 'check', for: `${name}-${i}` }, input,
      ` ${r.name} · ${r.source_label} · ${num(r.used_by)} CI`, r.sys_id === group.suggested ? [' ', pill('Önerilen', 'good')] : '');
  });
  const reason = h('textarea', { id: 'refAliasReason', rows: '2', maxlength: '2000' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn', type: 'button', id: 'refAliasGo' }, 'Onaya gönder');
  go.addEventListener('click', async () => {
    clear(out);
    const picked = radios.map((l) => l.querySelector('input')).find((i) => i.checked)?.value;
    if (reason.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçe en az 10 karakter olmalı.'));
      reason.focus();
      return;
    }
    go.disabled = true;
    try {
      let sent = 0;
      for (const r of group.rows.filter((x) => x.sys_id !== picked && !x.pending)) {
        await refdataAlias(table, r.sys_id, { canonical: picked, reason: reason.value.trim() });
        sent += 1;
      }
      toast(`${num(sent)} eşleme onaya gönderildi.`);
      closeOverlay();
      await onDone();
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: 'Kanonik kayda eşle',
    body: [h('p', {}, 'Bu satırlar aynı ad anahtarını taşıyor. Aynı kayıt mı, karar sizin: ad tek başına kimlik değildir. Kanonik kaydı seçin; öteki satırlar ona eşlenir, kaynakta değişmez. CI\'lar kanonik kayda çözülür.'),
      h('fieldset', {}, h('legend', {}, 'Kanonik kayıt'), ...radios),
      h('label', { class: 'field', for: 'refAliasReason' }, 'Gerekçe'), reason, out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: radios[0]?.querySelector('input'),
  });
}

function openUnaliasDialog(table, row, onDone) {
  const reason = h('textarea', { id: 'refUnaliasReason', rows: '2', maxlength: '2000' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn danger', type: 'button', id: 'refUnaliasGo' }, 'Onaya gönder');
  go.addEventListener('click', async () => {
    clear(out);
    if (reason.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçe en az 10 karakter olmalı.'));
      reason.focus();
      return;
    }
    go.disabled = true;
    try {
      toast((await refdataUnalias(table, row.sys_id, { reason: reason.value.trim() })).message);
      closeOverlay();
      await onDone();
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `Eşlemeyi kaldır · ${row.name}`,
    body: [h('p', {}, `Kayıt "${row.canonical_display}" kaydının takma adı olmaktan çıkar; CI'lar kaynağın yazdığı kayda döner.`),
      h('label', { class: 'field', for: 'refUnaliasReason' }, 'Gerekçe'), reason, out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: reason,
  });
}

/** Olası mükerrerler: aynı ad anahtarını taşıyan kanonik satırlar; kaynak sahibine bildirmek için CSV. */
function duplicatesBox(table, res, canWrite, onDone) {
  return h('details', { id: 'refDuplicates', class: 'card' },
    h('summary', {}, h('strong', {}, `Olası mükerrerler: ${num(res.groups.length)} grup`)),
    h('p', { class: 'muted small' }, res.note, ' ',
      h('a', { href: refdataDuplicatesCsvUrl(table), download: `${SLUG[table]}-mukerrer.csv`, id: 'refDupCsv' }, 'Kaynak sahibi için CSV indir')),
    h('ol', { class: 'mini', id: 'refDupList' }, res.groups.map((g) => h('li', { 'data-key': g.key },
      h('div', {}, g.rows.map((r, i) => [i ? ' · ' : '', h('strong', {}, r.name), ` (${r.source_label}, ${num(r.used_by)} CI)`,
        r.pending ? [' ', pill('İstek bekliyor', 'warn')] : ''])),
      canWrite && g.rows.some((r) => !r.pending && r.sys_id !== g.suggested)
        ? h('button', { class: 'btn secondary small', type: 'button', 'data-alias': g.key, onclick: () => openAliasDialog(table, g, onDone) }, 'Eşle…')
        : null))));
}

/** Onay bekleyen ana veri istekleri: neyin neye değiştiği, gerekçe, isteyen; kendi isteğine karar verilemez. */
function approvalList(items, onDone) {
  return h('ol', { class: 'mini', id: 'refApprovalList' }, items.map((x) => h('li', { 'data-request': x.id },
    h('strong', {}, `${x.table_label} · ${x.action_label}: ${x.name}`),
    x.adopts ? [' ', pill('ServiceNow kaydı devralınır', 'warn')] : '',
    h('div', { class: 'small' }, x.changes.map((c) => (c.before !== null && c.before !== c.value ? `${c.label}: ${c.before} → ${c.value}` : `${c.label}: ${c.value}`)).join(' · ')),
    h('div', { class: 'muted small' }, `${x.reason} · ${x.requested_by} · ${formatDateTime(x.requested_at)}`),
    x.can_decide ? h('div', { class: 'filters' },
      h('button', { class: 'btn small', type: 'button', 'data-approve': x.id, onclick: async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        try {
          toast((await refdataDecide(x.id, { approve: true })).message);
          await onDone();
        } catch (err) {
          btn.disabled = false;
          toast(err.message);
        }
      } }, 'Onayla'),
      h('button', { class: 'btn secondary small', type: 'button', 'data-decline': x.id, onclick: () => openDeclineDialog(x, onDone) }, 'Onaylama…'))
      : h('div', { class: 'muted small' }, x.own ? 'Sizin isteğiniz: başka bir Konfigürasyon yöneticisi onaylar.' : 'Karar Konfigürasyon yöneticisindedir.'))));
}

export async function renderRefdata(view, param) {
  setHeader({ title: 'Referans verileri', sub: 'Destek grupları, konumlar, departmanlar, maliyet merkezleri ve şirketler: CI\'ların başvurduğu kayıtlar.', crumbs: [['Yönetim', '#/yonetim'], ['Referans verileri']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Referans verileri canlı API ile çalışır.'));
    return {};
  }
  const state = { table: BY_SLUG[param] || 'cmn_location', q: '', source: '', offset: 0 };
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
  const approvals = h('div', { id: 'refApprovals' });
  const dupBox = h('div', { id: 'refDupBox' });
  const listBox = h('div', { id: 'refList' });
  const pager = h('div', { class: 'toolbar', id: 'refPager' });
  const status = h('p', { class: 'muted small', role: 'status', id: 'refStatus' });
  view.append(tabBox, note, approvals, dupBox, h('div', { class: 'toolbar' }, h('div', { class: 'filters' }, search, srcSel), actions), status, listBox, pager);
  const spec = () => summary.tables.find((t) => t.table === state.table);
  const route = () => { const want = `#/referans-verileri/${SLUG[state.table]}`; if (location.hash !== want) history.replaceState(null, '', want); };

  async function openRow(row, opener) {
    selected = row.sys_id;
    table?.refreshSelection();
    const s = spec();
    const hist = h('div', {}, h('p', { class: 'muted small' }, 'Yükleniyor…'));
    const isGroup = state.table === 'sys_user_group';
    const members = isGroup ? h('div', { id: 'refMembers' }, h('p', { class: 'muted small' }, 'Yükleniyor…')) : null;
    const canEdit = summary.can_write && row.editable && !row.pending;
    const canToggle = summary.can_write && row.legacy && s.can_deactivate && !row.pending;
    openDetail({
      kicker: `${s.singular} · ${row.source_label}`, title: row.name, opener,
      onClose: () => { selected = null; table?.refreshSelection(); },
      body: [
        statePills(row).length ? h('p', {}, ...statePills(row).flatMap((p) => [p, ' '])) : null,
        row.conflict ? h('div', { class: 'notice warn', role: 'note', id: 'refConflict' }, h('strong', {}, 'ServiceNow\'da da var. '),
          'Aynı ad artık ServiceNow\'dan da geliyor. Bu kayda bağlı CI\'ları ServiceNow kaydına taşıyın (CI listesinde toplu güncelleme), sonra bu kaydı ',
          s.can_deactivate ? 'pasifleştirin.' : 'kullanılmaz bırakın; bu tabloda pasifleştirme yok.') : null,
        !row.editable ? h('p', { class: 'muted small', id: 'refReadOnly' }, `Bu kaydın yetkili kaynağı ${s.authority}: değişiklik orada yapılır, alımla gelir.`,
          row.legacy ? ' Bu satır kural değişmeden önce Evren\'de girilmişti; yalnız pasifleştirilebilir. Bağlı CI\'ları kaynaktan gelen kayda taşıyın.' : '') : null,
        row.editable && row.source !== 'evren' ? h('p', { class: 'muted small', id: 'refAdoptNote' },
          'ServiceNow\'dan ilk yüklemeyle geldi. İlk onaylı düzenlemede Evren\'e devralınır; ServiceNow alımı artık ezmez.') : null,
        row.pending ? h('p', { class: 'muted small' }, row.request === 'proposed' ? 'Bu kayıtta onay bekleyen bir istek var; karar verilmeden yenisi açılmaz.'
          : 'Onaylanan istek uygulanıyor.') : null,
        kv([...s.fields.map((f) => [f.label, shownValue(f, row)]), ['Kaynak', row.source_label],
          ...(row.alias ? [['Kanonik kayıt', row.canonical_display || '—']] : []),
          ['Kullanan CI', row.used_by ? h('a', { href: usedHref(state.table, row.sys_id), id: 'refUsed' }, `${num(row.used_by)} CI'ı listele →`) : '0'],
          ['Son güncelleme', row.sys_updated_on ? formatDateTime(row.sys_updated_on) : '—']]),
        isGroup ? section('Üyeler', members) : null,
        section('Geçmiş', hist),
      ],
      footer: [
        canEdit ? h('button', { class: 'btn', type: 'button', id: 'refEdit', onclick: () => openEditDialog(s, row, reload) }, 'Düzenle…') : null,
        canToggle ? h('button', { class: 'btn secondary', type: 'button', id: 'refActive', onclick: () => openActiveDialog(s, row, reload) },
          row.active === false ? 'Etkinleştir…' : 'Pasifleştir…') : null,
        summary.can_write && row.alias && !row.pending
          ? h('button', { class: 'btn secondary', type: 'button', id: 'refUnalias', onclick: () => openUnaliasDialog(state.table, row, reload) }, 'Eşlemeyi kaldır…') : null,
      ].filter(Boolean),
    });
    if (isGroup) {
      refdataMembers(row.sys_id).then((res) => {
        if (!members.isConnected) return;
        clear(members).append(res.items.length
          ? h('div', {}, h('p', { class: 'muted small' }, res.note),
            h('ul', { class: 'mini', id: 'refMemberList' }, res.items.map((m) => h('li', {},
              h('strong', {}, m.name || m.user_name), ` · ${m.user_name} · `, pill(m.source_label, m.grants_roles ? '' : 'neutral'),
              m.active ? '' : [' ', pill('Pasif', 'neutral')]))))
          : h('p', { class: 'muted small' }, 'Bu grubun üyesi yok ya da üyelik kaynaktan henüz gelmedi.'));
      }).catch((err) => { if (members.isConnected) clear(members).append(h('p', { class: 'muted small' }, err.message)); });
    }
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
      h('p', { class: 'small' }, summary.note, ' Kayıt silinmez. Kişiler: ', h('a', { href: '#/kullanicilar', id: 'refPeople' }, 'Kullanıcılar ve Roller →')),
      s.evren_owned ? null : h('div', { class: 'notice', role: 'note', id: 'refAuthority' }, h('strong', {}, `${s.label} salt okunur. `),
        `Yetkili kaynak: ${s.authority}. Evren'de yeni kayıt açılmaz, alan değişmez; kayıtlar kaynaktan alımla gelir.`,
        s.legacy ? ` ${num(s.legacy)} kayıt kural değişmeden önce Evren'de girilmişti ("Eski Evren kaydı"); bağlı CI'ları kaynaktaki kayda taşıyıp ${s.can_deactivate ? 'pasifleştirin' : 'kullanılmaz bırakın'}.` : ''),
      s.pending ? h('p', { class: 'muted small', id: 'refPending' }, `${num(s.pending)} onaylanmış istek uzlaştırıcıda bekliyor.`) : null,
    ]);
    append(clear(actions), !s.evren_owned ? [] : summary.can_write ? [
      h('button', { class: 'btn', type: 'button', id: 'refNew', onclick: () => openEditDialog(s, null, reload) }, `Yeni ${s.singular.toLocaleLowerCase('tr')}…`),
      h('button', { class: 'btn secondary', type: 'button', id: 'refImport', onclick: () => openImportDialog(s, reload) }, 'CSV ile yükle…'),
    ] : [h('span', { class: 'muted small' }, 'Giriş Konfigürasyon yöneticisindedir.')]);
  }

  // Onay bekleyen istekler bütün tablolar için tek listede; sayı özetten gelir, liste yalnız varsa yüklenir
  async function loadApprovals() {
    const waiting = summary.tables.reduce((n, t) => n + t.proposed, 0);
    if (!waiting) { clear(approvals); return; }
    let res;
    try {
      res = await refdataRequests('proposed');
    } catch (err) {
      clear(approvals).append(errorBox(err));
      return;
    }
    // Kararınızı bekleyen istek varsa açık gelir; yalnız kendi istekleriniz bekliyorsa kapalı (liste sayfayı itmesin)
    const box = h('details', { id: 'refApprovalsBox', class: 'card' },
      h('summary', {}, h('strong', {}, `Onay bekleyen istekler: ${num(res.items.length)}`),
        summary.awaiting_my_decision ? [' ', pill(`Kararınızı bekleyen: ${num(summary.awaiting_my_decision)}`, 'warn')] : ''),
      h('p', { class: 'muted small' }, 'Dört göz: isteği açan değil başka bir Konfigürasyon yöneticisi karar verir. Onaylanan istek birkaç saniye içinde yazılır; onaylanmayan kapanır, gerekçesi geçmişte kalır.'),
      approvalList(res.items, reload));
    box.open = summary.awaiting_my_decision > 0 || approvals.dataset.open === '1';
    box.addEventListener('toggle', () => { approvals.dataset.open = box.open ? '1' : ''; });
    clear(approvals).append(box);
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
    await Promise.all([loadRows(), loadApprovals(), loadDuplicates()]);
  }

  // Olası mükerrerler yalnız varsa yüklenir (sayı özetten)
  async function loadDuplicates() {
    const s = spec();
    if (!s.duplicates) { clear(dupBox); return; }
    try {
      clear(dupBox).append(duplicatesBox(state.table, await refdataDuplicates(state.table), summary.can_write, reload));
    } catch (err) {
      clear(dupBox).append(errorBox(err));
    }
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
