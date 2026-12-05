// Konfigürasyon öğeleri: arama ve filtreli liste (API'de sunucu tarafı, imleçli); CI 360° paneli
// ("bu değer nereden geldi?"), API modunda zaman çizelgesi, geçmiş bir an ve ilişki haritası bağlantısı (U7.4).
import { h, clear, dataTable, formatDate, formatDateTime, fromIstanbulInput, kv, pill, section, toIstanbulInput } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import { spofView } from './scenario.js';
import { OUTCOME, ROLE_TR, attest, backend, frozenRoutes, ciAsOf, ciColumns, ciCustomers, ciDetail, ciExportUrl, ciFacets, ciImpact, ciRecentChanges, ciSearch, ciSpof, ciTimeline, deleteListView, interpretQuestion, interpretWithAi, listViews, reviewAnomaly, saveListView, splitCi, srcChip, updateListView } from '../lib/data.js';
import { conditionCount, describeQuery, openColumnChooser, openConditionBuilder, openSaveView } from '../lib/listtools.js';
import { rememberCi } from '../lib/recent.js';
import { STATE_TONE, openRejectDialog, waitForRequests } from './attestation.js';
import { STAGE_TONE, observationList, openDecisionDialog, sendDecision } from './staleness.js';
import { openEditDialog } from './ci-edit.js';
import { openCreateDialog } from './ci-create.js';
import { openImportDialog } from './ci-import.js';
import { openBulkEditDialog } from './bulk-edit.js';
import { confirmRemoveRelation, openAddRelationDialog } from './ci-relations.js';
import { ciExceptionList, openExceptionDialog } from './rule-exceptions.js';
import { coverageFileSection } from './coverage-file.js';
import { dedupSection, duplicateBanner, openMergeDialog, openPickDialog, openUndoDialog } from './ci-merge.js';

// KISITLI güvenlik duruşu (ADR-0023): API yalnızca Güvenlik okuyucu/Denetçi rolüne döndürür; her gösterim denetim izinde.
const POSTURE_TONE = { None: 'good', Informational: 'good', Low: 'good', Medium: 'warn', High: 'bad' };
const POSTURE_TR = { None: 'Yok', Informational: 'Bilgi', Low: 'Düşük', Medium: 'Orta', High: 'Yüksek' };
function postureSection(p) {
  const level = (v) => (v ? pill(POSTURE_TR[v] || v, POSTURE_TONE[v] || '') : '—');
  return section('Güvenlik duruşu (kısıtlı)',
    h('p', { class: 'notice warn small', role: 'note' }, h('strong', {}, 'Kısıtlı bilgi. '),
      'Yetkinize göre gösteriliyor ve görüntüleme denetim izine yazıldı; paylaşmayın veya rapora kopyalamayın.'),
    kv([
      ['Maruziyet düzeyi', level(p.exposure_level)], ['Risk puanı', level(p.risk_score)],
      ['Koruma durumu', p.protection_status || '—'], ['Sağlık', p.health_status || '—'],
      ['Kritik / yüksek zafiyet', p.vulnerabilities_critical == null && p.vulnerabilities_high == null ? 'Bilinmiyor'
        : `${p.vulnerabilities_critical ?? '—'} / ${p.vulnerabilities_high ?? '—'}`],
      ['Kaynakta son görülme', p.last_seen ? formatDateTime(p.last_seen) : '—'],
      ['Kaynak · gözlem', `${p.data_source} · ${formatDateTime(p.observed_at)}`],
    ]));
}

const SCOPES = {
  '': 'Tüm kapsam',
  // Role göre başlangıç (X1): sorumlusu (sahibi ya da yöneteni) olduğunuz CI'lar
  benim: 'Sorumlusu olduğum CI\'lar',
  izlenmeyen: 'İzlenmeyen sunucular',
  korumasiz: 'Uç nokta koruması olmayan',
  'itsm-yok': 'Mevcut CMDB\'de olmayan',
  yetkisiz: 'Yetkisiz kaynak denemesi olan',
  'yetkisiz-degisiklik': 'Onaysız yapılandırma değişikliği olan',
  // CMDB sağlığından ayrıntıya iniş (S1.7)
  'mukerrer-adayi': 'Mükerrer adayı',
  'kopuk-referans': 'Kopuk başvurusu olan',
  'onay-gecersiz': 'Sahiplik onayı geçerli olmayan',
  // Yaşam sonu radarından ayrıntıya iniş (Z1.4); ürün kapsamı (yasam-sonu.<ürün>) radardan gelir
  'yasam-sonu-bitti': 'Desteği bitmiş',
  'yasam-sonu-bitiyor': 'Desteği bitiyor',
  // Maliyet sayfasından ayrıntıya iniş (Z1.4b); hizmete göre kapsam (maliyet-eksik.<hizmet>) sayfadan gelir
  'maliyet-eksik': 'Maliyeti eksik (hizmet zincirinde)',
  'maliyet-dagitilmayan': 'Maliyeti var, hizmete bağlı değil',
  // İşletim sistemleri sekmesinden ayrıntıya iniş (C1.4); katalog satırı (isletim-sistemi.<kimlik>) sayfadan gelir
  'isletim-sistemi-eslenmemis': 'İşletim sistemi kataloğa eşlenmedi',
  'isletim-sistemi-celiskili': 'İşletim sisteminin adı ile sürümü çelişiyor',
  'isletim-sistemi-bos': 'İşletim sistemi girilmemiş',
  'uretici-cozulemedi': 'Üretici adı şirket kaydına çözülemedi',
};
const LIFE_TONE = { ended: 'bad', ending: 'warn', extended: 'info' };

/** CI ayrıntısında işletim sistemi satırı (C1.4): kataloğa eşlenen ad, sürüm türü, çelişki; eşlenmeyende bakım ipucu. */
function osLine(o) {
  if (!o || o.state === 'empty') return null;
  if (o.state === 'unmatched') {
    return h('div', { class: 'notice', id: 'ciOs', role: 'note' }, h('strong', {}, 'İşletim sistemi. '),
      `"${o.raw || o.version}" kataloğa eşlenmedi. `, h('a', { href: '#/isletim-sistemleri' }, 'İşletim sistemleri →'));
  }
  const e = o.entry;
  return h('p', { class: 'small', id: 'ciOs' }, h('strong', {}, 'İşletim sistemi: '),
    h('a', { href: `#/ci/kapsam=isletim-sistemi.${e.id}` }, e.label), o.edition ? ` ${o.edition}` : '',
    ` · ${e.publisher} · ${e.type_tr}`,
    o.raw && o.raw !== e.label ? h('span', { class: 'cell-sub' }, ` (kaynağın yazdığı: "${o.raw}"${o.version ? `, sürüm ${o.version}` : ''})`) : null,
    o.conflict ? h('span', { class: 'cell-sub' }, ` · sürüm alanı ${o.conflict.label} gösteriyor; kaynaklar çelişiyor`) : null);
}

/** CI ayrıntısında ağ satırı (C1.5, ADR-0086): VLAN üyeliği, IP adresini ve ağ adaptörlerinin adreslerini içeren en dar
 * ağlar (C1.9e), kullanım amacıyla. */
function networkLine(nets, usedFor) {
  if (!nets?.length) return null;
  const part = (n) => {
    const facts = [n.vlan_id ? `VLAN ${n.vlan_id}` : null, n.subnet, n.used_for_label || 'kullanım amacı girilmemiş'].filter(Boolean).join(' · ');
    const odd = n.used_for && usedFor && n.used_for !== usedFor;
    return [h('a', { href: `#/ci/${n.sys_id}` }, n.name), ` (${facts})`,
      h('span', { class: 'muted' }, n.how === 'relation' ? ' · VLAN üyeliği'
        : n.how === 'adapter' ? ` · ağ adaptörü ${n.adapter} (${n.ip}) bu alt ağda` : ' · IP adresi bu alt ağda',
        odd ? ' · CI\'ın kullanım amacından farklı' : '')];
  };
  return h('p', { class: 'small', id: 'ciNetwork' }, h('strong', {}, nets.length > 1 ? 'Ağlar: ' : 'Ağ: '),
    nets.flatMap((n, i) => (i ? ['; ', ...part(n)] : part(n))));
}

// lisans.<ürün> ve atama durumları lisans.<ürün>.atanmis|atamasiz|kullanmayan (C1.5b, ADR-0086)
const LICENSE_SCOPE = /^lisans\.([a-z0-9][a-z0-9-]{1,59})(?:\.(atanmis|atamasiz|kullanmayan))?$/;
const ALLOC_SCOPE_TR = { atanmis: 'hakkı atanmış', atamasiz: 'kullanıyor, ataması yok', kullanmayan: 'atanmış, kullanmıyor' };
const CERT_TONE = { expired: 'bad', expiring: 'warn', valid: 'good', unknown: 'neutral' };
const certDays = (c) => (c.days_left == null ? '' : c.days_left < 0 ? ` · ${-c.days_left} gün önce` : ` · ${c.days_left} gün kaldı`);

/** Sertifika (C1.5): sertifika CI'ında geçerlilik; başka CI'da kullandığı sertifikalar (önce süresi dolan ve dolacaklar). */
function certificateLine(cert) {
  if (!cert) return null;
  if (cert.self) {
    const c = cert.self;
    return h('div', { class: `notice ${c.state === 'expired' ? 'bad' : c.state === 'expiring' ? 'warn' : ''}`.trim(), id: 'ciCertificate', role: 'note' },
      h('strong', {}, 'Sertifika. '), c.cn ? `${c.cn} · ` : '', c.issuer ? `yayımlayan ${c.issuer} · ` : '',
      c.valid_to ? `bitiş ${formatDate(String(c.valid_to).slice(0, 10))}${certDays(c)}` : 'bitiş tarihi bilinmiyor', ' · ', c.state_tr.toLocaleLowerCase('tr'),
      `. Kullanan ${c.users} CI (ilişkiler aşağıda).`);
  }
  return h('div', { id: 'ciCertificates' }, h('p', { class: 'small' }, h('strong', {}, 'Kullandığı sertifikalar: ')),
    h('ul', { class: 'mini' }, cert.used.map((c) => h('li', {},
      h('a', { href: `#/ci/${c.sys_id}` }, c.cn || c.name), ' ', pill(c.state_tr, CERT_TONE[c.state]),
      c.valid_to ? h('span', { class: 'muted' }, ` ${formatDate(String(c.valid_to).slice(0, 10))}${certDays(c)}`) : null))));
}

/** Bu cihaza atanmış lisans hakları (C1.5b): yalnız lisans okuma yetkisi olana gelir. */
function licenseLine(items) {
  if (!items?.length) return null;
  return h('p', { class: 'small', id: 'ciLicenses' }, h('strong', {}, 'Lisans atamaları: '),
    items.flatMap((x, i) => [i ? '; ' : '', h('a', { href: '#/lisanslar' }, x.number), ` ${x.product_label} · ${x.quantity} ${x.metric_tr.toLocaleLowerCase('tr')}`,
      x.active ? '' : h('span', { class: 'muted' }, ' (hak etkin değil)')]));
}

/** CI ayrıntısında yaşam sonu satırı (Z1.4): yalnız risk varsa; destekteki ve kataloğa eşlenmeyen CI'da gösterilmez. */
function lifecycleLine(l) {
  if (!l || !LIFE_TONE[l.state]) return null;
  const text = l.state === 'extended' ? `yalnız güvenlik desteği var (${formatDate(l.end)} tarihine kadar)`
    : `${l.state_tr.toLocaleLowerCase('tr')} (${formatDate(l.end)})`;
  return h('div', { class: `notice ${l.state === 'ended' ? 'bad' : l.state === 'ending' ? 'warn' : ''}`.trim(), id: 'ciLifecycle', role: 'note' },
    h('strong', {}, 'Yaşam sonu. '), `${l.label}: ${text}`, l.extended_until ? ' · kurumun ek sözleşmesiyle' : '', '. ',
    h('a', { href: '#/yasam-sonu' }, 'Yaşam sonu radarı →'));
}

// Değişiklik denetimi (ADR-0025): gözlenen değişiklikler onaylı değişiklik penceresine göre değerlendirilir.
const VERDICT_TONE = { pending: 'neutral', authorized: 'good', unauthorized: 'bad', suppressed: 'warn' };
const ANOMALY_TONE = { open: 'bad', acknowledged: 'warn', resolved: 'good', false_positive: 'neutral' };

function changeWindow(c) {
  if (c.work_start) return `Gerçekleşen: ${formatDateTime(c.work_start)} – ${c.work_end ? formatDateTime(c.work_end) : 'sürüyor'}`;
  if (c.start_date && c.end_date) return `Planlı: ${formatDateTime(c.start_date)} – ${formatDateTime(c.end_date)}`;
  return 'Pencere yok';
}

/** Anomali kararı düğmeleri (yalnızca API modu ve anomaly_review izni). */
function anomalyActions(a, review) {
  if (!review) return null;
  const btn = (label, status, tone = 'secondary') => h('button', { class: `btn ${tone} small`, type: 'button',
    'data-review': status, onclick: (ev) => review(a, status, ev.currentTarget) }, label);
  if (a.status === 'open') return h('div', { class: 'link-actions' }, btn('İncelendi', 'acknowledged'), btn('Yanlış alarm…', 'false_positive', 'ghost'));
  if (a.status === 'acknowledged') return h('div', { class: 'link-actions' }, btn('Yanlış alarm…', 'false_positive', 'ghost'), btn('Yeniden aç', 'open', 'ghost'));
  if (a.status === 'false_positive') return h('div', { class: 'link-actions' }, btn('Yeniden aç', 'open', 'ghost'));
  return null;
}

// "Ne değişti?" (Z1.1, ADR-0065): CI'da ve bağımlı olduğu CI'larda son 72 saat; olay incelemesinin ilk sorusu
function recentView(doc, selfId, linkChanges = true) {
  const item = (e) => {
    const where = e.ci && e.ci.sys_id !== selfId ? [' · ', h('a', { href: `#/ci/${e.ci.sys_id}` }, e.ci.name)] : [];
    if (e.kind === 'observed') {
      return h('li', {}, h('div', { class: 'pills' }, pill(e.verdict_label, VERDICT_TONE[e.verdict] || 'neutral')),
        h('span', {}, `${e.label} değişti`, ...where), h('div', { class: 'cell-sub' }, `${formatDateTime(e.at)} · ${e.source}`));
    }
    return h('li', {}, h('div', { class: 'pills' }, pill('Değişiklik kaydı', 'info')),
      h('span', {}, linkChanges ? h('a', { href: `#/degisiklikler/${encodeURIComponent(e.number)}` }, e.number) : h('strong', {}, e.number),
        ` ${e.short_description || ''}`, ...where),
      h('div', { class: 'cell-sub' }, e.window ? e.window.text : formatDateTime(e.at)));
  };
  return [h('p', { class: 'small', id: 'ciRecentSummary' }, doc.summary),
    doc.events.length ? h('ul', { class: 'mini', id: 'ciRecentEvents', 'aria-label': 'Son değişiklikler' }, doc.events.slice(0, 15).map(item)) : null]
    .filter(Boolean);
}

function changeSection(cc, review = null) {
  if (!cc || (!cc.observations.length && !cc.changes.length && !cc.anomalies?.length)) return null;
  const anomalies = cc.anomalies || [];
  const span = (o) => (o.observed_from ? `${formatDateTime(o.observed_from)} – ${formatDateTime(o.observed_at)}` : formatDateTime(o.observed_at));
  return section('Değişiklik denetimi',
    cc.open_unauthorized ? h('div', { class: 'notice warn', role: 'note' }, h('strong', {}, 'Onaysız değişiklik. '),
      `${cc.open_unauthorized} açık kayıt: keşfin gözlediği değişiklik onaylı bir değişiklik penceresine düşmüyor. Kanıt GRC kontrolü CMDB-05'e gider.`) : null,
    anomalies.length ? h('ul', { class: 'mini', id: 'ciAnomalies', tabindex: '-1', 'aria-label': 'Yetkisiz değişiklik kayıtları' }, anomalies.map((a) => h('li', {},
      h('div', { class: 'pills' }, pill(a.status_label, ANOMALY_TONE[a.status] || 'neutral'), a.related_change ? pill(a.related_change, 'info') : null),
      h('div', { class: 'cell-sub' }, `Tespit: ${formatDateTime(a.detected_at)}`
        + (a.reviewed_by ? ` · karar: ${a.reviewed_by}, ${formatDateTime(a.reviewed_at)}` : '')),
      a.review_note ? h('div', { class: 'small muted' }, `Gerekçe: ${a.review_note}`) : null,
      anomalyActions(a, review)))) : null,
    cc.observations.length
      ? h('ul', { class: 'mini', id: 'ciObservations', 'aria-label': 'Gözlenen yapılandırma değişiklikleri' }, cc.observations.map((o) => h('li', {},
        h('div', { class: 'pills' }, pill(o.verdict_label, VERDICT_TONE[o.verdict] || 'neutral'),
          o.change_number ? pill(o.change_number, 'info') : null, o.late ? pill('Kayıt sonradan açıldı', 'warn') : null,
          o.anomaly_status && o.anomaly_status !== 'open' ? pill(`Karar: ${o.anomaly_status_label}`, ANOMALY_TONE[o.anomaly_status] || 'neutral') : null),
        h('div', {}, h('strong', {}, o.label), `: ${o.old_display} → ${o.new_display}`),
        h('div', { class: 'cell-sub' }, `${o.source} · değişiklik aralığı ${span(o)}`),
        o.explanation ? h('div', { class: 'small muted' }, o.explanation) : null)))
      : h('p', { class: 'muted small' }, 'İzlenen özniteliklerde gözlenen değişiklik yok.'),
    cc.changes.length ? h('div', { id: 'ciChanges' }, h('p', { class: 'small' }, h('strong', {}, 'Bağlı değişiklik kayıtları')),
      h('ul', { class: 'mini' }, cc.changes.map((c) => h('li', {},
        h('div', { class: 'pills' }, pill(c.number, 'neutral'), c.kind && c.kind !== 'servicenow' ? pill(c.kind_label, 'neutral') : null,
          pill(c.state_label, c.state === 'canceled' ? 'bad' : 'info'),
          c.type === 'standard' ? pill('önceden onaylı (standart)', 'good')
            : pill(`onay: ${c.approval_label}`, c.approval === 'approved' ? 'good' : 'warn'),
          c.type === 'standard' ? null : pill(c.type_label, c.type === 'emergency' ? 'warn' : 'neutral')),
        c.short_description ? h('div', {}, c.short_description) : null,
        c.kind === 'automation' ? h('div', { class: 'cell-sub' }, c.request_number ? `Bağlı talep ${c.request_number}; onay talepten`
          : 'Bağlı talep yok: iş tek başına onay sayılmaz') : null,
        h('div', { class: 'cell-sub' }, changeWindow(c)))))) : null);
}
const PAGE = 100;
// Liste araçları (C1.3, ADR-0084): öntanımlı sütunlar ve sözlükte olmayan, listeye özgü sütun
const DEFAULT_COLUMNS = ['name', 'sys_class_name', 'ip_address', 'os', 'used_for', '_sources'];
const BUILTIN = new Set(['name', 'sys_class_name', 'ip_address', 'os', 'used_for', '_sources']);
const PSEUDO_COLUMNS = [{ name: '_sources', label: 'Kaynaklar (Evren)' }];
const SPLIT_TONE = { pending: 'warn', applied: 'good', rejected: 'bad' };
// Öznitelik güveni (A1.7, ADR-0063): satır özetinde yalnız dikkat isteyen düzeyler; "tek kaynak" olağandır, gösterilmez
const TRUST_TONE = { verified: 'good', weak: 'warn', conflict: 'bad' };
function trustPill(t) {
  return t && TRUST_TONE[t.level] ? pill(t.label, TRUST_TONE[t.level]) : null;
}
function trustLine(summary) {
  if (!summary) return null;
  const total = Object.values(summary).reduce((x, y) => x + y, 0);
  if (!total) return null;
  const parts = [['verified', 'doğrulanmış'], ['single', 'tek kaynaktan'], ['weak', 'zayıf'], ['conflict', 'çelişkili'], ['unknown', 'kaydı yok']]
    .filter(([k]) => summary[k]).map(([k, label]) => `${summary[k]} ${label}`);
  return h('p', { class: 'small', id: 'trustSummary' }, h('strong', {}, `Veri güveni: `), `${total} değerin ${parts.join(', ')}.`);
}
const EDIT_RESULT = { applied: 'uygulandı', cleared: 'elle değer kaldırıldı', overridden: 'yedek', unauthorized: 'elle yazılamaz', invalid: 'geçersiz' };
/** Tarih-saat alanları yerel biçimde (API ISO 8601 UTC döner). */
const shown = (a) => (a.type === 'glide_date_time' ? formatDateTime(a.value) : a.display);

export async function renderCis(view, param) {
  const { mode, me } = await backend();
  const cust = Boolean(me?.customer); // müşteri personeli: sade ayrıntı, kapalı uçlar çağrılmaz (T1.6)
  const frozen = await frozenRoutes(); // devredilen modüllere bağlantı verilmez (O1, ADR-0096)
  const [facets, customers] = await Promise.all([ciFacets(), ciCustomers().catch(() => ({ customers: [], provider: 0 }))]);
  const roleOf = Object.fromEntries(facets.sources.map((x) => [x.name, x.role]));
  const state = { q: '', cls: '', src: '', scope: '', customer: '', query: '', columns: null, sort: '' };
  let colMeta = null;      // { fields, default } — sınıfa göre (API modunda)
  let views = { items: [], can_share: false };
  let currentView = null;
  let skipped = [];
  let rows = [];
  let nextCursor = null;
  let total = 0;
  let selected = null;
  let seq = 0;

  // Elle CI oluşturma (U6.1): yalnızca API modunda ve CI oluşturma izni olana
  const canCreate = mode === 'api' && me?.can?.create_ci;
  // Toplu güncelleme (Z1.4b): var olan CI'lar, sys_id sütunlu dosya; yazma izni (koşullu da) olana
  const canEdit = mode === 'api' && me?.can?.edit_ci;
  setHeader({
    title: 'Konfigürasyon Öğeleri',
    sub: cust ? 'Şirketinizin CI\'ları. Bir öğeye tıklayın: verisi, ilişkileri ve etkisi görünür.'
      : 'Bir öğeye tıklayın: her değerin kaynağı ve gerekçesi görünür.',
    crumbs: [['Konfigürasyon Öğeleri']],
    actions: [
      canEdit ? h('button', { class: 'btn secondary', type: 'button', id: 'ciBulkEdit', onclick: () => openBulkEditDialog(() => load()) }, 'Toplu güncelle…') : null,
      canCreate ? h('button', { class: 'btn secondary', type: 'button', id: 'ciImport', onclick: () => openImportDialog(() => load()) }, 'CSV içe aktar…') : null,
      canCreate ? h('button', { class: 'btn', type: 'button', id: 'ciCreate',
        onclick: () => openCreateDialog(async (ciId) => { await load(); await open(ciId); }) }, 'Yeni CI…') : null].filter(Boolean),
  });

  const search = h('input', { type: 'search', class: 'searchbar', id: 'ciSearch', placeholder: 'Ad, FQDN, IP, işletim sistemi', 'aria-label': 'CI ara' });
  const selCls = h('select', { class: 'compact', id: 'ciClass', 'aria-label': 'Sınıf' },
    h('option', { value: '' }, 'Sınıf: tümü'),
    [...facets.classes].sort((a, b) => a.label_tr.localeCompare(b.label_tr, 'tr')).map((c) => h('option', { value: c.name }, c.label_tr)));
  const selSrc = h('select', { class: 'compact', id: 'ciSource', 'aria-label': 'Kaynak' },
    h('option', { value: '' }, 'Kaynak: tümü'), facets.sources.filter((x) => x.stats.records).map((x) => h('option', { value: x.name }, x.label_tr)));
  const selScope = h('select', { class: 'compact', id: 'ciScope', 'aria-label': 'Kapsam' },
    Object.entries(SCOPES).map(([v, l]) => h('option', { value: v }, l)));
  // Müşteri süzgeci (T1.2, ADR-0102): yalnız görülebilen CI'ı olan müşteriler; müşteri yoksa gösterilmez
  const selCustomer = h('select', { class: 'compact', id: 'ciCustomer', 'aria-label': 'Müşteri', hidden: !customers.customers.length },
    h('option', { value: '' }, 'Müşteri: tümü'),
    h('option', { value: 'saglayici' }, `Sağlayıcı ve paylaşılan (${customers.provider})`),
    customers.customers.map((c) => h('option', { value: c.sys_id }, `${c.name} (${c.count})`)));
  const ensureCustomerOption = (v) => {
    if (v && !selCustomer.querySelector(`option[value="${CSS.escape(v)}"]`)) selCustomer.append(h('option', { value: v }, 'Seçilen müşteri'));
  };
  const count = h('span', { class: 'count', id: 'ciCount', 'aria-live': 'polite' });
  const listBox = h('div');
  const more = h('button', { class: 'btn secondary', type: 'button', id: 'ciMore', onclick: () => load(true) }, 'Daha fazla yükle');
  let table = null;

  const chosenColumns = () => state.columns || DEFAULT_COLUMNS;
  const extraFields = () => chosenColumns().filter((c) => !BUILTIN.has(c));

  async function load(append = false) {
    const my = ++seq;
    const res = await ciSearch({ ...state, fields: extraFields(), cursor: append ? nextCursor : null, limit: PAGE });
    if (my !== seq) return; // eski yanıt yeni aramayı ezmesin
    skipped = res.skipped_fields || [];
    rows = append ? rows.concat(res.items) : res.items;
    nextCursor = res.next_cursor;
    total = res.count;
    count.textContent = `${total} kayıt${rows.length < Number(total) || String(total).endsWith('+') ? ` · ${rows.length} gösteriliyor` : ''}`;
    renderList();
  }

  const labelOf = (name) => colMeta?.fields.find((f) => f.name === name)?.label || PSEUDO_COLUMNS.find((f) => f.name === name)?.label || name;
  const COLUMN_DEF = {
    name: { key: 'name', label: 'Ad', render: (c) => h('span', {}, h('span', { class: 'cell-primary' }, c.name),
      c.fqdn ? h('span', { class: 'cell-sub' }, c.fqdn) : c.parent_name ? h('span', { class: 'cell-sub' }, `${c.parent_name} üzerinde`) : null) },
    sys_class_name: { key: 'class_label', sortKey: 'sys_class_name', label: 'Sınıf', render: (c) => pill(c.class_label, 'neutral') },
    ip_address: { key: 'ip_address', label: 'IP adresi', render: (c) => c.ip_address || '—' },
    os: { key: 'os', label: 'İşletim sistemi', render: (c) => c.os || '—' },
    used_for: { key: 'used_for_label', sortKey: 'used_for', label: 'Kullanım', render: (c) => (c.used_for ? c.used_for_label || c.used_for : '—') },
    _sources: { key: 'sources', label: 'Kaynaklar', sortable: false,
      render: (c) => h('span', { class: 'pills' }, c.sources.map((x) => srcChip(x, roleOf[x] || (x === 'Manual' ? 'Manual' : null)))) },
  };
  function columnDef(name) {
    if (COLUMN_DEF[name]) return COLUMN_DEF[name];
    return { key: `v.${name}`, sortKey: name, label: labelOf(name), render: (c) => c.values?.[name]?.display_value || '—' };
  }

  function renderList() {
    const cols = chosenColumns().filter((c) => !skipped.includes(c)).map(columnDef);
    const sortKey = state.sort.replace(/^-/, '');
    const current = cols.find((c) => (c.sortKey || c.key) === sortKey);
    table = dataTable({
      label: 'Konfigürasyon öğeleri', rows, idOf: (c) => c.sys_id, selectedId: () => selected,
      onOpen: (c, tr) => open(c.sys_id, tr),
      sort: mode === 'api' ? (current ? { key: current.key, dir: state.sort.startsWith('-') ? -1 : 1 } : { key: 'name', dir: 1 }) : { key: 'name', dir: 1 },
      onSort: mode === 'api' ? ({ key, dir }) => {
        const col = cols.find((c) => c.key === key);
        const field = col?.sortKey || key;
        state.sort = field === 'name' && dir > 0 ? '' : `${dir < 0 ? '-' : ''}${field}`;
        load();
      } : undefined,
      columns: cols,
    });
    clear(listBox).append(table);
    if (skipped.length) listBox.prepend(h('p', { class: 'muted small', id: 'ciSkipped' }, `Bu sınıfta olmayan ya da göremediğiniz sütunlar gösterilmiyor: ${skipped.map(labelOf).join(', ')}.`));
    if (nextCursor) listBox.append(h('div', { class: 'toolbar' }, more));
  }

  function attrRow(a, c, opener) {
    const contested = a.overridden.length > 0;
    // Öznitelik engeli (K1.3): bu CI'da bu alan için bir kaynağın değerini yok say. Elle girilen değer düzenlemeyle kalkar.
    const blockable = c && mode === 'api' && c.can_except
      ? [...new Set([a.source, ...a.overridden.map((o) => o.source)])].filter((src) => src && !['Manual', 'Evren', '—'].includes(src)
        && !(a.excepted || []).includes(src) && !(c.exceptions || []).some((x) => x.attribute === a.attribute && x.blocked_source === src))
      : [];
    return h('details', { class: `attr${contested ? ' contested' : ''}`, id: `attr-${a.attribute}` },
      h('summary', {}, h('span', { class: 'k' }, a.label, a.excepted?.length ? [' ', pill('İstisna', 'purple')] : null),
        h('span', { class: 'v' }, shown(a), a.trust && TRUST_TONE[a.trust.level] ? [' ', trustPill(a.trust)] : null), srcChip(a.source, a.role)),
      h('div', { class: 'why' },
        a.trust ? h('div', { class: 'trust' }, h('strong', {}, `Güven: ${a.trust.label}. `), a.trust.reasons.join(' ')) : null,
        h('div', {}, h('strong', {}, 'Gerekçe: '), a.reason),
        a.normalized_from ? h('div', {}, h('strong', {}, 'Kaynağın yazdığı: '), `"${a.normalized_from}" (normalleştirme kataloğuyla şirket kaydına bağlandı)`) : null,
        a.observed_at ? h('div', {}, `Gözlem: ${formatDateTime(a.observed_at)} · Rol: ${ROLE_TR[a.role] || a.role}`) : null,
        a.overridden.length ? h('div', {}, h('strong', {}, 'Ezilen değerler:'),
          h('ul', {}, a.overridden.map((o) => h('li', {}, `${o.source}: ${o.display}`)))) : null,
        a.shadow?.length ? h('div', {}, h('strong', {}, 'Gölge kaynak (karşılaştırma, yazmaz): '),
          a.shadow.map((o) => `${o.source}: ${o.display}`).join(', ')) : null,
        a.unauthorized.length ? h('div', {}, h('strong', {}, 'Yetkisiz kaynak: '), a.unauthorized.join(', '), ' (bu alan bu kaynağın rolüne kapalı)') : null,
        a.excepted?.length ? h('div', {}, h('strong', {}, 'İstisna: '), `${a.excepted.join(', ')} değeri bu CI'da yok sayılıyor (kural merkezi → istisnalar).`) : null,
        blockable.length ? h('div', {}, h('button', { class: 'btn small secondary', type: 'button', id: `excOpen-${a.attribute}`,
          onclick: (ev) => openExceptionDialog({ kind: 'attribute_block', target: { ci_sys_id: c.sys_id, attribute: a.attribute },
            summary: `${c.name} · ${a.label}`, choiceField: 'blocked_source', choiceLabel: 'Yok sayılacak kaynak',
            choices: blockable.map((src) => ({ value: src, label: src === a.source ? `${src} (bugün kazanan)` : src })),
            opener: ev.currentTarget, onDone: () => open(c.sys_id, opener) }) }, 'İstisna aç…')) : null));
  }

  /** Ayırma onayı: hangi değerlerin etkileneceği önceden gösterilir; gerekçe denetim izine yazılır. Kayıt yeni bir CI'a
   *  ya da (birleştirme yetkisiyle) var olan bir CI'a taşınır (D1.2b); hedefte olası mükerrerler önce listelenir. */
  function confirmSplit(c, l, opener) {
    const own = c.attributes.filter((a) => a.source === l.data_source);
    const canTarget = Boolean(c.dedup?.can_merge);
    const note = h('input', { type: 'text', id: 'splitNote', maxlength: '2000', placeholder: 'Ör. seri numarası başka sunucuya ait',
      'aria-describedby': 'splitHelp' });
    const q = h('input', { type: 'search', id: 'splitSearch', placeholder: 'Hedef CI ara (ad, FQDN, IP)', 'aria-controls': 'splitTarget' });
    const target = h('select', { id: 'splitTarget', size: '5', 'aria-label': 'Hedef CI' });
    const pickBox = h('div', { id: 'splitPick', hidden: true }, h('label', { class: 'field', for: 'splitSearch' }, 'Hedef CI'), q, target);
    const lead = h('span', {}, 'yeni bir CI\'a');
    let toExisting = false;
    let seq = 0;
    let timer = null;
    const fill = (items) => {
      clear(target);
      items.filter((x) => x.sys_id !== c.sys_id).forEach((x) => target.append(
        h('option', { value: x.sys_id }, `${x.name || '(adsız)'} · ${x.class_label}${x.reasons ? ` · ${x.reasons.join(', ')}` : ''}`)));
      if (!target.options.length) target.append(h('option', { value: '', disabled: true }, 'Eşleşen CI yok'));
      else target.selectedIndex = 0;
    };
    async function search() {
      const my = ++seq;
      const text = q.value.trim();
      if (!text) { fill(c.dedup?.candidates || []); return; }
      try {
        const res = await ciSearch({ q: text, limit: 30 });
        if (my === seq) fill(res.items);
      } catch (err) {
        toast(`Arama yapılamadı: ${err.message}`);
      }
    }
    q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 250); });
    q.addEventListener('keydown', (ev) => { if (ev.key === 'ArrowDown') { ev.preventDefault(); target.focus(); } });
    const choose = (existing) => {
      toExisting = existing;
      pickBox.hidden = !existing;
      lead.textContent = existing ? 'seçtiğiniz var olan CI\'a' : 'yeni bir CI\'a';
      if (existing) search();
    };
    const targetChoice = canTarget ? h('fieldset', { class: 'split-target', id: 'splitWhere' }, h('legend', {}, 'Kayıt nereye taşınsın?'),
      h('label', { class: 'choice' }, h('input', { type: 'radio', name: 'splitWhere', value: 'new', checked: true, onchange: () => choose(false) }),
        h('span', {}, 'Yeni bir CI\'a (kaynak yeni CI açabiliyorsa)')),
      h('label', { class: 'choice' }, h('input', { type: 'radio', name: 'splitWhere', value: 'existing', onchange: () => choose(true) }),
        h('span', {}, 'Var olan bir CI\'a (kayıt aslında başka bir CI\'ın)'))) : null;
    const confirm = h('button', { class: 'btn danger', type: 'button', id: 'splitConfirm', onclick: async () => {
      if (toExisting && !target.value) {
        toast('Hedef CI\'ı seçin.');
        q.focus();
        return;
      }
      confirm.disabled = true;
      try {
        const res = await splitCi(c.sys_id, l.id, note.value.trim(), toExisting ? target.value : null);
        closeOverlay();
        toast(res.message);
        await open(c.sys_id, opener);
      } catch (err) {
        confirm.disabled = false;
        toast(`Ayırma isteği kaydedilemedi: ${err.message}`);
      }
    } }, 'Ayır');
    dialog({
      title: 'Kaynak kaydını ayır',
      body: [
        h('p', {}, h('strong', {}, `${l.data_source} · ${l.source_key}`), ` kaydı "${c.name}" CI'ından ayrılır ve `, lead, ' bağlanır. ',
          'Bağ kalıcıdır: sonraki çalışmalarda kayıt bu CI ile otomatik olarak yeniden birleşmez.'),
        own.length ? h('div', { class: 'notice warn' }, h('strong', {}, 'Bu CI\'da etkilenecek değerler'),
          h('ul', {}, own.map((a) => h('li', {}, `${a.label}: ${shown(a)} → `,
            a.overridden.length ? `${a.overridden[0].source} değeri geçer (${a.overridden[0].display})` : 'temizlenir'))))
          : h('p', { class: 'muted' }, 'Bu kaynak bu CI\'da hiçbir özniteliğin kazananı değil; değerler değişmez.'),
        targetChoice, pickBox,
        h('p', { class: 'muted small', id: 'splitHelp' }, 'CI silinmez; bağ geçmişi korunur. İstek uzlaştırıcı tarafından uygulanır ve sizin adınızla denetim izine yazılır.'),
        h('label', { class: 'field', for: 'splitNote' }, 'Gerekçe'), note,
      ],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), confirm],
      focus: note,
    });
  }

  /** Mükerrer giderme (D1.2b): olası mükerrerden ya da aranan CI'dan birleştirme önizlemesi; geri alma. */
  function mergeActions(c, opener) {
    if (mode !== 'api') return null;
    const reopen = () => open(c.sys_id, opener);
    return {
      merge: (other) => openMergeDialog(c, other, reopen),
      pick: () => openPickDialog(c, (other) => openMergeDialog(c, other, reopen)),
      undo: (item) => openUndoDialog(c, item, reopen),
    };
  }

  /** İlişkiler: kaynağı görünür; API modunda izinli kural varsa elle ilişki eklenir, elle girilmiş olan kaldırılır (U6.2). */
  function relationSection(c, opener) {
    const canAdd = mode === 'api' && c.can_relate;
    const pending = c.pending_relations || [];
    if (!c.relations.length && !pending.length && !canAdd) return null;
    const reopen = () => open(c.sys_id, opener);
    const verb = (r) => (r.direction === 'parent' ? r.type.split('::')[0] : r.type.split('::')[1]);
    return section('İlişkiler',
      c.relations.length ? h('ul', { class: 'mini', id: 'ciRelations' }, c.relations.map((r) => h('li', {},
        h('span', { class: 'muted' }, `${verb(r)} · `),
        r.hidden ? h('span', { class: 'muted' }, r.target_name) : h('a', { href: `#/ci/${r.target}` }, r.target_name), ' ',
        r.shared ? [pill('Paylaşılan altyapı', 'neutral'), h('span', { class: 'cell-sub' },
          `${r.shared.class_label} · ${r.shared.operational_status}`), ' '] : null,
        r.source ? srcChip(r.source, roleOf[r.source] || (r.source === 'Manual' ? 'Manual' : null)) : null,
        r.manual && r.source !== 'Manual' ? pill('elle de girildi', 'neutral') : null,
        mode === 'api' && c.can_unrelate && r.manual ? h('button', { class: 'btn ghost small', type: 'button',
          'data-unrelate': r.target, onclick: () => confirmRemoveRelation(c, r, reopen) }, 'Kaldır') : null))) : null,
      pending.length ? h('ul', { class: 'mini', id: 'ciPendingRelations' }, pending.map((p) => h('li', {},
        pill(p.action === 'add' ? 'Ekleme bekliyor' : 'Kaldırma bekliyor', 'warn'), ` ${verb(p)} · ${p.target_name}`,
        h('span', { class: 'cell-sub' }, `${p.requested_by} · ${formatDateTime(p.requested_at)}`)))) : null,
      canAdd ? h('div', { class: 'panel-actions' }, h('button', { class: 'btn secondary small', type: 'button', id: 'relAdd',
        onclick: () => openAddRelationDialog(c, reopen) }, 'İlişki ekle…')) : null);
  }

  /** Yetkisiz değişiklik kararı (ADR-0025): yanlış alarm gerekçe ister; karar sizin adınızla denetim izine yazılır. */
  // Sahiplik onayı (U6.4, ADR-0027): durum, son onay, sorumlular; sorumluya Onayla / Reddet
  function attestationSection(c, opener) {
    const a = c.attestation;
    if (mode !== 'api' || !a?.enabled || a.state === 'out_of_scope') return null;
    const send = async (decision, reason = null, note = null) => {
      try {
        const res = await attest({ items: [c.sys_id], decision, reason, note });
        toast(res.message);
        const st = await waitForRequests(res.accepted.map((x) => x.request));
        const r = st.requests[0];
        if (r?.status === 'rejected') toast(`Uygulanmadı: ${r.result_note}`);
        await open(c.sys_id, opener);
        document.getElementById('ciAttestation')?.focus({ preventScroll: false });
      } catch (err) {
        toast(`Kaydedilemedi: ${err.details?.[0]?.reason || err.message}`);
      }
    };
    const actions = a.can_attest ? h('div', { class: 'link-actions' },
      h('button', { class: 'btn small', type: 'button', id: 'ciAttest', onclick: (ev) => { ev.currentTarget.disabled = true; send('attested'); } }, 'Onayla'),
      h('button', { class: 'btn ghost small', type: 'button', id: 'ciAttestReject',
        onclick: () => openRejectDialog({ name: c.name, reasons: a.reasons, onSend: (reason, note) => send('rejected', reason, note) }) }, 'Reddet…'))
      : a.blocker && a.blocker_code !== 'role' ? h('p', { class: 'muted small' }, a.blocker) : null;
    const last = a.history?.[0];
    return section('Sahiplik onayı', h('div', { id: 'ciAttestation', tabindex: '-1' },
      h('div', { class: 'pills' }, pill(a.state_label, STATE_TONE[a.state] || 'neutral'), a.pending ? pill('İstek uygulanıyor', 'neutral') : null,
        a.orphan ? pill('Sahipsiz', 'bad') : null, a.open_rejection ? pill('Veri sorumlusunda', 'warn') : null),
      a.state === 'rejected' && last?.decision === 'rejected' ? h('div', { class: 'notice bad', role: 'note' }, h('strong', {}, `${last.reason_label}. `), last.note || '') : null,
      kv([['Politika', a.policy ? `${a.policy.label} · ${a.policy.period_days} gün` : '—'],
        ['Son onay', a.attested_date ? `${formatDateTime(a.attested_date)} · ${a.attested_by || '—'}` : 'Hiç onaylanmadı'],
        ['Geçerlilik sonu', a.valid_until ? formatDateTime(a.valid_until) : '—'],
        ['Onay verebilen', a.owners.length ? a.owners.map((o) => o.name).join(', ') : h('span', { class: 'pill warn' }, 'Sahip ve yönetici yok')]]),
      actions));
  }

  // Etki analizi (U7.3, ADR-0030): bu CI düşerse etkilenenler (yukarı) ve bağımlılıkları (aşağı)
  function impactList(nodes, id, label, up) {
    const LIMIT = 15;
    const item = (n) => h('li', { class: `depth-${Math.min(n.depth, 4)}` },
      h('div', { class: 'pills' }, pill(n.class_label, n.service ? 'info' : 'neutral'), n.production ? pill('Üretim', 'good') : null,
        n.retired ? pill('Emekli', 'warn') : null, n.depth > 1 ? pill(`${n.depth}. düzey`, 'neutral') : null,
        n.shared ? pill(`Paylaşılan altyapı · ${n.operational_status}`, 'neutral') : null),
      // Paylaşılan altyapı (T1.5): müşteri personeli ayrıntısını açamaz; bağlantı verilmez
      n.shared ? h('span', {}, n.name) : h('a', { href: `#/ci/${n.sys_id}` }, n.name),
      h('div', { class: 'cell-sub' }, up ? `${n.phrase} → ${n.via_name}` : `${n.via_name} → ${n.phrase} → ${n.name}`));
    const list = h('ul', { class: 'mini', id, 'aria-label': label }, nodes.slice(0, LIMIT).map(item));
    if (nodes.length <= LIMIT) return list;
    const more = h('button', { class: 'btn ghost small', type: 'button', onclick: () => {
      list.append(...nodes.slice(LIMIT).map(item));
      more.remove();
    } }, `Tümünü göster (${nodes.length})`);
    return h('div', {}, list, more);
  }

  function impactView(doc) {
    const s = doc.summary;
    const up = doc.upstream;
    const down = doc.downstream;
    const head = s.affected_services
      ? h('div', { class: `notice ${s.affected_production_services ? 'warn' : ''}`.trim(), role: 'note' },
        h('strong', {}, `Bu CI düşerse ${s.affected_services} hizmet veya iş uygulaması etkilenir`),
        s.affected_production_services ? ` (${s.affected_production_services} tanesi üretimde).` : '.')
      : h('p', { class: 'muted small' }, s.affected ? 'Bu CI\'a bağımlı CI\'lar var; hizmet katmanına ulaşan bağımlılık yok.' : 'Bu CI\'a bağımlı CI yok.');
    // Değişiklik öncesi "neyi riske atıyorum?": etkilenen hizmetlerin en yüksek iş kritikliği (A1.8, P1.4 eşlemesi)
    const crit = s.highest_criticality;
    const critLine = crit ? h('p', { class: 'small', id: 'ciImpactCritical' }, 'En kritik etkilenen hizmet: ',
      h('a', { href: `#/ci/${crit.service.sys_id}` }, crit.service.name),
      ` · iş kritikliği ${crit.value} (etki ${crit.impact_tr.toLocaleLowerCase('tr')})`) : null;
    const note = (part) => (part.hidden || part.truncated ? h('p', { class: 'muted small' },
      part.hidden ? `${part.hidden} CI yetkiniz olmadığı için gösterilmiyor. ` : '', part.truncated ? 'Liste kısaltıldı.' : '') : null);
    return [head, critLine,
      up.nodes.length ? h('p', { class: 'small' }, h('strong', {}, 'Etkilenenler')) : null,
      up.nodes.length ? impactList(up.nodes, 'ciImpactUp', 'Bu CI düşerse etkilenenler', true) : null, note(up),
      down.nodes.length ? h('p', { class: 'small' }, h('strong', {}, 'Bağımlı olduğu CI\'lar')) : null,
      down.nodes.length ? impactList(down.nodes, 'ciImpactDown', 'Bu CI\'ın bağımlılıkları', false) : null, note(down),
      cust ? null : h('p', { class: 'muted small' }, 'Yön ilişki tipinden gelir (metadata/relationship_types.yaml → impact); fiziksel bağlantı ve sahiplik etki taşımaz.')]
      .filter(Boolean);
  }

  // Zaman çizelgesi (U7.4, F1-19): aynı çalışmanın veya elle isteğin değişiklikleri tek an; "Daha eski" ile sayfalanır
  function momentItem(m) {
    const who = m.reason === 'reconciliation' ? '' : ` · ${m.actor}`;
    return h('li', { class: 'moment', tabindex: '-1' },
      h('div', { class: 'moment-head' }, `${formatDateTime(m.at)} · ${m.source || 'Evren'} · ${m.reason_label}${who}`),
      h('ul', {},
        m.changes.map((x) => h('li', {}, h('strong', {}, x.label), `: ${x.old} → ${x.new}`)),
        m.relations.map((r) => h('li', {}, r.action === 'added' ? 'İlişki açıldı: ' : 'İlişki kalktı: ', `${r.phrase} → `,
          r.other ? h('a', { href: `#/ci/${r.other}` }, r.other_name) : r.other_name,
          r.no_effect ? h('span', { class: 'cell-sub' }, 'Elle kayıt; ilişkiyi başka bir kaynak da bildirdiği için satır değişmedi') : null,
          r.ended === 'not_reported' ? h('span', { class: 'cell-sub' }, 'Kaynak bu ilişkiyi artık bildirmiyor') : null))));
  }

  function loadTimeline(id, box, before = null) {
    return ciTimeline(id, before).then((doc) => {
      if (!box.isConnected) return;
      if (!before) clear(box);
      box.querySelector('#ciHistoryMore')?.remove();
      let list = box.querySelector('ul.timeline');
      if (!list) { list = h('ul', { class: 'mini timeline', 'aria-label': 'Değişiklikler, yeniden eskiye' }); box.append(list); }
      const items = doc.moments.map(momentItem);
      list.append(...items);
      if (!list.children.length) box.append(h('p', { class: 'muted small' }, 'Kayıt yok.'));
      if (doc.next_cursor) {
        box.append(h('button', { class: 'btn ghost small', type: 'button', id: 'ciHistoryMore',
          onclick: () => loadTimeline(id, box, doc.next_cursor) }, 'Daha eski değişiklikler'));
      } else if (doc.horizon_note) {
        box.append(h('p', { class: 'muted small', id: 'ciHistoryHorizon' }, doc.horizon_note));
      }
      if (before && items.length) items[0].focus({ preventScroll: false });
    }).catch(() => { if (box.isConnected) box.append(h('p', { class: 'muted small' }, 'Zaman çizelgesi yüklenemedi.')); });
  }

  // Geçmiş bir an (F1-19): öznitelikler ve ilişkiler o ana geri sarılır; bugünle farkı
  const relList = (items, id) => h('ul', { class: 'mini', id }, items.map((x) => h('li', {}, `${x.phrase} `,
    h('a', { href: `#/ci/${x.other}` }, x.other_name), h('span', { class: 'cell-sub' }, x.other_class_label))));

  function asOfView(c, d) {
    if (!d.existed) {
      return [h('p', { class: 'notice', role: 'note', id: 'ciAsOfNone' },
        `Bu CI ${formatDateTime(d.at)} anında henüz yoktu (oluşturulma: ${formatDateTime(d.created_on)}).`)];
    }
    const changed = d.attributes.filter((a) => a.changed);
    const r = d.relations;
    return [
      h('p', { class: 'small', id: 'ciAsOfSummary' }, h('strong', {}, `${formatDateTime(d.at)} anında: `),
        changed.length ? `${changed.length} öznitelik bugünkünden farklıydı` : 'öznitelikler bugünkü gibiydi',
        `; ${r.then.length} ilişkisi vardı.`, d.class !== c.class ? ` Sınıfı ${d.class_label} idi.` : ''),
      changed.length ? h('ul', { class: 'mini', id: 'ciAsOfChanged', 'aria-label': 'O anda farklı olan öznitelikler' },
        changed.map((a) => h('li', {}, h('strong', {}, a.label), ': ', a.then, h('span', { class: 'cell-sub' }, `Bugün: ${a.now}`)))) : null,
      r.removed_since.length ? h('p', { class: 'small' }, h('strong', {}, 'O anda vardı, bugün yok')) : null,
      r.removed_since.length ? relList(r.removed_since, 'ciAsOfRemoved') : null,
      r.added_since.length ? h('p', { class: 'small' }, h('strong', {}, 'Sonradan açılan ilişkiler')) : null,
      r.added_since.length ? relList(r.added_since, 'ciAsOfAdded') : null,
      d.hidden_relations ? h('p', { class: 'muted small' }, `Okuma izniniz olmayan ${d.hidden_relations} ilişki gösterilmiyor.`) : null,
    ].filter(Boolean);
  }

  function asOfSection(c) {
    const box = h('div', { id: 'ciAsOf', 'aria-live': 'polite' });
    const input = h('input', { type: 'datetime-local', id: 'ciAsOfAt', step: '1', 'aria-label': 'Geçmiş an', max: toIstanbulInput(new Date()),
      value: toIstanbulInput(new Date(Date.now() - 7 * 864e5)) });
    const map = h('a', { class: 'btn ghost small', id: 'ciAsOfMap', href: `#/iliski-haritasi/${c.sys_id}` }, 'O andaki ilişki haritası');
    const sync = () => {
      const iso = fromIstanbulInput(input.value);
      map.setAttribute('href', `#/iliski-haritasi/${c.sys_id}${iso ? `@${iso}` : ''}`);
    };
    const show = async () => {
      if (!input.value) {
        input.setAttribute('aria-invalid', 'true');
        toast('Bir an seçin.');
        input.focus();
        return;
      }
      input.removeAttribute('aria-invalid');
      clear(box).append(h('p', { class: 'muted small' }, 'Yükleniyor…'));
      try {
        const d = await ciAsOf(c.sys_id, fromIstanbulInput(input.value));
        if (box.isConnected) clear(box).append(...asOfView(c, d));
      } catch (err) {
        // Saklama süresi dolmuş an (ADR-0058) veya çok eski an: API'nin açıklaması olduğu gibi gösterilir
        clear(box).append(err.status === 422
          ? h('p', { class: 'notice', role: 'note', id: 'ciAsOfArchived' }, err.message)
          : h('p', { class: 'muted small' }, `Yüklenemedi: ${err.message}`));
      }
    };
    input.addEventListener('input', sync);
    input.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); show(); } });
    sync();
    return section('Geçmiş bir an', h('p', { class: 'muted small' },
      'Seçtiğiniz andaki öznitelikler ve ilişkiler, değişim geçmişi bugünden geriye sarılarak gösterilir.'),
    h('div', { class: 'asof-form' }, input,
      h('button', { class: 'btn secondary small', type: 'button', id: 'ciAsOfShow', onclick: show }, 'O andaki hâli'), map), box);
  }

  // Bağımlı CI kimliği (U7.2, ADR-0029): ana CI'a bağlı CI'lar (ağ adaptörü, uygulama…) ve bağımlının ana CI'ı
  function dependentSection(c) {
    const deps = c.dependents || [];
    const parents = c.depends_on || [];
    if (!deps.length && !parents.length) return null;
    const link = (x) => h('a', { href: `#/ci/${x.sys_id}` }, x.name);
    return section('Bağımlı CI\'lar', h('div', { id: 'ciDependents' },
      parents.length ? h('p', { class: 'small' }, 'Bu CI ', parents.map((p, i) => h('span', {}, i ? ', ' : '', link(p), ` (${p.class_label})`)),
        ' bağlamında tanımlanır: kimliği ana CI ile kendi yerel anahtarıdır.') : null,
      deps.length ? h('ul', { class: 'mini', 'aria-label': 'Bu CI\'a bağlı CI\'lar' }, deps.map((d) => h('li', {},
        h('div', { class: 'pills' }, pill(d.class_label, 'neutral')), link(d),
        d.key ? h('div', { class: 'cell-sub mono' }, d.key) : null))) : null));
  }

  // Kalite bulguları (U8.6, ADR-0037): CI'ın açık ve istisnalı bulguları, nedeni ve görevi
  function findingSection(list) {
    if (!list?.length) return null;
    return section('Kalite bulguları', h('ul', { class: 'mini', id: 'ciFindings' }, list.map((f) => h('li', {},
      h('div', { class: 'pills' }, pill(f.state === 'excepted' ? 'İstisna' : 'Açık', f.state === 'excepted' ? 'neutral' : 'warn'),
        pill(f.rule.severity_tr, f.rule.severity === 'low' ? 'neutral' : f.rule.severity === 'medium' ? 'warn' : 'bad')),
      h('a', { href: `#/saglik/bulgular/${f.sys_id}` }, f.rule.name),
      h('div', { class: 'cell-sub' }, [f.text, f.task ? `görev ${f.task.number}${f.task.assignee ? ` · ${f.task.assignee}` : ''}` : null].filter(Boolean).join(' · '))))));
  }

  // ServiceNow replikasında elle yapılan değişiklikler (F1-12, ADR-0051): Evren'e alınan veya Evren değeri geri yazılan
  function snEditSection(list) {
    if (!list?.length) return null;
    return section('ServiceNow\'da elle değişiklikler', h('ul', { class: 'mini', id: 'ciSnEdits' }, list.map((e) => h('li', {},
      h('div', { class: 'pills' }, pill(e.outcome_label, e.outcome === 'accepted' ? 'good' : e.repushed_at ? 'neutral' : 'warn')),
      h('span', {}, `${e.attribute_label}: ServiceNow'da ${e.sn_display}`),
      h('div', { class: 'cell-sub' }, [e.outcome === 'reverted' ? `Evren değeri ${e.evren_display}${e.winner ? ` (${e.winner})` : ''}` : null,
        e.edited_by, e.edited_on ? formatDateTime(e.edited_on) : null].filter(Boolean).join(' · '))))),
    h('p', { class: 'muted small' }, 'Alanı hangi tarafın yönettiğini uzlaştırma kuralları belirler. Evren\'in yönettiği alanda ServiceNow\'daki değişiklik Evren değeriyle düzeltilir.'));
  }

  // Talep (Hazırlama rolü, F1-31, ADR-0052): CI'ın niyetini taşıyan self-service talepleri
  function sizeText(z) {
    const parts = [z.cpu_count != null ? `${z.cpu_count} CPU` : null,
      z.ram != null ? `${Math.round(z.ram / 1024)} GB bellek` : null,
      z.disk_space != null ? `${z.disk_space} GB disk` : null].filter(Boolean);
    return parts.length ? `İstenen boyut: ${parts.join(' · ')}` : null;
  }

  function intentSection(intent) {
    if (!intent?.requests?.length) return null;
    const STATE_TONE = { completed: 'good', approved: 'warn', in_progress: 'warn' };
    return section('Talep', h('div', { id: 'ciIntent', tabindex: '-1' },
      intent.pending_install ? h('div', { class: 'notice' }, h('strong', {}, 'Kurulum bekliyor. '),
        'Talep onaylandı, makine henüz keşifte görülmedi. Keşif makineyi görünce bu CI\'a bağlanır; gördüğü değerler istenenin önüne geçer.') : null,
      h('ul', { class: 'mini' }, intent.requests.map((r) => h('li', {},
        h('div', { class: 'pills' }, pill(r.state_label || 'Durum bilinmiyor', STATE_TONE[r.state] || 'neutral'),
          r.reported ? null : pill('Kaynak artık bildirmiyor', 'neutral')),
        h('span', {}, `${r.number} · ${r.type_label || 'Talep'} · ${r.data_source_label}`),
        h('div', { class: 'cell-sub' }, [r.requested_by ? `Talep eden ${r.requested_by}` : null,
          r.requested_on ? formatDateTime(r.requested_on) : null,
          r.completed_on ? `tamamlandı ${formatDateTime(r.completed_on)}` : null,
          r.automation_run ? `otomasyon işi ${r.automation_run}` : null].filter(Boolean).join(' · ')),
        sizeText(r.size || {}) ? h('div', { class: 'cell-sub' }, sizeText(r.size)) : null))),
      h('p', { class: 'muted small' }, 'Talepteki niyet (sahip, maliyet merkezi, ortam, istenen boyut) uzlaştırmadan geçer: elle giriş ve ServiceNow önce gelir, keşfin gördüğü değer istenen boyutun önündedir.')));
  }

  // Eskime (U7.1, ADR-0028): açık öneri veya son karar; Veri sorumlusuna Emekliye ayır / Koru
  function stalenessSection(c, opener) {
    const s = c.staleness;
    if (mode !== 'api' || !s?.case) return null;
    const k = s.case;
    const decide = (action) => openDecisionDialog({ name: c.name, action, onSend: async (note) => {
      try {
        await sendDecision(k.id, action, note);
        await open(c.sys_id, opener);
        document.getElementById('ciStaleness')?.focus();
      } catch (err) {
        toast(`Kaydedilemedi: ${err.message}`);
      }
    } });
    return section('Eskime', h('div', { id: 'ciStaleness', tabindex: '-1' },
      h('div', { class: 'pills' }, pill(k.status === 'open' ? k.stage_label : k.status_label, k.status === 'open' ? STAGE_TONE[k.stage] : 'neutral'),
        k.pending ? pill('Karar uygulanıyor', 'neutral') : null, k.reappeared_at ? pill('Emekliye ayrıldıktan sonra yeniden görüldü', 'warn') : null),
      k.status === 'open' ? h('p', { class: 'small' }, `Gözlemci kaynakların hiçbiri ${k.days_since} gündür görmüyor (son görülme ${formatDateTime(k.last_seen)}). Kural: ${k.rule_label}, ${s.rule ? `${s.rule.stale_after_days} gün eskimiş, ${s.rule.candidate_after_days} gün aday` : ''}.`) : null,
      k.decided_by ? h('p', { class: 'small muted' }, `Karar: ${k.decided_by} · ${k.decision_note || ''}`) : null,
      observationList(k.observations),
      s.can_decide ? h('div', { class: 'link-actions' },
        s.can_retire ? h('button', { class: 'btn secondary small', type: 'button', id: 'ciRetire', onclick: () => decide('retire') }, 'Emekliye ayır…') : null,
        h('button', { class: 'btn ghost small', type: 'button', id: 'ciStaleDismiss', onclick: () => decide('dismiss') }, 'Koru…')) : null));
  }

  function reviewFor(c, opener) {
    if (mode !== 'api' || !c.change_control?.can_review) return null;
    const send = async (a, status, note) => {
      try {
        const res = await reviewAnomaly(a.sys_id, status, note);
        toast(`Karar kaydedildi: ${res.status_label}`);
        await open(c.sys_id, opener);
        const list = document.getElementById('ciAnomalies'); // panel yeniden çizildi: sonucu göster, odağı listeye al
        list?.scrollIntoView({ block: 'center' });
        list?.focus({ preventScroll: true });
      } catch (err) {
        toast(`Karar kaydedilemedi: ${err.message}`);
      }
    };
    return async (a, status, button) => {
      if (status !== 'false_positive') {
        // istek sürerken listedeki bütün karar düğmeleri kilitli (ardışık tıklama çakışmasın)
        button.closest('ul')?.querySelectorAll('button[data-review]').forEach((b) => { b.disabled = true; });
        await send(a, status, null);
        return;
      }
      const note = h('input', { type: 'text', id: 'reviewNote', maxlength: '2000', required: 'required',
        placeholder: 'Ör. değişiklik kaydı başka sistemde; CHG numarası…', 'aria-describedby': 'reviewHelp' });
      const confirm = h('button', { class: 'btn', type: 'button', id: 'reviewConfirm', onclick: async () => {
        if (!note.value.trim()) {
          note.setAttribute('aria-invalid', 'true');
          toast('Gerekçe zorunludur.');
          note.focus();
          return;
        }
        confirm.disabled = true;
        closeOverlay();
        await send(a, status, note.value.trim());
      } }, 'Yanlış alarm olarak işaretle');
      note.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); confirm.click(); } });
      dialog({
        title: 'Yanlış alarm',
        body: [
          h('p', {}, `"${c.name}" için açılan yetkisiz değişiklik kaydı yanlış alarm olarak işaretlenir ve GRC kontrolü CMDB-05'in kanıtından çıkar.`),
          h('label', { class: 'field', for: 'reviewNote' }, 'Gerekçe'), note,
          h('p', { class: 'muted small', id: 'reviewHelp' }, 'Kayıt silinmez; karar adınızla denetim izine yazılır ve istenirse yeniden açılabilir.'),
        ],
        footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), confirm],
        focus: note,
      });
    };
  }

  function linkItem(c, l) {
    let action = null;
    if (mode === 'api' && c.can_split && l.split) {
      if (l.split.allowed) {
        const btn = h('button', { class: 'btn secondary small', type: 'button', dataset: { split: l.id },
          'aria-label': `${l.data_source} kaydını bu CI'dan ayır`, onclick: () => confirmSplit(c, l, btn) }, 'Ayır…');
        action = btn;
      } else if (l.split.pending) {
        action = pill('Ayırma bekliyor', 'warn');
      } else if (l.split.reason) {
        action = h('span', { class: 'muted small' }, l.split.reason);
      }
    }
    return h('li', {},
      h('div', { class: 'pills' }, srcChip(l.data_source, l.role), pill(OUTCOME[l.outcome] || l.outcome, l.outcome === 'new' ? 'info' : 'good')),
      h('div', { class: 'small', title: l.summary }, l.summary),
      h('div', { class: 'cell-sub mono' }, `${l.source_key} · ${formatDateTime(l.observed_at)}`),
      action ? h('div', { class: 'link-actions' }, action) : null);
  }

  function splitItem(s) {
    const other = s.side === 'source' ? s.result_ci : s.ci_sys_id;
    return h('li', {},
      h('div', { class: 'pills' }, pill(s.status_label, SPLIT_TONE[s.status] || 'neutral'), srcChip(s.data_source, roleOf[s.data_source])),
      h('div', { class: 'small' }, `${s.source_key} · ${s.requested_by} · ${formatDateTime(s.requested_at)}`),
      s.note ? h('div', { class: 'small muted' }, s.note) : null,
      other ? h('div', { class: 'small' }, h('a', { href: `#/ci/${other}` }, s.side === 'source' ? 'Kaydın taşındığı CI' : 'Kaydın ayrıldığı CI')) : null);
  }

  function editItem(c, e) {
    const labels = Object.fromEntries(c.editable.map((f) => [f.attribute, f.label]));
    return h('li', {},
      h('div', { class: 'pills' }, pill(e.status_label, SPLIT_TONE[e.status] || 'neutral'), srcChip('Manual', 'Manual')),
      h('div', { class: 'small' }, e.attributes.map((a) => {
        const r = e.result?.[a];
        const label = labels[a] || a;
        if (!r) return label;
        return r.status === 'overridden' ? `${label}: yedek (${r.source} öncelikli)` : `${label}: ${EDIT_RESULT[r.status] || r.status}`;
      }).join(' · ')),
      e.status === 'rejected' && e.note ? h('div', { class: 'small muted' }, e.note) : null,
      h('div', { class: 'cell-sub' }, `${e.requested_by} · ${formatDateTime(e.requested_at)}`));
  }

  /** Müşteri personelinin CI paneli (T1.6, ADR-0102): CI'ın verisi, ilişkileri (paylaşılan altyapı yalnız adı, sınıfı
   * ve durumuyla), bağımlıları ve etkisi. Kaynak kayıtları, kimlik kararları, anomaliler ve bulgular sağlayıcının işletim
   * bilgisidir; API döndürmez, panel göstermez. */
  function openForCustomer(c, opener) {
    selected = c.sys_id;
    rememberCi({ sys_id: c.sys_id, name: c.name, class_label: c.class_label });
    if (location.hash !== `#/ci/${c.sys_id}`) history.replaceState(null, '', `#/ci/${c.sys_id}`);
    const impactBox = h('div', { id: 'ciImpact' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
    openDetail({
      kicker: `Konfigürasyon öğesi · ${c.class_label}`, title: c.name, opener,
      onClose: () => { openSeq += 1; selected = null; history.replaceState(null, '', '#/ci'); table?.refreshSelection(); },
      body: [
        h('div', { class: 'panel-actions' },
          h('a', { class: 'btn ghost small', id: 'ciMap', href: `#/iliski-haritasi/${c.sys_id}` }, 'İlişki haritası')),
        h('div', { class: 'pills' }, pill(c.class_label, 'neutral'),
          c.used_for ? pill(c.used_for_label || c.used_for, c.used_for === 'Production' ? 'good' : 'neutral') : null,
          c.operational_status ? pill(c.operational_status, 'info') : null),
        osLine(c.os_catalog),
        networkLine(c.networks, c.used_for),
        certificateLine(c.certificates),
        lifecycleLine(c.lifecycle),
        section('Öznitelikler', kv(c.attributes.map((a) => [a.label, shown(a)]))),
        relationSection(c, opener),
        dependentSection(c),
        section('Etki', impactBox),
      ],
    });
    table?.refreshSelection();
    ciImpact(c.sys_id).then((doc) => { if (impactBox.isConnected) clear(impactBox).append(...impactView(doc)); })
      .catch(() => clear(impactBox).append(h('p', { class: 'muted small' }, 'Etki analizi yüklenemedi.')));
  }

  // Panel isteği sırası: kullanıcı paneli kapattıktan veya başka CI açıldıktan sonra yanıtlanan eski istek paneli
  // yeniden açmaz (bağlantı tıklaması + hash değişimi gibi ardışık açılışlarda yarış).
  let openSeq = 0;
  async function open(id, opener) {
    const seq = ++openSeq;
    const c = await ciDetail(id);
    if (!c || seq !== openSeq) return;
    if (c.customer) {
      openForCustomer(c, opener);
      return;
    }
    selected = id;
    rememberCi({ sys_id: id, name: c.name, class_label: c.class_label });
    if (location.hash !== `#/ci/${id}`) history.replaceState(null, '', `#/ci/${id}`);
    const cov = [['Keşif', c.coverage.discovery], ['İzleme', c.coverage.monitoring], ['Uç nokta güvenliği', c.coverage.security], ['ITSM (ServiceNow)', c.coverage.itsm]];
    const historyBox = h('div', { id: 'ciHistory' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
    const impactBox = h('div', { id: 'ciImpact' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
    const recentBox = h('div', { id: 'ciRecent' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
    const spofBox = h('div', { id: 'ciSpofBox' });
    openDetail({
      kicker: `Konfigürasyon öğesi · ${c.class_label}`, title: c.name, opener,
      onClose: () => { openSeq += 1; selected = null; history.replaceState(null, '', '#/ci'); table?.refreshSelection(); },
      body: [
        mode === 'api' ? h('div', { class: 'panel-actions' },
          c.can_edit ? h('button', { class: 'btn secondary small', type: 'button', id: 'ciEdit',
            onclick: (ev) => openEditDialog(c, ev.currentTarget, () => open(c.sys_id, opener)) }, 'Düzenle…') : null,
          h('a', { class: 'btn ghost small', id: 'ciMap', href: `#/iliski-haritasi/${c.sys_id}` }, 'İlişki haritası'),
          h('a', { class: 'btn ghost small', id: 'ciScenario', href: `#/senaryo/${c.sys_id}` }, 'Ya şöyle olursa?'),
          frozen.has('degisiklik-plani') ? null
            : h('a', { class: 'btn ghost small', id: 'ciChangePlan', href: `#/degisiklik-plani/${c.sys_id}` }, 'Değişiklik planı')) : null,
        duplicateBanner(c, mergeActions(c, opener)?.undo),
        h('div', { class: 'pills' }, pill(c.class_label, 'neutral'), c.used_for ? pill(c.used_for_label || c.used_for, c.used_for === 'Production' ? 'good' : 'neutral') : null,
          c.operational_status ? pill(c.operational_status, 'info') : null),
        osLine(c.os_catalog),
        networkLine(c.networks, c.used_for),
        certificateLine(c.certificates),
        licenseLine(c.licenses),
        lifecycleLine(c.lifecycle),
        // API modunda kapsam dosyası (P1.5) tazelikle değerlendirir; şerit yalnız bağ olup olmadığına baktığı için
        // ("Var" ama 10 gündür görmüyor) yalnız demo modunda kalır
        mode === 'api' ? coverageFileSection(c.sys_id)
          : h('div', { class: 'stat-strip', 'aria-label': 'Kaynak kapsamı' }, cov.map(([label, ok]) => h('div', { class: `stat ${ok ? 'good' : c.server || label === 'Keşif' ? 'bad' : ''}` },
            h('span', { class: 'stat-value' }, ok ? 'Var' : 'Yok'), h('span', { class: 'stat-label' }, label)))),
        c.suspended?.length ? h('div', { class: 'notice warn', id: 'ciSuspended', role: 'note' }, h('strong', {}, 'Askıdaki kaynak. '),
          c.suspended.map((x) => `${x.data_source} kaydının bağı askıya alındı (${x.reason}); değerleri bu CI'a yazılmıyor.`).join(' '), ' ',
          h('a', { href: '#/kuyruk' }, 'Eşleştirme kuyruğunda karar verin')) : null,
        c.rejected.length ? h('div', { class: 'notice warn' }, h('strong', {}, 'Yetkisiz kaynak denemesi. '),
          c.rejected.map((r) => `${r.attempts.map((x) => x.source).join(', ')} "${r.label}" alanına ${r.attempts.map((x) => x.display).join(', ')} yazmaya çalıştı; bu alan bu kaynağın rolüne kapalı, değer alınmadı.`).join(' ')) : null,
        section('Öznitelikler ve kaynakları', trustLine(c.trust_summary),
          h('p', { class: 'muted small' }, 'Bir satırı açın: değerin güveni ve nedeni, değeri veren kaynak, uygulanan kural ve ezilen değerler. Doğrulanmış: başka kaynak aynı değeri bildiriyor veya sahibi onayladı; Zayıf: eski ya da kuralsız; Çelişkili: yetkili başka kaynak farklı değer bildiriyor.'),
          h('div', { class: 'attrs' }, c.attributes.map((a) => attrRow(a, c, opener)))),
        c.exceptions?.length ? section('Kural istisnaları', ciExceptionList(c.exceptions),
          h('p', { class: 'muted small' }, h('a', { href: '#/kurallar/istisnalar' }, 'Kural merkezi → İstisnalar'), ': onay, ret ve geri alma.')) : null,
        c.security_posture ? postureSection(c.security_posture) : null,
        changeSection(c.change_control, reviewFor(c, opener)),
        mode === 'api' ? section('Ne değişti? (son 72 saat)', recentBox) : null,
        findingSection(c.findings),
        snEditSection(c.sn_edits),
        intentSection(c.intent),
        mode === 'api' ? section('Etki', impactBox) : null,
        mode === 'api' ? spofBox : null,
        stalenessSection(c, opener),
        attestationSection(c, opener),
        relationSection(c, opener),
        dependentSection(c),
        dedupSection(c, mergeActions(c, opener)),
        section('Kaynak kayıtları ve kimlik kararı', h('ul', { class: 'mini', id: 'ciLinks' }, c.links.map((l) => linkItem(c, l))),
          mode === 'api' && c.can_split && c.links.length > 1
            ? h('p', { class: 'muted small' }, 'Yanlış birleştirilmiş bir kaynak kaydını "Ayır" ile bu CI\'dan ayırabilirsiniz.') : null),
        c.edits?.length ? section('Elle düzenlemeler', h('ul', { class: 'mini', id: 'ciEdits' }, c.edits.map((e) => editItem(c, e)))) : null,
        c.splits?.length ? section('Ayırma geçmişi', h('ul', { class: 'mini', id: 'ciSplits' }, c.splits.map(splitItem))) : null,
        mode === 'api' ? asOfSection(c) : null,
        mode === 'api' ? section('Zaman çizelgesi', historyBox) : null,
        section('Kimlik', kv([['sys_id', h('span', { class: 'mono' }, c.sys_id)], ['Sınıf (sys_class_name)', h('span', { class: 'mono' }, c.class)],
          ['Destek grubu', c.support_group], ['Sahip', c.owned_by || h('span', { class: 'pill warn' }, 'Atanmamış')]])),
      ],
    });
    table?.refreshSelection();
    if (mode === 'api') {
      // Etki ve değişim geçmişi arka planda yüklenir: panel hemen kullanılabilir, açılış bunları beklemez
      ciImpact(id).then((doc) => { if (impactBox.isConnected) clear(impactBox).append(...impactView(doc)); })
        .catch(() => clear(impactBox).append(h('p', { class: 'muted small' }, 'Etki analizi yüklenemedi.')));
      ciRecentChanges(id).then((doc) => { if (recentBox.isConnected) clear(recentBox).append(...recentView(doc, id, !frozen.has('degisiklikler'))); })
        .catch(() => clear(recentBox).append(h('p', { class: 'muted small' }, 'Son değişiklikler yüklenemedi.')));
      // Tek hata noktaları (Z1.2, ADR-0066): yalnız hizmet ve iş uygulamalarında görünür
      ciSpof(id).then((doc) => { if (doc.applicable && spofBox.isConnected) spofBox.append(section('Tek hata noktaları', ...spofView(doc))); })
        .catch(() => {});
      loadTimeline(id, historyBox);
    }
  }

  async function applyParam(p) {
    if (p && p.startsWith('kapsam=')) {
      const sc = p.slice(7);
      // Ürün kapsamı (yasam-sonu.<ürün>) listede yoksa geçici seçenek olarak eklenir
      if (sc.startsWith('yasam-sonu.') && !selScope.querySelector(`option[value="${CSS.escape(sc)}"]`)) {
        selScope.append(h('option', { value: sc }, `Yaşam sonu: ${sc.slice(11)}`));
      }
      // Lisans kataloğundaki ürünü kullanan CI'lar (lisans.<ürün>, Z1.6) ve atama durumları (C1.5b): geçici seçenek
      const lic = LICENSE_SCOPE.exec(sc);
      if (lic && !selScope.querySelector(`option[value="${CSS.escape(sc)}"]`)) {
        selScope.append(h('option', { value: sc }, `Lisans: ${lic[1]}${lic[2] ? ` · ${ALLOC_SCOPE_TR[lic[2]]}` : ''}`));
      }
      // İşletim sistemi kataloğundaki satırı kullanan makineler (isletim-sistemi.<kimlik>, C1.4): geçici seçenek
      if (/^isletim-sistemi\.[a-z0-9][a-z0-9-]{1,59}$/.test(sc) && !selScope.querySelector(`option[value="${CSS.escape(sc)}"]`)) {
        selScope.append(h('option', { value: sc }, `İşletim sistemi: ${sc.slice(16)}`));
      }
      // Hizmete göre maliyeti eksik CI'lar (maliyet-eksik.<hizmet>): geçici seçenek
      if (/^maliyet-eksik\.[0-9a-f]{32}$/.test(sc) && !selScope.querySelector(`option[value="${CSS.escape(sc)}"]`)) {
        selScope.append(h('option', { value: sc }, 'Maliyeti eksik: seçilen hizmet'));
      }
      state.scope = sc in SCOPES || sc.startsWith('yasam-sonu.') || /^maliyet-eksik\.[0-9a-f]{32}$/.test(sc)
        || LICENSE_SCOPE.test(sc) || /^isletim-sistemi\.[a-z0-9][a-z0-9-]{1,59}$/.test(sc) ? sc : '';
      selScope.value = state.scope;
      await load();
      closeDetail({ silent: true });
    } else if (p && /^[0-9a-f]{32}$/.test(p)) {
      await open(p);
    } else if (p === 'yeni' && canCreate) {
      openCreateDialog(async (ciId) => { await load(); await open(ciId); });
    } else if (p && /^(sinif|sorgu|kaynak|ara|musteri|gorunum)=/.test(p)) {
      // Karşılama sayfasından süzülmüş liste (C1.3b): #/ci/sinif=…&sorgu=…&kaynak=…&ara=…  ya da gorunum=<sys_id>
      const u = new URLSearchParams(p);
      if (u.get('gorunum') && mode === 'api') {
        await refreshViews(u.get('gorunum'));
        await applyView(currentView);
      } else {
        const cust = u.get('musteri') || '';
        Object.assign(state, { cls: u.get('sinif') || '', query: u.get('sorgu') || '', src: u.get('kaynak') || '', q: u.get('ara') || '', scope: '',
          customer: /^([0-9a-f]{32}|saglayici)$/.test(cust) ? cust : '' });
        ensureCustomerOption(state.customer); selCustomer.value = state.customer;
        if (state.cls && !selCls.querySelector(`option[value="${CSS.escape(state.cls)}"]`)) {
          selCls.append(h('option', { value: state.cls }, facets.classes.find((c) => c.name === state.cls)?.label_tr || state.cls));
        }
        selCls.value = state.cls; selSrc.value = state.src; selScope.value = ''; search.value = state.q;
        clear(askActive);
        await refreshColumns();
        paintFilter();
        await load();
      }
      closeDetail({ silent: true });
    } else {
      closeDetail({ silent: true });
    }
  }

  // Doğal dille sorgu (Z1.9, ADR-0074): soru → plan; plan önce gösterilir, "Listele" süzgeçlere uygular
  const askInput = h('input', { type: 'search', class: 'searchbar', id: 'ciAsk', maxlength: '300', 'aria-describedby': 'ciAskHelp',
    placeholder: 'Sorun: ör. İstanbul\'daki desteği biten Linux sunucular', 'aria-label': 'Doğal dille sor' });
  const askPlan = h('div', { id: 'ciAskPlan', 'aria-live': 'polite' });
  const askActive = h('div', { id: 'ciAskActive' });
  const askGo = h('button', { class: 'btn secondary', type: 'button', id: 'ciAskGo', onclick: () => ask() }, 'Yorumla');
  askInput.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); ask(); } });

  function ensureScopeOption(sc) {
    if (sc && !selScope.querySelector(`option[value="${CSS.escape(sc)}"]`)) selScope.append(h('option', { value: sc }, sc));
  }

  function applyPlan(doc) {
    const l = doc.list || {};
    state.cls = l.class || '';
    state.scope = l.scope || '';
    state.src = l.source || '';
    state.q = l.q || '';
    state.query = l.query || '';
    selCls.value = state.cls;
    ensureScopeOption(state.scope);
    selScope.value = state.scope;
    selSrc.value = state.src;
    search.value = state.q;
    clear(askActive).append(h('div', { class: 'pills ask-active' },
      h('span', { class: 'small' }, 'Soru süzgeci: '), ...doc.parts.map((p) => pill(p.label, 'info')),
      h('button', { class: 'btn ghost small', type: 'button', id: 'ciAskClear', onclick: () => {
        Object.assign(state, { q: '', cls: '', src: '', scope: '', query: '' });
        selCls.value = ''; selScope.value = ''; selSrc.value = ''; search.value = '';
        clear(askActive); clear(askPlan); paintFilter(); load(); askInput.focus();
      } }, 'Süzgeci kaldır')));
    clear(askPlan);
    paintFilter();
    load();
    document.getElementById('ciCount')?.focus?.();
  }

  function planView(doc) {
    const box = h('div', { class: 'ask-plan', id: 'ciAskResult', tabindex: '-1' },
      h('p', { class: 'small' }, doc.engine === 'yapay zekâ' ? `Yapay zekânın planı (model: ${doc.model_id}). ${doc.rationale || ''}` : 'Evren sorunuzu şöyle anladı:'),
      doc.parts.length ? h('div', { class: 'pills', id: 'ciAskParts' }, doc.parts.map((p) => pill(`${p.kind}: ${p.label}`, 'info'))) : null,
      doc.unknown.length ? h('p', { class: 'notice warn small', id: 'ciAskUnknown' }, `Anlaşılmayan: ${doc.unknown.join(', ')}. Bu sözcükler süzgece girmez.`) : null,
      doc.notes.length ? h('ul', { class: 'mini small' }, doc.notes.map((n) => h('li', {}, n))) : null,
      doc.servicenow_query ? h('p', { class: 'small muted' }, 'Eşdeğer ServiceNow sorgusu: ', h('code', {}, doc.servicenow_query),
        doc.scope ? ' (kapsam süzgeci Evren\'e özgüdür)' : '') : null);
    const actions = h('div', { class: 'link-actions' });
    if (!doc.empty) actions.append(h('button', { class: 'btn', type: 'button', id: 'ciAskRun', onclick: () => applyPlan(doc) }, 'Listele'));
    const ai = doc.ai;
    if (doc.engine !== 'yapay zekâ' && ai?.available && (doc.empty || doc.unknown.length)) {
      const btn = h('button', { class: 'btn secondary', type: 'button', id: 'ciAskAi', onclick: async () => {
        btn.disabled = true;
        try {
          const res = await interpretWithAi(askInput.value.trim());
          clear(askPlan).append(planView(res));
          document.getElementById('ciAskResult')?.focus();
        } catch (err) {
          toast(`Yapay zekâ yorumlayamadı: ${err.message}`);
          btn.disabled = false;
        }
      } }, 'Yapay zekâya sor');
      actions.append(btn);
    }
    if (actions.childNodes.length) box.append(actions);
    return box;
  }

  async function ask() {
    const text = askInput.value.trim();
    if (text.length < 2) {
      askInput.setAttribute('aria-invalid', 'true');
      toast('Bir soru yazın.');
      return;
    }
    askInput.removeAttribute('aria-invalid');
    askGo.disabled = true;
    try {
      const doc = await interpretQuestion(text);
      clear(askPlan).append(planView(doc));
      document.getElementById('ciAskResult')?.focus();
    } catch (err) {
      toast(`Soru yorumlanamadı: ${err.message}`);
    } finally {
      askGo.disabled = false;
    }
  }

  let typing = null;
  search.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { state.q = search.value.trim(); load(); }, mode === 'api' ? 250 : 0); });
  const dropAsk = () => { if (state.query && askActive.childNodes.length) { state.query = ''; clear(askActive); paintFilter(); } };
  selCls.addEventListener('change', async () => { dropAsk(); state.cls = selCls.value; await refreshColumns(); load(); });
  selSrc.addEventListener('change', () => { dropAsk(); state.src = selSrc.value; load(); });
  selScope.addEventListener('change', () => { dropAsk(); state.scope = selScope.value; load(); });
  selCustomer.addEventListener('change', () => { state.customer = selCustomer.value; load(); });

  // ------------------------------------------------------------------ liste araçları (C1.3, ADR-0084; yalnız API modunda)
  const filterBtn = h('button', { class: 'btn secondary small', type: 'button', id: 'ciFilter', 'aria-haspopup': 'dialog',
    onclick: () => openConditionBuilder({ fields: colMeta?.fields || [], query: state.query, onApply: (q) => {
      state.query = q; clear(askActive); paintFilter(); load();
    } }) }, 'Süzgeç');
  const columnsBtn = h('button', { class: 'btn secondary small', type: 'button', id: 'ciColumns', 'aria-haspopup': 'dialog',
    onclick: () => openColumnChooser({ fields: colMeta?.fields || [], extra: PSEUDO_COLUMNS, chosen: chosenColumns(),
      defaults: DEFAULT_COLUMNS, max: (colMeta?.max_fields || 20) + 1, onApply: (cols) => { state.columns = cols; load(); } }) }, 'Sütunlar');
  const viewSel = h('select', { class: 'compact', id: 'ciView', 'aria-label': 'Kayıtlı görünüm' });
  const viewSave = h('button', { class: 'btn ghost small', type: 'button', id: 'ciViewSave', 'aria-haspopup': 'dialog' }, 'Görünümü kaydet…');
  const viewDelete = h('button', { class: 'btn ghost small', type: 'button', id: 'ciViewDelete', hidden: true }, 'Kaldır');
  const exportLink = h('a', { class: 'btn ghost small', id: 'ciExport', href: '#', download: '' }, 'Dışa aktar (CSV)');
  const filterLine = h('div', { id: 'ciFilterLine', 'aria-live': 'polite' });

  function definition() {
    return { columns: chosenColumns(), query: state.query || undefined, class_name: state.cls || undefined,
      scope: state.scope || undefined, source: state.src || undefined, customer: state.customer || undefined, q: state.q || undefined, sort: state.sort || undefined };
  }
  function exportHref() {
    const fields = chosenColumns().filter((c) => c !== 'name' && c !== '_sources');
    return ciExportUrl({ ...state, fields });
  }
  exportLink.addEventListener('click', () => { exportLink.href = exportHref(); });
  function paintFilter() {
    const n = conditionCount(state.query);
    filterBtn.textContent = n ? `Süzgeç (${n})` : 'Süzgeç';
    filterBtn.setAttribute('aria-pressed', n ? 'true' : 'false');
    clear(filterLine);
    if (!state.query || askActive.childNodes.length) return;
    filterLine.append(h('div', { class: 'filter-line' }, h('span', { class: 'small' }, 'Süzgeç: ', h('strong', {}, describeQuery(state.query, colMeta?.fields || []))),
      h('button', { class: 'btn ghost small', type: 'button', id: 'ciFilterEdit', onclick: () => filterBtn.click() }, 'Düzenle'),
      h('button', { class: 'btn ghost small', type: 'button', id: 'ciFilterClear', onclick: () => { state.query = ''; paintFilter(); load(); } }, 'Kaldır')));
  }
  async function refreshColumns() {
    if (mode !== 'api') return;
    colMeta = await ciColumns(state.cls).catch(() => colMeta);
    paintFilter();
  }
  function paintViews(selectId = currentView?.sys_id || '') {
    const shared = views.items.filter((v) => v.shared);
    const mine = views.items.filter((v) => !v.shared);
    clear(viewSel).append(h('option', { value: '' }, 'Görünüm: varsayılan'),
      shared.length ? h('optgroup', { label: 'Paylaşılan' }, shared.map((v) => h('option', { value: v.sys_id }, v.name))) : null,
      mine.length ? h('optgroup', { label: 'Benim' }, mine.map((v) => h('option', { value: v.sys_id }, v.name))) : null);
    viewSel.value = selectId;
    currentView = views.items.find((v) => v.sys_id === viewSel.value) || null;
    viewDelete.hidden = !currentView?.can_edit;
  }
  async function refreshViews(selectId) {
    views = await listViews().catch(() => views);
    paintViews(selectId);
  }
  async function applyView(v) {
    const d = v?.definition || {};
    Object.assign(state, { columns: d.columns?.length ? d.columns : null, query: d.query || '', cls: d.class_name || '',
      scope: d.scope || '', src: d.source || '', customer: d.customer || '', q: d.q || '', sort: d.sort || '' });
    selCls.value = state.cls; ensureScopeOption(state.scope); selScope.value = state.scope; selSrc.value = state.src; search.value = state.q;
    ensureCustomerOption(state.customer); selCustomer.value = state.customer;
    clear(askActive); clear(askPlan);
    await refreshColumns();
    paintFilter();
    await load();
  }
  viewSel.addEventListener('change', async () => {
    currentView = views.items.find((v) => v.sys_id === viewSel.value) || null;
    viewDelete.hidden = !currentView?.can_edit;
    await applyView(currentView);
  });
  viewSave.addEventListener('click', () => openSaveView({ current: currentView, canShare: views.can_share, onSave: async ({ name, shared, overwrite }) => {
    const res = overwrite && currentView
      ? await updateListView(currentView.sys_id, { name, definition: definition() })
      : await saveListView({ name, shared, definition: definition() });
    toast(res.message);
    await refreshViews(res.sys_id);
  } }));
  viewDelete.addEventListener('click', () => {
    if (!currentView) return;
    const v = currentView;
    const yes = h('button', { class: 'btn', type: 'button', id: 'ciViewDeleteYes', onclick: async () => {
      try {
        const res = await deleteListView(v.sys_id);
        closeOverlay();
        toast(res.message);
        await refreshViews('');
      } catch (err) { toast(err.message); }
    } }, 'Kaldır');
    dialog({ title: 'Görünümü kaldır', body: [h('p', {}, `"${v.name}" görünümü kaldırılsın mı?${v.shared ? ' Paylaşılan görünüm herkesten kalkar.' : ''} Liste verisi değişmez.`)],
      footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), yes], focus: yes });
  });

  // Müşteri personeli (T1.6, ADR-0102): doğal dil sorgusu, kaynak ve kapsam süzgeçleri kurum içidir
  if (mode === 'api' && !cust) {
    view.append(h('div', { class: 'ask-box' }, h('div', { class: 'filters' }, askInput, askGo),
      h('p', { class: 'muted small', id: 'ciAskHelp' }, 'Doğal dille sorun; Evren sorunuzu süzgeçlere çevirir ve önce size gösterir. Liste yetkinizle süzülür.'),
      askPlan, askActive));
  }
  view.append(h('div', { class: 'toolbar' }, h('div', { class: 'filters' }, search, selCls, cust ? null : selSrc, cust ? null : selScope,
    selCustomer), count));
  if (mode === 'api') {
    view.append(h('div', { class: 'toolbar list-tools', role: 'toolbar', 'aria-label': 'Liste araçları' },
      h('div', { class: 'filters' }, filterBtn, columnsBtn, viewSel, viewSave, viewDelete), exportLink), filterLine);
    await Promise.all([refreshColumns(), refreshViews('')]);
  }
  view.append(listBox);
  if (!(param && /^(kapsam|sinif|sorgu|kaynak|ara|gorunum)=/.test(param))) await load();
  await applyParam(param);
  return { update: applyParam };
}
