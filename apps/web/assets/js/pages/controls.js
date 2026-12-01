// GRC Kontrolleri: CMDB tabanlı kontrol sonuçları ve GRC Platformu'na aktarımı (ADR-0025, ADR-0027, ADR-0061).
// Sonuç burada görüldüğü gibi GRC'ye gider: aynı hesap, aynı kanıt. Bağlama, şimdi gönderme ve duraklatma Platform
// operatörünündür; gönderimi görev çalışanı yapar.
import { h, clear, dataTable, formatDateTime, kv, metric, pill, section } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import { CONTROL, backend, controlsView, grcLink, grcLinkCreate, grcLinkUpdate, grcSend, grcView } from '../lib/data.js';

const MIN = 10;
const MODE = {
  'açık': ['GRC Platformu aktarımı açık: bağlı kontrollerin sonucu ve kanıtı görev çalışanınca gönderilir.', 'success'],
  'simülatör': ['GRC Platformu aktarımı simülatörde (geliştirme): gönderimler gerçek GRC\'ye gitmez.', 'warn'],
  'kapalı': ['GRC Platformu aktarımı kapalı: görev çalışanında GRC adresi ve makine anahtarı tanımlı değil. Bağlar kurulabilir; gönderim adres tanımlanınca başlar.', 'warn'],
  bilinmiyor: ['Görev çalışanı çalışmıyor: GRC Platformu\'na gönderim yapılamıyor.', 'warn'],
};
const DELIVERY_TONE = { sent: 'good', pending: 'warn', rejected: 'bad' };

const statusPill = (st) => pill(...(CONTROL[st] || [st, '']));

function field(label, el, hint) {
  return [h('label', { class: 'field', for: el.id }, label), el, hint ? h('p', { class: 'small muted' }, hint) : null];
}

function problem(box, message) {
  clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, message));
}

/** Gerekçeli tek adım (şimdi gönder, duraklat, etkinleştir, bağı kaldır). */
function reasonDialog({ title, intro, action, placeholder, run, onDone }) {
  const why = h('input', { type: 'text', id: 'grcWhy', maxlength: '500', placeholder });
  const error = h('div', { id: 'grcError' });
  const go = h('button', { class: 'btn', type: 'button', id: 'grcGo' }, action);
  const submit = async () => {
    if (why.value.trim().length < MIN) {
      why.setAttribute('aria-invalid', 'true');
      problem(error, `Gerekçe en az ${MIN} karakter olmalı.`);
      why.focus();
      return;
    }
    go.disabled = true;
    try {
      const res = await run(why.value.trim());
      closeOverlay();
      toast(res.message || 'Kaydedildi.');
      await onDone();
    } catch (err) {
      go.disabled = false;
      problem(error, err.message);
    }
  };
  go.addEventListener('click', submit);
  why.addEventListener('input', () => { why.removeAttribute('aria-invalid'); clear(error); });
  why.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); submit(); } });
  dialog({ title, body: [h('p', {}, intro), ...field('Gerekçe', why), error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go], focus: why });
}

/** Bağ kurma veya düzenleme. ``control`` verilmezse kalite kuralı / kampanya seçilir (Kontrol ekle). */
function linkDialog(grc, { control = null, title = null, link = null, onDone }) {
  const catalog = grc.catalog.filter((c) => c.kind !== 'builtin');
  const pick = control || link ? null : h('select', { id: 'grcControlKey' },
    h('option', { value: '' }, 'Seçin…'),
    ['quality', 'campaign'].map((kind) => {
      const items = catalog.filter((c) => c.kind === kind);
      return items.length ? h('optgroup', { label: items[0].kind_tr }, items.map((c) => h('option', { value: c.key }, c.title))) : null;
    }));
  const free = grc.grc_controls.filter((c) => !c.used || c.id === link?.grc_control_id);
  const target = free.length
    ? h('select', { id: 'grcControlId' }, h('option', { value: '' }, 'Seçin…'),
      free.map((c) => h('option', { value: String(c.id), selected: c.id === link?.grc_control_id },
        `${c.code} · ${c.name}${c.frequency ? ` (${c.frequency})` : ''}`)))
    : h('input', { type: 'number', id: 'grcControlId', min: '1', inputmode: 'numeric', value: link ? String(link.grc_control_id) : '',
      placeholder: 'Ör. 12' });
  const isCampaign = () => (control || link?.control || pick?.value || '').startsWith('campaign:');
  const freq = h('select', { id: 'grcFrequency' }, grc.frequencies.filter((f) => f.id !== 'per_run').map((f) =>
    h('option', { value: f.id, selected: f.id === (link?.frequency || 'weekly') }, f.label)));
  const freqNote = h('p', { class: 'small muted', id: 'grcFrequencyNote' });
  const why = h('input', { type: 'text', id: 'grcWhy', maxlength: '500', placeholder: 'Ör. ISO 27001 A.5.9 denetim planı, DK-41' });
  const error = h('div', { id: 'grcError' });
  const save = h('button', { class: 'btn', type: 'button', id: 'grcSave' }, link ? 'Kaydet' : 'Bağla');
  const sync = () => {
    const camp = isCampaign();
    freq.hidden = camp;
    freqNote.textContent = camp ? 'Kampanya sonucu her çalışma sonuçlanınca (görevler kapanınca veya süre dolunca) bir kez gider.'
      : 'GRC\'deki kontrolün sıklığıyla aynı seçin; gerekirse "Şimdi gönder" ile ara sonuç gönderilir.';
  };
  pick?.addEventListener('change', sync);
  sync();
  for (const el of [pick, target, why].filter(Boolean)) el.addEventListener('input', () => { el.removeAttribute('aria-invalid'); clear(error); });
  save.addEventListener('click', async () => {
    const key = control || link?.control || pick?.value;
    const id = Number(target.value);
    const bad = !key ? [pick, 'Bağlanacak kontrolü seçin.']
      : !Number.isInteger(id) || id <= 0 ? [target, 'GRC Platformu\'ndaki otomatik kontrolü seçin.']
        : why.value.trim().length < MIN ? [why, `Gerekçe en az ${MIN} karakter olmalı.`] : null;
    if (bad) {
      bad[0].setAttribute('aria-invalid', 'true');
      problem(error, bad[1]);
      bad[0].focus();
      return;
    }
    save.disabled = true;
    try {
      const reason = why.value.trim();
      const res = link
        ? await grcLinkUpdate(link.sys_id, { grc_control_id: id, ...(isCampaign() ? {} : { frequency: freq.value }), reason })
        : await grcLinkCreate({ control: key, grc_control_id: id, ...(isCampaign() ? {} : { frequency: freq.value }), reason });
      closeOverlay();
      toast(res.message || 'Bağ kaydedildi.');
      await onDone(key);
    } catch (err) {
      save.disabled = false;
      if (err.status === 422 && /grc/i.test(err.code || '')) target.setAttribute('aria-invalid', 'true');
      problem(error, err.message);
    }
  });
  dialog({
    title: link ? `GRC bağını düzenle · ${link.title}` : title || 'Kontrol ekle',
    body: [
      link ? null : h('p', {}, 'Sonuç ve kanıtı GRC Platformu\'ndaki bir otomatik kontrole gönderilir. Bir GRC kontrolüne yalnız bir Evren kontrolü bağlanır; çelişen iki sonuç yazılmaz.'),
      pick ? field('Evren kontrolü', pick, catalog.length ? 'Kalite ve uyum kuralları ile kampanyalar. Hazır kontroller (CMDB-01…06) tablodaki satırından bağlanır.' : 'Bağlanacak kalite kuralı veya kampanya yok.') : null,
      ...field('GRC Platformu kontrolü', target, free.length ? 'Listede GRC\'deki etkin otomatik kontroller var; GRC elle kontrollere makine sonucu yazdırmaz.'
        : 'GRC kontrol listesi henüz okunmadı (aktarım kapalı veya ilk tur). GRC\'deki otomatik kontrolün numarasını yazın.'),
      h('label', { class: 'field', for: 'grcFrequency', hidden: isCampaign() }, 'Sıklık'), freq, freqNote,
      ...field('Gerekçe', why),
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
    focus: pick || target,
  });
}

function historyTable(items, canEvidence) {
  return dataTable({
    label: 'GRC gönderimleri', rows: items, idOf: (x) => String(x.id), empty: 'Henüz gönderim yok.',
    columns: [
      { key: 'created_at', label: 'Zaman', render: (x) => formatDateTime(x.created_at) },
      { key: 'status', label: 'Sonuç', render: (x) => statusPill(x.status) },
      { key: 'state', label: 'Gönderim', render: (x) => h('span', {}, pill(x.state_tr, DELIVERY_TONE[x.state]),
        x.last_error ? h('span', { class: 'cell-sub' }, x.last_error) : null) },
      { key: 'grc', label: 'GRC kaydı', sortable: false, render: (x) => (x.grc_execution_id
        ? h('span', {}, `#${x.grc_execution_id}`, x.grc_finding_id ? h('span', { class: 'cell-sub' }, `bulgu #${x.grc_finding_id}`) : null) : '—') },
      { key: 'evidence', label: 'Kanıt', sortable: false, render: (x) => h('span', {},
        canEvidence ? h('a', { href: `/api/v1/grc/evidence/${x.snapshot}?download=true`, download: '' }, 'İndir') : 'Kanıt',
        h('span', { class: 'cell-sub', title: x.sha256 },
          x.hash_match === true ? 'Özet iki sistemde aynı' : x.hash_match === false ? 'Özet uyuşmuyor' : `SHA-256 ${x.sha256.slice(0, 12)}…`)) },
    ],
  });
}

export async function renderControls(view, param) {
  const d = { controls: [], grc: null };
  let selected = null;
  let table = null;
  async function load() {
    // grc: null = aktarım yok (demo), false = görme izni yok (403)
    [d.controls, d.grc] = await Promise.all([controlsView(), grcView().catch((err) => (err.status === 403 ? false : null))]);
  }
  await load();
  const canExposure = Boolean((await backend()).me?.can?.exposure);

  setHeader({
    title: 'GRC Kontrolleri',
    sub: 'CMDB tabanlı kontrol sonuçları ve GRC Platformu\'na aktarımı.',
    crumbs: [['GRC Kontrolleri']],
  });
  const linkOf = (id) => d.grc?.links.find((l) => l.control === id) || null;
  const canManage = () => Boolean(d.grc?.can_manage);

  async function reload(id = selected) {
    await load();
    paint();
    if (id && d.controls.some((c) => c.id === id)) open(id);
  }

  function linkActions(c, link) {
    if (!canManage()) return null;
    const done = () => reload(c.id);
    if (!link) {
      return h('div', { class: 'grc-actions' }, h('button', { class: 'btn', type: 'button', id: 'grcLinkNew',
        onclick: () => linkDialog(d.grc, { control: c.id, title: `GRC kontrolüne bağla · ${c.title}`, onDone: done }) }, 'GRC kontrolüne bağla…'));
    }
    const active = link.state === 'active';
    return h('div', { class: 'grc-actions' },
      h('button', { class: 'btn', type: 'button', id: 'grcSendNow', disabled: !active, onclick: () => reasonDialog({
        title: `Şimdi gönder · ${c.title}`, action: 'Gönder', onDone: done, placeholder: 'Ör. denetçi ara kanıt istedi',
        intro: 'Görev çalışanı bir sonraki turda kontrolü değerlendirir, kanıtı sabitler ve GRC Platformu\'na gönderir.',
        run: (r) => grcSend(link.sys_id, r) }) }, 'Şimdi gönder…'),
      h('button', { class: 'btn secondary', type: 'button', id: 'grcEdit',
        onclick: () => linkDialog(d.grc, { link, onDone: done }) }, 'Düzenle…'),
      h('button', { class: 'btn secondary', type: 'button', id: 'grcPause', onclick: () => reasonDialog({
        title: `${active ? 'Duraklat' : 'Etkinleştir'} · ${c.title}`, action: active ? 'Duraklat' : 'Etkinleştir', onDone: done,
        intro: active ? 'Duraklatılan bağ gönderilmez; geçmiş gönderimler GRC\'de kalır.' : 'Bağ yeniden sıklığına göre gönderilir.',
        placeholder: 'Ör. GRC bakımı, CAB-881', run: (r) => grcLinkUpdate(link.sys_id, { state: active ? 'paused' : 'active', reason: r }) }) },
      active ? 'Duraklat…' : 'Etkinleştir…'),
      h('button', { class: 'btn ghost', type: 'button', id: 'grcRetire', onclick: () => reasonDialog({
        title: `Bağı kaldır · ${c.title}`, action: 'Bağı kaldır', onDone: done,
        intro: 'Bağ emekliye ayrılır ve bir daha gönderilmez. GRC kontrolü başka bir Evren kontrolüne bağlanabilir.',
        placeholder: 'Ör. kontrol kapsamdan çıktı', run: (r) => grcLinkUpdate(link.sys_id, { state: 'retired', reason: r }) }) }, 'Bağı kaldır…'));
  }

  function grcSection(c) {
    if (d.grc === null) return null;
    if (d.grc === false) return section('GRC Platformu', h('p', { class: 'muted' }, 'GRC aktarımını görmek için Platform okuma izni gerekir.'));
    const link = linkOf(c.id);
    if (!link) {
      return section('GRC Platformu', h('p', { class: 'muted', id: 'grcUnlinked' }, 'Bu kontrol GRC Platformu\'na bağlı değil; sonuç yalnız burada görünür.'),
        linkActions(c, null));
    }
    const last = link.last;
    const hist = h('div', { id: 'grcHistory' }, h('p', { class: 'muted small' }, 'Gönderimler yükleniyor…'));
    grcLink(link.sys_id).then((res) => clear(hist).append(historyTable(res.deliveries.slice(0, 10), d.grc.can_read_evidence)))
      .catch((err) => clear(hist).append(h('p', { class: 'notice bad' }, err.message)));
    return section('GRC Platformu',
      link.grc_present === false ? h('p', { class: 'notice bad', role: 'status' }, 'Bu GRC kontrolü artık GRC\'deki etkin otomatik kontroller arasında değil; gönderim reddedilir. Bağı düzenleyin.') : null,
      last?.state === 'rejected' ? h('p', { class: 'notice bad', role: 'status' }, `Son gönderim reddedildi: ${last.last_error}`) : null,
      kv([
        ['GRC kontrolü', link.grc_control_label || `#${link.grc_control_id}`],
        ['Sıklık', link.frequency_tr],
        ['Bağ', pill(link.state_tr, link.state === 'active' ? 'good' : 'warn')],
        ['Son gönderim', last ? h('span', {}, pill(last.state_tr, DELIVERY_TONE[last.state]), ' ', formatDateTime(last.sent_at || last.created_at)) : 'Henüz yok'],
        ['Şimdi gönder isteği', link.send_requested_at ? `${formatDateTime(link.send_requested_at)} · ${link.send_requested_by}` : '—'],
        ['Gerekçe', link.note],
      ]),
      linkActions(c, link),
      h('h4', {}, 'Gönderim geçmişi'),
      hist);
  }

  function open(id, opener) {
    const c = d.controls.find((x) => x.id === id);
    if (!c) return;
    selected = id;
    const hash = `#/kontroller/${encodeURIComponent(id)}`;
    if (location.hash !== hash) history.replaceState(null, '', hash);
    const [label, tone] = CONTROL[c.status] || [c.status, ''];
    const shown = c.evidence.length;
    const total = c.evidence_total ?? shown;
    openDetail({
      kicker: `GRC kontrolü · ${c.kind === 'builtin' || !c.kind ? c.id : (c.kind === 'quality' ? 'Kalite kuralı' : 'Kampanya')}`, title: c.title, opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/kontroller'); table?.refreshSelection(); },
      body: [
        h('div', { class: 'pills' }, pill(label, tone)),
        h('p', { class: `notice ${c.status === 'inconclusive' ? 'warn' : c.status === 'fail' ? 'bad' : 'success'}` }, c.why),
        section('Kaynak bilgisi (provenance)', kv([
          ['source_system', h('span', { class: 'mono' }, c.provenance.source_system)],
          ['query_reference', h('span', { class: 'mono' }, c.provenance.query_reference)],
          ['collection_status', h('span', { class: 'mono' }, c.provenance.collection_status)],
          ['Bağımlı kaynak', c.provenance.depends_on || '—'],
          ['Örnek / istisna', c.sample_size == null ? `${c.exceptions ?? total} istisna` : `${c.sample_size} incelenen · ${c.exceptions} istisna`],
        ])),
        grcSection(c),
        section(`Kanıt (${total > shown ? `${shown} / ${total}` : shown})`, shown
          ? h('ul', { class: 'mini' }, c.evidence.map((e) => h('li', {}, e.sys_id ? h('a', { href: `#/ci/${e.sys_id}` }, e.name || e.sys_id) : (e.name || '—'),
            e.state ? h('span', { class: 'cell-sub' }, e.state) : h('span', { class: 'cell-sub mono' }, e.sys_id))))
          : c.provenance.restricted
            ? h('p', { class: 'notice', id: 'controlRestricted' }, 'Kısıtlı veri: bu kontrolün kanıtında CI listesi yoktur, GRC\'ye yalnız sayılar gider'
              + (c.provenance.counts ? ` (açık maruziyet görevi ${c.provenance.counts.open_tasks}, süresi geçen ${c.provenance.counts.overdue_tasks})` : '')
              + '. Ayrıntı Maruziyet sayfasında; yalnız Güvenlik okuyucu ve Denetçi görür.',
              canExposure ? [' ', h('a', { href: '#/maruziyet' }, 'Maruziyet sayfasını aç')] : null)
            : h('p', { class: 'muted' }, 'Kanıt yok.')),
      ],
    });
    table?.refreshSelection();
  }

  const box = h('div', { id: 'controlsBody' });
  view.append(box);
  function paint() {
    clear(box);
    const n = (st) => d.controls.filter((c) => c.status === st).length;
    const linked = d.grc ? d.grc.links.length : 0;
    const rejected = d.grc?.counts?.rejected || 0;
    table = dataTable({
      label: 'GRC kontrolleri', rows: d.controls, idOf: (c) => c.id, selectedId: () => selected, onOpen: (c, tr) => open(c.id, tr),
      columns: [
        { key: 'id', label: 'Kontrol', render: (c) => h('span', { class: 'cell-primary' }, c.kind && c.kind !== 'builtin' ? (c.kind === 'quality' ? 'Kalite kuralı' : 'Kampanya') : c.id) },
        { key: 'title', label: 'Başlık' },
        { key: 'status', label: 'Sonuç', render: (c) => statusPill(c.status) },
        { key: 'evidence', label: 'İstisna', num: true, sortValue: (c) => String(c.exceptions ?? c.evidence.length).padStart(6, '0'),
          render: (c) => String(c.exceptions ?? c.evidence.length) },
        { key: 'collection', label: 'Toplama', sortable: false, render: (c) => (c.provenance.collection_status === 'complete' ? 'Tam' : pill('Kısmi', 'warn')) },
        { key: 'grc', label: 'GRC Platformu', sortable: false, render: (c) => {
          const l = linkOf(c.id);
          if (!d.grc) return '—';
          if (!l) return h('span', { class: 'muted' }, 'Bağlı değil');
          return h('span', {}, l.grc_control_label || `#${l.grc_control_id}`,
            h('span', { class: 'cell-sub' }, l.state === 'active' ? l.frequency_tr : l.state_tr,
              l.last ? ' · ' : '', l.last ? pill(l.last.state_tr, DELIVERY_TONE[l.last.state]) : null));
        } },
      ],
    });
    const mode = d.grc ? (MODE[d.grc.mode] || MODE.bilinmiyor) : null;
    box.append(
      mode ? h('p', { class: `notice ${mode[1]}`, id: 'grcMode', role: 'status' }, mode[0]) : null,
      h('div', { class: 'cards' },
        metric({ label: 'Kontrol', value: d.controls.length, foot: linked ? `${linked} tanesi GRC'ye bağlı` : 'GRC\'ye bağlı kontrol yok' }),
        metric({ label: 'Başarısız', value: n('fail'), tone: n('fail') ? 'bad' : 'good', foot: 'GRC\'de bulgu açar' }),
        metric({ label: 'Kesin değil', value: n('inconclusive'), tone: n('inconclusive') ? 'warn' : 'good', foot: 'Kaynak verisi kısmi toplandı' }),
        metric({ label: 'Reddedilen gönderim', value: rejected, tone: rejected ? 'bad' : 'good', foot: rejected ? 'Satırı açıp nedenine bakın' : 'Sorun yok' })),
      canManage() ? h('div', { class: 'grc-actions top' }, h('button', { class: 'btn secondary', type: 'button', id: 'grcAddControl',
        onclick: () => linkDialog(d.grc, { onDone: (key) => reload(key) }) }, 'Kalite kuralı veya kampanya ekle…')) : null,
      table,
      h('p', { class: 'muted small' }, 'Sözleşme GRC Platformu ile ortaktır: kanıt dosyası ve sonuç işlem anahtarıyla (idempotency_key) gider; kısmi toplamada sonuç yalnız "kesin değil" olur; kanıtın SHA-256 özeti iki sistemde karşılaştırılır (docs/08, ADR-0061).'),
    );
  }
  paint();
  if (param) open(decodeURIComponent(param));
  return { update: (p) => (p ? open(decodeURIComponent(p)) : closeDetail({ silent: true })) };
}
