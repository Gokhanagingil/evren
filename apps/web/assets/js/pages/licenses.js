// Lisans yönetimi (Z1.6, F3-11, ADR-0071). Önce tek cümle özet ve dört kart (hak kullanımı karşılamayan, sonuç kesin
// olmayan, atıl hakkı olan ürün, süresi yaklaşan hak), sonra ürünler (en büyük açık önce) ve haklar. Kullanım okuma
// anında CMDB'den sayılır; ürünün CMDB'de nasıl tanınacağı ve ölçütü kurum politikasıdır (Politikalar → Lisans
// kataloğu). Hak girişi, değişikliği (gerekçeli) ve emekliliği Lisans yöneticisindedir; her değişiklik geçmişte kalır,
// hak silinmez. CSV ile toplu yükleme önce önizler.
import { h, append, clear, dataTable, formatDate, formatDateTime, kv, metric, pill, section } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import {
  allocateEntitlement, backend, commitEntitlementImport, createEntitlement, globalSearch, licenseEntitlement, licenseView,
  previewEntitlementImport, removeAllocation, retireEntitlement, updateEntitlement,
} from '../lib/data.js';

const TONE = { over: 'bad', unlicensed: 'bad', inconclusive: 'warn', ok: 'good', not_measurable: 'neutral', unused: 'neutral' };
const ACTION_TR = { create: 'Oluşturuldu', update: 'Değiştirildi', retire: 'Emekliye ayrıldı', allocate: 'Atandı', deallocate: 'Atama kaldırıldı' };
const FIELD_TR = {
  display_name: 'Ad', product: 'Ürün', license_metric: 'Ölçüt', license_type: 'Tür', purchased_rights: 'Adet',
  start_date: 'Başlangıç', end_date: 'Bitiş', supplier: 'Tedarikçi', contract: 'Sözleşme', po_number: 'Sipariş no',
  note: 'Not', state: 'Durum',
};
const num = (v) => Number(v).toLocaleString('tr-TR');
const MAX_BYTES = 1_000_000;

function entState(e, today) {
  if (e.state === 'retired') return ['Emekli', 'neutral'];
  if (e.start_date && e.start_date > today) return ['Başlamadı', 'info'];
  if (e.end_date && e.end_date < today) return ['Süresi doldu', 'warn'];
  return ['Etkin', 'good'];
}

function errorBox(err) {
  return h('div', { class: 'notice bad', role: 'alert' }, err.message,
    err.details?.length ? h('ul', {}, err.details.map((d) => h('li', {}, d.hata || [d.alan, d.reason].filter(Boolean).join(': ')))) : null);
}

function field(id, label, input, help) {
  return [h('label', { class: 'field', for: id }, label), input, help ? h('p', { class: 'muted small', id: `${id}Help` }, help) : null];
}

/** Hak ekleme ve düzenleme penceresi. ``ent`` verilirse düzenleme: ürün ve ölçüt değişmez, gerekçe zorunlu. */
function openEntitlementDialog(d, ent, onDone) {
  const editing = Boolean(ent);
  const v = ent || {};
  const product = h('select', { id: 'entProduct', disabled: editing },
    d.catalog.map((p) => h('option', { value: p.id, selected: v.product === p.id }, `${p.label} · ${d.metrics[p.metric]}`)));
  if (editing && !d.catalog.some((p) => p.id === v.product)) product.append(h('option', { value: v.product, selected: true }, v.product));
  const metricText = h('p', { class: 'muted small', id: 'entMetric', 'aria-live': 'polite' });
  const showMetric = () => {
    const p = d.catalog.find((c) => c.id === product.value);
    metricText.textContent = p ? `Ölçüt: ${d.metrics[p.metric]} (katalogdan). Adet bu ölçütün birimindedir.` : '';
  };
  product.addEventListener('change', showMetric);
  showMetric();
  const name = h('input', { type: 'text', id: 'entName', maxlength: '120', value: v.display_name || '', required: true });
  const type = h('select', { id: 'entType' }, Object.entries(d.license_types).map(([k, t]) => h('option', { value: k, selected: (v.license_type || 'perpetual') === k }, t)));
  const rights = h('input', { type: 'number', id: 'entRights', min: '0', max: '10000000', step: '1', inputmode: 'numeric', value: v.purchased_rights ?? '' });
  const start = h('input', { type: 'date', id: 'entStart', value: v.start_date || '' });
  const end = h('input', { type: 'date', id: 'entEnd', value: v.end_date || '' });
  // GRC Platformu'ndaki kodlar öneri olarak (yansıma varsa); seçim zorunlu değil, sunucu yine denetler
  const supList = h('datalist', { id: 'entSupplierList' }, (d.supplier_options || []).map((o) => h('option', { value: o.code }, o.name)));
  const conList = h('datalist', { id: 'entContractList' });
  const supplier = h('input', { type: 'text', id: 'entSupplier', maxlength: '40', value: v.supplier || '', placeholder: 'Ör. TED-0012', 'aria-describedby': 'entSupplierHelp', list: 'entSupplierList', autocomplete: 'off' });
  const contract = h('input', { type: 'text', id: 'entContract', maxlength: '40', value: v.contract || '', placeholder: 'Ör. SOZ-0034', 'aria-describedby': 'entContractHelp', list: 'entContractList', autocomplete: 'off' });
  const fillContracts = () => {
    const sc = supplier.value.trim();
    append(clear(conList), (d.contract_options || []).filter((o) => !sc || !o.supplier || o.supplier === sc)
      .map((o) => h('option', { value: o.code }, o.title)));
  };
  supplier.addEventListener('input', fillContracts);
  fillContracts();
  const grcOn = Boolean(d.grc && d.grc.synced_at);
  const po = h('input', { type: 'text', id: 'entPo', maxlength: '60', value: v.po_number || '' });
  const note = h('input', { type: 'text', id: 'entNote', maxlength: '1000', value: v.note || '' });
  const why = h('input', { type: 'text', id: 'entWhy', maxlength: '1000', placeholder: 'Ör. Ek satın alma faturası 2026/118', 'aria-describedby': 'entWhyHelp' });
  const out = h('div', { id: 'entResult', 'aria-live': 'polite' });
  const save = h('button', { class: 'btn', type: 'button', id: 'entSave' }, editing ? 'Değişikliği kaydet' : 'Hakkı kaydet');

  save.addEventListener('click', async () => {
    clear(out);
    const body = {
      display_name: name.value.trim(), license_type: type.value,
      purchased_rights: rights.value === '' ? null : Number(rights.value),
      start_date: start.value || null, end_date: end.value || null,
      supplier: supplier.value.trim() || null, contract: contract.value.trim() || null,
      po_number: po.value.trim() || null, note: note.value.trim() || null,
    };
    if (!body.display_name || body.purchased_rights === null || !Number.isInteger(body.purchased_rights)) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Ad ve adet (tam sayı) gerekli.'));
      return;
    }
    if (body.license_type === 'subscription' && !body.end_date) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Abonelikte bitiş tarihi gerekli.'));
      end.focus();
      return;
    }
    if (body.start_date && body.end_date && body.end_date < body.start_date) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Bitiş tarihi başlangıçtan önce olamaz.'));
      end.focus();
      return;
    }
    if (editing && why.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Değişikliğin gerekçesini yazın (en az 10 karakter).'));
      why.focus();
      return;
    }
    save.disabled = true;
    try {
      let res;
      if (editing) {
        res = await updateEntitlement(ent.sys_id, { ...body, change_note: why.value.trim() });
      } else {
        const p = d.catalog.find((c) => c.id === product.value);
        res = await createEntitlement({ ...body, product: product.value, license_metric: p.metric });
      }
      toast(res.message);
      closeOverlay();
      await onDone(res.sys_id);
    } catch (err) {
      save.disabled = false;
      out.append(errorBox(err));
    }
  });

  dialog({
    title: editing ? `Hakkı düzenle · ${ent.number}` : 'Lisans hakkı ekle',
    body: [
      h('p', {}, 'Hak, kurumun satın aldığı lisanstır: ürün, ölçüt, adet ve geçerlilik. Kullanım CMDB\'den sayılır; burada girilmez.'),
      ...field('entProduct', 'Ürün', product), metricText,
      ...field('entName', 'Ad', name),
      h('div', { class: 'grid two' },
        h('div', {}, ...field('entRights', 'Adet', rights)),
        h('div', {}, ...field('entType', 'Tür', type))),
      h('div', { class: 'grid two' },
        h('div', {}, ...field('entStart', 'Başlangıç', start)),
        h('div', {}, ...field('entEnd', 'Bitiş', end, 'Abonelikte zorunlu.'))),
      h('div', { class: 'grid two' },
        h('div', {}, ...field('entSupplier', 'Tedarikçi kodu', supplier, grcOn ? 'GRC Platformu\'ndaki kayıtlarla denetlenir; yazarken öneri çıkar.' : 'GRC Platformu\'ndaki tedarikçi kodu.'), supList),
        h('div', {}, ...field('entContract', 'Sözleşme kodu', contract, grcOn ? 'Seçilen tedarikçinin GRC\'deki geçerli sözleşmeleri önerilir.' : 'GRC Platformu\'ndaki sözleşme kodu.'), conList)),
      h('div', { class: 'grid two' },
        h('div', {}, ...field('entPo', 'Sipariş no', po)),
        h('div', {}, ...field('entNote', 'Not', note))),
      editing ? field('entWhy', 'Değişikliğin gerekçesi', why, 'Geçmişte değişiklikle birlikte saklanır.') : null,
      out,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
    focus: editing ? rights : product,
    wide: true,
  });
}

function openRetireDialog(ent, onDone) {
  const reason = h('textarea', { id: 'entRetireReason', rows: '3', maxlength: '1000', 'aria-describedby': 'entRetireHelp' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn danger', type: 'button', id: 'entRetireGo' }, 'Emekliye ayır');
  go.addEventListener('click', async () => {
    clear(out);
    if (reason.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçe en az 10 karakter olmalı.'));
      reason.focus();
      return;
    }
    go.disabled = true;
    try {
      const res = await retireEntitlement(ent.sys_id, reason.value.trim());
      toast(res.message);
      closeOverlay();
      await onDone(ent.sys_id);
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `Hakkı emekliye ayır · ${ent.number}`,
    body: [h('p', {}, `${ent.display_name}: ${num(ent.purchased_rights)} ${ent.metric_tr.toLocaleLowerCase('tr')}. Emekliye ayrılan hak uyuma girmez; silinmez, geçmişi saklanır.`),
      h('label', { class: 'field', for: 'entRetireReason' }, 'Gerekçe'), reason,
      h('p', { class: 'muted small', id: 'entRetireHelp' }, 'Ör. sözleşme feshedildi, hak tedarikçiye iade edildi.'), out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: reason,
  });
}

/** Hakkı cihaza atama (C1.5b): CI adıyla ara, seç, adet (çekirdek ölçütünde boşsa cihazın çekirdek sayısı). */
function openAllocateDialog(ent, onDone) {
  const q = h('input', { type: 'search', id: 'allocQuery', maxlength: '120', placeholder: 'Ör. app01', 'aria-describedby': 'allocQueryHelp' });
  const find = h('button', { class: 'btn secondary', type: 'button', id: 'allocFind' }, 'Ara');
  const results = h('div', { id: 'allocResults', role: 'radiogroup', 'aria-label': 'Bulunan CI\'lar' });
  const qty = h('input', { type: 'number', id: 'allocQty', min: '1', max: '1000000', placeholder: ent.license_metric === 'core' || ent.license_metric === 'host_core' ? 'Boşsa cihazın çekirdek sayısı' : '1' });
  const note = h('input', { type: 'text', id: 'allocNote', maxlength: '500', placeholder: 'İsteğe bağlı' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn', type: 'button', id: 'allocGo', disabled: true }, 'Ata');
  let picked = null;
  async function search() {
    clear(results);
    if (q.value.trim().length < 2) { results.append(h('p', { class: 'muted small' }, 'En az iki harf yazın.')); return; }
    const res = await globalSearch(q.value.trim(), 10).catch((err) => ({ items: [], error: err }));
    if (!res.items.length) { results.append(h('p', { class: 'muted small' }, 'CI bulunamadı.')); return; }
    results.append(h('ul', { class: 'mini' }, res.items.map((x) => {
      const id = `alloc-${x.sys_id}`;
      const radio = h('input', { type: 'radio', name: 'allocCi', id, value: x.sys_id });
      radio.addEventListener('change', () => { picked = x; go.disabled = false; });
      return h('li', {}, radio, ' ', h('label', { for: id }, x.name, h('span', { class: 'cell-sub' }, ` ${x.class_label || x.sys_class_name || ''}`)));
    })));
  }
  find.addEventListener('click', search);
  q.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); search(); } });
  go.addEventListener('click', async () => {
    clear(out);
    go.disabled = true;
    try {
      const res = await allocateEntitlement(ent.sys_id, { ci: picked.sys_id, quantity: Number(qty.value) || null, note: note.value.trim() });
      toast(res.message);
      closeOverlay();
      await onDone(ent.sys_id);
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `CI'a ata · ${ent.number}`,
    body: [h('p', {}, `${ent.display_name}: ${num(ent.allocated)} / ${num(ent.purchased_rights)} atanmış. Hak ${ent.device_tr}a atanır.`),
      ...field('allocQuery', 'CI adı', h('div', { class: 'filters' }, q, find), 'Adın bir kısmını yazıp Enter\'a basın.'), results,
      ...field('allocQty', 'Adet', qty), ...field('allocNote', 'Not', note), out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: q,
  });
}

function openRemoveAllocationDialog(a, ent, onDone) {
  const reason = h('textarea', { id: 'allocRemoveReason', rows: '3', maxlength: '1000' });
  const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn danger', type: 'button', id: 'allocRemoveGo' }, 'Atamayı kaldır');
  go.addEventListener('click', async () => {
    clear(out);
    if (reason.value.trim().length < 10) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, 'Gerekçe en az 10 karakter olmalı.'));
      reason.focus();
      return;
    }
    go.disabled = true;
    try {
      const res = await removeAllocation(a.sys_id, reason.value.trim());
      toast(res.message);
      closeOverlay();
      await onDone(ent.sys_id);
    } catch (err) {
      go.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: `Atamayı kaldır · ${a.ci_name}`,
    body: [h('p', {}, `${ent.number} hakkından ${num(a.quantity)} adet geri alınır. Atama silinmez; geçmişte kalır.`),
      h('label', { class: 'field', for: 'allocRemoveReason' }, 'Gerekçe'), reason,
      h('p', { class: 'muted small' }, 'Ör. sunucu kapatıldı, yazılım kaldırıldı.'), out],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), go],
    focus: reason,
  });
}

/** Ürünün atama durumu (C1.5b): atama yapılmamışsa söylenmez; yapılmışsa eksik ve geri alınabilir atamalar iniş bağıyla. */
function allocationBlock(p) {
  const a = p.allocation;
  if (!a?.tracked) return null;
  const link = (which, text, n) => (n ? h('li', {}, h('a', { href: `#/ci/kapsam=${p.scope}.${which}`, id: `licAlloc-${which}` }, text)) : null);
  return section('Atamalar', h('p', { class: 'small', id: 'licAllocSummary' }, `${num(a.allocated)} ${p.metric_tr.toLocaleLowerCase('tr')} ${num(a.devices)} ${a.device_tr}a atanmış.`),
    h('ul', { class: 'mini' },
      link('atamasiz', `${num(a.unallocated)} ${a.device_tr} ürünü kullanıyor ama ataması yok →`, a.unallocated),
      link('kullanmayan', `${num(a.not_using)} ${a.device_tr} hakkı atanmış ama ürünü kullanmıyor (geri alınabilir) →`, a.not_using),
      link('atanmis', `Hakkı atanmış ${num(a.devices)} cihazı listele →`, a.devices),
      a.stale ? h('li', {}, `${num(a.stale)} atama süresi dolan, emekli hakta ya da emekli CI'da; kaldırılmalı.`) : null,
      ...a.over.map((o) => h('li', {}, `${o.number}: atanan ${num(o.allocated)}, hak ${num(o.rights)}.`))));
}

function allocationList(detail, can, onRemove) {
  if (!detail.allocations.length) {
    return h('p', { class: 'muted small', id: 'entAllocations' }, detail.allocatable ? 'Henüz atama yok. Kurum bu ürünü cihaza atıyorsa "CI\'a ata…" ile başlayın.' : 'Bu ölçütteki hak cihaza atanmaz.');
  }
  return h('ul', { class: 'mini', id: 'entAllocations' }, detail.allocations.map((a) => h('li', {},
    a.hidden ? h('span', { class: 'muted' }, a.ci_name) : h('a', { href: `#/ci/${a.ci}` }, a.ci_name),
    h('span', { class: 'muted small' }, ` · ${a.class_label} · ${num(a.quantity)} adet · ${formatDateTime(a.created_at)}${a.note ? ` · ${a.note}` : ''}`),
    a.retired ? [' ', h('span', { class: 'pill warn' }, 'Emekli CI: hak tüketmez, kaldırın')] : null,
    can ? [' ', h('button', { class: 'btn ghost small', type: 'button', dataset: { allocation: a.sys_id }, onclick: () => onRemove(a) }, 'Kaldır')] : null)));
}

function openImportDialog(onDone) {
  const file = h('input', { type: 'file', id: 'licFile', accept: '.csv,text/csv,text/plain', 'aria-describedby': 'licFileHelp' });
  const out = h('div', { id: 'licImportResult', 'aria-live': 'polite' });
  const previewBtn = h('button', { class: 'btn secondary', type: 'button', id: 'licPreview' }, 'Önizle');
  const commitBtn = h('button', { class: 'btn', type: 'button', id: 'licCommit', disabled: true }, 'Yükle');
  let text = '';
  let fileName = '';
  previewBtn.addEventListener('click', async () => {
    clear(out);
    commitBtn.disabled = true;
    try {
      const f = file.files[0];
      if (!f) throw new Error('Bir CSV dosyası seçin.');
      if (f.size > MAX_BYTES) throw new Error('Dosya en çok 1 MB olabilir.');
      fileName = f.name;
      text = await f.text();
      const p = await previewEntitlementImport({ csv: text, fileName });
      const rows = [...p.rows].sort((a, b) => (b.errors.length > 0) - (a.errors.length > 0) || a.row - b.row).slice(0, 200);
      out.append(h('div', { id: 'licPreviewBox' },
        h('p', { class: 'small', role: 'status' }, h('strong', {}, `${p.rows.length} satır · ${p.valid} hak eklenecek · ${p.invalid} hatalı`),
          p.ignored_columns.length ? ` · yok sayılan sütunlar: ${p.ignored_columns.join(', ')}` : ''),
        h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Önizleme: satır başına sonuç' },
          h('thead', {}, h('tr', {}, ['Satır', 'Ad', 'Ürün', 'Sonuç'].map((t) => h('th', { scope: 'col' }, t)))),
          h('tbody', {}, rows.map((r) => h('tr', {},
            h('td', {}, String(r.row)), h('td', {}, r.display_name || '—'), h('td', {}, r.product || '—'),
            h('td', { class: 'small' }, r.errors.length ? [pill('Hatalı', 'bad'), ' ', r.errors.join(' · ')]
              : [pill('Eklenecek', 'good'), ' ', `${num(r.values.purchased_rights)} · ${r.values.license_metric}`]))))))));
      commitBtn.disabled = p.valid === 0;
      commitBtn.textContent = `Yükle (${p.valid} hak)`;
      if (p.valid) commitBtn.focus();
    } catch (err) {
      out.append(errorBox(err));
    }
  });
  commitBtn.addEventListener('click', async () => {
    commitBtn.disabled = true;
    previewBtn.disabled = true;
    clear(out);
    try {
      const res = await commitEntitlementImport({ csv: text, fileName });
      out.append(h('div', { class: 'notice', role: 'status', id: 'licImportDone' }, h('strong', {}, res.message),
        res.skipped ? ` ${res.skipped} hatalı satır atlandı.` : ''));
      toast(res.message);
      await onDone();
    } catch (err) {
      previewBtn.disabled = false;
      out.append(errorBox(err));
    }
  });
  dialog({
    title: 'Hakları CSV ile yükle',
    body: [
      h('p', {}, 'Tedarikçi ya da satın alma tablosundaki hakları tek dosyayla ekleyin. Önizleme hiçbir şey kaydetmez; yalnız hatasız satırlar eklenir.'),
      h('label', { class: 'field', for: 'licFile' }, 'CSV dosyası'), file,
      h('p', { class: 'muted small', id: 'licFileHelp' },
        'Zorunlu sütunlar: Ad, Ürün (katalog kimliği), Ölçüt, Adet. İsteğe bağlı: Tür, Başlangıç, Bitiş, Tedarikçi, Sözleşme, SiparişNo, Not. ',
        'Başlık alan adı da olabilir (display_name, product…). Tarih YYYY-AA-GG. Ayraç virgül, noktalı virgül veya sekme; UTF-8; en çok 2000 satır. ',
        '=, +, @ ile başlayan hücreler güvenlik nedeniyle kabul edilmez.'),
      out,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Kapat'), previewBtn, commitBtn],
    focus: file,
    wide: true,
  });
}

function productTable(d, onOpen, selectedId) {
  return dataTable({
    label: 'Ürünlere göre lisans uyumu',
    idOf: (p) => `p:${p.id}`,
    rows: d.products,
    onOpen,
    selectedId,
    empty: 'Katalogda ürün yok.',
    columns: [
      { key: 'label', label: 'Ürün', render: (p) => [h('strong', {}, p.label), h('div', { class: 'cell-sub' }, [p.publisher, p.kind_tr].filter(Boolean).join(' · '))] },
      { key: 'metric_tr', label: 'Ölçüt' },
      { key: 'rights', label: 'Hak', num: true, render: (p) => num(p.rights) },
      { key: 'used', label: 'Kullanım', num: true, sortValue: (p) => String(p.used).padStart(9, '0'),
        render: (p) => (p.measurable ? [num(p.used), p.cis ? h('div', { class: 'cell-sub' }, h('a', { href: `#/ci/kapsam=${p.scope}`, 'aria-label': `${p.label}: kullanan ${p.cis} CI'ı listele`, onclick: (ev) => ev.stopPropagation() }, `${p.cis} CI`)) : null] : h('span', { class: 'muted' }, '—')) },
      { key: 'delta', label: 'Fark', num: true, sortValue: (p) => String(p.delta + 1e8).padStart(10, '0'),
        render: (p) => (p.measurable ? h('span', { class: p.delta < 0 ? 'gap' : null }, p.delta > 0 ? `+${num(p.delta)}` : num(p.delta)) : '—') },
      { key: 'status', label: 'Durum', render: (p) => [pill(p.status_tr, TONE[p.status]), p.reasons[0] ? h('div', { class: 'cell-sub' }, p.reasons[0]) : null,
        p.task ? h('div', { class: 'cell-sub' }, h('a', { href: `#/gorevler/${p.task.sys_id}`, onclick: (ev) => ev.stopPropagation() }, `Görev ${p.task.number}`)) : null] },
    ],
  });
}

/** GRC Platformu köprüsünün ve lisans görevlerinin durumu (tek satır). */
function grcLine(d) {
  const g = d.grc || {};
  const t = d.tasks || {};
  const grc = g.synced_at
    ? `Tedarikçi ve sözleşme kodları GRC Platformu'ndaki kayıtlarla denetleniyor (son eşitleme ${formatDateTime(g.synced_at)}: ${g.suppliers} tedarikçi, ${g.contracts} sözleşme).`
    : 'GRC Platformu bağlı değil: tedarikçi ve sözleşme kodları denetlenmiyor.';
  const tasks = t.enabled
    ? ` Aşım ve süresi yaklaşan hak için ${t.group ? `"${t.group}" grubuna` : 'atanmamış'} görev açılır; açık görev: ${t.open}.`
    : ' Lisans görevleri kapalı (Politikalar → Lisans kataloğu).';
  return h('p', { class: `small ${g.error ? 'notice warn' : 'muted'}`.trim(), id: 'licGrc', role: g.error ? 'note' : null },
    grc, g.error ? ` Son deneme başarısız: ${g.error}` : '', tasks,
    h('a', { href: '#/kontroller' }, ' LIS-01 kontrolü →'));
}

function historyList(items) {
  return h('ol', { class: 'mini', id: 'entHistory' }, items.map((x) => h('li', {},
    h('strong', {}, ACTION_TR[x.action] || x.action), ` · ${formatDateTime(x.at)} · ${x.by}`,
    x.action === 'update' ? h('div', { class: 'small' }, Object.keys(x.after).map((k) => `${FIELD_TR[k] || k}: ${x.before?.[k] ?? '—'} → ${x.after[k] ?? '—'}`).join(' · ')) : null,
    x.action === 'allocate' ? h('div', { class: 'small' }, `${x.after.ci_name}: ${num(x.after.quantity)} adet`) : null,
    x.action === 'deallocate' ? h('div', { class: 'small' }, `${x.before?.ci_name}: ${num(x.before?.quantity ?? 0)} adet geri alındı`) : null,
    x.note ? h('div', { class: 'muted small' }, x.note) : null)));
}

export async function renderLicenses(view) {
  setHeader({ title: 'Lisanslar', sub: 'Hangi lisansı kimden aldınız, nerede kullanılıyor, hakkınız yetiyor mu.', crumbs: [['Lisanslar']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Lisans görünümü canlı API ile çalışır.'));
    return {};
  }
  const box = h('div', { id: 'licensePage' });
  view.append(box);
  let d = null;
  let selected = null;
  let prodTable = null;
  let entTable = null;

  async function openProduct(p, opener) {
    selected = `p:${p.id}`;
    prodTable?.refreshSelection();
    entTable?.refreshSelection();
    const ents = d.entitlements.filter((e) => e.product === p.id);
    openDetail({
      kicker: `Lisans · ${p.kind_tr}`, title: p.label, opener,
      onClose: () => { selected = null; prodTable?.refreshSelection(); },
      body: [
        h('div', { class: `notice ${TONE[p.status] === 'bad' ? 'bad' : TONE[p.status] === 'warn' ? 'warn' : ''}`.trim(), role: 'status', id: 'licProductStatus' },
          h('strong', {}, `${p.status_tr}. `), p.measurable ? `Hak ${num(p.rights)}, kullanım ${num(p.used)} ${p.metric_tr.toLocaleLowerCase('tr')}.` : '',
          p.reasons.length ? h('ul', {}, p.reasons.map((r) => h('li', {}, r))) : null),
        kv([['Yayıncı', p.publisher || '—'], ['Ölçüt', p.metric_tr], ['Eşleşen CI', p.measurable ? String(p.cis) : '—'],
          p.metric === 'host' || p.metric === 'host_core' ? ['Host', String(p.hosts)] : null, ['Etkin hak kaydı', String(p.entitlements)]]),
        p.measurable && p.cis ? h('p', {}, h('a', { href: `#/ci/kapsam=${p.scope}`, id: 'licProductCis' }, `Kullanan ${p.cis} CI'ı listele →`)) : null,
        p.task ? h('p', {}, 'Açık görev: ', h('a', { href: `#/gorevler/${p.task.sys_id}`, id: 'licProductTask' }, p.task.number),
          ` · son tarih ${formatDate(p.task.due_at)}`, p.task.assigned ? '' : ' · atanmamış') : null,
        allocationBlock(p),
        section('Haklar', ents.length ? h('ul', { class: 'mini' }, ents.map((e) => {
          const [st, tone] = entState(e, d.today);
          return h('li', {}, pill(st, tone), ' ', h('strong', {}, e.number), ` ${e.display_name}: ${num(e.purchased_rights)} ${e.metric_tr.toLocaleLowerCase('tr')}`,
            e.end_date ? ` · bitiş ${formatDate(e.end_date)}` : '', e.supplier ? ` · ${e.supplier}` : '');
        })) : h('p', { class: 'muted' }, 'Bu ürün için hak girilmemiş.')),
      ],
      footer: [d.can.write ? h('button', { class: 'btn', type: 'button', onclick: () => openEntitlementDialog(d, null, reload) }, 'Hak ekle…') : null,
        d.can.policy ? h('a', { class: 'btn ghost', href: '#/politikalar/licensing' }, 'Katalogda düzenle →') : null],
    });
  }

  async function openEnt(e, opener) {
    selected = `e:${e.sys_id}`;
    prodTable?.refreshSelection();
    entTable?.refreshSelection();
    let detail;
    try {
      detail = await licenseEntitlement(e.sys_id);
    } catch (err) {
      toast(err.message);
      return;
    }
    const [st, tone] = entState(detail, d.today);
    openDetail({
      kicker: `Lisans hakkı · ${detail.number}`, title: detail.display_name, opener,
      onClose: () => { selected = null; entTable?.refreshSelection(); },
      body: [
        h('p', {}, pill(st, tone), detail.state === 'retired' ? h('span', { class: 'muted small' }, ` ${detail.retire_reason}`) : null),
        kv([['Ürün', e.product_label || detail.product], ['Ölçüt', e.metric_tr], ['Adet', num(detail.purchased_rights)], ['Tür', e.license_type_tr],
          ['Geçerlilik', `${detail.start_date ? formatDate(detail.start_date) : 'başlangıç yok'} – ${detail.end_date ? formatDate(detail.end_date) : 'süresiz'}`],
          ['Tedarikçi', detail.supplier ? [detail.supplier, e.supplier_name ? h('div', { class: 'cell-sub' }, e.supplier_name) : null] : null],
          ['Sözleşme', detail.contract ? [detail.contract, e.contract_title ? h('div', { class: 'cell-sub' }, `${e.contract_title}${e.contract_end ? ` · bitiş ${formatDate(e.contract_end)}` : ''}`) : null] : null],
          ['Sipariş no', detail.po_number], ['Not', detail.note]]),
        e.grc_notes?.length ? h('div', { class: 'notice warn', role: 'note', id: 'entGrcNotes' }, h('strong', {}, 'GRC Platformu ile uyuşmuyor: '),
          h('ul', { class: 'mini' }, e.grc_notes.map((n) => h('li', {}, n)))) : null,
        e.task ? h('p', {}, 'Yenileme görevi: ', h('a', { href: `#/gorevler/${e.task.sys_id}`, id: 'entTask' }, e.task.number), ` · son tarih ${formatDate(e.task.due_at)}`) : null,
        section(`Atamalar (${num(detail.allocated)} / ${num(detail.purchased_rights)})`,
          allocationList(detail, d.can.write && detail.state === 'active', (a) => openRemoveAllocationDialog(a, detail, reload))),
        section('Geçmiş', historyList(detail.history)),
      ],
      footer: d.can.write && detail.state === 'active' ? [
        h('button', { class: 'btn', type: 'button', id: 'entEdit', onclick: () => openEntitlementDialog(d, { ...detail, metric_tr: e.metric_tr }, reload) }, 'Düzenle…'),
        detail.allocatable ? h('button', { class: 'btn secondary', type: 'button', id: 'entAllocate', onclick: () => openAllocateDialog(detail, reload) }, 'CI\'a ata…') : null,
        h('button', { class: 'btn secondary', type: 'button', id: 'entRetire', onclick: () => openRetireDialog({ ...detail, metric_tr: e.metric_tr }, reload) }, 'Emekliye ayır…'),
      ] : [],
    });
  }

  async function reload(reopen) {
    await load();
    const e = reopen && d?.entitlements.find((x) => x.sys_id === reopen);
    if (e) await openEnt(e, document.querySelector(`#licEntitlements tr[data-id="${CSS.escape(e.sys_id)}"]`));
    else closeDetail();
  }

  async function load() {
    const focusedId = box.contains(document.activeElement) ? document.activeElement.id : '';
    try {
      d = await licenseView();
    } catch (err) {
      clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      return;
    }
    const c = d.counts;
    const short = c.over + c.unlicensed;
    prodTable = productTable(d, (p, tr) => openProduct(p, tr), () => selected);
    entTable = dataTable({
      label: 'Lisans hakları',
      idOf: (e) => `e:${e.sys_id}`,
      rows: d.entitlements,
      onOpen: (e, tr) => openEnt(e, tr),
      selectedId: () => selected,
      empty: 'Henüz hak girilmemiş.',
      columns: [
        { key: 'number', label: 'Numara', render: (e) => h('code', {}, e.number) },
        { key: 'display_name', label: 'Ad', render: (e) => [e.display_name, h('div', { class: 'cell-sub' }, e.product_label || `${e.product} (katalogda yok)`)] },
        { key: 'purchased_rights', label: 'Adet', num: true, sortValue: (e) => String(e.purchased_rights).padStart(9, '0'),
          render: (e) => [num(e.purchased_rights), h('div', { class: 'cell-sub' }, e.metric_tr)] },
        { key: 'end_date', label: 'Geçerlilik', render: (e) => (e.end_date ? `${formatDate(e.end_date)} bitiş` : e.license_type_tr) },
        { key: 'supplier', label: 'Tedarikçi · sözleşme', render: (e) => [e.supplier_name || e.supplier || '—',
          e.contract ? h('div', { class: 'cell-sub' }, e.contract_title ? `${e.contract} · ${e.contract_title}` : e.contract) : null,
          e.grc_notes?.length ? h('div', { class: 'cell-sub' }, pill('GRC ile uyuşmuyor', 'warn')) : null] },
        { key: 'state', label: 'Durum', render: (e) => pill(...entState(e, d.today)) },
      ],
    });
    const actions = h('div', { class: 'toolbar', id: 'licActions' },
      d.can.write ? h('div', { class: 'filters' },
        h('button', { class: 'btn', type: 'button', id: 'licAdd', disabled: !d.catalog.length, onclick: () => openEntitlementDialog(d, null, reload) }, 'Hak ekle…'),
        h('button', { class: 'btn secondary', type: 'button', id: 'licImport', onclick: () => openImportDialog(load) }, 'CSV ile yükle…')) : h('span'),
      h('a', { class: 'btn ghost', href: '#/politikalar/licensing' }, 'Lisans kataloğu →'));
    append(clear(box), [
      h('div', { class: `notice ${short ? 'bad' : c.inconclusive ? 'warn' : ''}`.trim(), id: 'licSummary', role: 'status' }, d.summary),
      h('div', { class: 'cards', id: 'licCards' },
        metric({ label: 'Hak yetmiyor', value: short, tone: short ? 'bad' : 'good', foot: short ? `${c.over} aşım · ${c.unlicensed} hakkı yok` : 'Aşım yok' }),
        metric({ label: 'Sonuç kesin değil', value: c.inconclusive, tone: c.inconclusive ? 'warn' : '', foot: 'Çekirdek bilgisi ya da keşif eksik' }),
        metric({ label: 'Atıl hakkı olan ürün', value: d.idle_products, foot: 'Hak kullanımdan fazla' }),
        metric({ label: 'Süresi yaklaşan hak', value: d.expiring.length, tone: d.expiring.length ? 'warn' : '', foot: `${d.expiry_warn_days} gün içinde` })),
      actions,
      grcLine(d),
      d.uncataloged.length ? h('div', { class: 'notice warn', role: 'note', id: 'licUncataloged' }, h('strong', {}, 'Katalogda olmayan ürünlerin hakları: '),
        d.uncataloged.join(', '), '. Bu haklar uyuma girmez; ürünü kataloğa ekleyin ya da hakkı emekliye ayırın.') : null,
      section('Ürünler', prodTable),
      d.expiring.length ? section('Süresi yaklaşan haklar', h('ul', { class: 'mini', id: 'licExpiring' }, d.expiring.map((e) => h('li', {},
        h('strong', {}, formatDate(e.end_date)), ` · ${e.number} ${e.display_name} (${e.product})`)))) : null,
      h('div', { id: 'licEntitlements' }, section('Haklar', entTable)),
      h('p', { class: 'muted small' }, d.note),
    ]);
    if (focusedId) document.getElementById(focusedId)?.focus();
  }

  await load();
  return {};
}
