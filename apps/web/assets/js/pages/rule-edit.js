// Kural değişikliği (K1.2, ADR-0047): Kural merkezi'nden uzlaştırma önceliği, veri tazeleme ve eskime eşiği değişikliği.
// Akış: değiştir → "Etkiyi gör" (kuru çalıştırma, yazmaz) → "Taslak oluştur" (değişiklik seti) → Veri modeli → Değişiklik
// setleri'nde onaya gönder; hazırlayan dışında biri onaylar ve yayınlar (kural 6). Taslak düğmesi yalnızca güncel girdilerle
// yapılmış bir provadan sonra açılır: girdi değişince prova yeniden istenir.
import { h, clear, formatNumber } from '../lib/dom.js';
import { closeOverlay, dialog, toast } from '../lib/shell.js';
import { createChangeSet, ruleChangePreview } from '../lib/data.js';

const WRITER_KINDS = ['manual', 'itsm', 'platform']; // kural 5: yönetişim alanlarını yazabilen rol türleri

function numberInput(id, value, min, max, label) {
  return h('input', { type: 'number', id, min: String(min), max: String(max), step: '1', inputmode: 'numeric',
    value: value === undefined || value === null ? '' : String(value), 'aria-label': label });
}

function previewBox(res, roleLabel) {
  if (!res.ok) {
    return h('div', { class: 'notice bad', role: 'alert', id: 'rulePreviewErrors' },
      h('strong', {}, 'Bu değişiklik kurallara uymuyor. '), h('ul', {}, res.errors.map((e) => h('li', {}, e))));
  }
  const d = res.dry_run || {};
  const rec = d.reconcile;
  const st = d.staleness;
  const parts = [h('ul', { class: 'mini', id: 'rulePreviewNotes' }, (d.notes || []).map((n) => h('li', {}, n)))];
  if (rec?.shifts?.length) {
    parts.push(h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Kaynağı değişecek alanlar', id: 'rulePreviewShifts' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Alan'), h('th', {}, 'Bugün kazanan'), h('th', {}, 'Değişiklikten sonra'),
        h('th', { class: 'num' }, 'Değer'))),
      h('tbody', {}, rec.shifts.map((x) => h('tr', {}, h('td', {}, x.attribute),
        h('td', {}, roleLabel[x.from_role] || x.from_role || 'değer yok'), h('td', {}, roleLabel[x.to_role] || x.to_role || 'değer yok'),
        h('td', { class: 'num' }, formatNumber(x.count))))))));
  }
  if (rec?.samples?.length) {
    parts.push(h('p', { class: 'small muted' }, 'Örnek CI\'lar: ',
      rec.samples.slice(0, 5).map((x, i) => [i ? ', ' : '', h('a', { href: `#/ci/${x.sys_id}` }, x.name || x.sys_id), ` (${x.attribute})`])));
  }
  const ide = d.identify;
  const RISK = { merge: 'başka CI\'a giderdi', attach: 'otomatik bağlanırdı', duplicate: 'mükerrer CI açardı', review: 'kuyruğa düşerdi' };
  if (ide?.moves?.length) {
    parts.push(h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Sonucu değişecek kayıtlar', id: 'rulePreviewMoves' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Bugünkü kuralla'), h('th', {}, 'Yeni kuralla'), h('th', { class: 'num' }, 'Kayıt'))),
      h('tbody', {}, ide.moves.map((m) => h('tr', {}, h('td', {}, m.from), h('td', {}, m.to), h('td', { class: 'num' }, formatNumber(m.count))))))));
  }
  if (ide?.samples?.length) {
    parts.push(h('ul', { class: 'mini', id: 'rulePreviewRecords' }, ide.samples.slice(0, 6).map((x) => h('li', {},
      h('strong', {}, `${x.data_source} · ${x.source_key}`),
      x.current_ci ? [' — bugün ', h('a', { href: `#/ci/${x.current_ci}` }, x.current_name || x.current_ci)] : ' — bugün bağı yok',
      `: ${x.from} → ${x.to}`,
      x.to_ci && x.to_ci !== x.current_ci ? [' (', h('a', { href: `#/ci/${x.to_ci}` }, x.to_name || x.to_ci), ')'] : null,
      x.risk ? h('span', { class: 'pill warn' }, RISK[x.risk]) : null))));
  }
  const dep = d.dependent;
  if (dep?.samples?.length) {
    const DEP_RISK = { missing: 'yeni girdinin alanları yok', collision: 'aynı ana CI içinde aynı anahtar' };
    parts.push(h('ul', { class: 'mini', id: 'rulePreviewDependents' }, dep.samples.slice(0, 6).map((x) => h('li', {},
      h('a', { href: `#/ci/${x.ci}` }, x.name || x.ci),
      x.others?.length ? ` ve ${x.others.join(', ')}` : null, ' ',
      h('span', { class: `pill ${x.risk === 'collision' ? 'bad' : 'warn'}` }, DEP_RISK[x.risk] || x.risk)))));
  }
  if (st?.samples?.length) {
    parts.push(h('p', { class: 'small muted' }, 'Örnek CI\'lar: ',
      st.samples.slice(0, 5).map((x, i) => [i ? ', ' : '', h('a', { href: `#/ci/${x.sys_id}` }, x.name || x.sys_id), ` (${x.from} → ${x.to})`])));
  }
  return h('div', { class: d.high ? 'notice warn' : 'notice', id: 'rulePreviewResult', role: 'status' }, parts);
}

/**
 * ``spec``: { title, intro, fields: Node[], read(): {change | changes, name} | {error}, focus, preview?, render?, done?,
 * after? }. Ortak akış: prova → taslak. ``preview(changes)`` ve ``render(res)`` verilmezse kural provası (kuru
 * çalıştırma). ``changes`` birden çok işlemi tek sette taşır (ör. politika eşikleri); ``after(res)`` taslaktan sonra.
 */
export function openFlow(spec, roleLabel, opener) {
  const preview = spec.preview || ruleChangePreview;
  const render = spec.render || ((res) => previewBox(res, roleLabel));
  const result = h('div', { id: 'rulePreviewBox', 'aria-live': 'polite' });
  let previewedKey = null;
  const previewBtn = h('button', { class: 'btn secondary', type: 'button', id: 'ruleImpactBtn' }, 'Etkiyi gör');
  const createBtn = h('button', { class: 'btn', type: 'button', id: 'ruleCreate', disabled: true,
    title: 'Önce "Etkiyi gör" ile provayı çalıştırın' }, 'Taslak oluştur');
  const listOf = (x) => x.changes || (x.change ? [x.change] : []);
  const keyOf = (x) => JSON.stringify(listOf(x));
  const invalidate = () => {
    const r = spec.read();
    if (!listOf(r).length || keyOf(r) !== previewedKey) { createBtn.disabled = true; }
  };
  const form = h('div', { class: 'rule-form' }, spec.fields);
  form.addEventListener('input', invalidate);
  form.addEventListener('change', invalidate);

  previewBtn.addEventListener('click', async () => {
    const r = spec.read();
    if (r.error) { clear(result).append(h('p', { class: 'notice bad', role: 'alert' }, r.error)); return; }
    previewBtn.disabled = true;
    clear(result).append(h('p', { class: 'muted small' }, 'Prova çalışıyor…'));
    try {
      const res = await preview(listOf(r));
      clear(result).append(render(res));
      previewedKey = res.ok ? keyOf(r) : null;
      createBtn.disabled = !res.ok;
      if (res.ok) createBtn.focus();
    } catch (err) {
      clear(result).append(h('p', { class: 'notice bad', role: 'alert' }, err.message));
    } finally {
      previewBtn.disabled = false;
    }
  });

  createBtn.addEventListener('click', async () => {
    const r = spec.read();
    if (r.error || keyOf(r) !== previewedKey) { createBtn.disabled = true; return; }
    createBtn.disabled = true;
    try {
      const res = await createChangeSet({ name: r.name, description: r.description || null, changes: listOf(r) });
      clear(result).append(h('div', { class: 'notice success', role: 'status', id: 'ruleDraftDone' },
        h('strong', {}, 'Taslak oluşturuldu. '),
        'Onaya göndermek için değişiklik setini açın; hazırlayan dışında biri onaylar ve yayınlar. ',
        h('a', { href: `#/sema/${res.id}`, id: 'ruleDraftLink', onclick: () => closeOverlay() }, 'Değişiklik setini aç')));
      toast(spec.done || 'Kural değişikliği taslak olarak kaydedildi.');
      spec.after?.(res);
      document.getElementById('ruleDraftLink')?.focus();
    } catch (err) {
      clear(result).append(h('div', { class: 'notice bad', role: 'alert' }, err.message,
        err.details?.length ? h('ul', {}, err.details.map((x) => h('li', {}, x.hata || JSON.stringify(x)))) : null));
      createBtn.disabled = false;
    }
  });

  dialog({
    title: spec.title, wide: true,
    body: [h('p', { class: 'intro' }, spec.intro), form, result],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), previewBtn, createBtn],
    focus: spec.focus, onClose: () => opener?.focus?.(),
  });
}

/** Uzlaştırma kuralı: var olan grubun öncelikleri ya da (``group`` yoksa) boşluktaki alan için yeni kural. */
export function editReconciliation({ group, cls, classLabel, attributes, roles, governance, opener }) {
  const roleLabel = Object.fromEntries(roles.map((r) => [r.name, r.label_tr]));
  const attrList = group ? group.attributes : attributes;
  const attrNames = attrList.map((a) => a.name);
  const governed = attrNames.some((a) => governance.includes(a));
  const writers = roles.filter((r) => r.ci_attribute_source !== false);
  const inputs = {};
  const items = writers.map((r) => {
    const locked = governed && !WRITER_KINDS.includes(r.kind);
    const inp = numberInput(`prio-${r.name}`, group?.priorities?.[r.name], 1, 999, `${r.label_tr} önceliği`);
    if (locked) {
      inp.disabled = true;
      inp.value = '';
      inp.title = 'Kural 5: keşif, izleme ve güvenlik araçları yönetişim alanlarını yazamaz';
    }
    inputs[r.name] = inp;
    return h('label', { class: `prio-item${locked ? ' locked' : ''}` }, h('span', {}, r.label_tr), inp,
      locked ? h('small', {}, 'Yazamaz (kural 5)') : null);
  });
  const desc = h('input', { type: 'text', id: 'ruleDesc', maxlength: '120', value: group?.description || '',
    placeholder: 'Ör. Sanal makine örneği kimliği', 'aria-label': 'Kural açıklaması', 'aria-required': group ? 'false' : 'true' });
  const fields = [
    h('p', { class: 'small' }, h('strong', {}, `${classLabel} · `), attrList.map((a) => a.label || a.name).join(', ')),
    group ? null : h('label', { class: 'field' }, h('span', {}, 'Kural açıklaması (zorunlu; ürün adı yazılmaz)'), desc),
    h('p', { class: 'small muted' }, 'Öncelik: küçük sayı kazanır; boş bırakılan rol bu alanlara yazamaz.'),
    h('div', { class: 'prio-grid', id: 'rulePriorities', role: 'group', 'aria-label': 'Rol öncelikleri' }, items),
  ].filter(Boolean);
  const read = () => {
    const priorities = {};
    for (const [role, inp] of Object.entries(inputs)) {
      if (inp.disabled || inp.value.trim() === '') continue;
      const v = Number(inp.value);
      if (!Number.isInteger(v) || v < 1 || v > 999) return { error: `${roleLabel[role]}: öncelik 1–999 arası tam sayı olmalı.` };
      priorities[role] = v;
    }
    if (!Object.keys(priorities).length) return { error: 'En az bir rol için öncelik girin.' };
    const payload = { attributes: attrNames, priorities };
    if (!group) {
      if (desc.value.trim().length < 3) return { error: 'Yeni kural için açıklama yazın (en az 3 karakter).' };
      payload.description = desc.value.trim();
    }
    const label = group ? group.description : payload.description;
    return { change: { op: 'set_reconciliation_rule', table: cls, payload }, name: `Uzlaştırma kuralı: ${label}`.slice(0, 120),
      description: `Kural merkezi'nden hazırlandı (${classLabel}).` };
  };
  openFlow({
    title: group ? `Uzlaştırma kuralını değiştir: ${group.description}` : `Yeni uzlaştırma kuralı: ${classLabel}`,
    intro: governed
      ? 'Bu kural yönetişim alanlarını kapsar: yalnızca elle giriş, ITSM ve platform yazabilir.'
      : 'Kaynaklar aynı alana farklı değer verirse en küçük öncelikli rolün değeri geçerli olur.',
    fields, read, focus: Object.values(inputs).find((i) => !i.disabled) || desc,
  }, roleLabel, opener);
}

/** Veri tazeleme kuralı: süre değişir veya kural kaldırılır. */
export function editRefresh({ rule, roles, opener }) {
  const roleLabel = Object.fromEntries(roles.map((r) => [r.name, r.label_tr]));
  const days = numberInput('refreshDays', rule.effective_days, 1, 90, 'Geçerlilik süresi (gün)');
  const remove = h('input', { type: 'checkbox', id: 'refreshRemove' });
  remove.addEventListener('change', () => { days.disabled = remove.checked; });
  const read = () => {
    if (remove.checked) {
      return { change: { op: 'set_refresh_rule', table: rule.applies_to, element: rule.role, payload: { remove: true } },
        name: `Veri tazeleme kuralını kaldır: ${rule.class_label} · ${roleLabel[rule.role] || rule.role}` };
    }
    const v = Number(days.value);
    if (!Number.isInteger(v) || v < 1 || v > 90) return { error: 'Süre 1–90 gün arası tam sayı olmalı.' };
    return { change: { op: 'set_refresh_rule', table: rule.applies_to, element: rule.role, payload: { effective_days: v } },
      name: `Veri tazeleme: ${rule.class_label} · ${roleLabel[rule.role] || rule.role} ${v} gün` };
  };
  openFlow({
    title: `Veri tazeleme kuralı: ${rule.class_label} · ${roleLabel[rule.role] || rule.role}`,
    intro: 'Bu rolün verisi süreden eskiyse sıradaki yetkili kaynağın taze verisi kabul edilir.',
    fields: [h('label', { class: 'field' }, h('span', {}, 'Geçerlilik süresi (gün)'), days),
      h('label', { class: 'check' }, remove, ' Kuralı kaldır (veri yaşı önemsenmez, öncelik her zaman kazanır)')],
    read, focus: days,
  }, roleLabel, opener);
}

/** Eskime kuralı: eşikler değişir. */
export function editStaleness({ rule, roles, opener }) {
  const roleLabel = Object.fromEntries(roles.map((r) => [r.name, r.label_tr]));
  const stale = numberInput('staleDays', rule.stale_after_days, 1, 365, 'Eskimiş sayılma (gün)');
  const cand = numberInput('candidateDays', rule.absent_candidate_after_days, 2, 730, 'Emekliye ayırma adayı (gün)');
  const read = () => {
    const a = Number(stale.value);
    const b = Number(cand.value);
    if (!Number.isInteger(a) || !Number.isInteger(b) || a < 1 || b <= a || b > 730) {
      return { error: 'Eşikler tam sayı olmalı; aday eşiği eskime eşiğinden büyük olmalı (en çok 730 gün).' };
    }
    return { change: { op: 'set_staleness_rule', table: rule.applies_to, payload: { stale_after_days: a, absent_candidate_after_days: b } },
      name: `Eskime: ${rule.class_label} ${a}/${b} gün` };
  };
  openFlow({
    title: `Eskime kuralı: ${rule.class_label}`,
    intro: 'Hiçbir gözlemci kaynak CI\'ı bu sürede görmezse öneri üretilir; kararı Veri sorumlusu verir, CI silinmez.',
    fields: [h('div', { class: 'edit-grid' }, h('label', { class: 'field' }, h('span', {}, 'Eskimiş sayılma (gün)'), stale),
      h('label', { class: 'field' }, h('span', {}, 'Emekliye ayırma adayı (gün)'), cand))],
    read, focus: stale,
  }, roleLabel, opener);
}

/** Tanımlama (IRE) kuralı: girdiler (öncelik + öznitelikler). Bağımlı kuralda üst bağlam sabittir, yalnız girdiler
 * değişir; seçenekler sınıfın alanlarıdır ve dağıtımdan sonra var olan bağımlı CI'ların anahtarı yeniden yazılır (C1.8). */
export function editIdentification({ rule, roles, opener }) {
  const roleLabel = Object.fromEntries(roles.map((r) => [r.name, r.label_tr]));
  const options = rule.attribute_options || [];
  const list = h('div', { class: 'id-entries', id: 'idEntries' });
  let seq = 0;
  const fire = () => list.dispatchEvent(new Event('input', { bubbles: true }));

  function entryRow(entry) {
    seq += 1;
    const n = seq;
    const prio = numberInput(`idPrio-${n}`, entry?.priority ?? (100 * (list.children.length + 1)), 1, 9999, `${n}. girdi önceliği`);
    const boxes = options.map((o) => h('label', { class: 'check' }, h('input', {
      type: 'checkbox', value: o.name, checked: !!entry?.attributes?.includes(o.name), 'data-entry': String(n),
    }), ` ${o.label}${o.key ? '' : ' (değiştirici)'}`));
    const remove = h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `${n}. girdiyi kaldır`,
      onclick: () => { row.remove(); fire(); } }, 'Kaldır');
    const row = h('fieldset', { class: 'id-entry', 'data-entry': String(n) },
      h('legend', {}, 'Girdi'), h('div', { class: 'id-entry-head' },
        h('label', { class: 'field-inline' }, 'Öncelik ', prio), remove),
      h('div', { class: 'id-attrs' }, boxes));
    return row;
  }
  rule.entries.forEach((e) => list.append(entryRow(e)));
  const add = h('button', { class: 'btn secondary small', type: 'button', id: 'idAddEntry',
    onclick: () => { const r = entryRow(null); list.append(r); r.querySelector('input')?.focus(); fire(); } }, 'Girdi ekle');

  const read = () => {
    const entries = [...list.querySelectorAll('fieldset.id-entry')].map((fs) => ({
      priority: Number(fs.querySelector('input[type=number]').value),
      attributes: [...fs.querySelectorAll('input[type=checkbox]:checked')].map((c) => c.value),
    }));
    if (!entries.length) return { error: 'En az bir girdi olmalı.' };
    if (entries.some((e) => !Number.isInteger(e.priority) || e.priority < 1 || e.priority > 9999)) return { error: 'Öncelikler 1–9999 arası tam sayı olmalı.' };
    if (new Set(entries.map((e) => e.priority)).size !== entries.length) return { error: 'İki girdi aynı önceliği alamaz.' };
    if (entries.some((e) => !e.attributes.length)) return { error: 'Her girdide en az bir öznitelik seçin.' };
    return { change: { op: 'set_identification_rule', table: rule.applies_to, payload: { entries: entries.sort((a, b) => a.priority - b.priority) } },
      name: `Tanımlama kuralı: ${rule.class_label}`.slice(0, 120), description: 'Kural merkezi\'nden hazırlandı (tanımlama).' };
  };
  const context = rule.independent ? null : h('div', { class: 'notice', id: 'idContext' },
    h('strong', {}, 'Bağımlı kural. '), rule.context ? `${rule.context.text}. ${rule.context.scope_text} ` : '',
    'Üst bağlam bu ekrandan değişmez; yalnız girdiler değişir.');
  openFlow({
    title: `Tanımlama kuralını değiştir: ${rule.class_label}`,
    intro: rule.independent
      ? 'Girdiler küçük öncelikten büyüğe denenir; seçilen özniteliklerin hepsi aynıysa kayıt o CI sayılır. Var olan bağlar değişmez; kural yalnızca yeni gelen kayıtlara uygulanır.'
      : 'Girdiler küçük öncelikten büyüğe denenir; aynı üst CI içinde seçilen alanların hepsi aynıysa kayıt o CI sayılır. Yayından sonra var olan bağımlı CI\'ların anahtarı yeni girdilerle yeniden yazılır; eski anahtarlar silinmez, bağlar değişmez.',
    fields: [context, list, add].filter(Boolean), read, focus: list.querySelector('input'),
  }, roleLabel, opener);
}
