// Anomaliler (Z1.8, F3-04, ADR-0073): Evren'in açtığı ve insan incelemesi bekleyen bütün bulgular — yetkisiz
// değişiklik, kaynak hacmi sapması, emekli CI'ın yeniden görülmesi, reddedilen sahiplik onayı. Her birinde ne olduğu,
// olası nedenler (kurallı ipuçları; güven, kanıt ve "ne yapmalı") ve isteğe bağlı yapay zekâ görüşü. Karar Veri
// sorumlusunundur: İncelendi, Yanlış alarm (gerekçeli) ya da Yeniden aç.
import { h, append, clear, dataTable, formatDateTime, kv, metric, pill, section, tabs } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import { anomalyExplain, anomalyList, anomalySecondOpinion, backend, reviewAnomaly } from '../lib/data.js';

const SEV_TONE = { critical: 'bad', high: 'bad', medium: 'warn', low: 'neutral' };
const STATUS_TONE = { open: 'warn', acknowledged: 'info', resolved: 'good', false_positive: 'neutral' };
const CONF_TONE = { high: 'bad', medium: 'warn', low: 'neutral' };
const VIEWS = [['open', 'Açık'], ['reviewed', 'İncelenen'], ['all', 'Hepsi']];

function hintItem(hy, i) {
  return h('li', { class: 'hint', id: `anomalyHint-${hy.id}` },
    h('div', { class: 'pills' }, pill(`${i + 1}. olası neden`, 'neutral'), pill(`Güven ${hy.confidence_tr.toLocaleLowerCase('tr')}`, CONF_TONE[hy.confidence])),
    h('strong', {}, hy.label),
    hy.evidence.length ? h('ul', { class: 'mini' }, hy.evidence.map((e) => h('li', { class: 'cell-sub' }, e))) : null,
    h('p', { class: 'small' }, h('b', {}, 'Ne yapmalı: '), hy.action));
}

/** Yapay zekâ görüşü bölümü: bekleyen öneri, iste düğmesi ya da neden kapalı olduğu. */
function aiSection(d, onAsk) {
  const ai = d.ai;
  if (ai.pending) {
    const p = ai.pending;
    return h('div', { id: 'anomalyAiProposal', tabindex: '-1' },
      h('div', { class: 'pills' }, pill(`Yapay zekâ önerisi ${p.number}`, 'info'), pill('Karar bekliyor', 'warn')),
      h('p', { class: 'small' }, h('b', {}, 'Olası neden: '), p.label),
      h('p', { class: 'small muted' }, p.rationale),
      h('p', { class: 'small' }, 'Kabul ya da ret: ', h('a', { href: '#/oneriler' }, 'Öneriler'),
        `. Kabul edilirse anomali "incelendi" olur. Model: ${p.model_id}.`));
  }
  if (!ai.available) return h('p', { class: 'muted small', id: 'anomalyAiOff' }, ai.reason);
  if (!ai.can_request) return h('p', { class: 'muted small', id: 'anomalyAiOff' }, d.status !== 'open' ? 'Yapay zekâ görüşü yalnız açık anomali için istenir.' : 'Yapay zekâ görüşünü Veri sorumlusu ister.');
  const ask = h('button', { class: 'btn secondary small', type: 'button', id: 'anomalyAiAsk', onclick: async () => {
    ask.disabled = true;
    try {
      await onAsk();
    } finally {
      ask.disabled = false;
    }
  } }, 'Yapay zekâya sor');
  return h('div', { id: 'anomalyAi', tabindex: '-1' },
    h('p', { class: 'small muted' }, `Model (${ai.model}) yalnız yukarıdaki olası nedenlerden birini seçebilir; seçimi öneri olarak kaydedilir, kararı siz verirsiniz. Yanlış alarm öneremez.`),
    ask);
}

export async function renderAnomalies(view, param) {
  const { mode } = await backend();
  setHeader({ title: 'Anomaliler', sub: 'Evren\'in açtığı ve incelemenizi bekleyen bulgular; her birinde olası neden ve ne yapılacağı.', crumbs: [['Anomaliler']] });
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Anomaliler canlı API ile çalışır: uzlaştırıcının açtığı yetkisiz değişiklik, kaynak hacmi sapması, emekli CI\'ın yeniden görülmesi ve reddedilen sahiplik onayı.'));
    return {};
  }
  const state = { view: 'open', kind: '' };
  let d = null;
  let selected = null;
  let table = null;
  const cards = h('div', { class: 'cards', id: 'anomalyCards' });
  const tabBox = h('div');
  const kindSel = h('select', { id: 'anomalyKind', 'aria-label': 'Anomali türü' });
  const status = h('p', { class: 'muted small', id: 'anomalyStatus', 'aria-live': 'polite' });
  const listBox = h('div', { id: 'anomalyList' });
  append(view, [h('p', { class: 'muted' }, 'Evren bir anomaliyi kendisi kapatmaz (onaylı değişiklik kaydı gelirse yetkisiz değişiklik kendiliğinden kapanır). Olası nedenler kurallarla, anomalinin kanıtı ve çevresindeki kayıtlardan çıkarılır; karar sizindir.'),
    cards, tabBox, h('div', { class: 'toolbar' }, h('div', {}, h('label', { class: 'field-inline', for: 'anomalyKind' }, 'Tür '), kindSel)), status, listBox]);

  async function review(a, st, note) {
    try {
      const res = await reviewAnomaly(a.sys_id, st, note);
      toast(`Karar kaydedildi: ${res.status_label}`);
      await load();
      await open(a.sys_id, null);
    } catch (err) {
      toast(`Karar kaydedilemedi: ${err.message}`);
    }
  }

  function falsePositive(a) {
    const note = h('input', { type: 'text', id: 'anomalyNote', maxlength: '2000', required: 'required', 'aria-describedby': 'anomalyNoteHelp',
      placeholder: 'Ör. kaynak aynı değeri iki birimle raporluyor; CHG numarası…' });
    const confirm = h('button', { class: 'btn', type: 'button', id: 'anomalyNoteSend', onclick: async () => {
      if (!note.value.trim()) {
        note.setAttribute('aria-invalid', 'true');
        toast('Gerekçe zorunludur.');
        note.focus();
        return;
      }
      confirm.disabled = true;
      closeOverlay();
      await review(a, 'false_positive', note.value.trim());
    } }, 'Yanlış alarm olarak işaretle');
    note.addEventListener('input', () => note.removeAttribute('aria-invalid'));
    note.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); confirm.click(); } });
    dialog({ title: 'Yanlış alarm', focus: note,
      body: [h('p', {}, 'Anomali yanlış alarm olarak kapanır. Kayıt silinmez; karar adınızla denetim izine yazılır ve gerekirse yeniden açılabilir.'),
        h('label', { class: 'field', for: 'anomalyNote' }, 'Gerekçe'), note,
        h('p', { class: 'muted small', id: 'anomalyNoteHelp' }, 'Yetkisiz değişiklikte yanlış alarm GRC kontrolü CMDB-05\'in kanıtından çıkar.')],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), confirm] });
  }

  function actions(x) {
    if (!x.can_review) return [];
    const btn = (label, st, tone, id) => h('button', { class: `btn ${tone}`, type: 'button', id, onclick: () => (st === 'false_positive' ? falsePositive(x) : review(x, st, null)) }, label);
    if (x.status === 'open') return [btn('İncelendi', 'acknowledged', '', 'anomalyAck'), btn('Yanlış alarm…', 'false_positive', 'secondary', 'anomalyFalse')];
    if (x.status === 'acknowledged') return [btn('Yanlış alarm…', 'false_positive', 'secondary', 'anomalyFalse'), btn('Yeniden aç', 'open', 'ghost', 'anomalyReopen')];
    if (x.status === 'false_positive') return [btn('Yeniden aç', 'open', 'ghost', 'anomalyReopen')];
    return [];
  }

  async function open(id, opener) {
    let x;
    try {
      x = await anomalyExplain(id);
    } catch (err) {
      toast(`Anomali açılamadı: ${err.message}`);
      return;
    }
    selected = id;
    const hash = `#/anomaliler/${id}`;
    if (location.hash !== hash) history.replaceState(null, '', hash);
    const aiBox = h('div');
    const ask = async () => {
      try {
        const res = await anomalySecondOpinion(id);
        toast(res.message);
        await open(id, null);
        document.getElementById(res.proposal ? 'anomalyAiProposal' : 'anomalyAi')?.focus?.();
      } catch (err) {
        toast(`Yapay zekâ görüşü alınamadı: ${err.message}`);
      }
    };
    append(aiBox, aiSection(x, ask));
    openDetail({
      kicker: `Anomali · ${x.kind_label}`, title: x.subject || x.ci_name || x.data_source || x.kind_label, opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/anomaliler'); table?.refreshSelection(); },
      body: [
        h('div', { class: 'pills' }, pill(x.severity_label, SEV_TONE[x.severity]), pill(x.status_label, STATUS_TONE[x.status]), pill(x.kind_label, 'neutral')),
        h('p', { id: 'anomalyParagraph' }, x.paragraph),
        section('Olası nedenler', x.hypotheses.length
          ? h('ol', { class: 'mini hints', id: 'anomalyHints', 'aria-label': 'Olası nedenler, güçlüden zayıfa' }, x.hypotheses.map(hintItem))
          : h('p', { class: 'muted', id: 'anomalyHints' }, 'Bu tür için olası neden üretilemedi; kanıtı inceleyin.')),
        section('Kanıt', kv([
          ['CI', x.ci_sys_id ? h('a', { href: `#/ci/${x.ci_sys_id}` }, x.ci_name || x.ci_sys_id) : '—'],
          ['Sınıf', x.ci_class || '—'],
          ['Kaynak', x.data_source || '—'],
          ['Tespit', formatDateTime(x.detected_at)],
          ['Evren\'in kaydı', x.explanation || '—'],
          ...(x.reviewed_at ? [['İnceleme', `${x.reviewed_by || ''} · ${formatDateTime(x.reviewed_at)}${x.review_note ? ` · ${x.review_note}` : ''}`]] : []),
        ])),
        section('Yapay zekâ görüşü', aiBox),
      ],
      footer: actions(x),
    });
    table?.refreshSelection();
  }

  function paint() {
    const byKind = Object.fromEntries(d.open_by_kind.map((k) => [k.kind, k]));
    clear(cards).append(
      metric({ label: 'Açık anomali', value: d.open_total, tone: d.open_total ? 'bad' : 'good', foot: d.open_total ? 'İncelemenizi bekliyor' : 'İncelenecek anomali yok' }),
      ...d.open_by_kind.slice(0, 4).map((k) => metric({ label: k.label, value: k.count, tone: k.count ? 'warn' : 'good', foot: 'Açık' })));
    clear(tabBox).append(tabs(VIEWS.map(([id, label]) => ({ id, label, count: id === 'open' ? d.open_total : undefined })), state.view, (id) => {
      state.view = id;
      load();
    }, 'Anomali görünümleri'));
    if (!kindSel.options.length) {
      kindSel.append(h('option', { value: '' }, 'Hepsi'));
      for (const [k, label] of [['unauthorized_change', 'Yetkisiz değişiklik'], ['source_volume', 'Kaynak hacmi sapması'],
        ['retired_ci_seen', 'Emekli CI yeniden görüldü'], ['attestation_rejected', 'Sahiplik onayı reddedildi']]) {
        kindSel.append(h('option', { value: k }, byKind[k] ? `${label} (${byKind[k].count} açık)` : label));
      }
    }
    table = dataTable({
      label: 'Anomaliler', rows: d.items, idOf: (r) => r.sys_id, selectedId: () => selected, onOpen: (r, tr) => open(r.sys_id, tr),
      empty: state.view === 'open' ? 'Açık anomali yok.' : 'Kayıt yok.',
      columns: [
        { key: 'severity', label: 'Önem', sortValue: (r) => String(['critical', 'high', 'medium', 'low'].indexOf(r.severity)), render: (r) => pill(r.severity_label, SEV_TONE[r.severity]) },
        { key: 'kind', label: 'Tür', render: (r) => r.kind_label },
        { key: 'ci', label: 'Konu', sortValue: (r) => r.subject || r.ci_name || r.data_source || '', render: (r) => h('span', {},
          h('span', { class: 'cell-primary' }, r.subject || r.ci_name || r.data_source || '—'), r.ci_name && r.data_source ? h('div', { class: 'cell-sub' }, r.data_source) : null) },
        { key: 'summary', label: 'Özet', sortable: false, render: (r) => h('span', { class: 'cell-sub' }, r.summary) },
        { key: 'detected_at', label: 'Tespit', render: (r) => formatDateTime(r.detected_at) },
        { key: 'status', label: 'Durum', render: (r) => pill(r.status_label, STATUS_TONE[r.status]) },
      ],
    });
    clear(listBox).append(table);
    status.textContent = `${d.items.length} anomali.`;
  }

  async function load() {
    status.textContent = 'Yükleniyor…';
    d = await anomalyList(state.view, state.kind);
    paint();
  }
  kindSel.addEventListener('change', () => { state.kind = kindSel.value; load(); });
  await load();
  if (param) await open(param, null);
  return {
    update(p) {
      if (!p) { if (selected) closeDetail(); return; }
      if (p !== selected) open(p, null);
    },
  };
}
