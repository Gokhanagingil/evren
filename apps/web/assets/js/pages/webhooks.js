// Olay Abonelikleri (A1.3, F2-06, ADR-0059): CI değişikliklerini dış sisteme imzalı HTTPS isteğiyle iletir.
// İlk bakışta abonelikler ve durumları; bir aboneliğe tıklanınca ayrıntı, sınama, duraklatma ve teslim geçmişi.
// Sır yalnız oluşturma ve yenilemede bir kez gösterilir.
import { h, append, clear, dataTable, formatDateTime, kv, pill, section } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import { backend, webhookCreate, webhookDeliveries, webhookPatch, webhookPing, webhookResend, webhookRotate, webhooks } from '../lib/data.js';
import { wfield } from '../lib/wizard.js';

const STATUS_TONE = { active: 'good', paused: 'neutral', suspended: 'bad' };
const DELIVERY_TONE = { delivered: 'good', pending: 'warn', skipped: 'neutral', expired: 'bad' };
const SUB = 'CI değişikliklerini dış sistemlere imzalı HTTPS isteğiyle iletir.';

function stat(label, value, tone = '') {
  return h('div', { class: `stat ${tone}`.trim() }, h('span', { class: 'stat-value' }, String(value)), h('span', { class: 'stat-label' }, label));
}

function problem(box, message) {
  clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, message));
}

function host(url) {
  try { return new URL(url).host; } catch { return url; }
}

/** Sır bir kez: Esc, ✕ veya düğme alanı temizler; pencere kapanınca liste yenilenir. */
function secretDialog(res, title, onClosed) {
  const field = h('input', { type: 'text', id: 'hookSecret', readonly: true, value: res.secret, class: 'mono', 'aria-describedby': 'hookSecretWarn',
    autocomplete: 'off', spellcheck: 'false' });
  const copy = h('button', { class: 'btn secondary', type: 'button', id: 'hookSecretCopy', onclick: async () => {
    try { await navigator.clipboard.writeText(field.value); toast('Sır panoya kopyalandı.'); } catch { field.select(); toast('Kopyalanamadı; seçili metni kopyalayın.'); }
  } }, 'Kopyala');
  dialog({
    title,
    body: [
      h('p', { class: 'notice warn', id: 'hookSecretWarn' }, h('strong', {}, 'Sır bir daha gösterilmez. '),
        'Alıcı sistemin sır kasasına koyun: alıcı her isteğin imzasını (webhook-signature, HMAC-SHA256) bu sırla doğrular. Günlüğe, bilete veya sohbete yazmayın; kaybedilirse sırrı yenileyin.'),
      h('label', { class: 'field', for: 'hookSecret' }, 'İmza sırrı'), field,
      h('p', { class: 'small muted' }, `${res.item.name} · parmak izi ${res.item.secret_fingerprint}`),
    ],
    footer: [copy, h('button', { class: 'btn', type: 'button', id: 'hookSecretDone', onclick: closeOverlay }, 'Alıcıya girdim, kapat')],
    focus: copy,
    onClose: () => { field.value = ''; onClosed(); },
  });
}

/** Seçilen sınıflar çip olarak; açılır listeden eklenir. Boş liste: rolün okuyabildiği bütün sınıflar. */
function classChooser(all, selected) {
  const chosen = new Set(selected);
  const byName = Object.fromEntries(all.map((c) => [c.name, c]));
  const select = h('select', { id: 'hookClassSelect' });
  const chips = h('ul', { class: 'chips hook-classes', id: 'hookClasses', 'aria-label': 'Seçilen sınıflar', 'aria-live': 'polite' });
  function paint() {
    clear(select).append(h('option', { value: '' }, 'Sınıf ekle…'),
      ...all.filter((c) => !chosen.has(c.name)).map((c) => h('option', { value: c.name }, `${c.label} (${c.name})`)));
    clear(chips);
    if (!chosen.size) chips.append(h('li', { class: 'muted small' }, 'Bütün sınıflar (rolün okuyabildikleri)'));
    for (const name of chosen) {
      const label = byName[name]?.label || name;
      chips.append(h('li', { class: 'chip plain' }, label, h('button', { type: 'button', class: 'chip-x', 'aria-label': `${label} sınıfını çıkar`,
        dataset: { remove: name }, onclick: () => { chosen.delete(name); paint(); select.focus(); } }, '✕')));
    }
  }
  select.addEventListener('change', () => { if (select.value) { chosen.add(select.value); paint(); select.focus(); } });
  paint();
  return { select, chips, value: () => [...chosen] };
}

/** Oluşturma ve düzenleme penceresi. Oluşturmada sır bir kez gösterilir. */
function editDialog(d, reload, item = null) {
  const name = h('input', { type: 'text', id: 'hookName', maxlength: '120', value: item?.name || '', placeholder: 'Ör. ITSM olay bildirimi' });
  const url = h('input', { type: 'url', id: 'hookUrl', maxlength: '2000', value: item?.url || '', class: 'mono',
    placeholder: 'https://alici.kurum.local/evren/olay', autocomplete: 'off', spellcheck: 'false' });
  const types = h('fieldset', { class: 'hook-types', id: 'hookTypes' }, h('legend', { class: 'field' }, 'Olay türleri'),
    d.event_types.map((t) => h('label', { class: 'check' }, h('input', { type: 'checkbox', value: t.id, name: 'hookType',
      checked: item ? item.event_types.includes(t.id) : !t.id.startsWith('evren.ci.') }), h('span', {}, t.label, h('span', { class: 'cell-sub mono' }, t.id)))));
  const classes = classChooser(d.classes, item?.classes || []);
  const role = item ? null : h('select', { id: 'hookRole' }, d.roles.map((r) => h('option', { value: r.name }, r.label)));
  const error = h('div', { id: 'hookError' });
  const save = h('button', { class: 'btn', type: 'button', id: 'hookSave' }, item ? 'Kaydet' : 'Oluştur');
  for (const el of [name, url]) el.addEventListener('input', () => { el.removeAttribute('aria-invalid'); clear(error); });
  save.addEventListener('click', async () => {
    const picked = [...types.querySelectorAll('input:checked')].map((i) => i.value);
    const bad = !name.value.trim() ? [name, 'Bir ad yazın.']
      : !/^https:\/\/[^\s/]+/i.test(url.value.trim()) ? [url, 'Adres https:// ile başlamalı.']
        : !picked.length ? [types.querySelector('input'), 'En az bir olay türü seçin.'] : null;
    if (bad) {
      bad[0].setAttribute('aria-invalid', 'true');
      problem(error, bad[1]);
      bad[0].focus();
      return;
    }
    const body = { name: name.value.trim(), url: url.value.trim(), event_types: picked, classes: classes.value() };
    save.disabled = true;
    try {
      if (item) {
        const r = await webhookPatch(item.sys_id, body);
        closeOverlay();
        toast(r.message);
        await reload(item.sys_id);
      } else {
        const r = await webhookCreate({ ...body, role: role.value });
        closeOverlay();
        secretDialog(r, `Abonelik oluşturuldu · ${r.item.name}`, () => reload(r.item.sys_id));
      }
    } catch (err) {
      save.disabled = false;
      problem(error, err.message);
      if (err.code === 'adres_gecersiz') { url.setAttribute('aria-invalid', 'true'); url.focus(); }
    }
  });
  dialog({
    title: item ? `Aboneliği düzenle · ${item.name}` : 'Yeni olay aboneliği',
    wide: true,
    body: [
      item ? null : h('p', {}, 'Seçtiğiniz olaylar alıcıya imzalı HTTPS isteğiyle gönderilir. Alıcı yalnız bağlı makine rolünün okuyabildiği sınıfları ve alanları alır; kısıtlı veri gönderilmez.'),
      wfield('Ad', name),
      wfield('Alıcı adresi', url, 'Yalnız https. Yerel ve bağlantı yerel adresler reddedilir; kurum içi özel ağ adresi yalnız izin listesindeyse kabul edilir. Yönlendirme izlenmez.'),
      types,
      wfield('Sınıflar', classes.select, 'Boş bırakılırsa rolün okuyabildiği bütün sınıflar. Alt sınıflar da dahildir.'),
      classes.chips,
      role ? wfield('Makine rolü', role, 'Alıcının görebileceği veriyi bu rol belirler. Makine rolünün izni panelden değişmez.') : null,
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
    focus: name,
  });
}

function rotateDialog(item, reload) {
  const go = h('button', { class: 'btn', type: 'button', id: 'hookRotateGo' }, 'Sırrı yenile');
  const error = h('div', { id: 'hookRotateError' });
  go.addEventListener('click', async () => {
    go.disabled = true;
    try {
      const r = await webhookRotate(item.sys_id);
      closeOverlay();
      secretDialog(r, `Sır yenilendi · ${item.name}`, () => reload(item.sys_id));
    } catch (err) {
      go.disabled = false;
      problem(error, err.message);
    }
  });
  dialog({
    title: `Sırrı yenile · ${item.name}`,
    body: [h('p', {}, 'Eski sır hemen geçersiz olur: alıcı yeni sırrı girene kadar gelen istekleri doğrulayamaz. Sır sızdıysa veya dönemsel yenileme zamanıysa yenileyin.'), error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: go,
  });
}

function deliveryResult(x) {
  let main = '—';
  if (x.status === 'delivered') main = `HTTP ${x.last_status}${x.duration_ms !== null ? ` · ${x.duration_ms} ms` : ''}`;
  else if (x.last_error) main = x.last_error;
  const sub = [x.attempts ? `${x.attempts} deneme` : null,
    x.status === 'pending' && x.attempts ? `sonraki ${formatDateTime(x.next_try_at)}` : null].filter(Boolean).join(' · ');
  return h('span', { class: 'small' }, main, sub ? h('span', { class: 'cell-sub' }, sub) : null);
}

function deliveriesTable(item, items, canManage, refresh) {
  const resend = async (x, btn) => {
    btn.disabled = true;
    try {
      toast((await webhookResend(item.sys_id, x.id)).message);
      await refresh();
    } catch (err) {
      btn.disabled = false;
      toast(err.message);
    }
  };
  return dataTable({
    label: 'Teslim geçmişi', rows: items, empty: 'Henüz teslim yok.',
    columns: [
      { key: 'created_at', label: 'Zaman', render: (x) => formatDateTime(x.created_at) },
      { key: 'kind', label: 'İçerik', render: (x) => (x.kind === 'ping' ? 'Sınama' : `${x.event_count} olay`) },
      { key: 'status', label: 'Durum', render: (x) => h('div', {}, pill(x.status_label, DELIVERY_TONE[x.status]),
        x.resent_from ? h('span', { class: 'cell-sub' }, `#${x.resent_from} yeniden`) : null) },
      { key: 'result', label: 'Sonuç', sortable: false, render: deliveryResult },
      canManage ? { key: 'actions', label: '', sortable: false, render: (x) => (x.status === 'pending' ? null
        : h('button', { class: 'btn secondary small', type: 'button', dataset: { resend: x.id },
          'aria-label': `${x.id} numaralı teslimi yeniden gönder`, onclick: (ev) => { ev.stopPropagation(); resend(x, ev.currentTarget); } }, 'Yeniden')) } : null,
    ].filter(Boolean),
  });
}

function explainStatus(item) {
  if (item.status === 'suspended') {
    return h('div', { class: 'notice bad', id: 'hookSuspended', role: 'status' }, h('strong', {}, 'Askıda. '),
      `Teslim ${item.failures} kez üst üste başarısız oldu${item.last_error ? `: ${item.last_error}` : ''}. Yeni olaylar biriktirilir, gönderilmez. Alıcıyı düzeltip "Sürdür"e basın; bekleyen teslimler hemen denenir.`);
  }
  if (item.status === 'paused') {
    return h('p', { class: 'notice', id: 'hookPaused' }, 'Duraklatıldı: olaylar biriktirilir, gönderilmez. Sürdürünce sırayla gönderilir.');
  }
  if (item.failures) {
    return h('p', { class: 'notice warn', id: 'hookFailing' }, `Son ${item.failures} deneme başarısız${item.last_error ? `: ${item.last_error}` : ''}. Sonraki deneme ${formatDateTime(item.next_try_at)}.`);
  }
  return null;
}

async function openSubscription(d, item, reload, opener) {
  let history = [];
  try {
    history = (await webhookDeliveries(item.sys_id)).items;
  } catch (err) {
    toast(err.message);
  }
  const classLabels = Object.fromEntries(d.classes.map((c) => [c.name, c.label]));
  const roleLabel = d.roles.find((r) => r.name === item.role)?.label || item.role;
  const run = async (fn, btn) => {
    btn.disabled = true;
    try {
      const r = await fn();
      toast(r.message);
      await reload(item.sys_id);
    } catch (err) {
      btn.disabled = false;
      toast(err.message);
    }
  };
  const footer = d.can_manage ? [
    h('button', { class: 'btn', type: 'button', id: 'hookPing', onclick: (ev) => run(() => webhookPing(item.sys_id), ev.currentTarget) }, 'Sına'),
    item.status === 'active'
      ? h('button', { class: 'btn secondary', type: 'button', id: 'hookPause', onclick: (ev) => run(() => webhookPatch(item.sys_id, { status: 'paused' }), ev.currentTarget) }, 'Duraklat')
      : h('button', { class: 'btn secondary', type: 'button', id: 'hookResume', onclick: (ev) => run(() => webhookPatch(item.sys_id, { status: 'active' }), ev.currentTarget) }, 'Sürdür'),
    h('button', { class: 'btn secondary', type: 'button', id: 'hookEdit', onclick: () => editDialog(d, reload, item) }, 'Düzenle…'),
    h('button', { class: 'btn ghost', type: 'button', id: 'hookRotate', onclick: () => rotateDialog(item, reload) }, 'Sırrı yenile…'),
  ] : [];
  openDetail({
    kicker: 'Olay aboneliği',
    title: item.name,
    opener,
    body: [
      h('div', { class: 'pills' }, pill(item.status_label, STATUS_TONE[item.status]), item.pending ? pill(`${item.pending} teslim bekliyor`, 'warn') : null),
      explainStatus(item),
      kv([
        ['Alıcı', h('span', { class: 'mono small' }, item.url)],
        ['Olaylar', d.event_types.filter((t) => item.event_types.includes(t.id)).map((t) => t.label).join(' · ')],
        ['Sınıflar', item.classes.length ? item.classes.map((c) => classLabels[c] || c).join(', ') : 'Bütün sınıflar (rolün okuyabildikleri)'],
        ['Makine rolü', roleLabel],
        ['Sır parmak izi', h('span', { class: 'mono' }, item.secret_fingerprint)],
        ['Son başarılı', item.last_success_at ? formatDateTime(item.last_success_at) : 'Henüz yok'],
        ['Oluşturan', `${item.created_by} · ${formatDateTime(item.created_at)}`],
        item.updated_by ? ['Son değişiklik', `${item.updated_by} · ${formatDateTime(item.updated_at)}`] : null,
      ]),
      section('Teslim geçmişi',
        h('p', { class: 'muted small' }, 'Her teslim en çok 100 olay taşır. Alıcı 2xx dönmezse üstel aralıklarla (1 dakikadan 1 saate) yeniden denenir; olay kimliği aynı kalır, alıcı tekrarı ayıklar.'),
        h('div', { id: 'hookDeliveries' }, deliveriesTable(item, history, d.can_manage, () => reload(item.sys_id)))),
    ],
    footer,
  });
}

export async function renderWebhooks(view, param) {
  const { mode } = await backend();
  setHeader({ title: 'Olay Abonelikleri', sub: SUB, crumbs: [['Olay Abonelikleri']] });
  if (mode !== 'api') {
    view.append(h('p', { class: 'notice' }, 'Olay abonelikleri canlı API ile çalışır: CI değişiklikleri dış sistemlere imzalı HTTPS isteğiyle iletilir (ADR-0059).'));
    return {};
  }
  const body = h('div', { id: 'hookBody' });
  view.append(body);
  let selected = null;

  async function load(openId = null) {
    let d;
    try {
      d = await webhooks();
    } catch (err) {
      clear(body).append(err.status === 403
        ? h('p', { class: 'notice' }, 'Olay aboneliklerini Platform operatörü, Veri sorumlusu ve Denetçi görür; Platform operatörü yönetir.')
        : h('div', { class: 'notice bad' }, `Abonelikler yüklenemedi: ${err.message}`));
      return;
    }
    const canCreate = d.can_manage && d.configured && d.roles.length;
    setHeader({ title: 'Olay Abonelikleri', sub: SUB, crumbs: [['Olay Abonelikleri']],
      actions: canCreate ? [h('button', { class: 'btn', type: 'button', id: 'hookNew', onclick: () => editDialog(d, load) }, 'Yeni abonelik…')] : [] });
    const count = (s) => d.items.filter((i) => i.status === s).length;
    const pending = d.items.reduce((n, i) => n + i.pending, 0);
    const rows = d.items.map((i) => ({ ...i, id: i.sys_id }));
    const open = (item, tr) => { selected = item.sys_id; openSubscription(d, item, load, tr); };
    append(clear(body), [
      d.configured ? null : h('p', { class: 'notice warn', id: 'hookNoKey' }, h('strong', {}, 'Sır anahtarı kurulmamış. '),
        'Abonelik oluşturmak ve teslim için API ile görev çalışanına aynı anahtar dosyası verilmelidir (EVREN_WEBHOOK_KEY_FILE). Kurulum: Teknik belge, işletim.'),
      h('div', { class: 'stat-strip', id: 'hookStats' },
        stat('Etkin', count('active'), count('active') ? 'good' : ''),
        stat('Duraklatıldı', count('paused')),
        stat('Askıda', count('suspended'), count('suspended') ? 'bad' : ''),
        stat('Bekleyen teslim', pending, pending ? 'warn' : '')),
      dataTable({
        label: 'Olay abonelikleri', rows, onOpen: open, selectedId: () => selected,
        empty: d.can_manage ? 'Henüz abonelik yok. "Yeni abonelik…" ile bir dış sistemi CI değişikliklerine abone edin.' : 'Henüz abonelik yok.',
        columns: [
          { key: 'name', label: 'Abonelik', render: (i) => h('div', {}, h('strong', {}, i.name), h('div', { class: 'cell-sub mono' }, host(i.url))) },
          { key: 'event_types', label: 'Olaylar', sortValue: (i) => i.event_types.length,
            render: (i) => h('span', { class: 'small' }, d.event_types.filter((t) => i.event_types.includes(t.id)).map((t) => t.label).join(' · ')) },
          { key: 'status', label: 'Durum', render: (i) => pill(i.status_label, STATUS_TONE[i.status]) },
          { key: 'pending', label: 'Bekleyen', num: true },
          { key: 'last_success_at', label: 'Son başarılı', render: (i) => (i.last_success_at ? formatDateTime(i.last_success_at) : '—') },
        ],
      }),
      h('details', { class: 'inherited', id: 'hookHow' }, h('summary', {}, 'Alıcı imzayı nasıl doğrular?'),
        h('p', { class: 'small' }, 'Her istekte webhook-id, webhook-timestamp ve webhook-signature başlıkları gelir. İmza: "v1," + Base64(HMAC-SHA256(sır, kimlik + "." + zaman + "." + gövde)). Alıcı imzayı sabit sürede karşılaştırır, 5 dakikadan eski zaman damgasını reddeder ve olay kimliğiyle (id) tekrarı ayıklar. Gövde CloudEvents toplu biçimidir (application/cloudevents-batch+json).'),
        h('p', { class: 'small' }, h('a', { href: '#/belge/08-api-ve-entegrasyon' }, 'Doğrulama örneği: API ve entegrasyon belgesi'))),
    ]);
    if (openId) {
      const item = d.items.find((i) => i.sys_id === openId);
      if (item) await openSubscription(d, item, load, body.querySelector(`tr[data-id="${openId}"]`));
      else closeDetail({ silent: true });
    }
  }
  // Doğrudan bağlantı: #/olay-abonelikleri/<sys_id> aboneliğin panelini açar (ör. askıya alma uyarısından)
  await load(param);
  return { update: (p) => (p ? load(p) : closeDetail()) };
}
