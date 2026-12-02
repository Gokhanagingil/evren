// Yönetişim görevleri (U8.4, ADR-0035, F1-24): bana atanan görevler ve kararı; Konfigürasyon yöneticisi için bütün
// görevler, atanmamışlar, dikkat isteyenler, görev açma ve kanal ayarı. Görev ServiceNow'da açıldıysa karar yine burada
// verilir; görev çalışanı ServiceNow kaydını kararla kapatır. Kanal devri (A1.4, ADR-0060): Kanallar sekmesinde adım
// adım (hazırlık → yeni görevler Evren'de → açık görevleri taşı → emekliye ayır); "Bana atanan"da toplu karar.
import { h, append, clear, dataTable, formatDateTime, kv, pill, priorityPill, section, tabs } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import {
  backend, ciSearch, refSearch, taskCancel, taskChannelHandover, taskChannels, taskChannelTransfer, taskChannelUpdate,
  taskComplete, taskCreate, taskDetail, tasksBulkComplete, tasksList,
} from '../lib/data.js';
import { campaignsTab } from './campaigns.js';

const SYSID = /^[0-9a-f]{32}$/;
const VIEWS = [['mine', 'Bana atanan'], ['all', 'Tümü'], ['unassigned', 'Atanmamış'], ['attention', 'Dikkat'],
  ['campaigns', 'Kampanyalar'], ['channels', 'Kanallar']];
const PARAM = { atanmamis: 'unassigned', dikkat: 'attention', tumu: 'all', kanallar: 'channels', kampanyalar: 'campaigns' };
const SLUG = Object.fromEntries(Object.entries(PARAM).map(([k, v]) => [v, k]));
const DELIVERY_TONE = { delivered: 'good', closed_sent: 'neutral', not_needed: 'neutral', pending: 'warn',
  failed: 'bad', kept_in_evren: 'warn' };
const MIN_TEXT = 10;
const EVENT_TR = {
  created: 'Açıldı', delivered: 'ServiceNow\'da açıldı', delivery_failed: 'ServiceNow\'a teslim edilemedi',
  kept_in_evren: 'Evren\'de tutuldu (ServiceNow\'da karşılık yok)', synced: 'Eşitlendi',
  external_closed: 'ServiceNow\'da karar verilmeden kapatıldı', completed: 'Karar verildi', cancelled: 'İptal edildi',
  closed_sent: 'ServiceNow kaydı kapatıldı', reassigned: 'Yeniden atandı', reminded: 'Hatırlatıldı (son tarih yaklaşıyor)',
  overdue: 'Süresi geçti', priority_changed: 'Öncelik değişti (taşıdığı hizmetin kritikliği)',
  transfer_requested: 'Evren\'e taşınması istendi', transferred: 'Evren\'e taşındı',
  transfer_failed: 'Taşınamadı (ServiceNow kaydı kapatılamadı; yeniden denenecek)',
};
const LIFECYCLE_TONE = { active: 'good', retiring: 'warn', retired: 'neutral', shadow: 'neutral' };
const eventSub = (e) => {
  if (e.action === 'priority_changed' && e.detail) return ` · ${e.detail.from ?? '—'} → ${e.detail.to}`;
  if (e.action === 'transferred' && e.detail?.number) return ` · ServiceNow ${e.detail.number} kapatıldı`;
  return '';
};

function stateCell(t) {
  if (t.state !== 'open') return pill(t.outcome_tr || 'Kapalı', t.state === 'cancelled' ? 'neutral' : 'good');
  if (t.external_closed) return pill('ServiceNow\'da kararsız kapatıldı', 'bad');
  return t.overdue ? pill('Süresi geçti', 'bad') : pill('Açık', 'warn');
}

function assigneeText(a) {
  const who = [a.user_name, a.group_name].filter(Boolean).join(' · ');
  return h('div', {}, who || h('span', { class: 'muted' }, 'Atanmamış'), h('div', { class: 'cell-sub' }, a.basis_tr));
}

function needText(input, box, message) {
  if (input.value.trim().length >= MIN_TEXT) return true;
  input.setAttribute('aria-invalid', 'true');
  clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, message));
  input.focus();
  return false;
}

function wire(inputs, button, box) {
  for (const el of inputs) {
    el.addEventListener('input', () => { el.removeAttribute('aria-invalid'); clear(box); });
    if (el.tagName === 'INPUT') el.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); button.click(); } });
  }
}

function openCompleteDialog(t, onDone) {
  const outcome = h('select', { id: 'taskOutcome', 'aria-describedby': 'taskOutcomeHelp' },
    t.outcomes.map((o) => h('option', { value: o.id }, o.label)));
  const note = h('textarea', { id: 'taskNote', rows: '3', maxlength: '2000', placeholder: 'Ne yaptınız? Ör. sahip ve destek grubu güncellendi.' });
  const error = h('div', { id: 'taskError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'taskSend' }, 'Kararı kaydet');
  send.addEventListener('click', async () => {
    if (outcome.value !== 'confirmed' && !needText(note, error, `Bu karar için en az ${MIN_TEXT} karakterlik açıklama yazın.`)) return;
    send.disabled = true;
    try {
      const res = await taskComplete(t.sys_id, outcome.value, note.value.trim());
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  });
  wire([note, outcome], send, error);
  dialog({
    title: `Karar: ${t.number}`,
    body: [h('p', {}, t.title),
      h('label', { class: 'field', for: 'taskOutcome' }, 'Karar'), outcome,
      h('p', { class: 'muted small', id: 'taskOutcomeHelp' }, '"Doğrulandı / yapıldı" dışındaki kararlar açıklama ister.'),
      h('label', { class: 'field', for: 'taskNote' }, 'Açıklama'), note,
      t.delivery_status === 'delivered' ? h('p', { class: 'muted small' }, `ServiceNow'daki ${t.external_number} kaydı bu kararla kapatılır.`) : null,
      error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: outcome,
  });
}

function openCancelDialog(t, onDone) {
  const why = h('input', { type: 'text', id: 'cancelWhy', maxlength: '2000', placeholder: 'Ör. yanlışlıkla açıldı, TALEP-3' });
  const error = h('div', { id: 'cancelError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'cancelSend' }, 'Görevi iptal et');
  send.addEventListener('click', async () => {
    if (!needText(why, error, `İptal gerekçesi en az ${MIN_TEXT} karakter olmalı.`)) return;
    send.disabled = true;
    try {
      const res = await taskCancel(t.sys_id, why.value.trim());
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  });
  wire([why], send, error);
  dialog({ title: `İptal: ${t.number}`, body: [h('label', { class: 'field', for: 'cancelWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send], focus: why });
}

/** Gerekçe isteyen tek adımlık pencere (kanal devri adımları). ``run(reason)`` başarılıysa kapanır, ileti gösterilir. */
function reasonDialog({ title, intro, action, placeholder, run, onDone }) {
  const why = h('input', { type: 'text', id: 'handWhy', maxlength: '500', placeholder });
  const error = h('div', { id: 'handError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'handSend' }, action);
  send.addEventListener('click', async () => {
    if (!needText(why, error, `Gerekçe en az ${MIN_TEXT} karakter olmalı.`)) return;
    send.disabled = true;
    try {
      const res = await run(why.value.trim());
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  });
  wire([why], send, error);
  dialog({ title, body: [h('p', {}, intro), h('label', { class: 'field', for: 'handWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send], focus: why });
}

/** Kanal devri kartı (ADR-0060): üç adım, yalnız sıradaki adımın düğmesi etkin; hazırlık bulguları adımın üstünde. */
function handoverCard(c, canAdmin, onDone) {
  const ho = c.handover;
  const st = ho.stats;
  const order = ['start', 'move', 'retire'];
  const at = ho.step === 'moving' ? 1 : ho.step === 'done' ? 3 : order.indexOf(ho.step);
  const labels = ['Evren\'e geç…', 'Taşı…', 'Emekliye ayır…'];
  const steps = [
    ['Yeni görevleri Evren\'de açın', `Evren varsayılan kanal olur; ${c.label_tr} yeni görev almaz. Açık görevler orada eşitlenmeye devam eder; adım geri alınabilir.`],
    ['Açık görevleri Evren\'e taşıyın', ho.step === 'moving'
      ? `Taşınıyor: ${st.pending_transfers} görev kaldı. Görev çalışanı ServiceNow kayıtlarını "atlandı" diye kapatıyor.`
      : st.open_tasks ? `${st.open_tasks} açık görev taşınır; ServiceNow kaydı Evren bağlantılı notla kapanır, görevin numarası ve geçmişi aynı kalır. Sorumlulara "göreviniz Evren'e taşındı" bildirimi gider.`
        : 'Taşınacak açık görev yok.'],
    ['Kanalı emekliye ayırın', 'Açık görev kalmayınca kanal emekliye ayrılır; geçmiş görevlerin ServiceNow numaraları tarihçe olarak durur.'],
  ];
  const actions = {
    start: () => reasonDialog({ title: `${c.label_tr}: yeni görevleri Evren'de aç`, action: 'Evren\'e geç', onDone,
      intro: 'Bundan sonra açılan görevler Evren\'de açılır ve sorumlulara Evren bildirir (uygulama içi, e-posta, Teams). ServiceNow\'daki açık görevler taşınana kadar orada kalır.',
      placeholder: 'Ör. süreç sahibi kararı DK-12, duyuru yapıldı', run: (r) => taskChannelHandover(c.name, r) }),
    move: () => reasonDialog({ title: `${st.open_tasks} açık görevi Evren'e taşı`, action: 'Taşı', onDone,
      intro: 'Görev çalışanı her görevin ServiceNow kaydını kapatır ve görevi Evren kanalına alır. Yarıda kesilirse kaldığı yerden sürer.',
      placeholder: 'Ör. devir takvimi, ikinci hafta', run: (r) => taskChannelTransfer(c.name, r) }),
    retire: () => reasonDialog({ title: `${c.label_tr}: emekliye ayır`, action: 'Emekliye ayır', onDone,
      intro: 'Kanal bir daha görev almaz ve eşitlenmez. Gerekirse yeniden etkinleştirilebilir.',
      placeholder: 'Ör. devir tamamlandı, DK-12', run: (r) => taskChannelUpdate(c.name, { lifecycle: 'retired', reason: r }) }),
  };
  const list = h('ol', { class: 'handover-steps' }, steps.map(([title, text], i) => {
    const state = i < at ? 'done' : i === at ? 'current' : 'todo';
    const key = order[i];
    const btn = canAdmin && state === 'current' && ho.step !== 'moving'
      ? h('button', { class: 'btn small', type: 'button', dataset: { step: key }, onclick: actions[key] }, labels[i])
      : null;
    return h('li', { class: `handover-step ${state}`, 'aria-current': state === 'current' ? 'step' : null },
      h('div', { class: 'handover-mark', 'aria-hidden': 'true' }, state === 'done' ? '✓' : String(i + 1)),
      h('div', {}, h('strong', {}, title), h('p', { class: 'small muted' }, text), btn));
  }));
  const readiness = ho.findings.length
    ? h('div', { class: 'notice warn handover-ready', role: 'status' }, h('strong', {}, 'Devirden önce bakın: '),
      h('ul', { class: 'handover-findings' }, ho.findings.map((f) => h('li', {}, f))))
    : h('p', { class: 'notice success handover-ready', role: 'status' },
      ho.step === 'done' ? 'Devir tamamlandı: görevler Evren\'de.'
        : st.open_tasks ? 'Hazırlık sorunu yok: açık görevlerin sorumluları Evren\'de görevlerini görebilir ve e-posta alabilir.'
          : 'Bu kanalda açık görev yok; yeni görevleri Evren\'e açtıktan sonra kanal hemen emekliye ayrılabilir.');
  const moving = ho.step === 'moving'
    ? h('div', { class: 'task-actions' }, h('button', { class: 'btn small secondary', type: 'button', dataset: { step: 'refresh' }, onclick: onDone }, 'Yenile'),
      st.failed_transfers && canAdmin ? h('button', { class: 'btn small', type: 'button', dataset: { step: 'retry' }, onclick: actions.move }, 'Yeniden dene…') : null)
    : null;
  return h('section', { class: 'panel handover', dataset: { channel: c.name }, 'aria-labelledby': `handoverTitle-${c.name}` },
    h('h3', { id: `handoverTitle-${c.name}` }, `Görev kanalının devri: ${c.label_tr} → Evren`),
    h('p', { class: 'small muted' }, `Son 30 günde kararı Evren'de verilen ${st.decided_30d}, ServiceNow'da kararsız kapatılan ${st.closed_undecided_30d} görev · açık ${st.open_tasks} görev.`),
    readiness, list, moving);
}

/** Tek seferlik görev aç. CI seçilirse sorumlu CI'dan bulunur (sahip → yöneten → destek grubu). */
export async function openNewTaskDialog(onDone) {
  const { channels } = await taskChannels();
  const title = h('input', { type: 'text', id: 'newTaskTitle', maxlength: '160', placeholder: 'Ör. Uygulama verilerinin güncelliğini teyit edin' });
  const desc = h('textarea', { id: 'newTaskDesc', rows: '3', maxlength: '4000', placeholder: 'Sorumlunun ne yapacağı, nereye bakacağı' });
  const ciInput = h('input', { type: 'search', id: 'newTaskCi', class: 'searchbar', placeholder: 'CI adı, IP veya FQDN', autocomplete: 'off',
    'aria-controls': 'newTaskCiResults', 'aria-describedby': 'newTaskCiChosen' });
  const ciList = h('ul', { class: 'pick-list', id: 'newTaskCiResults', 'aria-label': 'CI sonuçları', 'aria-live': 'polite' });
  const ciChosen = h('p', { class: 'muted small', id: 'newTaskCiChosen' }, 'CI seçilmedi.');
  const who = h('select', { id: 'newTaskWho' }, h('option', { value: 'auto' }, 'CI\'ın sorumlusu (sahip → yöneten → destek grubu)'),
    h('option', { value: 'user' }, 'Bir kişi seçeceğim'), h('option', { value: 'group' }, 'Bir grup seçeceğim'));
  const target = h('select', { id: 'newTaskTarget', hidden: true, 'aria-label': 'Kişi veya grup' });
  const due = h('input', { type: 'number', id: 'newTaskDue', min: '1', max: '365', value: '14' });
  const channel = h('select', { id: 'newTaskChannel' }, channels.filter((c) => c.lifecycle === 'active')
    .map((c) => h('option', { value: c.name, selected: c.is_default }, c.label_tr + (c.is_default ? ' (varsayılan)' : ''))));
  const error = h('div', { id: 'newTaskError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'newTaskSend' }, 'Görevi aç');
  let ci = null;
  let timer = null;
  ciInput.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = ciInput.value.trim();
      if (q.length < 2) { clear(ciList); return; }
      const res = await ciSearch({ q, limit: 6 });
      clear(ciList).append(...res.items.map((c) => h('li', {}, h('button', { class: 'pick-item', type: 'button', dataset: { id: c.sys_id },
        onclick: () => { ci = c; ciChosen.textContent = `Seçilen CI: ${c.name}`; clear(ciList); who.focus(); } },
      h('strong', {}, c.name), h('span', { class: 'cell-sub' }, c.class_label)))));
      if (!res.items.length) ciList.append(h('li', { class: 'muted small' }, 'Eşleşen CI yok.'));
    }, 250);
  });
  who.addEventListener('change', async () => {
    target.hidden = who.value === 'auto';
    if (who.value === 'auto') return;
    const res = await refSearch(who.value === 'user' ? 'sys_user' : 'sys_user_group', '', 200);
    clear(target).append(...res.items.map((x) => h('option', { value: x.sys_id }, x.name)));
  });
  send.addEventListener('click', async () => {
    clear(error);
    if (title.value.trim().length < 3) { title.setAttribute('aria-invalid', 'true'); title.focus(); clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, 'Başlık yazın.')); return; }
    if (who.value === 'auto' && !ci) { ciInput.focus(); clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, 'Sorumluyu CI\'dan bulmak için bir CI seçin veya kişi/grup seçin.')); return; }
    send.disabled = true;
    try {
      const res = await taskCreate({ title: title.value.trim(), description: desc.value.trim(), ci_sys_id: ci?.sys_id || null,
        assignee: who.value === 'auto' ? { mode: 'auto' } : { mode: who.value, sys_id: target.value || null },
        due_days: Number(due.value) || 14, channel: channel.value });
      closeOverlay();
      toast(res.message);
      onDone(res.sys_id);
    } catch (err) {
      send.disabled = false;
      clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, err.code === 'gecersiz_istek' ? 'Alanları kontrol edin (süre 1–365 gün).' : err.message));
    }
  });
  wire([title, desc], send, error);
  dialog({
    title: 'Tek seferlik görev aç',
    body: [
      h('p', { class: 'muted small' }, 'Düzenli görevler (her çeyrek veri teyidi gibi) için ', h('a', { href: '#/gorevler/kampanyalar/yeni', onclick: closeOverlay }, 'kampanya tanımlayın'), '. Kararı sorumlu Evren\'de verir.'),
      h('label', { class: 'field', for: 'newTaskTitle' }, 'Başlık'), title,
      h('label', { class: 'field', for: 'newTaskDesc' }, 'Açıklama'), desc,
      h('label', { class: 'field', for: 'newTaskCi' }, 'CI'), ciInput, ciList, ciChosen,
      h('label', { class: 'field', for: 'newTaskWho' }, 'Sorumlu'), who, target,
      h('label', { class: 'field', for: 'newTaskDue' }, 'Süre (gün)'), due,
      h('label', { class: 'field', for: 'newTaskChannel' }, 'Kanal'), channel,
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: title,
  });
}

function openChannelDialog(c, onDone) {
  const s = c.settings || {};
  const table = h('input', { type: 'text', id: 'chTable', value: s.table || 'sc_task', maxlength: '80' });
  const close = h('input', { type: 'text', id: 'chClose', value: s.close_state || '3', maxlength: '4' });
  const cancel = h('input', { type: 'text', id: 'chCancel', value: s.cancel_state || '4', maxlength: '4' });
  const moved = h('input', { type: 'text', id: 'chTransfer', value: s.transfer_state || '7', maxlength: '4' });
  const group = h('input', { type: 'text', id: 'chGroup', value: s.default_group || '', maxlength: '32', placeholder: 'ServiceNow grup sys_id (isteğe bağlı)' });
  const why = h('input', { type: 'text', id: 'chWhy', maxlength: '500', placeholder: 'Ör. süreç sahibi kararı, TALEP-8' });
  const error = h('div', { id: 'chError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'chSend' }, 'Kaydet');
  send.addEventListener('click', async () => {
    if (!needText(why, error, `Gerekçe en az ${MIN_TEXT} karakter olmalı.`)) return;
    send.disabled = true;
    try {
      const res = await taskChannelUpdate(c.name, { reason: why.value.trim(), settings: { table: table.value.trim(),
        close_state: close.value.trim(), cancel_state: cancel.value.trim(), closed_states: s.closed_states,
        transfer_state: moved.value.trim(), default_group: group.value.trim() || null } });
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  });
  wire([table, close, cancel, moved, group, why], send, error);
  dialog({
    title: `Kanal ayarı: ${c.label_tr}`,
    body: [h('p', { class: 'muted small' }, 'Görev ServiceNow\'da bu tabloya, yalnızca standart görev alanlarıyla açılır; ServiceNow\'da kural veya alan değişikliği gerekmez. Bağlantı adresi ve kimliği sunucu ayarındadır, burada değişmez.'),
      h('label', { class: 'field', for: 'chTable' }, 'Hedef tablo'), table,
      h('label', { class: 'field', for: 'chClose' }, 'Kapanış durumu (tamamlandı)'), close,
      h('label', { class: 'field', for: 'chCancel' }, 'Kapanış durumu (iptal)'), cancel,
      h('label', { class: 'field', for: 'chTransfer' }, 'Kapanış durumu (Evren\'e taşındı)'), moved,
      h('label', { class: 'field', for: 'chGroup' }, 'Varsayılan atama grubu'), group,
      h('p', { class: 'muted small' }, 'Sorumlunun ServiceNow\'da karşılığı yoksa görev bu gruba açılır; boşsa görev Evren\'de kalır.'),
      h('label', { class: 'field', for: 'chWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: table,
  });
}

export async function renderTasks(view, param) {
  const { mode, me } = await backend();
  const head = { title: 'Görevler', crumbs: [['Görevler']],
    sub: 'Size ve grubunuza atanan görevler.' };
  if (mode !== 'api') {
    setHeader(head);
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Görevler canlı API ile çalışır.'));
    return {};
  }
  let first = await tasksList({ view: 'mine' });
  const admin = first.can_admin;
  const readAll = first.can_read_all;
  const openBtn = admin ? h('button', { class: 'btn', type: 'button', id: 'taskNew', onclick: () => openNewTaskDialog((id) => { show('all').then(() => openTask(id)); }) }, 'Görev aç') : null;
  setHeader({ ...head, actions: openBtn ? [openBtn] : [] });
  const tabBox = h('div', { id: 'taskTabs' });
  const body = h('div', { id: 'taskBody' });
  if (!first.mapped) view.append(h('p', { class: 'notice warn', role: 'note' }, 'Oturumunuz bir kişi kaydına eşlenmedi: size atanan görevler görünmez. Yetki yöneticinize başvurun.'));
  view.append(tabBox, body);
  let active = 'mine';
  let state = 'open';
  let q = '';
  let campaign = null;  // { sys_id } — kampanyanın görevleri
  let camp = null;
  let selected = null;
  let reload = async () => {};

  function renderTabs(counts) {
    const items = VIEWS.filter(([id]) => id === 'mine' || readAll).map(([id, label]) => ({ id, label, count: counts[id] }));
    clear(tabBox).append(tabs(items, active, (id) => {
      history.replaceState(null, '', id === 'mine' ? '#/gorevler' : `#/gorevler/${SLUG[id]}`);
      show(id);
    }, 'Görev görünümleri'));
  }

  const picked = new Set();
  let skippedNote = null;

  function openBulkDialog(ids, onDone) {
    const note = h('textarea', { id: 'bulkTaskNote', rows: '2', maxlength: '2000', placeholder: 'İsteğe bağlı. Ör. kayıtlar güncel, değişiklik yok.' });
    const error = h('div', { id: 'bulkTaskError' });
    const send = h('button', { class: 'btn', type: 'button', id: 'bulkTaskSend' }, `${ids.length} görevi kapat`);
    send.addEventListener('click', async () => {
      send.disabled = true;
      try {
        const res = await tasksBulkComplete(ids, note.value.trim());
        closeOverlay();
        toast(res.message);
        skippedNote = res.skipped.length ? res.skipped : null;
        onDone();
      } catch (err) {
        send.disabled = false;
        clear(error).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      }
    });
    dialog({
      title: 'Toplu karar: Doğrulandı / yapıldı',
      body: [h('p', {}, `Seçtiğiniz ${ids.length} görev "Doğrulandı / yapıldı" kararıyla kapanır. Düzeltme, geçerli değil veya red gibi açıklama isteyen kararları görevi açıp tek tek verin.`),
        h('label', { class: 'field', for: 'bulkTaskNote' }, 'Açıklama'), note, error],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
      focus: send,
    });
  }

  async function listTab() {
    const search = h('input', { type: 'search', class: 'searchbar', id: 'taskSearch', placeholder: 'Numara, başlık veya CI', value: q, 'aria-label': 'Görev ara' });
    const stateSel = h('select', { id: 'taskState', 'aria-label': 'Durum' },
      [['open', 'Açık görevler'], ['closed', 'Kapananlar'], ['all', 'Hepsi']].map(([v, l]) => h('option', { value: v, selected: v === state }, l)));
    const list = h('div', { id: 'taskList' });
    const scoped = campaign ? h('p', { class: 'notice', id: 'taskCampaignScope' }, 'Yalnızca bir kampanyanın görevleri gösteriliyor. ',
      h('a', { href: `#/gorevler/kampanyalar/${campaign}` }, 'Kampanyayı aç'), ' · ',
      h('a', { href: '#/gorevler/tumu' }, 'Bütün görevler')) : null;
    append(clear(body), [scoped, h('div', { class: 'toolbar' }, search, stateSel), list]);
    let res = null;
    const bulkOn = () => active === 'mine' && state === 'open';
    function pickColumn(rows) {
      const pickable = rows.filter((t) => t.kind !== 'finding');
      const all = h('input', { type: 'checkbox', id: 'taskPickAll', 'aria-label': 'Görünen görevlerin tümünü seç',
        checked: pickable.length > 0 && pickable.every((t) => picked.has(t.sys_id)),
        onchange: (ev) => { for (const t of pickable) { if (ev.target.checked) picked.add(t.sys_id); else picked.delete(t.sys_id); } paint(); } });
      return { key: 'pick', label: all, sortable: false,
        render: (t) => (t.kind === 'finding' ? h('span', { class: 'muted small', title: 'Bulgu görevi tek tek karara bağlanır' }, '—')
          : h('input', { type: 'checkbox', checked: picked.has(t.sys_id), dataset: { pick: t.sys_id },
            'aria-label': `Seç: ${t.number} ${t.title}`, onclick: (ev) => ev.stopPropagation(), onkeydown: (ev) => ev.stopPropagation(),
            onchange: (ev) => { if (ev.target.checked) picked.add(t.sys_id); else picked.delete(t.sys_id); paint(); } })) };
    }
    function paint() {
      const ids = res.items.filter((t) => picked.has(t.sys_id)).map((t) => t.sys_id);
      const bar = bulkOn() && ids.length ? h('div', { class: 'notice bulk-bar', id: 'taskBulkBar', role: 'region', 'aria-label': 'Toplu işlem' },
        h('strong', { id: 'taskBulkCount' }, `${ids.length} görev seçildi`),
        h('button', { class: 'btn small', type: 'button', id: 'taskBulkDecide', onclick: () => openBulkDialog(ids, () => { picked.clear(); load(); }) }, 'Doğrulandı olarak kapat…'),
        h('button', { class: 'btn small ghost', type: 'button', id: 'taskBulkClear', onclick: () => { picked.clear(); paint(); } }, 'Seçimi temizle')) : null;
      const skipped = skippedNote ? h('div', { class: 'notice warn', id: 'taskBulkSkipped', role: 'status' },
        h('strong', {}, `${skippedNote.length} görev atlandı: `),
        skippedNote.map((x) => `${x.number || ''} ${x.reason}`.trim()).join(' · ')) : null;
      skippedNote = null;
      const columns = [
          { key: 'number', label: 'Görev', render: (t) => h('div', {}, h('strong', {}, t.title), h('div', { class: 'cell-sub' }, `${t.number} · ${t.kind_tr}`)) },
          { key: 'priority', label: 'Öncelik', render: (t) => priorityPill(t.priority, t.priority_tr) || h('span', { class: 'muted' }, '—'), sortValue: (t) => t.priority ?? 9 },
          { key: 'ci', label: 'CI', render: (t) => (t.ci ? t.ci.name : '—'), sortValue: (t) => t.ci?.name || '' },
          { key: 'assignee', label: 'Sorumlu', sortable: false, render: (t) => assigneeText(t.assignee) },
          { key: 'due_at', label: 'Son tarih', render: (t) => formatDateTime(t.due_at) },
          { key: 'channel', label: 'Kanal', render: (t) => h('div', {}, pill(t.delivery_tr, DELIVERY_TONE[t.delivery_status] || 'neutral'),
            t.external_number ? h('div', { class: 'cell-sub' }, t.external_number) : null) },
          { key: 'state', label: 'Durum', render: stateCell },
      ];
      if (bulkOn() && res.items.some((t) => t.kind !== 'finding')) columns.unshift(pickColumn(res.items));
      append(clear(list), [skipped, bar, dataTable({
        label: 'Görevler', idOf: (t) => t.sys_id, selectedId: () => selected,
        empty: active === 'mine' ? 'Size atanmış açık görev yok.' : 'Bu görünümde görev yok.',
        columns, rows: res.items, onOpen: (t, tr) => openTask(t.sys_id, tr),
      })]);
    }
    async function load() {
      res = first || await tasksList({ view: active, state, q, campaign });
      first = null;
      renderTabs(res.counts);
      paint();
    }
    reload = load;
    let timer = null;
    search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { q = search.value.trim(); load(); }, 250); });
    stateSel.addEventListener('change', () => { state = stateSel.value; load(); });
    if (first && active !== 'mine') first = null;
    await load();
  }

  async function openTask(id, opener) {
    selected = id;
    if (location.hash !== `#/gorevler/${id}`) history.replaceState(null, '', `#/gorevler/${id}`);
    let t;
    try { t = await taskDetail(id); } catch (err) { toast(err.message); return; }
    const refresh = async () => { await reload(); await openTask(id); };
    const footer = [];
    // Kontrol listeli gözden geçirme (C1.6, ADR-0087): teyit gözden geçirme ekranında; buradan yalnız "geçerli değil" ve ret
    if (t.review?.can_review) footer.push(h('a', { class: 'btn', href: `#/gozden-gecir/${t.sys_id}`, id: 'taskReview' }, 'Gözden geçir ve teyit et'));
    if (t.can_complete) footer.push(h('button', { class: t.review?.required ? 'btn secondary' : 'btn', type: 'button', id: 'taskDecide', onclick: () => openCompleteDialog(t, refresh) },
      t.review?.required ? 'Geçerli değil / reddet…' : 'Kararı ver'));
    if (t.can_cancel) footer.push(h('button', { class: 'btn secondary', type: 'button', id: 'taskCancel', onclick: () => openCancelDialog(t, refresh) }, 'İptal et'));
    openDetail({
      kicker: `Görev · ${t.number}`, title: t.title, opener,
      onClose: () => { selected = null; history.replaceState(null, '', active === 'mine' ? '#/gorevler' : `#/gorevler/${SLUG[active]}`); },
      body: [
        h('div', { class: 'pills' }, stateCell(t), priorityPill(t.priority, t.priority_tr), pill(t.kind_tr, 'neutral')),
        t.external_closed && t.state === 'open' ? h('p', { class: 'notice warn' }, `ServiceNow'daki ${t.external_number} kaydı karar verilmeden kapatıldı. Kararı burada verin; görev Evren'de açık.`) : null,
        t.delivery_status === 'failed' ? h('p', { class: 'notice bad' }, `ServiceNow'a teslim edilemedi: ${t.delivery_note || 'bilinmeyen hata'}. Görev çalışanı yeniden deneyecek.`) : null,
        t.delivery_status === 'kept_in_evren' ? h('p', { class: 'notice' }, t.delivery_note) : null,
        t.description ? section('Ne yapılacak', h('p', { class: 'small' }, t.description)) : null,
        t.finding ? section('Bulgu', h('p', { class: 'small', id: 'taskFinding' }, t.finding.summary || t.finding.rule.name),
          kv([['Kural', t.finding.rule.name], ['Neden önemli', t.finding.rule.why || '—'],
            ['Bulgu', h('a', { href: `#/saglik/bulgular/${t.finding.sys_id}` }, t.finding.state === 'resolved' ? 'Giderildi' : 'Bulguyu aç')]]),
          t.state === 'open' ? h('p', { class: 'muted small', id: 'taskFindingHelp' }, t.finding.grc
            ? `Düzeltince kural bir sonraki değerlendirmede bulguyu kapatır, görev de kendiliğinden kapanır. Bu kural GRC kontrolüne bağlı (${t.finding.grc}): "Geçerli değil" istisna talebi olur; Konfigürasyon yöneticisi GRC'deki politika istisnasıyla karara bağlar, o zamana kadar kontrolde sapma sayılır. "Reddedildi" sorumlusu siz değilseniz.`
            : `Düzeltince kural bir sonraki değerlendirmede bulguyu kapatır, görev de kendiliğinden kapanır. "Geçerli değil" bulguyu ${t.finding.exception_days} gün istisna yapar; "Reddedildi" sorumlusu siz değilseniz.`) : null,
          t.finding.exception_requested_at ? h('p', { class: 'notice', id: 'taskFindingRequest' }, `İstisna talebi ${formatDateTime(t.finding.exception_requested_at)} tarihinde Konfigürasyon yöneticisine iletildi; karar bekliyor.`) : null) : null,
        t.source === 'exposure' ? h('p', { class: 'notice', id: 'taskExposure' },
          'Güvenlik ekibinin uç nokta güvenliği verisine göre bu CI bakım (yama veya yapılandırma) gerektiriyor. Ayrıntı güvenlik ekibinde; görevde kısıtlı bilgi yer almaz. Bakım tamamlanınca bir sonraki taramada görev kendiliğinden kapanır.',
          me?.can?.exposure && t.ci ? [' ', h('a', { href: `#/maruziyet/${t.ci.sys_id}` }, 'Maruziyet ayrıntısını aç')] : null) : null,
        t.review?.required && t.state === 'open' ? h('p', { class: 'notice', id: 'taskReviewNote' },
          `Bu görev ${t.review.items} maddelik kontrol listesiyle gözden geçirilir: kaydı ve ilişkileri aynı ekranda düzeltip maddeleri işaretleyerek teyit edersiniz. Teyit kanıt olarak saklanır ve GRC Platformu'na gider.`) : null,
        t.review?.done ? section('Gözden geçirme kanıtı', kv([['Zaman', formatDateTime(t.review.done.reviewed_at)],
          ['Kanıt', h('a', { href: `#/gozden-gecir/${t.sys_id}`, id: 'taskReviewEvidence' }, 'Kanıtı aç')]])) : null,
        t.kind === 'attestation' && t.state === 'open' && t.can_complete && !t.review?.required ? h('p', { class: 'notice', id: 'taskAttest' },
          'Kayıt doğruysa ', h('a', { href: '#/sahiplik-onayi' }, 'Sahiplik Onayı'), ' sayfasında onaylayın; görev kendiliğinden kapanır. Düzeltme gerekiyorsa CI\'ı düzenleyip kararı burada verin.') : null,
        section('Görev', kv([
          ['CI', t.ci ? h('a', { href: `#/ci/${t.ci.sys_id}` }, t.ci.name) : '—'],
          ['Sorumlu', assigneeText(t.assignee)],
          ['Son tarih', formatDateTime(t.due_at)],
          t.priority ? ['Öncelik', h('div', { id: 'taskPriority' }, t.priority_tr,
            h('div', { class: 'cell-sub' }, (t.priority_basis?.text || '').replace(/^Öncelik [^:]+: /, '')),
            t.priority_basis?.service ? h('a', { href: `#/ci/${t.priority_basis.service.sys_id}`, class: 'small' }, `${t.priority_basis.service.name} (hizmet)`) : null)] : null,
          ['Kanal', `${t.channel_tr} · ${t.delivery_tr}${t.external_number ? ` · ${t.external_number}` : ''}`],
          t.source === 'campaign' && t.source_ref ? ['Kampanya', readAll ? h('a', { href: `#/gorevler/kampanyalar/${t.source_ref}` }, 'Kampanyayı aç') : 'Zamanlanmış kampanya'] : null,
          ['Açan', t.created_by], ['Açılış', formatDateTime(t.created_at)],
        ])),
        t.state !== 'open' ? section('Karar', kv([['Karar', t.outcome_tr], ['Açıklama', t.outcome_note || '—'], ['Veren', t.closed_by], ['Zaman', formatDateTime(t.closed_at)]])) : null,
        section('Geçmiş', h('ul', { class: 'mini', id: 'taskEvents' }, t.events.map((e) => h('li', {},
          h('strong', {}, EVENT_TR[e.action] || e.action), h('div', { class: 'cell-sub' }, `${formatDateTime(e.at)} · ${e.actor}${eventSub(e)}`))))),
      ],
      footer,
    });
  }

  async function channelsTab() {
    const res = await taskChannels();
    const w = res.worker;
    const cards = h('div', { class: 'mini-grid', id: 'channelList' });
    for (const c of res.channels) {
      const s = c.settings || {};
      const actions = [];
      if (res.can_admin && !c.is_default && c.lifecycle === 'active') {
        actions.push(h('button', { class: 'btn small secondary', type: 'button', dataset: { channel: c.name }, onclick: async () => {
          try {
            const r = await taskChannelUpdate(c.name, { is_default: true, reason: 'Varsayılan görev kanalı değişikliği (yönetim ekranı)' });
            toast(r.message);
            channelsTab();
          } catch (err) { toast(err.message); }
        } }, 'Varsayılan yap'));
      }
      if (res.can_admin && c.kind === 'servicenow') actions.push(h('button', { class: 'btn small secondary', type: 'button', id: 'chEdit', onclick: () => openChannelDialog(c, channelsTab) }, 'Ayarları düzenle'));
      cards.append(h('section', { class: 'panel channel-card', dataset: { name: c.name } },
        h('h3', {}, c.label_tr, ' ', c.is_default ? pill('Varsayılan', 'good') : null, ' ',
          c.lifecycle !== 'active' ? pill(c.lifecycle_tr, LIFECYCLE_TONE[c.lifecycle]) : null),
        kv([['Açık görev', String(c.open)], ['Teslim edilemeyen', String(c.failed)],
          c.kind === 'servicenow' ? ['Hedef tablo', h('span', { class: 'mono' }, s.table)] : null,
          c.kind === 'servicenow' ? ['Kapanış durumları', `tamamlandı ${s.close_state}, iptal ${s.cancel_state}, taşındı ${s.transfer_state}`] : null,
          c.kind === 'servicenow' ? ['Varsayılan grup', s.default_group ? h('span', { class: 'mono' }, s.default_group) : 'yok (karşılığı olmayan görev Evren\'de kalır)'] : null,
          c.updated_by ? ['Son değişiklik', `${c.updated_by} · ${formatDateTime(c.updated_at)}`] : null]),
        actions.length ? h('div', { class: 'task-actions' }, actions) : null));
    }
    const status = !w ? h('p', { class: 'notice warn' }, 'Görev çalışanı hiç çalışmadı: ServiceNow kanalındaki görevler teslim bekliyor.')
      : w.alive ? h('p', { class: 'notice success' }, `Görev çalışanı çalışıyor (kanal: ${w.channel}).`)
        : h('p', { class: 'notice warn' }, `Görev çalışanı ${formatDateTime(w.seen_at)} tarihinden beri görülmüyor.`);
    const handover = res.channels.filter((c) => c.handover && c.handover.step !== 'done')
      .map((c) => handoverCard(c, res.can_admin, channelsTab));
    clear(body).append(status, ...handover, h('p', { class: 'muted small' }, 'Görev Evren\'de tutulur; kanal teslim ve iş takibidir. Karar her kanalda Evren\'de verilir.'), cards);
    renderTabs({});
    reload = channelsTab;
  }

  async function campaignsView() {
    camp = await campaignsTab(body, {
      onRoute: (p) => { if (location.hash !== `#/gorevler/${p}`) history.replaceState(null, '', `#/gorevler/${p}`); },
      onChange: () => {},
    });
    renderTabs({});
    reload = async () => {};
  }

  async function show(id, opts = {}) {
    active = id;
    campaign = opts.campaign || null;
    camp = null;
    // Açılışta alınan "Bana atanan" listesi yalnız ilk gösterimde kullanılır; başka sekmeden dönünce yeniden alınır
    // (ör. Kanallar sekmesinde görevler taşındıktan sonra bayat liste görünmesin)
    if (id !== 'mine') first = null;
    if (id === 'channels') { await channelsTab(); return; }
    if (id === 'campaigns') { await campaignsView(); return; }
    await listTab();
  }

  async function update(p) {
    const parts = (p || '').split('/');
    if (parts[0] === 'kampanyalar' && readAll) {
      if (!camp) await show('campaigns');
      if (parts[1] === 'yeni') { closeDetail({ silent: true }); camp.create(); return; }
      if (SYSID.test(parts[1] || '')) { await camp.open(parts[1]); return; }
      closeDetail({ silent: true });
      return;
    }
    if (parts[0] === 'kampanya' && readAll && SYSID.test(parts[1] || '')) {
      closeDetail({ silent: true });
      await show('all', { campaign: parts[1] });
      return;
    }
    if (p && SYSID.test(p)) {
      if (!document.getElementById('taskList')) await show(active === 'campaigns' || active === 'channels' ? 'mine' : active);
      await openTask(p);
      return;
    }
    closeDetail({ silent: true });
    if (p === 'yeni') {
      await show(readAll ? 'all' : 'mine');
      if (admin) openNewTaskDialog((id) => { show('all').then(() => openTask(id)); });
      return;
    }
    await show(PARAM[p] && (readAll || PARAM[p] === 'mine') ? PARAM[p] : 'mine');
  }
  await update(param);
  return { update };
}

