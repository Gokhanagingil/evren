// Yapay zekâ yönetişimi (Z1.5, F3-05, ADR-0070). Önce tek cümle özet ve dört kart, sonra kullanımlar (kapıdan geçiyor mu,
// neden; etki değerlendirmesi özeti, ayrıntısı açılır), onaylı modeller, GRC'ye giden kontroller; ISO/IEC 42001
// eşlemesi açılır bölümde. Değiştirmek için Politikalar → Yapay zekâ yönetişimi (değişiklik seti, dört göz). Yalnız okur.
import { h, append, clear, formatDate, formatDateTime, metric, pill, section } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { aiGovernance, backend } from '../lib/data.js';

const LEVEL_TONE = { low: 'good', medium: 'warn', high: 'bad' };
const ISO_TONE = { ok: 'good', gap: 'bad', external: 'neutral' };
const CTL_TONE = { pass: 'good', fail: 'bad', inconclusive: 'warn', not_applicable: 'neutral' };
const CTL_TR = { pass: 'Geçti', fail: 'İstisna var', inconclusive: 'Kesin değil', not_applicable: 'İncelenecek kayıt yok' };

// G1 (ADR-0107): değerlendirmeyi GRC Platformu'ndaki yapay zekâ sistemi kaydı veriyorsa onun özeti; bağlı ama yansıma
// yoksa yerel değerlendirmeye düşüldüğü açıkça yazılır
const GRC_RISK_TONE = { prohibited: 'bad', high: 'warn', limited: 'info', minimal: 'good', unassessed: 'bad' };

function grcLine(u) {
  if (!u.grc_system) return null;
  const r = u.grc_record;
  if (u.assessment_source === 'local_fallback') {
    return h('div', { class: 'cell-sub', id: `aiGrc-${u.id}` }, `GRC kaydı ${u.grc_system} okunamadı; yerel etki değerlendirmesi kullanılıyor.`);
  }
  if (!r) return h('div', { class: 'cell-sub', id: `aiGrc-${u.id}` }, `GRC kaydı ${u.grc_system} GRC Platformu'nda bulunamadı.`);
  return h('div', { class: 'cell-sub', id: `aiGrc-${u.id}` }, `GRC kaydı ${r.code} (${r.name}): ${r.risk_class_tr}, ${r.lifecycle_tr}`
    + (r.review_date ? ` · gözden geçirme ${formatDate(r.review_date)}` : '')
    + (r.risk_class === 'high' ? ` · insan gözetimi ${r.human_oversight ? 'tanımlı' : 'tanımsız'}` : ''));
}

function useItem(u) {
  const a = u.assessment;
  const stats = u.proposals;
  const byGrc = u.assessment_source === 'grc';
  return h('li', { id: `aiUse-${u.id}` },
    h('div', { class: 'pills' }, pill(u.state_tr, u.state === 'disabled' ? 'neutral' : 'info'),
      u.usable ? pill('Kapıdan geçiyor', 'good') : pill('Kapıda duruyor', 'bad'),
      byGrc ? (u.grc_record ? pill(`GRC: ${u.grc_record.risk_class_tr}`, GRC_RISK_TONE[u.grc_record.risk_class] || 'neutral') : pill('GRC kaydı yok', 'bad'))
        : (a ? pill(`Kalan risk: ${a.residual_tr}`, LEVEL_TONE[a.residual]) : pill('Değerlendirme yok', 'bad'))),
    h('strong', {}, u.label),
    h('div', { class: 'cell-sub' }, u.purpose),
    u.reasons.length ? h('p', { class: 'small' }, u.reasons.join(' ')) : null,
    grcLine(u),
    a && !byGrc ? h('div', { class: 'cell-sub' }, `Etki değerlendirmesi ${formatDate(a.assessed_on)} · gözden geçirme ${formatDate(a.next_review)}`
      + (a.days_left >= 0 ? ` (${a.days_left} gün)` : ' (süresi geçti)') + ` · önlemlerden önce ${a.inherent_tr.toLocaleLowerCase('tr')}`) : null,
    stats ? h('div', { class: 'cell-sub' }, `Son 30 gün: ${stats.proposed_30d} öneri, ${stats.accepted_30d} kabul, ${stats.rejected_30d} ret · `
      + `bekleyen ${stats.pending}` + (stats.oldest_pending_days !== null ? ` (en eskisi ${stats.oldest_pending_days} gün)` : '')) : null,
    u.denied_30d ? h('div', { class: 'cell-sub' }, `Kapının reddettiği istek (30 gün): ${u.denied_30d}`) : null,
    a ? h('details', {}, h('summary', {}, 'Değerlendirmenin ayrıntısı'),
      h('dl', { class: 'kv' }, h('dt', {}, 'Etkilenenler'), h('dd', {}, a.affected), h('dt', {}, 'Olası zararlar'), h('dd', {}, a.harms),
        h('dt', {}, 'Alınan önlemler'), h('dd', {}, a.mitigations || '—'))) : null);
}

function controlItem(c) {
  return h('li', { id: `aiCtl-${c.id}` }, h('div', { class: 'pills' }, pill(c.id, 'neutral'), pill(CTL_TR[c.status] || c.status, CTL_TONE[c.status])),
    h('strong', {}, c.title), h('div', { class: 'cell-sub' }, c.details));
}

function isoTable(items) {
  return h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'ISO/IEC 42001 Annex A eşlemesi', id: 'aiIso' },
    h('thead', {}, h('tr', {}, ['Madde', 'Konu', 'Evren\'deki karşılığı', 'Durum'].map((t) => h('th', { scope: 'col' }, t)))),
    h('tbody', {}, items.map((i) => h('tr', {},
      h('td', {}, h('code', {}, i.control)), h('td', {}, i.topic, h('div', { class: 'cell-sub' }, i.area)),
      h('td', { class: 'small' }, i.evren),
      h('td', {}, pill(i.status_tr, ISO_TONE[i.status]), h('div', { class: 'cell-sub' }, i.where_tr)))))));
}

export async function renderAiGovernance(view) {
  setHeader({ title: 'Yapay zekâ', sub: 'Hangi yapay zekâ kullanımı açık, etki değerlendirmesi geçerli mi, öneriler insan kararına bağlanıyor mu.', crumbs: [['Yapay zekâ']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Yapay zekâ yönetişimi canlı API ile çalışır.'));
    return {};
  }
  const box = h('div', { id: 'aiPage' });
  view.append(box);
  let d;
  try {
    d = await aiGovernance();
  } catch (err) {
    box.append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    return {};
  }
  const built = d.uses.filter((u) => u.built);
  const planned = d.uses.filter((u) => !u.built);
  const usable = built.filter((u) => u.usable).length;
  const blocked = built.filter((u) => u.state !== 'disabled' && !u.usable).length;
  const proposed = d.uses.reduce((n, u) => n + (u.proposals?.proposed_30d || 0), 0);
  const failing = d.controls.filter((c) => c.status === 'fail').length;
  append(clear(box), [
    h('div', { class: `notice ${blocked || failing ? 'warn' : ''}`.trim(), id: 'aiSummary', role: 'status' }, d.summary),
    h('div', { class: 'cards', id: 'aiCards' },
      metric({ label: 'Açık kullanım', value: usable, tone: 'good', foot: `${planned.length} yetenek planlı` }),
      metric({ label: 'Kapıda duran', value: blocked, tone: blocked ? 'bad' : '', foot: 'Değerlendirme ya da model eksik' }),
      metric({ label: 'Öneri (30 gün)', value: proposed, href: '#/oneriler', foot: `Karar süresi ${d.decision_days} gün` }),
      metric({ label: 'Reddedilen istek (30 gün)', value: d.denied_30d, tone: d.denied_30d ? 'warn' : '', foot: 'Kapı · denetim izinde' })),
    section('Kullanımlar', d.grc?.linked ? h('p', { class: `notice ${d.grc.available ? '' : 'warn'}`.trim(), id: 'aiGrcNote', role: 'note' },
      d.grc.available
        ? `${d.grc.linked} kullanımın değerlendirmesini GRC Platformu'ndaki yapay zekâ sistemi kaydı veriyor (risk sınıfı ve yaşam döngüsü GRC'nin kararı; `
          + `son okuma ${formatDateTime(d.grc.synced_at)}).`
        : `${d.grc.linked} kullanım GRC kaydına bağlı ama kayıtlar okunamıyor: ${d.grc.note || 'GRC yanıt vermiyor.'} Bu sürede yerel etki değerlendirmesi kullanılıyor.`) : null,
      h('ul', { class: 'mini', id: 'aiUses' }, built.map(useItem)),
      planned.length ? h('details', { id: 'aiPlanned' }, h('summary', {}, `Planlı yetenekler (${planned.length}) · kapalı`),
        h('ul', { class: 'mini' }, planned.map((u) => h('li', {}, h('strong', {}, u.label), h('span', { class: 'cell-sub' }, ` ${u.plan} · ${u.purpose}`))))) : null,
      h('p', { class: 'muted small' }, `Kabul edilen en yüksek kalan risk: ${d.max_residual_tr.toLocaleLowerCase('tr')}. `,
        h('a', { href: '#/politikalar/ai_governance' }, d.can.policy ? 'Politikayı düzenle →' : 'Politikayı gör →'))),
    section('Onaylı modeller', h('ul', { class: 'mini', id: 'aiModels' }, d.models.length ? d.models.map((m) => h('li', {},
      h('strong', {}, m.label), h('div', { class: 'cell-sub' }, `${m.deployment_tr} · en çok ${m.max_sensitivity_tr.toLocaleLowerCase('tr')} veri`
        + (m.supplier ? ` · tedarikçi ${m.supplier}` : '')))) : h('li', { class: 'muted' }, 'Onaylı model yok: hiçbir öneri kapıdan geçmez.'))),
    section('GRC Platformu\'na giden kontroller', h('ul', { class: 'mini', id: 'aiControls' }, d.controls.map(controlItem))),
    h('details', { id: 'aiIsoBox' }, h('summary', {}, `ISO/IEC 42001 eşlemesi (${d.iso42001.length} madde)`),
      h('p', { class: 'muted small' }, d.note), isoTable(d.iso42001)),
  ]);
  return {};
}
