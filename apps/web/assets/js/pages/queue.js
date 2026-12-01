// Eşleştirme kuyruğu: otomatik birleştirilmeyen kaynak kayıtları; yan yana karşılaştırma, kanıtlar, karar.
// API modunda kararlar kalıcıdır (idempotency_key ile); uzlaştırıcı uygular. Demo modunda oturumluk önizlemedir.
// Toplu karar ve atama (F1-29, ADR-0049): seçilen kayıtlara tek gerekçeyle karar (önce önizleme; zayıf veya birbirine
// yakın adaylar, birleştirme yasağı ve sınıf uyumsuzluğu atlanır), kişiye veya gruba atama, "Bana atananlar".
import { h, clear, dataTable, formatDateTime, kv, pill, section, tabs, fold } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import { backend, decide, matchExplain, matchSecondOpinion, queueAssign, queueBulkDecide, queueBulkPreview, queueView,
  refSearch, srcChip, undoDemoDecision } from '../lib/data.js';
import { openExceptionDialog } from './rule-exceptions.js';

const COMPARE = [['name', 'Ad'], ['fqdn', 'FQDN'], ['serial_number', 'Seri numarası'], ['bios_uuid', 'BIOS UUID'],
  ['ip_address', 'IP adresi'], ['os', 'İşletim sistemi'], ['used_for', 'Kullanım amacı']];
const KIND_LABEL = { review: 'İnceleme', insufficient: 'Kimliği yetersiz', unmatched_shadow: 'Gölge kaynak eşleşmedi',
  unmatched_retiring: 'Devredilen kaynak eşleşmedi' };

const BULK = [['merge', 'En iyi adayla birleştir', 'Yalnızca inceleme kayıtlarında; aday güçlü (≥ %50) ve ikinciden açıkça ayrılıyorsa.'],
  ['new_ci', 'Yeni CI aç (ret)', 'Adaylarla aynı nesne değil: her kayıt için yeni CI açılır.'],
  ['defer', 'Ertele', 'Karar sonraya kalır; kayıt kuyrukta kalır.'],
  ['fix_at_source', 'Kaynakta düzeltilsin', 'Kimliği yetersiz veya eşleşmeyen kayıtlar için: veri kaynakta düzeltilecek.']];

function assignedText(a) {
  if (!a) return '—';
  return [a.user?.name, a.group?.name].filter(Boolean).join(' · ');
}

/** Atama penceresi: kişi (arama) ve/veya grup; "Bana ata"; "Atamayı kaldır". */
function openAssign(ids, opener, done) {
  const search = h('input', { type: 'search', id: 'assignSearch', placeholder: 'Kişi ara (ad)', 'aria-label': 'Kişi ara',
    autocomplete: 'off' });
  const user = h('select', { id: 'assignUser', 'aria-label': 'Kişi' }, h('option', { value: '' }, '— kişi yok —'));
  const group = h('select', { id: 'assignGroup', 'aria-label': 'Grup' }, h('option', { value: '' }, '— grup yok —'));
  const status = h('p', { class: 'muted small', 'aria-live': 'polite' });
  let timer = null;
  const loadUsers = async () => {
    const res = await refSearch('sys_user', search.value.trim(), 20);
    clear(user).append(h('option', { value: '' }, '— kişi yok —'), ...res.items.map((u) => h('option', { value: u.sys_id }, u.name)));
    if (res.items.length && search.value.trim()) user.value = res.items[0].sys_id;
    status.textContent = res.items.length ? `${res.items.length} kişi bulundu.` : 'Kişi bulunamadı.';
  };
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(loadUsers, 250); });
  refSearch('sys_user_group', '', 200).then((res) => group.append(...res.items.map((g) => h('option', { value: g.sys_id }, g.name))));
  loadUsers();
  const send = async (target, btn) => {
    btn.disabled = true;
    try {
      const res = await queueAssign(ids, target);
      toast(res.message);
      closeOverlay();
      done();
    } catch (err) {
      status.textContent = `Atama kaydedilemedi: ${err.message}`;
      btn.disabled = false;
    }
  };
  const assignBtn = h('button', { class: 'btn', type: 'button', id: 'assignSave' }, 'Ata');
  assignBtn.addEventListener('click', () => {
    if (!user.value && !group.value) { status.textContent = 'Kişi veya grup seçin.'; return; }
    send({ user: user.value || null, group: group.value || null }, assignBtn);
  });
  const meBtn = h('button', { class: 'btn secondary', type: 'button', id: 'assignMe' }, 'Bana ata');
  meBtn.addEventListener('click', () => send({ me: true, group: group.value || null }, meBtn));
  const clearBtn = h('button', { class: 'btn ghost', type: 'button', id: 'assignClear' }, 'Atamayı kaldır');
  clearBtn.addEventListener('click', () => send({}, clearBtn));
  dialog({
    title: ids.length > 1 ? `${ids.length} kaydı ata` : 'Kaydı ata',
    body: [h('p', { class: 'intro' }, 'Kayıt kişiye, gruba veya ikisine birden atanır. Atanan kişi kaydı "Bana atananlar"da görür; '
      + 'karar yetkisi yine Eşleştirme analisti rolündedir.'),
    h('label', { class: 'field', for: 'assignSearch' }, 'Kişi'), search, user,
    h('label', { class: 'field', for: 'assignGroup' }, 'Grup'), group, status],
    footer: [clearBtn, meBtn, assignBtn], focus: search, onClose: () => opener?.focus?.(),
  });
}

/** Toplu karar penceresi: karar seç → önizle (yazmaz) → gerekçe → uygula. */
function openBulkDecision(ids, opener, done) {
  let decision = 'merge';
  let previewed = null;
  const result = h('div', { id: 'bulkPreview', 'aria-live': 'polite' });
  const note = h('textarea', { id: 'bulkNote', rows: '3', maxlength: '2000', 'aria-label': 'Gerekçe (zorunlu)',
    placeholder: 'Ör. Aynı keşif çalışmasından gelen, seri numarası eşleşen kayıtlar' });
  const previewBtn = h('button', { class: 'btn secondary', type: 'button', id: 'bulkPreviewBtn' }, 'Önizle');
  const applyBtn = h('button', { class: 'btn', type: 'button', id: 'bulkApply', disabled: true }, 'Uygula');
  const sync = () => {
    const ok = previewed?.decision === decision ? previewed.ok_count : 0;
    applyBtn.disabled = !ok || note.value.trim().length < 10;
    applyBtn.textContent = ok ? `Uygula (${ok} kayıt)` : 'Uygula';
  };
  const radios = h('fieldset', { class: 'section', id: 'bulkChoice' }, h('legend', { class: 'sr-only' }, 'Karar'),
    h('h3', {}, 'Karar'),
    BULK.map(([v, label, hint], i) => h('label', { class: 'choice' },
      h('input', { type: 'radio', name: 'bulkDecision', value: v, checked: i === 0,
        onchange: () => { decision = v; previewed = null; clear(result); sync(); } }),
      h('span', {}, label, h('span', { class: 'cell-sub' }, hint)))));
  note.addEventListener('input', sync);
  previewBtn.addEventListener('click', async () => {
    previewBtn.disabled = true;
    clear(result).append(h('p', { class: 'muted small' }, 'Önizleme hazırlanıyor…'));
    try {
      previewed = await queueBulkPreview(ids, decision);
      clear(result).append(
        h('p', { class: previewed.ok_count ? 'notice' : 'notice bad', id: 'bulkSummary', role: 'status' },
          h('strong', {}, `${previewed.ok_count} kayıt: ${previewed.label}. `),
          previewed.skipped_count ? `${previewed.skipped_count} kayıt atlanacak (nedeni tabloda).` : 'Atlanan kayıt yok.'),
        h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Toplu karar önizlemesi' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Kayıt'), h('th', {}, 'Kaynak kaydı'), h('th', {}, 'Sonuç'), h('th', {}, 'Hedef / neden'))),
          h('tbody', {}, previewed.items.map((x) => h('tr', {}, h('td', { class: 'mono' }, x.code), h('td', {}, x.name || '—'),
            h('td', {}, x.ok ? pill('Uygulanır', 'good') : pill('Atlanır', 'warn')),
            h('td', {}, x.ok ? (x.target ? h('a', { href: `#/ci/${x.target.sys_id}` }, `${x.target.name} · %${Math.round(x.target.probability * 100)}`) : '—')
              : x.reason)))))));
    } catch (err) {
      clear(result).append(h('p', { class: 'notice bad', role: 'alert' }, err.message));
      previewed = null;
    } finally {
      previewBtn.disabled = false;
      sync();
    }
  });
  applyBtn.addEventListener('click', async () => {
    if (applyBtn.disabled) return;
    applyBtn.disabled = true;
    try {
      const res = await queueBulkDecide(ids, decision, note.value.trim());
      toast(res.message);
      closeOverlay();
      done();
    } catch (err) {
      clear(result).append(h('p', { class: 'notice bad', role: 'alert' }, err.message,
        err.details?.length ? h('ul', {}, err.details.map((d) => h('li', {}, `${d.kayit}: ${d.neden}`))) : null));
      applyBtn.disabled = false;
    }
  });
  dialog({
    title: `${ids.length} kayıt için toplu karar`, wide: true,
    body: [h('p', { class: 'intro' }, 'Karar her kayda ayrı uygulanır ve tek kararın kurallarına uyar. Önizleme hiçbir şey yazmaz; '
      + 'uygun olmayan kayıtlar nedeniyle atlanır. Gerekçe her kayda ve denetim izine yazılır.'),
    radios, result, h('label', { class: 'field', for: 'bulkNote' }, 'Gerekçe (en az 10 karakter)'), note],
    footer: [h('button', { class: 'btn ghost', type: 'button', onclick: closeOverlay }, 'Vazgeç'), previewBtn, applyBtn],
    focus: previewBtn, onClose: () => opener?.focus?.(),
  });
}

const CONF_TONE = { high: 'good', medium: 'info', low: 'warn' };

/** Kurallı açıklama, önerilen karar ve yapay zekâdan ikinci görüş (Z1.7, ADR-0072). Karar her zaman kişinindir. */
function explainSection(q, onChoose) {
  const box = h('div', { class: 'section', id: 'queueExplain', 'aria-live': 'polite' }, h('h3', {}, 'Neden kuyrukta?'),
    h('p', { class: 'muted small' }, 'Açıklama hazırlanıyor…'));
  const aiBox = h('div', { id: 'queueAi' });
  function proposalView(p) {
    return h('div', { class: 'notice', role: 'status', id: 'queueAiProposal' },
      h('strong', {}, `Yapay zekâ önerisi ${p.number}: ${p.label}`), h('p', { class: 'small' }, p.rationale),
      h('p', { class: 'muted small' }, `Model ${p.model_id} · öneri kaydı; karar sizin. `,
        h('a', { href: '#/oneriler' }, 'Öneriler\'de kabul ya da ret edin →')));
  }
  matchExplain(q.id).then((d) => {
    const s = d.suggestion;
    clear(box).append(h('h3', {}, 'Neden kuyrukta?'), h('p', { id: 'queueExplainText' }, d.paragraph),
      h('div', { class: 'notice', id: 'queueSuggestion' },
        h('strong', {}, `Önerilen karar: ${s.label}`), ' ', pill(`Güven: ${s.confidence_tr}`, CONF_TONE[s.confidence]),
        h('ul', { class: 'mini' }, s.reasons.map((r) => h('li', {}, r))),
        h('p', { class: 'muted small' }, 'Kurallı öneri: kimlik motorunun normalleştirmesiyle karşılaştırma; model kullanılmaz.')),
      aiBox);
    if (s.decision === 'merge' && s.ci_sys_id) onChoose(s.ci_sys_id);
    const ai = d.ai;
    if (ai.pending) {
      aiBox.append(proposalView(ai.pending));
    } else if (ai.can_request && ai.available) {
      const btn = h('button', { class: 'btn small secondary', type: 'button', id: 'queueAiAsk' }, 'Yapay zekâdan ikinci görüş');
      const out = h('div', { 'aria-live': 'polite' });
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        clear(out).append(h('p', { class: 'muted small' }, 'Model yanıtlıyor…'));
        try {
          const r = await matchSecondOpinion(q.id);
          clear(out).append(r.proposal ? proposalView(r.proposal)
            : h('div', { class: 'notice', role: 'status', id: 'queueAiUnsure' }, h('strong', {}, r.label), h('p', { class: 'small' }, r.rationale)));
          if (r.proposal) btn.remove();
          toast(r.message);
        } catch (err) {
          btn.disabled = false;
          clear(out).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
        }
      });
      aiBox.append(h('div', { class: 'panel-actions' }, btn), h('p', { class: 'muted small' },
        `Olgular onaylı modele (${ai.model}) gider; yanıt yalnız adaylardan birini seçebilir ve öneri olarak kaydedilir.`), out);
    } else if (ai.can_request && ai.reason) {
      aiBox.append(h('p', { class: 'muted small', id: 'queueAiOff' }, ai.reason));
    }
  }).catch((err) => { clear(box).append(h('h3', {}, 'Neden kuyrukta?'), h('p', { class: 'muted small' }, err.message)); });
  return box;
}

function same(a, b) {
  if (!a || !b || a === '—' || b === '—') return null;
  return fold(a).split('.')[0] === fold(b).split('.')[0];
}

export async function renderQueue(view, param) {
  const { mode } = await backend();
  let assigned = '';
  let open = await queueView('open', assigned);
  let decided = null;
  let tab = param === 'yetersiz' ? 'insufficient' : 'review';
  let selected = null;
  const picked = new Set();
  const box = h('div');

  setHeader({
    title: 'Eşleştirme Kuyruğu',
    sub: 'Evren\'in emin olamadığı eşleşmeler kararınızı bekliyor.',
    crumbs: [['Eşleştirme Kuyruğu']],
  });

  async function refresh() {
    open = await queueView('open', assigned);
    const live = new Set(open.items.map((q) => q.id));
    for (const id of [...picked]) if (!live.has(id)) picked.delete(id);
    decided = tab === 'decided' ? await queueView('decided') : null;
    render();
  }

  function rows() {
    if (tab === 'decided') return decided?.items || [];
    if (tab === 'other') return open.items.filter((q) => !['review', 'insufficient'].includes(q.kind));
    return open.items.filter((q) => q.kind === tab);
  }

  const bulkOn = () => mode === 'api' && open.can_decide && tab !== 'decided';

  function bulkBar() {
    if (!bulkOn() || !picked.size) return null;
    const ids = [...picked];
    return h('div', { class: 'notice bulk-bar', id: 'bulkBar', role: 'region', 'aria-label': 'Toplu işlem' },
      h('strong', { id: 'bulkCount' }, `${ids.length} kayıt seçildi`),
      h('button', { class: 'btn small', type: 'button', id: 'bulkDecide',
        onclick: (ev) => openBulkDecision(ids, ev.currentTarget, () => { picked.clear(); refresh(); }) }, 'Toplu karar…'),
      h('button', { class: 'btn small secondary', type: 'button', id: 'bulkAssign',
        onclick: (ev) => openAssign(ids, ev.currentTarget, () => { picked.clear(); refresh(); }) }, 'Ata…'),
      h('button', { class: 'btn small ghost', type: 'button', id: 'bulkClear',
        onclick: () => { picked.clear(); render(); } }, 'Seçimi temizle'));
  }

  function pickColumn(list) {
    const allBox = h('input', { type: 'checkbox', id: 'queuePickAll', 'aria-label': 'Görünen kayıtların tümünü seç',
      checked: list.length > 0 && list.every((q) => picked.has(q.id)),
      onchange: (ev) => { for (const q of list) { if (ev.target.checked) picked.add(q.id); else picked.delete(q.id); } render(); } });
    return { key: 'pick', label: allBox, sortable: false,
      render: (q) => h('input', { type: 'checkbox', checked: picked.has(q.id), dataset: { pick: q.id },
        'aria-label': `Seç: ${q.code || q.id} ${q.record.name || ''}`.trim(),
        onclick: (ev) => ev.stopPropagation(), onkeydown: (ev) => ev.stopPropagation(),
        onchange: (ev) => { if (ev.target.checked) picked.add(q.id); else picked.delete(q.id); render(); } }) };
  }

  function render() {
    clear(box);
    const count = (k) => open.items.filter((q) => q.kind === k).length;
    const others = open.items.filter((q) => !['review', 'insufficient'].includes(q.kind)).length;
    const tabItems = [{ id: 'review', label: 'İnceleme', count: count('review') },
      { id: 'insufficient', label: 'Kimliği yetersiz', count: count('insufficient') }];
    if (others) tabItems.push({ id: 'other', label: 'Eşleşmeyen (gölge/devir)', count: others });
    tabItems.push({ id: 'decided', label: mode === 'api' ? 'Karar verilenler' : 'Bu oturumda karar verilen' });
    const list = rows();
    const filter = mode === 'api' && tab !== 'decided' ? h('label', { class: 'field-inline' }, 'Atama ',
      h('select', { id: 'queueAssigned', 'aria-label': 'Atama süzgeci',
        onchange: async (ev) => { assigned = ev.target.value; picked.clear(); await refresh(); } },
      [['', 'Tümü'], ['me', `Bana atananlar (${open.assigned_to_me ?? 0})`], ['none', 'Atanmamış']]
        .map(([v, label]) => h('option', { value: v, selected: v === assigned }, label)))) : null;
    const columns = [
      { key: 'code', label: 'Kayıt', render: (q) => h('span', { class: 'cell-primary' }, q.code || q.id) },
      { key: 'data_source', label: 'Kaynak', render: (q) => srcChip(q.data_source, q.role) },
      { key: 'name', label: 'Kaynak kaydı', sortValue: (q) => q.record.name,
        render: (q) => h('span', {}, q.record.name || q.source_key, h('span', { class: 'cell-sub' }, q.class_label)) },
      { key: 'summary', label: 'Neden', sortable: false, render: (q) => h('span', { class: 'small' }, q.reasons[0] || q.summary) },
      { key: 'best', label: 'En iyi aday', sortValue: (q) => q.candidates[0]?.name,
        render: (q) => (q.candidates.length ? h('span', {}, q.candidates[0].name,
          h('span', { class: 'cell-sub' }, q.candidates.length > 1 ? `+${q.candidates.length - 1} aday` : q.candidates[0].class_label)) : '—') },
      mode === 'api' ? { key: 'assigned', label: 'Atanan', sortValue: (q) => assignedText(q.assigned), render: (q) => assignedText(q.assigned) } : null,
      { key: 'state', label: 'Durum', sortable: false,
        render: (q) => (q.decision ? (q.decision.error ? pill(`${q.decision.label} · uygulanamadı`, 'bad')
          : pill(q.decision.label + (q.decision.applied ? ' · uygulandı' : ''), 'good'))
          : pill(KIND_LABEL[q.kind] || q.kind, q.kind === 'review' ? 'bad' : 'warn')) },
    ].filter(Boolean);
    if (bulkOn()) columns.unshift(pickColumn(list));
    box.append(
      h('div', { class: 'toolbar' }, tabs(tabItems, tab, async (t) => {
        tab = t;
        if (t === 'decided') { decided = null; render(); decided = await queueView('decided'); }
        render();
      }, 'Kuyruk görünümü'), filter),
      bulkBar() || '',
      dataTable({
        label: 'Eşleştirme kuyruğu', rows: list, idOf: (q) => q.id, selectedId: () => selected,
        onOpen: (q, tr) => openItem(q.id, tr),
        empty: tab === 'decided' ? (decided === null ? 'Yükleniyor…' : 'Henüz karar verilmedi.') : 'Bu görünümde bekleyen kayıt yok.',
        columns,
      }),
      h('p', { class: 'muted small' }, mode === 'api'
        ? 'Kararlar kalıcıdır ve karar verenin kimliğiyle kaydedilir. Uzlaştırıcı uyguladığında kimlik bağı kurulur ve CI güncellenir.'
        : 'Demo modu: kararlar yalnızca bu oturumda tutulur. API ile çalışırken kalıcı olarak kaydedilir.'),
    );
  }

  async function submit(q, body, opener) {
    try {
      const res = await decide(q, body);
      toast(`${q.code || q.id}: ${res.label || res.decision}. ${res.message || ''}`.trim());
      closeDetail();
      await refresh();
    } catch (err) {
      toast(`Karar kaydedilemedi: ${err.message}`);
      opener?.focus?.();
    }
  }

  function openItem(id, opener) {
    const q = [...open.items, ...(decided?.items || [])].find((x) => x.id === id);
    if (!q) return;
    selected = id;
    if (location.hash !== `#/kuyruk/${id}`) history.replaceState(null, '', `#/kuyruk/${id}`);
    const cands = q.candidates;
    let choice = cands[0]?.sys_id || null;
    const table = h('div', { class: 'tablewrap' }, h('table', { class: 'compare', 'aria-label': 'Kaynak kaydı ve adaylar' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Öznitelik'), h('th', {}, `Kaynak kaydı (${q.data_source})`),
        cands.map((c, i) => h('th', {}, `Aday ${i + 1}`)))),
      h('tbody', {}, COMPARE.filter(([k]) => q.record[k] || cands.some((c) => c.attributes[k])).map(([k, label]) => h('tr', {},
        h('th', { scope: 'row' }, label), h('td', {}, q.record[k] || '—'),
        cands.map((c) => {
          const v = c.attributes[k] || '—';
          const eq = same(q.record[k], v);
          return h('td', { class: eq === null ? '' : eq ? 'same' : 'diff' }, v);
        }))))));
    const evidence = q.features.length
      ? h('ul', { class: 'evidence' }, q.features.map((f) => h('li', {},
          h('span', { class: `w ${f.weight >= 0 ? 'plus' : 'minus'}` }, `${f.weight > 0 ? '+' : ''}${String(f.weight).replace('.', ',')}`),
          h('span', {}, f.detail))))
      : h('p', { class: 'muted' }, 'Ek kanıt yok.');
    const picker = cands.length > 1 ? h('fieldset', { class: 'section' }, h('legend', { class: 'sr-only' }, 'Birleştirilecek aday'),
      h('h3', {}, 'Birleştirilecek aday'),
      cands.map((c, i) => h('label', { class: 'choice' },
        h('input', { type: 'radio', name: 'cand', value: c.sys_id, checked: i === 0, onchange: () => { choice = c.sys_id; } }),
        h('span', {}, `Aday ${i + 1}: ${c.name} · ${c.class_label} · %${Math.round(c.probability * 1000) / 10}`,
          h('span', { class: 'cell-sub mono' }, c.sys_id))))) : null;
    const note = h('input', { type: 'text', id: 'decisionNote', placeholder: 'Gerekçe (isteğe bağlı; denetim izine yazılır)',
      'aria-label': 'Karar gerekçesi', maxlength: '2000' });
    const canDecide = open.can_decide && !q.decision;
    const act = (decision, extra = {}) => submit(q, { decision, note: note.value.trim() || null, ...extra }, opener);
    const similar = mode === 'api' && canDecide ? open.items.filter((x) => x.group_key === q.group_key) : [];
    const assignSection = mode === 'api' && !q.decision ? section('Atama',
      h('p', { class: 'small', id: 'queueAssignedText' }, q.assigned
        ? [h('strong', {}, assignedText(q.assigned)), q.assigned.at ? h('span', { class: 'cell-sub' }, `${q.assigned.by || ''} · ${formatDateTime(q.assigned.at)}`) : null]
        : 'Atanmamış.'),
      open.can_decide ? h('div', { class: 'panel-actions' },
        h('button', { class: 'btn small secondary', type: 'button', id: 'queueAssignOne',
          onclick: (ev) => openAssign([q.id], ev.currentTarget, () => { closeDetail(); refresh(); }) }, 'Ata…'),
        similar.length > 1 ? h('button', { class: 'btn small secondary', type: 'button', id: 'queuePickSimilar',
          onclick: () => { for (const x of similar) picked.add(x.id); closeDetail(); render(); document.getElementById('bulkDecide')?.focus(); } },
        `Benzerlerini seç (${similar.length})`) : null) : null,
      similar.length > 1 ? h('p', { class: 'muted small' }, `Aynı kaynak, sınıf ve nedenle bekleyen ${similar.length} kayıt var; birlikte karar verebilirsiniz.`) : null) : null;

    let footer = [];
    if (q.decision && mode === 'demo') {
      footer = [h('button', { class: 'btn secondary', type: 'button', onclick: () => { undoDemoDecision(q.id); toast(`${q.code}: karar geri alındı.`); closeDetail(); refresh(); } }, 'Kararı geri al')];
    } else if (canDecide && q.kind === 'review') {
      footer = [h('button', { class: 'btn secondary', type: 'button', onclick: () => act('defer') }, 'Ertele'),
        h('button', { class: 'btn secondary', type: 'button', onclick: () => act('new_ci') }, 'Ret: yeni CI aç'),
        cands.length ? h('button', { class: 'btn', type: 'button', id: 'mergeBtn', onclick: () => act('merge', { ci_sys_id: choice }) }, 'Adayla birleştir') : null];
    } else if (canDecide) {
      footer = [h('button', { class: 'btn secondary', type: 'button', onclick: () => act('fix_at_source') }, 'Kaynakta düzeltilsin'),
        cands.length ? h('button', { class: 'btn', type: 'button', onclick: () => act('merge', { ci_sys_id: cands[0].sys_id }) }, `Elle bağla: ${cands[0].name}`) : null];
    }

    openDetail({
      kicker: `Eşleştirme · ${q.code || q.id}`, title: q.record.name || q.source_key, opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/kuyruk'); box.querySelector('.tablewrap')?.refreshSelection?.(); },
      body: [
        h('div', { class: `notice ${q.kind === 'review' ? 'bad' : 'warn'}` }, h('strong', {}, q.summary.split(';')[0]),
          q.reasons.length ? h('ul', {}, q.reasons.map((r) => h('li', {}, r))) : null),
        mode === 'api' && !q.decision ? explainSection(q, (ci) => {
          choice = ci;
          const r = document.querySelector(`input[name="cand"][value="${CSS.escape(ci)}"]`);
          if (r) r.checked = true;
        }) : null,
        q.decision ? h('p', { class: `notice ${q.decision.error ? 'bad' : 'success'}` }, `Karar: ${q.decision.label}`,
          q.decision.by ? ` · ${q.decision.by}` : '', q.decision.at ? ` · ${formatDateTime(q.decision.at)}` : '',
          q.decision.error ? ` · ${q.decision.error}` : q.decision.applied ? ' · uzlaştırıcı uyguladı'
            : mode === 'api' ? ' · uygulanmayı bekliyor' : '') : null,
        section('Kaynak kaydı', kv([
          ['Kaynak', srcChip(q.data_source, q.role)], ['Kaynak anahtarı', h('span', { class: 'mono' }, q.source_key)],
          ['Sınıf ipucu', q.class_label], ['Gözlem', formatDateTime(q.observed_at)], q.rule ? ['Eşleşen kural', q.rule] : null,
          q.lookup.ip.length ? ['IP adresleri', q.lookup.ip.join(', ')] : null, q.lookup.mac.length ? ['MAC adresleri', q.lookup.mac.join(', ')] : null,
        ])),
        cands.length ? section('Yan yana karşılaştırma', table, h('p', { class: 'muted small' }, 'Yeşil: aynı · Kırmızı: farklı (çelişki). Ad karşılaştırması alan adı eki olmadan yapılır.')) : null,
        section('Kanıtlar (log-odds ağırlığı)', evidence),
        cands.length ? section('Adayların kaynakları', h('ul', { class: 'mini' }, cands.map((c, i) => h('li', {},
          h('a', { href: `#/ci/${c.sys_id}` }, `Aday ${i + 1}: ${c.name}`), ' ', h('span', { class: 'pills' }, c.sources.map((src) => srcChip(src)))))))
          : null,
        assignSection,
        canDecide ? picker : null,
        canDecide ? section('Gerekçe', note) : null,
        mode === 'api' && open.can_except && !q.decision ? section('Kural istisnası',
          h('p', { class: 'muted small' }, 'Kural bu kayıtta yanlış sonuç veriyorsa: test veya hayalet kaydı yok sayın; aynı adlı başka bir sunucuyla birleşmesini yasaklayın. Başka bir kural yöneticisi onaylar.'),
          h('div', { class: 'panel-actions' },
            h('button', { class: 'btn small secondary', type: 'button', id: 'excIgnore',
              onclick: (ev) => openExceptionDialog({ kind: 'ignore_record', target: { data_source: q.data_source, source_key: q.source_key },
                summary: `${q.data_source} · ${q.source_key}`, opener: ev.currentTarget }) }, 'Kaydı yok say…'),
            cands.length ? h('button', { class: 'btn small secondary', type: 'button', id: 'excNoMerge',
              onclick: (ev) => openExceptionDialog({ kind: 'no_merge', target: { data_source: q.data_source, source_key: q.source_key },
                summary: `${q.data_source} · ${q.source_key}`, choiceField: 'ci_sys_id', choiceLabel: 'Birleşmeyecek CI',
                choices: cands.map((c, i) => ({ value: c.sys_id, label: `Aday ${i + 1}: ${c.name} · ${c.class_label}` })),
                opener: ev.currentTarget }) }, 'Birleştirme yasağı…') : null)) : null,
        !open.can_decide && !q.decision ? h('p', { class: 'notice' }, 'Karar vermek için Eşleştirme analisti rolü gerekir.') : null,
      ],
      footer,
    });
    box.querySelector('.tablewrap')?.refreshSelection?.();
  }

  view.append(box);
  render();
  const route = (p) => {
    if (p && p !== 'yetersiz') {
      const q = open.items.find((x) => x.id === p);
      if (q) { tab = ['review', 'insufficient'].includes(q.kind) ? q.kind : 'other'; render(); openItem(q.id); }
    } else {
      if (p === 'yetersiz') { tab = 'insufficient'; render(); }
      closeDetail({ silent: true });
    }
  };
  route(param);
  return { update: route };
}
