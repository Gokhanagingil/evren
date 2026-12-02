// Uygulama sahibinin dönemsel gözden geçirmesi (C1.6, F1-37, ADR-0087). Tek ekranda: kaydın bilgileri ve ilişkileri
// (aynı ekranda düzenlenir), gözden geçirme süresince istenen değişiklikler, kontrol listesi ve beyan. "Teyit et"
// bütün maddeler işaretlenince açılır; onay penceresi ne kaydedileceğini söyler. Teyit kanıt olarak saklanır (kişi,
// an, maddeler, kaydın anlık görüntüsünün özeti) ve GRC Platformu'na kampanya sonucuyla gider.
import { h, clear, formatDateTime, kv, pill, section } from '../lib/dom.js';
import { closeOverlay, dialog, setHeader, toast } from '../lib/shell.js';
import { backend, ciDetail, submitTaskReview, taskReview } from '../lib/data.js';
import { openEditDialog } from './ci-edit.js';
import { confirmRemoveRelation, openAddRelationDialog } from './ci-relations.js';

const STATUS = { pending: ['Uygulanmayı bekliyor', 'warn'], applied: ['Uygulandı', 'good'], rejected: ['Reddedildi', 'bad'] };
const verb = (r) => (r.direction === 'parent' ? r.type.split('::')[0] : r.type.split('::')[1]);

function changeRow(c) {
  const [label, tone] = STATUS[c.status] || [c.status, 'neutral'];
  const what = c.kind === 'edit' ? `Alan düzeltmesi: ${c.labels.join(', ')}`
    : `İlişki ${c.action === 'add' ? 'ekleme' : 'kaldırma'}: ${verb(c)} · ${c.target_name || 'görme yetkiniz olmayan CI'}`;
  return h('li', {}, pill(label, tone), ' ', what, h('span', { class: 'cell-sub' }, ` ${formatDateTime(c.at)} · ${c.by}`));
}

function evidence(r) {
  return section('Kanıt', h('p', { class: 'notice good', id: 'reviewDone', role: 'status', tabindex: '-1' },
    h('strong', {}, `${r.outcome_tr}. `), `${r.reviewer_name || r.reviewer} · ${formatDateTime(r.reviewed_at)}`),
  kv([['Beyan', r.statement], ['Maddeler', h('ul', { class: 'mini' }, r.checklist.map((i) => h('li', {}, i.checked ? '☑ ' : '☐ ', i.item)))],
    ['Değişiklik', r.changes.length ? `${r.changes.length} değişiklik istendi` : 'Değişiklik gerekmedi'],
    ['Kaydın özeti (SHA-256)', h('code', { class: 'small', id: 'reviewSha' }, r.snapshot_sha256)],
    r.note ? ['Not', r.note] : null, ['Sahiplik onayı', r.attestation ? 'Bu teyitle yenilendi' : 'Yenilenmedi']]));
}

export async function renderReview(view, param) {
  setHeader({ title: 'Gözden geçirme', sub: 'Uygulamanızın kaydını gözden geçirin, gerekirse düzeltin, sonra teyit edin.',
    crumbs: [['İşlerim', '#/gorevler'], ['Gözden geçirme']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Gözden geçirme canlı API ile çalışır.'));
    return {};
  }
  if (!param) {
    // Gözden geçirme bir göreve bağlıdır; görev seçilmeden açılırsa API'ye boş kimlik gönderilmez (C1.10)
    view.append(h('div', { class: 'notice', role: 'note' }, 'Gözden geçirilecek görev seçilmedi. ',
      h('a', { href: '#/gorevler' }, 'Görevlerim'), ' listesinden kontrol listeli bir görevi açın.'));
    return {};
  }
  const box = h('div', { id: 'reviewPage' });
  view.append(box);

  async function load() {
    let d;
    let c;
    try {
      d = await taskReview(param);
      c = await ciDetail(d.ci.sys_id);
    } catch (err) {
      clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    setHeader({ title: `Gözden geçirme: ${d.ci.name}`, sub: d.campaign?.title || 'Uygulamanızın kaydını gözden geçirin.',
      crumbs: [['İşlerim', '#/gorevler'], [d.task.number, `#/gorevler/${d.task.sys_id}`], ['Gözden geçirme']] });
    const reload = () => load();
    const fields = c.attributes.filter((a) => a.value !== null && a.value !== '');
    const relations = c.relations || [];
    const pendingRel = c.pending_relations || [];
    const editable = d.can_review && c.can_edit;
    const steps = [
      h('p', { class: 'lead', id: 'reviewIntro' }, d.campaign?.instructions
        || 'Kaydın bilgilerini ve ilişkilerini gözden geçirin; yanlış ya da eksik olanı düzeltin, sonra teyit edin.'),
      h('p', { class: 'muted small' }, `${d.task.number} · son tarih ${formatDateTime(d.task.due_at)} · `,
        h('a', { href: `#/ci/${d.ci.sys_id}` }, `${d.ci.class_label}: ${d.ci.name}`)),
      d.blocker && !d.review ? h('div', { class: 'notice warn', role: 'note', id: 'reviewBlocker' }, d.blocker) : null,
      section('1. Bilgiler',
        h('p', { class: 'muted small' }, 'Sahip, destek grubu, sürüm, tür ve kullanım amacı gibi bilgiler. Kaynağı sütununda değerin nereden geldiği yazar.'),
        h('div', { class: 'tablewrap' }, h('table', { class: 'table compact review-fields', id: 'reviewFields' },
          h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Alan'), h('th', { scope: 'col' }, 'Değer'), h('th', { scope: 'col' }, 'Kaynağı'))),
          h('tbody', {}, fields.map((a) => h('tr', {}, h('td', {}, a.label), h('td', {}, a.display ?? String(a.value)), h('td', { class: 'muted' }, a.source)))))),
        editable ? h('div', { class: 'panel-actions' }, h('button', { class: 'btn secondary small', type: 'button', id: 'reviewEdit',
          onclick: (ev) => openEditDialog(c, ev.currentTarget, reload) }, 'Bilgileri düzelt…')) : null),
      section('2. İlişkiler',
        h('p', { class: 'muted small' }, 'Uygulamanın çalıştığı sunucular, kullandığı veritabanları ve hizmetler. Eksik olanı ekleyin, artık geçerli olmayanı kaldırın.'),
        relations.length ? h('ul', { class: 'mini', id: 'reviewRelations' }, relations.map((r) => h('li', {},
          h('span', { class: 'muted' }, `${verb(r)} · `),
          r.hidden ? h('span', { class: 'muted' }, r.target_name) : h('a', { href: `#/ci/${r.target}` }, r.target_name),
          editable && c.can_unrelate && r.manual ? [' ', h('button', { class: 'btn ghost small', type: 'button',
            onclick: () => confirmRemoveRelation(c, r, reload) }, 'Kaldır')] : null)))
          : h('p', { class: 'muted', id: 'reviewRelations' }, 'Kayıtlı ilişki yok.'),
        pendingRel.length ? h('ul', { class: 'mini' }, pendingRel.map((p) => h('li', {},
          pill(p.action === 'add' ? 'Ekleme bekliyor' : 'Kaldırma bekliyor', 'warn'), ` ${verb(p)} · ${p.target_name}`))) : null,
        editable && c.can_relate ? h('div', { class: 'panel-actions' }, h('button', { class: 'btn secondary small', type: 'button', id: 'reviewRelAdd',
          onclick: () => openAddRelationDialog(c, reload) }, 'İlişki ekle…')) : null),
      section('3. Bu gözden geçirmede yapılan değişiklikler',
        d.changes.length ? h('ul', { class: 'mini', id: 'reviewChanges' }, d.changes.map(changeRow))
          : h('p', { class: 'muted small', id: 'reviewChanges' }, 'Henüz değişiklik yok. Değişiklik gerekmiyorsa doğrudan teyit edebilirsiniz.')),
    ];
    if (d.review) {
      steps.push(evidence(d.review));
      append(box, steps);
      return;
    }
    if (!d.can_review) {
      append(box, steps);
      return;
    }
    const checks = d.checklist.map((item, i) => h('input', { type: 'checkbox', id: `reviewItem${i}`, value: String(i) }));
    const ack = h('input', { type: 'checkbox', id: 'reviewAck' });
    const note = h('textarea', { id: 'reviewNote', rows: '2', maxlength: '2000', placeholder: 'İsteğe bağlı: düzelttikleriniz ya da notunuz' });
    const go = h('button', { class: 'btn', type: 'button', id: 'reviewConfirm', disabled: true }, 'Teyit et…');
    const left = h('p', { class: 'muted small', id: 'reviewLeft', 'aria-live': 'polite' });
    const update = () => {
      const missing = checks.filter((x) => !x.checked).length + (ack.checked ? 0 : 1);
      go.disabled = missing > 0;
      left.textContent = missing ? `Teyit için ${missing} işaret kaldı.` : 'Hazır: teyit edebilirsiniz.';
    };
    for (const el of [...checks, ack]) el.addEventListener('change', update);
    update();
    go.addEventListener('click', () => {
      const send = h('button', { class: 'btn', type: 'button', id: 'reviewSend' }, 'Evet, teyit ediyorum');
      const out = h('div', { 'aria-live': 'polite' });
      send.addEventListener('click', async () => {
        send.disabled = true;
        try {
          const res = await submitTaskReview(param, { checked: checks.filter((x) => x.checked).map((x) => Number(x.value)),
            acknowledged: ack.checked, note: note.value.trim() });
          closeOverlay();
          toast(res.message);
          await load();
          document.getElementById('reviewDone')?.focus();
        } catch (err) {
          send.disabled = false;
          clear(out).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
        }
      });
      dialog({
        title: 'Teyidi onaylayın',
        body: [h('p', {}, d.statement),
          h('p', { class: 'muted small' }, `Kaydedilecek: adınız, şu an, ${d.checklist.length} madde, kaydın şu anki bilgileri ve ilişkilerinin özeti`,
            d.changes.length ? ` ve bu gözden geçirmedeki ${d.changes.length} değişiklik (sonuç: düzeltildi ve teyit edildi).` : ' (sonuç: teyit edildi).',
            ' Kanıt değiştirilemez ve GRC Platformu\'na gider.'), out],
        footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
        focus: send,
      });
    });
    steps.push(section('4. Kontrol listesi ve teyit',
      h('fieldset', { class: 'checklist', id: 'reviewChecklist' }, h('legend', {}, 'Kontrol ettiklerinizi işaretleyin'),
        d.checklist.map((item, i) => h('div', { class: 'check-row' }, checks[i], h('label', { for: `reviewItem${i}` }, item)))),
      h('div', { class: 'check-row statement' }, ack, h('label', { for: 'reviewAck' }, h('strong', {}, d.statement))),
      h('label', { class: 'field', for: 'reviewNote' }, 'Not'), note, left,
      h('div', { class: 'panel-actions' }, go,
        h('a', { class: 'btn ghost', href: `#/gorevler/${d.task.sys_id}` }, 'Geçerli değil ya da benim değil…'))));
    append(box, steps);
  }

  function append(target, children) {
    clear(target).append(...children.filter(Boolean));
  }

  await load();
  return {};
}
