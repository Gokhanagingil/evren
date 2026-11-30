// Kapsam dosyası (P1.5, ADR-0046): bir CI'ın kapsam durumu tek cümlede; ayrıntı istenince açılır
// (rol × kaynak × son görülme, kapsam politikası, taşıdığı hizmet ve öncelik, sorumlu, bulgu ve görev).
import { h, append, clear, formatDateTime, kv, pill, priorityPill } from '../lib/dom.js';
import { ciCoverage } from '../lib/data.js';

const TONE = { good: 'success', warn: 'warn', bad: 'bad', neutral: '' };
const STATE_TONE = { ok: 'good', seen: 'good', stale: 'bad', missing: 'bad', shadow_only: 'warn', not_seen: 'neutral' };

function responsibleText(r) {
  const parts = [r.owned_by && `Sahip: ${r.owned_by.name}`, r.managed_by && `Yöneten: ${r.managed_by.name}`,
    r.support_group && `Destek grubu: ${r.support_group.name}`].filter(Boolean);
  return parts.length ? parts.join(' · ') : h('span', { class: 'muted' }, 'Sorumlu yok (görev atanmamış açılır)');
}

function roleTable(roles) {
  return h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Rol, kaynak ve son görülme', id: 'coverageRoles' },
    h('thead', {}, h('tr', {}, ['Rol', 'Durum', 'Kaynak', 'Son görülme'].map((t) => h('th', { scope: 'col' }, t)))),
    h('tbody', {}, roles.map((r) => h('tr', {},
      h('td', {}, h('strong', {}, r.role_tr), r.required ? h('div', { class: 'cell-sub' }, 'zorunlu')
        : r.observer ? h('div', { class: 'cell-sub' }, 'çalıştığını gösterir') : null),
      h('td', {}, pill(r.state_tr, STATE_TONE[r.state] || 'neutral')),
      h('td', {}, r.sources.length ? r.sources.map((s) => h('div', {}, s.data_source,
        s.counts ? null : h('span', { class: 'cell-sub' }, ` (${s.lifecycle}; kapsam saymaz)`))) : '—'),
      h('td', {}, r.sources.length ? r.sources.map((s) => h('div', {}, s.last_seen ? formatDateTime(s.last_seen) : '—',
        s.age_days ? h('span', { class: 'cell-sub' }, ` · ${s.age_days} gün önce`) : null)) : '—'))))));
}

function render(box, d) {
  const p = d.policy;
  const details = h('details', { class: 'inherited', id: 'coverageDetails' },
    h('summary', {}, 'Ayrıntı: roller, kaynaklar, hizmet, sorumlu'),
    roleTable(d.roles),
    h('p', { class: 'muted small' }, p.rules.length
      ? `Politika: ${p.rules.map((r) => r.name).join(', ')} · zorunlu: ${p.required.join(', ')} (son ${p.fresh_days} gün)`
        + (p.observers.length ? ` · çalıştığını gösteren: ${p.observers.join(', ')} (son ${p.within_hours} saat)` : '')
      : 'Bu CI hiçbir kapsam politikasının kapsamında değil.'),
    kv([
      ['Taşıdığı hizmet', d.services.length
        ? h('ul', { class: 'mini', id: 'coverageServices' }, d.services.slice(0, 5).map((s) => h('li', {},
          h('a', { href: `#/ci/${s.sys_id}` }, s.name || '(adsız)'),
          h('span', { class: 'cell-sub' }, ` · ${s.criticality || 'iş kritikliği girilmemiş'} · ${s.depth} ilişki adımı`))))
        : h('span', { class: 'muted' }, 'Bulunamadı (hizmet bağı yok)')],
      d.priority ? ['Öncelik', h('span', {}, priorityPill(d.priority.priority, d.priority.priority_tr),
        d.priority.service ? null : h('span', { class: 'cell-sub' }, ' tahmin (hizmet bağı yok)'))] : null,
      ['Sorumlu', responsibleText(d.responsible)],
      d.finding ? ['Bulgu', h('a', { href: `#/saglik/bulgular/${d.finding.sys_id}` }, d.finding.rule.name)] : null,
      d.task ? ['Görev', h('a', { href: `#/gorevler/${d.task.sys_id}` },
        `${d.task.number} · ${d.task.assignee || 'atanmamış'} · son tarih ${formatDateTime(d.task.due_at)}`)] : null,
    ]));
  append(clear(box), [h('h3', { id: 'coverageFileTitle' }, 'Kapsam dosyası'),
    h('p', { class: `notice ${TONE[d.tone] || ''}`.trim(), id: 'coverageSummary' }, d.summary), details]);
}

/** CI ayrıntısında ve kapsam bulgusunda kullanılır; veri ayrı istekle yüklenir (panel beklemez). */
export function coverageFileSection(ciId) {
  const status = h('p', { class: 'muted small' }, 'Kapsam dosyası yükleniyor…');
  const box = h('div', { class: 'section', id: 'coverageFile', role: 'group', 'aria-labelledby': 'coverageFileTitle' },
    h('h3', { id: 'coverageFileTitle' }, 'Kapsam dosyası'), status);
  ciCoverage(ciId).then((d) => render(box, d)).catch((err) => {
    status.textContent = `Kapsam dosyası yüklenemedi: ${err.message}`;
  });
  return box;
}
