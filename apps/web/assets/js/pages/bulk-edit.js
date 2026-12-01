// Toplu güncelleme (Z1.4b, ADR-0069): var olan CI'ların alanlarını sys_id sütunlu bir CSV ile değiştirir. İki aşama:
// önizleme (hiçbir şey yazmaz; satır başına önce → sonra ve hatalar) ve onay (değişen her CI için elle düzenleme isteği;
// uzlaştırıcı Manual kaynağı olarak uygular, kural 1). Yetki ve doğrulama tek CI düzenlemesiyle aynıdır.
import { h, clear, pill } from '../lib/dom.js';
import { closeOverlay, dialog, toast } from '../lib/shell.js';
import { commitBulkEdit, previewBulkEdit } from '../lib/data.js';

const MAX_BYTES = 2_000_000;
const STATE = { change: ['Değişecek', 'good'], same: ['Değişmiyor', 'neutral'], error: ['Hatalı', 'bad'] };

/**
 * @param {() => Promise<void>|void} onDone onaydan sonra
 * @param {{ templateHref?: string, templateLabel?: string }} [opts] eksik değerlerin dosyası (ör. Maliyet sayfası)
 */
export function openBulkEditDialog(onDone, opts = {}) {
  const file = h('input', { type: 'file', id: 'bulkFile', accept: '.csv,text/csv,text/plain', 'aria-describedby': 'bulkHelp' });
  const note = h('input', { type: 'text', id: 'bulkNote', maxlength: '2000', placeholder: 'Ör. 2027 bütçesi, kaynak: finans tablosu' });
  const out = h('div', { id: 'bulkResult', 'aria-live': 'polite' });
  const previewBtn = h('button', { class: 'btn secondary', type: 'button', id: 'bulkPreview' }, 'Önizle');
  const commitBtn = h('button', { class: 'btn', type: 'button', id: 'bulkCommit', disabled: true }, 'Güncelle');
  let text = '';
  let fileName = '';

  async function readFile() {
    const f = file.files[0];
    if (!f) throw new Error('Bir CSV dosyası seçin.');
    if (f.size > MAX_BYTES) throw new Error('Dosya en çok 2 MB olabilir.');
    fileName = f.name;
    return f.text();
  }

  function changeText(r) {
    if (r.state === 'error') return r.errors.join(' · ');
    if (r.state === 'same') return 'Dosyadaki değerler CI\'daki değerlerle aynı.';
    return r.changes.map((c) => `${c.label}: ${c.before} → ${c.after}`).join(' · ');
  }

  function previewView(p) {
    const order = { error: 0, change: 1, same: 2 };
    const rows = [...p.rows].sort((a, b) => order[a.state] - order[b.state] || a.row - b.row).slice(0, 200);
    return h('div', { id: 'bulkPreviewBox' },
      h('p', { class: 'small', role: 'status' }, h('strong', {}, `${p.total} satır · ${p.counts.change} CI değişecek · ${p.counts.same} değişmiyor · ${p.counts.error} hatalı`),
        ` · ayraç: ${p.delimiter}`),
      h('div', { class: 'pills', 'aria-label': 'Sütun eşlemesi' }, p.columns.map((c) => {
        if (c.field === 'sys_id') return pill('sys_id: CI kimliği', 'info');
        if (c.status === 'unknown' || c.status === 'duplicate') return pill(`${c.header}: yok sayılır`, 'neutral');
        const target = c.label || c.field;
        return pill(target && target !== c.header ? `${c.header} → ${target}` : c.header, 'good');
      })),
      h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Önizleme: satır başına değişiklik' },
        h('thead', {}, h('tr', {}, ['Satır', 'CI', 'Durum', 'Değişiklik'].map((t) => h('th', { scope: 'col' }, t)))),
        h('tbody', {}, rows.map((r) => h('tr', {},
          h('td', {}, String(r.row)),
          h('td', {}, r.name ? [r.name, h('div', { class: 'cell-sub' }, r.class_label || r.class)] : h('code', {}, r.sys_id || '—')),
          h('td', {}, pill(...STATE[r.state])),
          h('td', { class: 'small' }, changeText(r))))))),
      p.rows.length > rows.length ? h('p', { class: 'muted small' }, `İlk ${rows.length} satır gösteriliyor (hatalılar önce).`) : null);
  }

  previewBtn.addEventListener('click', async () => {
    clear(out);
    commitBtn.disabled = true;
    try {
      text = await readFile();
      const p = await previewBulkEdit({ csv: text, fileName });
      out.append(previewView(p));
      commitBtn.disabled = p.counts.change === 0;
      commitBtn.textContent = `Güncelle (${p.counts.change} CI)`;
      if (p.counts.change) commitBtn.focus();
    } catch (err) {
      out.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  });

  commitBtn.addEventListener('click', async () => {
    commitBtn.disabled = true;
    previewBtn.disabled = true;
    clear(out);
    try {
      const res = await commitBulkEdit({ csv: text, fileName, note: note.value.trim() });
      out.append(h('div', { class: 'notice', role: 'status', id: 'bulkDone' }, h('strong', {}, `${res.requests} CI için düzenleme kaydedildi. `),
        res.skipped ? `${res.skipped} satır atlandı (değişmeyen ya da hatalı). ` : '',
        'Uzlaştırıcı değerleri Manual kaynağı olarak uyguladığında CI\'lar ve toplamlar güncellenir.'));
      toast(res.message);
      await onDone();
    } catch (err) {
      previewBtn.disabled = false;
      out.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  });

  dialog({
    title: 'Toplu güncelle',
    body: [
      h('p', {}, 'Var olan CI\'ların alanlarını bir dosyayla değiştirin. Her değişiklik ', h('strong', {}, 'elle giriş (Manual)'),
        ' kaynağıyla uzlaştırmadan geçer; yetki ve doğrulama tek CI düzenlemesiyle aynıdır.'),
      opts.templateHref ? h('p', {}, h('a', { href: opts.templateHref, download: '', id: 'bulkTemplate' }, opts.templateLabel || 'Şablonu indir'),
        h('span', { class: 'muted small' }, ' — doldurup buradan yükleyin.')) : null,
      h('label', { class: 'field', for: 'bulkFile' }, 'CSV dosyası'), file,
      h('p', { class: 'muted small', id: 'bulkHelp' },
        'sys_id sütunu zorunlu (güncellenecek CI). Öteki başlıklar alan adı (cost) veya Türkçe etiket (Maliyet) olabilir; tanınmayan sütunlar yok sayılır, sınıf değişmez. ',
        'Boş hücre değişiklik değildir. Ayraç virgül, noktalı virgül veya sekme; UTF-8; en çok 2000 satır ve 2 MB. Ondalık virgül kabul edilir (1250,50). ',
        '=, +, @ ile başlayan hücreler güvenlik nedeniyle kabul edilmez.'),
      h('label', { class: 'field', for: 'bulkNote' }, 'Not'), note,
      out,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Kapat'), previewBtn, commitBtn],
    focus: file,
    wide: true,
  });
}
