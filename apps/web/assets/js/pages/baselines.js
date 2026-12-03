// CMDB taban çizgisi (B1, F1-49, ADR-0104): kapsamlı taban, karşılaştırma ve dört gözlü onay. Taban bir kapsamın
// (sınıf, hizmet zinciri ya da sorgu) alındığı andaki konfigürasyonudur; içerik değişim geçmişinden kurulur ve özetle
// doğrulanır. Karşılaştırma her değişen alanın nedenini gösterir: onaylı değişiklik, yetkisiz değişiklik, elle düzenleme.
import { h, append, clear, formatDateTime, formatNumber, kv, metric, pill } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import {
  backend, baselineApprove, baselineCompare, baselineCreate, baselineDetail, baselinePreview, baselineRetire,
  baselines, ciFacets, ciSearch,
} from '../lib/data.js';

const n = (v) => formatNumber(v || 0);
const STATE_TONE = { draft: 'warn', approved: 'good', retired: 'neutral' };
const WHY_TONE = { authorized: 'good', unauthorized: 'bad', pending: 'warn', manual: 'neutral', recorded: 'neutral', unknown: 'bad' };
const KINDS = [['class', 'Sınıf (alt sınıflarıyla)'], ['service', 'Hizmet ve aşağı zinciri'], ['query', 'Sorgu (ServiceNow encoded query)']];

export async function renderBaselines(view) {
  setHeader({ title: 'Taban çizgileri', sub: 'Onaylı konfigürasyon ve bugünden sapması.', crumbs: [['Taban çizgileri']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note', id: 'baselineDemo' }, h('strong', {}, 'Demo modu. '),
      'Taban çizgileri değişim geçmişinden kurulur; canlı API ile çalışır.'));
    return {};
  }
  const listBox = h('div', { id: 'baselineList' });
  const compareBox = h('div', { id: 'baselineCompare' });
  let data = null;

  async function reload(openId) {
    data = await baselines();
    const add = data.can.create
      ? h('button', { class: 'btn', type: 'button', id: 'baselineNew', onclick: newDialog }, 'Yeni taban…') : null;
    const rows = data.items.map((b) => h('tr', { id: `bl-${b.sys_id}`, tabindex: '0', class: 'clickable',
      onclick: () => openBaseline(b.sys_id), onkeydown: (ev) => { if (ev.key === 'Enter') openBaseline(b.sys_id); } },
    h('td', {}, h('span', { class: 'cell-primary' }, b.name), h('span', { class: 'cell-sub' }, b.scope_text)),
    h('td', {}, formatDateTime(b.taken_at)),
    h('td', { class: 'num' }, n(b.member_count)),
    h('td', {}, pill(b.state_label, STATE_TONE[b.state]), b.snapshot ? h('span', { class: 'cell-sub' }, 'Kopyası alındı') : null)));
    append(clear(listBox), [
      h('div', { class: 'notice info', role: 'note', id: 'baselineHelp' },
        h('strong', {}, 'Taban, bir kapsamın onaylanmış hâlidir. '),
        'Değişiklikten önce taban alın, sonra bugünle karşılaştırın: eklenen ve çıkan CI\'lar, değişen alanlar ve her ',
        'değişikliğin nedeni (onaylı değişiklik, yetkisiz değişiklik, elle düzenleme) görünür. Bütün CMDB taban olmaz; ',
        `bir sınıf, hizmet ya da sorgu seçin (en çok ${n(data.max_members)} CI). İçerik değişim geçmişinden kurulur ve özetle doğrulanır.`),
      h('div', { class: 'toolbar' }, h('span', { class: 'muted small' },
        `${n(data.counts.draft)} taslak · ${n(data.counts.approved)} onaylı · ${n(data.counts.retired)} emekli`), add),
      data.items.length
        ? h('div', { class: 'tablewrap' }, h('table', { id: 'baselineTable', 'aria-label': 'Taban çizgileri' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Taban ve kapsam'), h('th', {}, 'Alındı'), h('th', { class: 'num' }, 'CI'),
            h('th', {}, 'Durum'))),
          h('tbody', {}, rows)))
        : h('p', { class: 'muted', id: 'baselineEmpty' }, 'Henüz taban alınmadı.'),
    ]);
    if (openId) openBaseline(openId);
  }

  async function newDialog() {
    const name = h('input', { id: 'blName', type: 'text', maxlength: '120', required: true, autocomplete: 'off' });
    const desc = h('textarea', { id: 'blDesc', rows: '2', maxlength: '1000' });
    const kind = h('select', { id: 'blKind' }, KINDS.map(([v, l]) => h('option', { value: v }, l)));
    const valueBox = h('div', { id: 'blValueBox' });
    const result = h('p', { id: 'blPreview', class: 'muted small', 'aria-live': 'polite' });
    const facets = await ciFacets();
    const classes = [...(facets.classes || [])].sort((a, b) => (a.label_tr || a.name).localeCompare(b.label_tr || b.name, 'tr'));
    let valueEl = null;
    let classEl = null;

    async function kindChanged() {
      clear(valueBox);
      classEl = null;
      if (kind.value === 'class') {
        valueEl = h('select', { id: 'blValue' }, classes.filter((c) => c.name !== 'cmdb_ci')
          .map((c) => h('option', { value: c.name }, c.label_tr || c.name)));
        append(valueBox, [h('label', { class: 'field', for: 'blValue' }, 'Sınıf'), valueEl]);
      } else if (kind.value === 'service') {
        const svc = await ciSearch({ cls: 'cmdb_ci_service', limit: 200 });
        valueEl = h('select', { id: 'blValue' }, (svc.items || []).map((s) => h('option', { value: s.sys_id }, s.name || s.sys_id)));
        append(valueBox, [h('label', { class: 'field', for: 'blValue' }, 'Hizmet'), valueEl,
          (svc.items || []).length ? null : h('p', { class: 'muted small' }, 'Hizmet kaydı bulunamadı.')]);
      } else {
        classEl = h('select', { id: 'blClass' }, classes.map((c) => h('option', { value: c.name, selected: c.name === 'cmdb_ci' }, c.label_tr || c.name)));
        valueEl = h('input', { id: 'blValue', type: 'text', maxlength: '2000', placeholder: 'ör. used_for=Production^location=…' });
        append(valueBox, [h('label', { class: 'field', for: 'blClass' }, 'Sınıf'), classEl,
          h('label', { class: 'field', for: 'blValue' }, 'Sorgu'), valueEl]);
      }
      result.textContent = '';
    }
    const scope = () => ({ kind: kind.value, value: valueEl?.value || '', ...(classEl ? { class: classEl.value } : {}) });
    const check = h('button', { class: 'btn secondary', type: 'button', id: 'blCheck', onclick: async () => {
      const res = await baselinePreview(scope());
      result.className = res.valid ? 'small' : 'notice bad small';
      result.textContent = res.valid ? `${res.scope_text}: ${n(res.count)} CI.` : res.problem;
    } }, 'Kapsamı denetle');
    const save = h('button', { class: 'btn', type: 'button', id: 'blSave', onclick: async () => {
      if (!name.value.trim()) { name.focus(); return; }
      save.disabled = true;
      try {
        const b = await baselineCreate({ name: name.value, description: desc.value || null, scope: scope() });
        closeOverlay();
        toast(`Taban alındı: ${n(b.member_count)} CI.`);
        await reload(b.sys_id);
      } catch (err) {
        result.className = 'notice bad small';
        result.textContent = err.message;
      } finally {
        save.disabled = false;
      }
    } }, 'Tabanı al');
    kind.addEventListener('change', kindChanged);
    await kindChanged();
    dialog({
      title: 'Yeni taban', wide: true, focus: name,
      body: [
        h('label', { class: 'field', for: 'blName' }, 'Ad'), name,
        h('label', { class: 'field', for: 'blDesc' }, 'Açıklama (isteğe bağlı)'), desc,
        h('label', { class: 'field', for: 'blKind' }, 'Kapsam'), kind, valueBox, result,
        h('p', { class: 'muted small' }, 'Taban şu anki hâli alır. Başka bir Konfigürasyon yöneticisi onaylayınca onaylı taban olur.'),
      ],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), check, save],
    });
  }

  async function openBaseline(id) {
    const b = await baselineDetail(id);
    const others = data.items.filter((x) => x.sys_id !== id);
    const against = h('select', { id: 'blAgainst', 'aria-label': 'Karşılaştırılacak' },
      h('option', { value: 'now' }, 'Bugün'), others.map((o) => h('option', { value: o.sys_id }, o.name)));
    const run = h('button', { class: 'btn', type: 'button', id: 'blCompare', onclick: () => compare(id, against.value) }, 'Karşılaştır');
    const actions = [];
    if (b.can.approve) {
      actions.push(h('button', { class: 'btn', type: 'button', id: 'blApprove', onclick: () => approveDialog(b) }, 'Onayla…'));
    }
    if (b.can.retire) {
      actions.push(h('button', { class: 'btn secondary', type: 'button', id: 'blRetire', onclick: () => retireDialog(b) }, 'Emekliye ayır…'));
    }
    openDetail({
      kicker: 'Taban çizgisi', title: b.name,
      body: [
        h('p', {}, pill(b.state_label, STATE_TONE[b.state]), ' ', b.scope_text),
        b.description ? h('p', { class: 'muted' }, b.description) : null,
        kv([
          ['Alındı', formatDateTime(b.taken_at)], ['Alan', b.created_by],
          b.approved_by ? ['Onaylayan', `${b.approved_by} · ${formatDateTime(b.approved_at)}`] : null,
          b.approval_note ? ['Onay notu', b.approval_note] : null,
          b.retired_by ? ['Emekliye ayıran', `${b.retired_by} · ${b.retire_reason || ''}`] : null,
          ['CI', n(b.member_count)], ['İlişki', n(b.relation_count)],
          ['İçerik özeti', h('code', { title: b.digest }, `${b.digest.slice(0, 16)}…`)],
          ['Kopya', b.snapshot ? `Alındı (${formatDateTime(b.snapshot_at)})` : 'Gerekmedi: içerik değişim geçmişinden kurulur'],
        ]),
        b.can.approve_blocked ? h('p', { class: 'notice small', id: 'blFourEyes' }, b.can.approve_blocked) : null,
        h('h3', {}, 'Karşılaştır'),
        h('div', { class: 'row' }, against, run),
        h('h3', {}, 'Üyelerden'),
        h('ul', { class: 'plain' }, b.members_sample.map((m) => h('li', {}, h('a', { href: `#/ci/${m.sys_id}` }, m.name),
          h('span', { class: 'muted small' }, ` · ${m.class_label}`)))),
        b.hidden_members ? h('p', { class: 'muted small' }, `${n(b.hidden_members)} üye okuma yetkiniz dışında.`) : null,
      ],
      footer: actions,
    });
  }

  async function compare(id, other) {
    clear(compareBox).append(h('p', { class: 'muted small' }, 'Karşılaştırılıyor…'));
    let d;
    try {
      d = await baselineCompare(id, other);
    } catch (err) {
      clear(compareBox).append(h('p', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    closeDetail();
    const c = d.counts;
    const ciRow = (x) => h('li', {}, h('a', { href: `#/ci/${x.sys_id}` }, x.name), h('span', { class: 'muted small' }, ` · ${x.class_label}`));
    const hiddenTotal = d.hidden.cis + d.hidden.attributes + d.hidden.relations;
    const csv = `/api/v1/baselines/${id}/compare?with=${encodeURIComponent(other)}&format=csv`;
    append(clear(compareBox), [
      h('h2', { id: 'blCompareTitle', tabindex: '-1' }, `${d.baseline.name} ↔ ${d.against.label}`),
      h('p', { class: 'muted small' }, `${formatDateTime(d.from)} → ${formatDateTime(d.to)}`),
      d.verified
        ? h('p', { class: 'notice success small', id: 'blVerified' }, d.origin === 'copy'
          ? 'Taban içeriği kopyadan kuruldu ve özeti tutuyor.' : 'Taban içeriği değişim geçmişinden kuruldu ve özeti tutuyor.')
        : h('p', { class: 'notice bad', role: 'alert', id: 'blUnverified' },
          'Taban içeriği özetle doğrulanamadı: değişim geçmişinde kaydı olmayan bir değişiklik var (ör. veritabanında elle). ',
          'Fark yine gösterilir ama kanıt olarak kullanılmamalı; Platform operatörüne bildirin.'),
      d.same ? h('p', { class: 'notice success', id: 'blSame' }, 'Fark yok: kapsam tabandaki hâliyle aynı.') : h('div', { class: 'cards', id: 'blCards' },
        metric({ label: 'Eklenen / çıkan CI', value: `+${n(c.added)} / −${n(c.removed)}`, id: 'blAdded' }),
        metric({ label: 'Değişen CI', value: n(c.changed), foot: `${n(c.attributes)} alan` }),
        metric({ label: 'Onaylı değişiklikle açıklanan', value: n(d.explained.authorized), tone: d.explained.authorized ? 'good' : '',
          foot: `${n(d.explained.other)} alan başka nedenle` }),
        metric({ label: 'Yetkisiz değişiklik', value: n(d.explained.unauthorized), tone: d.explained.unauthorized ? 'bad' : '',
          foot: `İlişki +${n(c.relations_added)} / −${n(c.relations_removed)}` })),
      d.changed.length ? h('div', { class: 'tablewrap' }, h('table', { id: 'blChanged', 'aria-label': 'Değişen alanlar' },
        h('thead', {}, h('tr', {}, h('th', {}, 'CI'), h('th', {}, 'Alan'), h('th', {}, 'Tabanda'), h('th', {}, 'Şimdi'),
          h('th', {}, 'Neden'))),
        h('tbody', {}, d.changed.flatMap((x) => x.attributes.map((a, i) => h('tr', {},
          h('td', {}, i ? '' : h('a', { href: `#/ci/${x.sys_id}` }, x.name), i ? null : h('span', { class: 'cell-sub' }, x.class_label)),
          h('td', {}, a.label), h('td', {}, a.before), h('td', {}, a.after),
          h('td', {}, pill(a.why.text, WHY_TONE[a.why.kind] || 'neutral')))))))) : null,
      d.added.length ? h('div', {}, h('h3', {}, 'Kapsama eklenen CI\'lar'), h('ul', { class: 'plain', id: 'blAddedList' }, d.added.map(ciRow))) : null,
      d.removed.length ? h('div', {}, h('h3', {}, 'Kapsamdan çıkan CI\'lar'), h('ul', { class: 'plain' }, d.removed.map(ciRow))) : null,
      [...d.relations_added.map((r) => ['+', r]), ...d.relations_removed.map((r) => ['−', r])].length
        ? h('div', {}, h('h3', {}, 'İlişkiler'), h('ul', { class: 'plain', id: 'blRelations' },
          [...d.relations_added.map((r) => ['Eklendi', r]), ...d.relations_removed.map((r) => ['Kalktı', r])].map(([what, r]) =>
            h('li', {}, pill(what, what === 'Eklendi' ? 'good' : 'warn'), ` ${r.parent.name} → ${r.child.name}`,
              h('span', { class: 'muted small' }, ` · ${r.type.split('::')[0]}`))))) : null,
      hiddenTotal ? h('p', { class: 'muted small' }, `Okuma yetkiniz dışında: ${n(d.hidden.cis)} CI, ${n(d.hidden.attributes)} alan, ${n(d.hidden.relations)} ilişki.`) : null,
      h('p', {}, h('a', { href: csv, id: 'blCsv', download: '' }, 'CSV olarak indir')),
    ]);
    compareBox.querySelector('#blCompareTitle').focus();
  }

  function approveDialog(b) {
    const note = h('textarea', { id: 'blNote', rows: '3', maxlength: '1000' });
    const send = h('button', { class: 'btn', type: 'button', id: 'blApproveSend', onclick: async () => {
      try {
        await baselineApprove(b.sys_id, note.value || null);
        closeOverlay();
        toast('Taban onaylandı.');
        await reload(b.sys_id);
      } catch (err) { toast(err.message); }
    } }, 'Onayla');
    dialog({
      title: 'Tabanı onayla', focus: note,
      body: [h('p', {}, `"${b.name}" onaylı taban olur. Onay değiştirilemez; taban gerekirse emekliye ayrılır.`),
        h('label', { class: 'field', for: 'blNote' }, 'Not (isteğe bağlı)'), note],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    });
  }

  function retireDialog(b) {
    const reason = h('textarea', { id: 'blReason', rows: '3', maxlength: '1000', required: true });
    const send = h('button', { class: 'btn', type: 'button', id: 'blRetireSend', onclick: async () => {
      if (reason.value.trim().length < 5) { reason.focus(); return; }
      try {
        await baselineRetire(b.sys_id, reason.value);
        closeOverlay();
        closeDetail();
        toast('Taban emekliye ayrıldı.');
        await reload();
      } catch (err) { toast(err.message); }
    } }, 'Emekliye ayır');
    dialog({
      title: 'Tabanı emekliye ayır', focus: reason,
      body: [h('p', {}, `"${b.name}" listeden kalkar; silinmez, geçmişi kalır.`),
        h('label', { class: 'field', for: 'blReason' }, 'Gerekçe'), reason],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    });
  }

  view.append(listBox, compareBox);
  await reload();
  return {};
}
