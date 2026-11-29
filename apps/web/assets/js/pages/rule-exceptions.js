// Kural istisnaları (K1.3, ADR-0047): kuralı değiştirmeden tek bir CI'ın tek bir alanına ya da tek bir kaynak kaydına.
// Gerekçeli, süreli (en çok 365 gün) ve dört gözle onaylı. Açma yeri bağlamdır: öznitelik engeli CI detayında değerin
// yanında, kayıt yok sayma ve birleştirme yasağı eşleştirme kuyruğunda. Burada liste, onay/ret ve geri alma var.
import { h, append, clear, pill, formatDateTime, formatNumber } from '../lib/dom.js';
import { closeOverlay, dialog, toast } from '../lib/shell.js';
import { ruleExceptions, ruleExceptionCreate, ruleExceptionDecide, ruleExceptionRevoke } from '../lib/data.js';

export const KIND_HELP = {
  attribute_block: 'Bu CI\'da bu alan için seçtiğiniz kaynağın değeri yok sayılır. Sıradaki yetkili kaynak kazanır; başka kaynak yoksa alan temizlenir. Kural diğer CI\'lara aynen uygulanır.',
  ignore_record: 'Bu kaynak kaydı kimlik çözümlemesine girmez: CI açmaz, bir CI\'a bağlanmaz, kuyruğa düşmez. Kayıt saklanır; istisna kalkınca hemen yeniden çözülür.',
  no_merge: 'Bu kaynak kaydı seçtiğiniz CI ile otomatik birleşmez. Kural veya skor eşleştirse de kuyruğa gider; kuyruk kararıyla da bu CI\'a bağlanamaz.',
};
const KIND_TITLE = { attribute_block: 'Öznitelik engeli', ignore_record: 'Kaynak kaydını yok say', no_merge: 'Birleştirme yasağı' };
const STATUS_TONE = { pending: 'warn', active: 'good', rejected: 'neutral', revoked: 'neutral', expired: 'neutral' };
const n = (v) => formatNumber(v || 0);

function errorBox(err) {
  return h('div', { class: 'notice bad', role: 'alert' }, err.message);
}

/**
 * İstisna açma iletişim kutusu. ``target``: POST alanları (seçim gerektirmeyenler); ``choices``: [{value, label}] —
 * öznitelik engelinde engellenecek kaynak, birleştirme yasağında CI; ``choiceField``: seçimin yazılacağı alan.
 */
export function openExceptionDialog({ kind, target, summary, choices = null, choiceField = null, choiceLabel = '',
  opener = null, onDone = null }) {
  const reason = h('textarea', { id: 'excReason', rows: '3', minlength: '10', maxlength: '2000', required: true,
    'aria-describedby': 'excReasonHelp', placeholder: 'Ör. keşif ajanı bu sunucunun belleğini yanlış okuyor; üretici kaydı açıldı.' });
  const days = h('input', { id: 'excDays', type: 'number', min: '1', max: '365', value: '30', required: true,
    inputmode: 'numeric', 'aria-describedby': 'excDaysHelp' });
  const pick = choices ? h('select', { id: 'excChoice' }, choices.map((c) => h('option', { value: c.value }, c.label))) : null;
  const result = h('div', { id: 'excResult', 'aria-live': 'polite' });
  const submit = h('button', { class: 'btn', type: 'button', id: 'excSubmit' }, 'Onaya gönder');

  submit.addEventListener('click', async () => {
    const text = reason.value.trim();
    const d = Number(days.value);
    if (text.length < 10) { clear(result).append(errorBox({ message: 'Gerekçe en az 10 karakter olmalı.' })); reason.focus(); return; }
    if (!Number.isInteger(d) || d < 1 || d > 365) {
      clear(result).append(errorBox({ message: 'Süre 1 ile 365 gün arasında olmalı.' })); days.focus(); return;
    }
    submit.disabled = true;
    try {
      const body = { kind, ...target, reason: text, days: d };
      if (pick && choiceField) body[choiceField] = pick.value;
      const res = await ruleExceptionCreate(body);
      closeOverlay();
      toast(res.message);
      onDone?.(res);
    } catch (err) {
      clear(result).append(errorBox(err));
      submit.disabled = false;
    }
  });

  dialog({
    title: KIND_TITLE[kind],
    body: [
      h('p', { class: 'intro' }, KIND_HELP[kind]),
      h('p', {}, h('strong', {}, 'Hedef: '), summary),
      pick ? [h('label', { class: 'field', for: 'excChoice' }, choiceLabel), pick] : null,
      h('label', { class: 'field', for: 'excReason' }, 'Gerekçe'), reason,
      h('p', { class: 'muted small', id: 'excReasonHelp' }, 'Denetim izine yazılır ve onaylayana gösterilir (10–2000 karakter).'),
      h('label', { class: 'field', for: 'excDays' }, 'Süre (gün)'), days,
      h('p', { class: 'muted small', id: 'excDaysHelp' }, 'En çok 365 gün. Süre dolunca istisna kendiliğinden kalkar ve kural yeniden uygulanır.'),
      h('div', { class: 'notice info', role: 'note' }, 'Dört göz: istisnayı başka bir kural yöneticisi onaylar. Onaydan önce hiçbir şey değişmez.'),
      result,
    ],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), submit],
    focus: pick || reason, onClose: () => opener?.focus?.(),
  });
}

function decideDialog(item, opener, reload) {
  const note = h('input', { type: 'text', id: 'excDecisionNote', maxlength: '2000', 'aria-describedby': 'excDecisionHelp',
    placeholder: 'Ör. üretici kaydı doğrulandı' });
  const result = h('div', { 'aria-live': 'polite' });
  const send = (decision, btn) => async () => {
    btn.disabled = true;
    try {
      const res = await ruleExceptionDecide(item.sys_id, decision, note.value.trim());
      closeOverlay();
      toast(res.message);
      reload();
    } catch (err) {
      clear(result).append(errorBox(err));
      btn.disabled = false;
    }
  };
  const reject = h('button', { class: 'btn secondary', type: 'button', id: 'excReject' }, 'Reddet');
  const approve = h('button', { class: 'btn', type: 'button', id: 'excApprove' }, 'Onayla');
  reject.addEventListener('click', send('reject', reject));
  approve.addEventListener('click', send('approve', approve));
  dialog({
    title: `İstisna kararı · ${item.kind_label}`,
    body: [
      h('p', { class: 'intro' }, KIND_HELP[item.kind]),
      h('dl', { class: 'kv' }, h('dt', {}, 'Hedef'), h('dd', {}, item.target), h('dt', {}, 'Gerekçe'), h('dd', {}, item.reason),
        h('dt', {}, 'Açan'), h('dd', {}, `${item.requested_by} · ${formatDateTime(item.requested_at)}`),
        h('dt', {}, 'Bitiş'), h('dd', {}, formatDateTime(item.valid_until))),
      h('label', { class: 'field', for: 'excDecisionNote' }, 'Not'), note,
      h('p', { class: 'muted small', id: 'excDecisionHelp' }, 'Ret kararında not zorunludur (en az 5 karakter). Onaylanan istisnayı uzlaştırıcı birkaç saniye içinde uygular.'),
      result,
    ],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), reject, approve],
    focus: note, onClose: () => opener?.focus?.(),
  });
}

function revokeDialog(item, opener, reload) {
  const note = h('input', { type: 'text', id: 'excRevokeNote', maxlength: '2000', required: true,
    placeholder: 'Ör. kaynakta düzeltildi' });
  const result = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn danger', type: 'button', id: 'excRevokeConfirm' }, 'Geri al');
  go.addEventListener('click', async () => {
    if (note.value.trim().length < 5) { clear(result).append(errorBox({ message: 'Gerekçe en az 5 karakter olmalı.' })); note.focus(); return; }
    go.disabled = true;
    try {
      const res = await ruleExceptionRevoke(item.sys_id, note.value.trim());
      closeOverlay();
      toast(res.message);
      reload();
    } catch (err) {
      clear(result).append(errorBox(err));
      go.disabled = false;
    }
  });
  dialog({
    title: 'İstisnayı geri al',
    body: [h('p', {}, h('strong', {}, item.target), ': istisna kalkar ve kural yeniden uygulanır. İstisna kaydı silinmez; geçmişte kalır.'),
      h('label', { class: 'field', for: 'excRevokeNote' }, 'Gerekçe'), note, result],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: note, onClose: () => opener?.focus?.(),
  });
}

/** Kural merkezi → İstisnalar sekmesi. ``onRules``: uzlaştırma sekmesine geçiş (birikme uyarısındaki düğme). */
export function exceptionsPanel({ onRules }) {
  const box = h('div', { id: 'exceptionsBox' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
  let status = 'open';

  async function load() {
    let data;
    try {
      data = await ruleExceptions(status);
    } catch (err) {
      clear(box).append(errorBox(err));
      return;
    }
    if (!data) {
      clear(box).append(h('p', { class: 'notice', id: 'exceptionsDemo' }, 'İstisna kayıtları gerçek kurulumda (API modunda) görünür. Açma yeri bağlamdır: öznitelik engeli CI detayında, kayıt yok sayma ve birleştirme yasağı eşleştirme kuyruğunda.'));
      return;
    }
    const c = data.counts;
    const select = h('select', { id: 'excStatus', onchange: (ev) => { status = ev.currentTarget.value; load(); } },
      [['open', `Açık (${n(c.pending + c.active)})`], ['closed', `Kapanmış (${n(c.rejected + c.revoked + c.expired)})`], ['all', 'Tümü']]
        .map(([v, l]) => h('option', { value: v, selected: v === status }, l)));
    const rows = data.items.map((x) => h('tr', { id: `exc-${x.sys_id}` },
      h('td', {}, h('span', { class: 'cell-primary' }, x.kind_label), x.class_label ? h('span', { class: 'cell-sub' }, x.class_label) : null),
      h('td', {}, x.ci_sys_id ? h('a', { href: `#/ci/${x.ci_sys_id}` }, x.target) : x.target),
      h('td', {}, h('span', { class: 'cell-sub exc-reason' }, x.reason)),
      h('td', {}, pill(x.status_label, STATUS_TONE[x.status]),
        x.status === 'active' ? h('span', { class: 'cell-sub' }, `${n(x.days_left)} gün kaldı`) : null,
        x.apply_error ? h('span', { class: 'cell-sub bad' }, x.apply_error) : null),
      h('td', {}, h('span', { class: 'cell-sub' }, `Açan: ${x.requested_by}`),
        x.decided_by ? h('span', { class: 'cell-sub' }, `Karar: ${x.decided_by}`) : null,
        x.ended_by ? h('span', { class: 'cell-sub' }, `Geri alan: ${x.ended_by}`) : null),
      h('td', {}, x.can_decide ? h('button', { class: 'btn small', type: 'button', id: `excDecide-${x.sys_id}`,
        onclick: (ev) => decideDialog(x, ev.currentTarget, load) }, 'Karar ver…') : null,
      x.can_revoke ? h('button', { class: 'btn small secondary', type: 'button', id: `excRevoke-${x.sys_id}`,
        onclick: (ev) => revokeDialog(x, ev.currentTarget, load) }, 'Geri al…') : null,
      x.status === 'pending' && x.own ? h('span', { class: 'cell-sub' }, 'Başka bir kural yöneticisi onaylar') : null)));
    append(clear(box), [
      h('div', { class: 'notice info', role: 'note', id: 'exceptionsHelp' },
        h('strong', {}, 'İstisna kuralı değiştirmez. '),
        'Tek bir CI\'ın tek bir alanına ya da tek bir kaynak kaydına uygulanır; gerekçeli, en çok 365 gün süreli ve dört gözle onaylıdır. ',
        'Öznitelik engelini CI detayında değerin yanından, kayıt yok saymayı ve birleştirme yasağını ',
        h('a', { href: '#/kuyruk' }, 'eşleştirme kuyruğundan'), ' açın.',
        data.can.request ? null : ' İstisna açmak ve onaylamak için Veri sorumlusu (kural yönetimi) rolü gerekir.'),
      data.patterns.length ? h('div', { class: 'notice warn', role: 'note', id: 'exceptionPatterns' },
        h('strong', {}, 'İstisnalar birikiyor: kural yanlış olabilir. '),
        h('ul', { class: 'gap-list' }, data.patterns.map((p) => h('li', {}, p.message))),
        h('button', { class: 'btn small secondary', type: 'button', id: 'exceptionPatternsGo', onclick: onRules }, 'Uzlaştırma kurallarına git')) : null,
      h('div', { class: 'toolbar' },
        h('span', { class: 'exc-filter' }, h('label', { for: 'excStatus' }, 'Göster'), select),
        h('span', { class: 'muted small' }, `Kalite bulgularına verilen istisnalar (${n(data.finding_exceptions.excepted)}) `,
          h('a', { href: data.finding_exceptions.href }, 'CMDB Sağlığı\'nda'), ' yönetilir.')),
      data.items.length
        ? h('div', { class: 'tablewrap' }, h('table', { id: 'excTable', 'aria-label': 'Kural istisnaları' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Tür'), h('th', {}, 'Hedef'), h('th', {}, 'Gerekçe'), h('th', {}, 'Durum'),
            h('th', {}, 'Kişiler'), h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')))),
          h('tbody', {}, rows)))
        : h('p', { class: 'muted', id: 'excEmpty' }, status === 'open' ? 'Açık istisna yok.' : 'Kayıt yok.')]);
  }
  load();
  return box;
}

/** CI detayında açık istisnalar (öznitelik engeli ve birleştirme yasağı). */
export function ciExceptionList(items) {
  return h('ul', { class: 'mini', id: 'ciExceptions' }, items.map((x) => h('li', {},
    h('span', {}, h('strong', {}, x.kind_label), ` · ${x.target}`), ' ', pill(x.status_label, STATUS_TONE[x.status]),
    h('span', { class: 'cell-sub' }, `${x.reason} · bitiş ${formatDateTime(x.valid_until)}`))));
}
