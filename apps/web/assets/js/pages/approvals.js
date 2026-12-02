// Onaylar (E1.3, F4-06, ADR-0079): karar bekleyen onaylar. "Bana bekleyen": karar verebileceğim (grubumun satırı,
// kaydı açan, onaya gönderen ya da atanan değilim); "Bütün bekleyenler"; "Son kararlar". Satır açılınca kayıt panelde
// açılır; karar (Onayla, gerekçeli Reddet) kayıt panelindeki Onaylar bölümündedir.
import { h, append, clear, dataTable, formatDateTime, pill, tabs } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { approvalInbox, backend } from '../lib/data.js';

const TONE = { requested: 'warn', approved: 'ok', rejected: 'bad', not_required: 'neutral', cancelled: 'neutral' };
const VIEWS = [['mine', 'Bana bekleyen'], ['open', 'Bütün bekleyenler'], ['decided', 'Son kararlar']];

export async function renderApprovals(view) {
  setHeader({ title: 'Onaylar', sub: 'Karar bekleyen değişiklik onayları; karar kayıt panelinde verilir.', crumbs: [['Onaylar']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Onaylar canlı API ile çalışır.'));
    return {};
  }
  let current = 'mine';
  const tabBox = h('div');
  const status = h('p', { class: 'muted small', id: 'approvalStatus', 'aria-live': 'polite' });
  const listBox = h('div', { id: 'approvalList' });
  append(view, [h('p', { class: 'muted' }, 'Değişiklik Yetkilendirme durumuna girince Evren risk düzeyine göre onay ister (onay kuralı '
    + 'Yönetim → Politikalar → Değişiklik riski ve onay). Onaylayan her grup için bir satır açılır; grubun bir üyesi karar verir. '
    + 'Kaydı açan, onaya gönderen ve kayda atanan kişi onaylayamaz. Hepsi onaylayınca değişiklik Planlandı\'ya geçer; ret '
    + 'gerekçesiyle Yeni\'ye döner.'), tabBox, status, listBox]);

  async function load() {
    status.textContent = 'Yükleniyor…';
    const d = await approvalInbox(current);
    clear(tabBox).append(tabs(VIEWS.map(([id, label]) => ({ id, label })), current, (id) => { current = id; load(); }, 'Onay görünümü'));
    const table = dataTable({
      label: 'Onaylar', rows: d.items, idOf: (r) => r.sys_id,
      onOpen: (r) => { location.hash = `#/kayitlar/${encodeURIComponent(r.number)}`; },
      empty: current === 'mine' ? (d.can_decide ? 'Kararınızı bekleyen onay yok.' : 'Onay yetkiniz yok (Onaylayıcı rolü).') : 'Kayıt yok.',
      columns: [
        { key: 'number', label: 'Kayıt', render: (r) => h('span', {}, h('span', { class: 'cell-primary' }, r.number),
          h('div', { class: 'cell-sub' }, `${r.class_label} · ${r.record_state_label || ''}`)) },
        { key: 'short_description', label: 'Kısa açıklama', render: (r) => r.short_description },
        { key: 'group', label: 'Onaylayan', render: (r) => r.group },
        { key: 'level', label: 'Risk', sortValue: (r) => ({ high: '0', medium: '1', low: '2' }[r.level] || '9'),
          render: (r) => (r.level_tr ? pill(r.level_tr, r.level === 'high' ? 'bad' : r.level === 'medium' ? 'warn' : 'neutral') : '—') },
        { key: 'state', label: 'Durum', render: (r) => pill(r.state_tr, TONE[r.state] || 'neutral') },
        { key: 'requested_at', label: current === 'decided' ? 'Karar' : 'İstendi',
          render: (r) => formatDateTime(current === 'decided' ? r.acted_at : r.requested_at) },
      ],
    });
    clear(listBox).append(table);
    status.textContent = `${d.items.length} onay.`;
  }
  await load();
  return {};
}
