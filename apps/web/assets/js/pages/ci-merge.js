// Mükerrer CI giderme (D1.2b, F1-43, ADR-0094): olası mükerrerler, birleştirme önizlemesi ve onayı, geri alma.
// Arayüz yalnız istek kaydeder; golden record'a uzlaştırıcı yazar ve engelleri uygulama anında yeniden denetler.
// Ana CI'ı insan seçer; Evren gerekçesiyle önerir (ServiceNow'daki kaydı, en çok ilişkisi olan, en eski).
import { h, clear, formatDateTime, pill, section } from '../lib/dom.js';
import { closeOverlay, dialog, toast } from '../lib/shell.js';
import { ciDetail, ciSearch, mergeCis, mergePreview, undoMerge } from '../lib/data.js';

const STATUS_TONE = { pending: 'warn', applied: 'good', rejected: 'bad' };
const MIN_NOTE = 10;
const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/** İstekten sonra uzlaştırıcının uygulamasını kısa süre bekler; sonucu bildirir (uygulanmadıysa gerekçesiyle). */
async function waitForMerge(ciId, requestId, fallback) {
  for (let i = 0; i < 25; i += 1) {
    await wait(400);
    let c;
    try { c = await ciDetail(ciId); } catch { break; }
    const item = c?.dedup?.history?.find((x) => x.id === requestId);
    if (item && item.status !== 'pending') {
      toast(item.status === 'applied' ? item.result_note : `Uygulanmadı: ${item.result_note}`);
      return;
    }
  }
  toast(fallback);
}

function noteInput(id, placeholder, help) {
  return h('input', { type: 'text', id, maxlength: '2000', minlength: String(MIN_NOTE), placeholder, 'aria-describedby': help, required: true,
    oninput: (ev) => { if (ev.currentTarget.value.trim().length >= MIN_NOTE) ev.currentTarget.removeAttribute('aria-invalid'); } });
}

function noteOk(note) {
  if (note.value.trim().length >= MIN_NOTE) {
    note.removeAttribute('aria-invalid');
    return true;
  }
  note.setAttribute('aria-invalid', 'true');
  toast(`Gerekçe en az ${MIN_NOTE} karakter olmalı; denetim izine yazılır.`);
  note.focus();
  return false;
}

/** Mükerrer olarak birleştirilmiş CI'ın panelin üstündeki şeridi. */
export function duplicateBanner(c, onUndo) {
  const d = c.dedup?.duplicate_of;
  if (!d) return null;
  const item = c.dedup.history.find((x) => x.action === 'merge' && x.side === 'duplicate' && x.status === 'applied' && !x.undone);
  return h('div', { class: 'notice warn', id: 'ciMergedBanner', role: 'note' },
    h('strong', {}, 'Mükerrer kayıt. '), 'Bu CI ',
    d.hidden ? 'görme yetkiniz olmayan bir CI' : h('a', { href: `#/ci/${d.sys_id}` }, d.name),
    ' ile birleştirildi ve emekliye ayrıldı; kaynak kayıtları ve ilişkileri ana CI\'da. Kayıt silinmedi.',
    item?.can_undo && onUndo ? [' ', h('button', { class: 'btn secondary small', type: 'button', id: 'mergeUndoBanner',
      onclick: (ev) => onUndo(item, ev.currentTarget) }, 'Geri al…')] : null);
}

function historyItem(x, onUndo) {
  return h('li', {},
    h('div', { class: 'pills' }, pill(x.status_label, STATUS_TONE[x.status] || 'neutral'), pill(x.action_label, 'neutral'),
      x.undone ? pill('Geri alındı', 'neutral') : null, x.undo_pending ? pill('Geri alma bekliyor', 'warn') : null),
    h('div', { class: 'small' }, x.side === 'main' ? 'Mükerrer: ' : 'Ana CI: ',
      x.other_hidden ? x.other_name : h('a', { href: `#/ci/${x.other}` }, x.other_name)),
    x.note ? h('div', { class: 'small muted' }, `Gerekçe: ${x.note}`) : null,
    x.result_note ? h('div', { class: 'small' }, x.result_note) : null,
    h('div', { class: 'cell-sub' }, `${x.requested_by} · ${formatDateTime(x.requested_at)}`),
    x.can_undo && onUndo ? h('div', { class: 'link-actions' }, h('button', { class: 'btn secondary small', type: 'button',
      dataset: { undo: x.id }, 'aria-label': `${x.other_name} birleştirmesini geri al`, onclick: (ev) => onUndo(x, ev.currentTarget) }, 'Geri al…')) : null);
}

/**
 * CI panelinin "Mükerrer giderme" bölümü: olası mükerrerler (mükerrer adayı görünümüyle aynı ölçüt), başka bir CI ile
 * birleştirme ve birleştirme geçmişi. ``act``: {merge(other, opener), pick(opener), undo(item, opener)}; demo modunda yok.
 */
export function dedupSection(c, act) {
  const dd = c.dedup;
  if (!dd) return null;
  const canAct = Boolean(act) && dd.can_merge && !dd.pending && !dd.duplicate_of;
  if (!dd.candidates.length && !dd.history.length && !canAct) return null;
  const parts = [];
  if (dd.pending) parts.push(h('p', { class: 'notice warn small', role: 'status' }, 'Bir birleştirme isteği uzlaştırıcının uygulamasını bekliyor.'));
  if (dd.candidates.length) {
    parts.push(h('p', { class: 'muted small' }, 'Olası mükerrerler: aynı güçlü kimlik anahtarını taşıyan ya da eşleştirme kuyruğunda aynı kaydın adayı olan CI\'lar. Ad tek başına kimlik değildir; karar sizindir.'),
      h('ul', { class: 'mini', id: 'ciDuplicates' }, dd.candidates.map((x) => h('li', {},
        h('div', {}, h('a', { href: `#/ci/${x.sys_id}` }, x.name), ' ', pill(x.class_label, 'neutral')),
        h('div', { class: 'pills' }, x.reasons.map((r) => pill(r, 'warn'))),
        canAct ? h('div', { class: 'link-actions' }, h('button', { class: 'btn secondary small', type: 'button', dataset: { merge: x.sys_id },
          'aria-label': `${x.name} ile birleştir`, onclick: (ev) => act.merge(x, ev.currentTarget) }, 'Birleştir…')) : null))));
  } else if (!dd.duplicate_of) {
    parts.push(h('p', { class: 'muted small' }, 'Bu CI ile aynı güçlü kimlik anahtarını paylaşan ya da kuyrukta birlikte aday olan CI yok.'));
  }
  if (canAct) {
    parts.push(h('p', {}, h('button', { class: 'btn ghost small', type: 'button', id: 'mergePick', onclick: (ev) => act.pick(ev.currentTarget) },
      'Başka bir CI ile birleştir…')));
  }
  if (dd.history.length) {
    parts.push(h('h4', {}, 'Birleştirme geçmişi'),
      h('ul', { class: 'mini', id: 'ciMerges' }, dd.history.map((x) => historyItem(x, act?.undo))));
  }
  parts.push(h('p', { class: 'muted small' }, 'Birleştirmede ana CI kalır; mükerrerin kaynak kayıtları, ilişkileri ve bağımlıları ana CI\'a taşınır, mükerrer emekliye ayrılır (silinmez). Birleştirme geri alınabilir.'));
  return section('Mükerrer giderme', ...parts);
}

/** Birleştirilecek CI'ı arayarak seçme (olası mükerrerler dışında kalan bir CI için). */
export function openPickDialog(c, onPick) {
  const q = h('input', { type: 'search', id: 'mergeSearch', placeholder: 'CI ara (ad, FQDN, IP)', 'aria-controls': 'mergeTarget' });
  const target = h('select', { id: 'mergeTarget', size: '6', 'aria-label': 'Birleştirilecek CI' });
  const errors = h('div', { 'aria-live': 'polite' });
  const next = h('button', { class: 'btn', type: 'button', id: 'mergePickNext' }, 'Önizle');
  let seq = 0;
  let timer = null;
  async function search() {
    const my = ++seq;
    let res;
    try {
      res = await ciSearch({ q: q.value.trim() || c.name, limit: 30 });
    } catch (err) {
      clear(errors).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    if (my !== seq) return;
    clear(target);
    res.items.filter((x) => x.sys_id !== c.sys_id).forEach((x) => target.append(
      h('option', { value: x.sys_id, dataset: { name: x.name || '(adsız)' } }, `${x.name || '(adsız)'} · ${x.class_label}`)));
    if (!target.options.length) target.append(h('option', { value: '', disabled: true }, 'Eşleşen CI yok'));
    else target.selectedIndex = 0;
  }
  function choose() {
    const opt = target.selectedOptions[0];
    if (!opt || !opt.value) {
      clear(errors).append(h('div', { class: 'notice bad', role: 'alert' }, 'Birleştirilecek CI\'ı seçin.'));
      q.focus();
      return;
    }
    closeOverlay();
    onPick({ sys_id: opt.value, name: opt.dataset.name });
  }
  next.addEventListener('click', choose);
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 250); });
  q.addEventListener('keydown', (ev) => { if (ev.key === 'ArrowDown') { ev.preventDefault(); target.focus(); } });
  target.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); choose(); } });
  dialog({
    title: `Birleştirilecek CI · ${c.name}`,
    body: [h('p', {}, 'Aynı nesnenin ikinci kaydı olduğunu bildiğiniz CI\'ı seçin. Sonraki adımda ana CI\'ı seçer, ne taşınacağını görür ve onaylarsınız.'),
      h('label', { class: 'field', for: 'mergeSearch' }, 'CI'), q, target, errors],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), next],
    focus: q,
  });
  search();
}

/** Birleştirme önizlemesi ve onayı: ana CI seçimi (öneri gerekçesiyle), engeller, ne olacağı, gerekçe. */
export function openMergeDialog(c, other, onDone) {
  let choice = null;
  let refocus = false;
  let pv = null;
  const box = h('div', { id: 'mergePreview', 'aria-live': 'polite' }, h('p', { class: 'muted' }, 'Önizleme yükleniyor…'));
  const note = noteInput('mergeNote', 'Ör. aynı sunucu; vCenter eski adla ikinci kayıt açmış', 'mergeHelp');
  const confirm = h('button', { class: 'btn danger', type: 'button', id: 'mergeConfirm', disabled: true }, 'Birleştir');

  function paint() {
    const byId = Object.fromEntries(pv.sides.map((s) => [s.sys_id, s]));
    const main = byId[pv.main];
    const dup = byId[pv.duplicate];
    const m = pv.moves;
    const radios = h('fieldset', { class: 'merge-main', id: 'mergeMain' }, h('legend', {}, 'Ana CI (kalacak olan)'),
      pv.sides.map((s) => h('label', { class: 'choice' },
        h('input', { type: 'radio', name: 'mergeMain', value: s.sys_id, checked: s.sys_id === pv.main,
          onchange: () => { choice = s.sys_id; refocus = true; load(); } }),
        h('span', {}, h('strong', {}, s.name), ` · ${s.class_label} · ${s.sources.join(', ') || 'keşif kaynağı yok'} · ${s.relations} ilişki`,
          s.in_servicenow ? ' · ServiceNow\'da kayıtlı' : '',
          s.sys_id === pv.recommended.sys_id ? [' ', pill(`Önerilen: ${pv.recommended.reason}`, 'info')] : null))));
    const effects = [
      `${m.links.length} kaynak kaydı ${main.name} CI'ına taşınır${m.links.length ? ` (${m.links.map((l) => `${l.data_source} · ${l.source_key}`).join(', ')})` : ''}; ana CI kaynak önceliğiyle yeniden uzlaştırılır.`,
      m.relations ? `${m.relations} ilişki ana CI'a taşınır.` : null,
      m.between ? `İki CI arasındaki ${m.between} ilişki kalkar (CI kendisiyle ilişkili olamaz).` : null,
      m.dependents ? `${m.dependents} bağımlı kayıt (yazılım, disk, ağ adaptörü…) ana CI'a taşınır.` : null,
      m.records ? `${m.records} açık süreç kaydı (olay, problem, değişiklik, talep) ana CI'ı gösterir; kapanmış kayıtlar olduğu gibi kalır.` : null,
      m.carried.length ? `Mükerrerde elle girilmiş, ana CI'da boş alanlar aktarılır: ${m.carried.join(', ')}.` : null,
      `${dup.name} emekliye ayrılır ve mükerrer olarak işaretlenir (duplicate_of); silinmez.`,
    ].filter(Boolean);
    clear(box).append(...[radios,
      pv.blockers.length ? h('div', { class: 'notice bad', role: 'alert', id: 'mergeBlockers' }, h('strong', {}, 'Birleştirilemez.'),
        h('ul', {}, pv.blockers.map((b) => h('li', {}, b.message)))) : null,
      h('div', { class: 'notice' }, h('strong', {}, 'Ne olacak'), h('ul', { id: 'mergeEffects' }, effects.map((t) => h('li', {}, t)))),
      ...pv.warnings.map((w) => h('p', { class: 'notice warn small' }, w)),
      pv.can_merge ? null : h('p', { class: 'notice warn small' }, 'Birleştirme yetkiniz yok (iki CI\'ın sınıfında Eşleştirme analisti rolü gerekir).')]
      .filter(Boolean));
    confirm.disabled = !pv.allowed;
    if (refocus) {
      refocus = false;
      box.querySelector('input[name="mergeMain"]:checked')?.focus();
    }
  }
  async function load() {
    try {
      pv = await mergePreview(c.sys_id, other.sys_id, choice);
    } catch (err) {
      confirm.disabled = true;
      clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, `Önizleme alınamadı: ${err.message}`));
      return;
    }
    paint();
  }
  confirm.addEventListener('click', async () => {
    if (!pv?.allowed || !noteOk(note)) return;
    confirm.disabled = true;
    try {
      const res = await mergeCis(pv.main, pv.duplicate, note.value.trim());
      closeOverlay();
      toast(res.message);
      await waitForMerge(c.sys_id, res.id, 'Birleştirme isteği kaydedildi; uzlaştırıcı uyguladığında panel güncellenir.');
      await onDone();
    } catch (err) {
      confirm.disabled = false;
      toast(`Birleştirme isteği kaydedilemedi: ${err.message}`);
    }
  });
  note.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); confirm.click(); } });
  dialog({
    title: `Mükerrer birleştir · ${c.name} ↔ ${other.name}`, wide: true,
    body: [
      h('p', {}, 'Ana CI kalır; öteki CI onun mükerreri olarak birleştirilir. Değerler alan alan seçilmez: mükerrerin kaynak kayıtları ana CI\'a taşınır ve değerleri kaynak önceliği belirler.'),
      box,
      h('label', { class: 'field', for: 'mergeNote' }, 'Gerekçe'), note,
      h('p', { class: 'muted small', id: 'mergeHelp' }, 'Gerekçe adınızla denetim izine yazılır. Birleştirme geri alınabilir: panelde birleştirme geçmişinden "Geri al…".'),
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), confirm],
    focus: note,
  });
  load();
}

/** Uygulanmış birleştirmenin geri alınması (taşınan kayıtlar mükerrere döner, mükerrer yeniden etkin olur). */
export function openUndoDialog(c, item, onDone) {
  const [mainName, dupName] = item.side === 'main' ? [c.name, item.other_name] : [item.other_name, c.name];
  const note = noteInput('undoNote', 'Ör. iki ayrı sunucu; seri numarası farklı çıktı', 'undoHelp');
  const confirm = h('button', { class: 'btn danger', type: 'button', id: 'undoConfirm' }, 'Geri al');
  confirm.addEventListener('click', async () => {
    if (!noteOk(note)) return;
    confirm.disabled = true;
    try {
      const res = await undoMerge(item.id, note.value.trim());
      closeOverlay();
      toast(res.message);
      await waitForMerge(c.sys_id, res.id, 'Geri alma isteği kaydedildi; uzlaştırıcı uyguladığında panel güncellenir.');
      await onDone();
    } catch (err) {
      confirm.disabled = false;
      toast(`Geri alma isteği kaydedilemedi: ${err.message}`);
    }
  });
  note.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); confirm.click(); } });
  dialog({
    title: 'Birleştirmeyi geri al',
    body: [
      h('p', {}, h('strong', {}, dupName), ' kaydının ', h('strong', {}, mainName), ' ile birleştirilmesi geri alınır: birleştirmede taşınan kaynak kayıtları, ilişkiler, bağımlılar ve elle değerler mükerrere döner; mükerrer yeniden etkin olur.'),
      h('p', { class: 'muted small' }, 'Birleştirmeden sonra başka bir CI\'a taşınmış kaynak kayıtlarına dokunulmaz; sonuç notunda sayısı yazılır.'),
      h('label', { class: 'field', for: 'undoNote' }, 'Gerekçe'), note,
      h('p', { class: 'muted small', id: 'undoHelp' }, 'Gerekçe adınızla denetim izine yazılır.'),
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), confirm],
    focus: note,
  });
}
