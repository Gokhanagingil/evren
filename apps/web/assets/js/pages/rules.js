// Kural merkezi (K1.1, ADR-0047): akıl katmanının bütün kuralları tek yerde, sade dille ve son 7 günde ne yaptıklarıyla.
// Kaynak: metadata/*.yaml (görünüm evren_core.rule_center) ve /api/v1/rules/impact (yalnızca sayılar).
import { h, append, clear, pill, tabs, formatNumber, formatDateTime } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { icon } from '../lib/icons.js';
import { backend, changeSets, rulesView, rulesImpact, sourcesView, srcChip } from '../lib/data.js';
import { editIdentification, editReconciliation, editRefresh, editStaleness } from './rule-edit.js';
import { exceptionsPanel } from './rule-exceptions.js';
import { admissionPanel } from './admission.js';

const DAYS = 7;
const TABS = ['ozet', 'tanimlama', 'uzlastirma', 'tazeleme', 'alma', 'istisnalar'];
const FAMILY_ICON = { identification: 'key', reconciliation: 'layers', refresh: 'clock', staleness: 'calendar',
  relations: 'graph', quality: 'heart', change_control: 'shield', exceptions: 'flag' };
const ENFORCEMENT_TR = { warn: 'uyarır', enforce: 'engeller' };

const n = (v) => formatNumber(v || 0);

export async function renderRules(view, param) {
  const [rules, sv, impact, be] = await Promise.all([rulesView(), sourcesView(), rulesImpact(DAYS).catch(() => null), backend()]);
  // Önceki sürüme dönüş (K1.4): son kural setleri ve geri alma yolu (yalnız API modunda; setler veritabanındadır)
  const sets = be.mode === 'api' ? await changeSets().catch(() => null) : null;
  // Kural değişikliği (K1.2): Şema tasarımcısı taslak hazırlar; onay ve yayın Veri modeli → Değişiklik setleri'nde
  const canDraft = !!be.me?.can?.schema_draft;
  const governance = rules.governance_attributes || [];
  const editBtn = (id, label, onclick) => (canDraft
    ? h('button', { class: 'btn secondary small', type: 'button', id, onclick: (ev) => onclick(ev.currentTarget) }, label) : null);
  const roleLabel = Object.fromEntries(sv.roles.map((r) => [r.name, r.label_tr]));
  const roleOrder = sv.roles.filter((r) => rules.reconciliation.some((g) => r.name in g.priorities)).map((r) => r.name);
  let tab = TABS.includes(param) ? param : 'ozet';
  const box = h('div');

  setHeader({
    title: 'Kural merkezi',
    sub: `Akıl katmanının kuralları ve son ${DAYS} günde ne yaptıkları.`,
    crumbs: [['Kural merkezi']],
  });

  const go = (t) => { tab = t; history.replaceState(null, '', `#/kurallar/${t}`); render(); document.getElementById(`tab-${t}`)?.focus(); };

  // ---------- Özet: her aile için bir kart ----------
  function impactLine(id) {
    if (!impact) return 'Etki sayıları gerçek kurulumda (API modunda) görünür.';
    const i = impact;
    const rec = i.reconciliation.totals;
    switch (id) {
      case 'identification': {
        const t = i.identification.totals;
        return `${n(t.matched)} kayıt kuralla eşleşti · ${n(t.new)} yeni CI açıldı · ${n(t.queued)} kayıt kuyruğa gitti`;
      }
      case 'reconciliation':
        return `${n(rec.values - rec.no_rule)} değer kurallarla belirlendi · ${n(rec.conflicts)} değerde kaynaklar ayrıştı · ${n(rec.blocked)} yetkisiz yazma engellendi`;
      case 'refresh': return `${n(rec.refresh)} değerde öncelikli kaynağın verisi eski olduğu için sıradaki kabul edildi`;
      case 'staleness': {
        const t = i.staleness.totals;
        return `${n(t.opened)} yeni eskime vakası · ${n(t.retired)} emekliye ayrıldı · ${n(t.dismissed)} korundu · ${n(t.open_now)} karar bekliyor`;
      }
      case 'relations':
        return `${n(i.relations.rules)} kural, kural dışı ilişkide ${ENFORCEMENT_TR[i.relations.enforcement] || i.relations.enforcement} · `
          + `${n(i.relations.requests)} elle ilişki isteği, ${n(i.relations.rejected)} reddedildi`;
      case 'quality':
        return `${n(i.quality.active)} etkin kural · ${n(i.quality.opened)} yeni bulgu · ${n(i.quality.resolved)} bulgu giderildi · ${n(i.quality.open_now)} açık`;
      case 'exceptions': {
        const e = i.exceptions;
        return `${n(e.active)} etkin istisna · ${n(e.pending)} onay bekliyor · son ${DAYS} günde ${n(e.ended)} istisna kalktı (süresi doldu veya geri alındı)`;
      }
      case 'change_control': {
        const c = i.change_control;
        return `${n(c.watched_attributes)} alan izleniyor · ${n(c.observed)} değişiklik gözlendi · ${n(c.unauthorized)} yetkisiz · ${n(c.pending)} değerlendirme bekliyor`;
      }
      default: return '';
    }
  }

  function familyCard(f) {
    const id = `family-${f.id}`;
    const action = f.tab
      ? h('button', { class: 'btn small secondary', type: 'button', id: `${id}-go`, onclick: () => go(f.tab) }, 'Kuralları gör')
      : h('a', { class: 'btn small secondary', href: f.href, id: `${id}-go` }, 'Aç');
    return h('article', { class: 'task-card family-card', id, 'aria-labelledby': `${id}-h` },
      h('div', { class: 'task-icon', 'aria-hidden': 'true' }, icon(FAMILY_ICON[f.id] || 'sliders')),
      h('div', { class: 'task-body' },
        h('h3', { id: `${id}-h` }, f.title, f.editable ? pill('Panelden düzenlenir', 'good') : null),
        h('p', { class: 'small' }, f.sentence),
        h('p', { class: 'family-impact', id: `${id}-impact` }, impactLine(f.id)),
        h('div', { class: 'task-actions' }, action, h('span', { class: 'muted small' }, `Tanım: ${f.source}`))));
  }

  function gaps() {
    const nr = impact?.reconciliation.no_rule;
    if (!nr?.values) return null;
    const top = nr.attributes.slice(0, 4);
    return h('div', { class: 'notice warn', role: 'note', id: 'rulesGaps' },
      h('strong', {}, `${n(nr.values)} değer hiçbir uzlaştırma kuralına bağlı değil. `),
      'Bu alanlarda en güncel gözlem kazanır; kaynaklar ayrışırsa sonuç gözlem zamanına bağlıdır. En çok:',
      h('ul', { class: 'gap-list' }, top.map((x, i) => h('li', {}, `${x.class_label} · ${x.label} (${n(x.values)}) `,
        editBtn(`gapAdd-${i}`, 'Kural ekle…', (opener) => editReconciliation({ cls: x.class, classLabel: x.class_label,
          attributes: [{ name: x.attribute, label: x.label }], roles: sv.roles, governance, opener }))))),
      canDraft ? null : 'Kural eklemek için Şema tasarımcısı rolü gerekir.');
  }

  function recentRuleSets() {
    if (!sets) return null;
    const items = sets.items.filter((r) => r.rule_set || r.reverts).slice(0, 5);
    // Dağıtım sonrası yeniden uzlaştırma (K1.5): sürüyorsa ilerleme; set dışı (doğrudan YAML) değişiklikler de burada
    const running = (impact?.rollouts || []).filter((x) => x.status === 'running');
    return h('section', { class: 'panel', 'aria-labelledby': 'recentRulesH', id: 'recentRuleSets' },
      h('h2', { id: 'recentRulesH' }, 'Son kural değişiklikleri'),
      running.length ? h('p', { class: 'notice info', role: 'status', id: 'rolloutRunning' },
        h('strong', {}, 'Dağıtılan kural uygulanıyor: '),
        running.map((x) => (x.rekey ? `${n(x.done)}/${n(x.total)} bağımlı CI'ın yerel anahtarı yeni girdilerle yazıldı`
          : `${n(x.done)}/${n(x.total)} CI yeniden uzlaştırıldı`)).join(' · '),
        '. Golden record ve kimlik anahtarları yeni kurala göre güncelleniyor.') : null,
      (impact?.rollouts || []).filter((x) => x.rekey && x.conflicts).slice(0, 1).map((x) => h('p', {
        class: 'notice warn', role: 'status', id: 'rekeyConflicts' },
      h('strong', {}, 'Bağımlı kimlik çakışması: '),
      `${n(x.conflicts)} bağımlı CI yeni girdilerle aynı üst CI içindeki başka bir CI'la aynı anahtarı alıyor; yeni kural `
        + 'bunları ayırt edemiyor. Girdiye ayırt edici bir alan ekleyin ya da mükerrer CI\'ları CI panelindeki Mükerrer giderme ile birleştirin.'))[0] || null,
      items.length
        ? h('ul', { class: 'mini' }, items.map((r) => h('li', {},
          h('a', { href: `#/sema/${r.id}` }, r.name), ' ',
          h('span', { class: 'pills' }, pill(r.state_label, r.state === 'published' ? 'good' : 'neutral'),
            r.reverts ? pill('Geri alma', 'purple') : null, r.reverted_by ? pill('Geri alındı', 'neutral') : null),
          h('span', { class: 'cell-sub' }, r.deploy ? r.deploy.label
            : r.published_on ? `Yayın: ${formatDateTime(r.published_on)}` : `Hazırlayan: ${r.created_by}`))))
        : h('p', { class: 'muted small' }, 'Panelden yayımlanmış kural değişikliği yok.'),
      h('p', { class: 'small muted' }, 'Yanlış giden bir değişikliği setin sayfasındaki "Geri alma taslağı…" ile önceki sürüme döndürün; geri alma da etki provası ve dört gözden geçer.'));
  }

  function overview() {
    const scope = impact
      ? `Sayılar son ${DAYS} günün (uzlaştırma ve tazeleme: bugünkü kayıtlar) · ${formatDateTime(impact.generated_at)}`
      : 'Demo modu: kurallar gerçek metadata; etki sayıları yok.';
    return [
      h('p', { class: 'muted small', id: 'rulesScope' }, scope),
      gaps(),
      h('div', { class: 'task-grid', id: 'ruleFamilies' }, rules.families.map(familyCard)),
      recentRuleSets(),
    ];
  }

  // ---------- Tanımlama ----------
  function identification() {
    const by = impact?.identification.by_rule || {};
    return rules.identification.map((r, ri) => {
      const imp = by[r.applies_to];
      const summary = imp ? `Son ${DAYS} günde: ${n(imp.matched)} eşleşme · ${n(imp.new)} yeni CI · ${n(imp.queued)} kayıt kuyruğa` : null;
      return h('section', { class: 'panel' },
        h('div', { class: 'panel-title' }, h('h2', {}, `${r.class_label} · ${r.applies_to}`),
          h('div', { class: 'pills' }, pill(r.independent ? 'Bağımsız' : 'Bağımlı (üst CI bağlamında)', r.independent ? 'neutral' : 'purple'),
            editBtn(`idEdit-${ri}`, 'Değiştir…', (opener) => editIdentification({ rule: r, roles: sv.roles, opener })))),
        h('p', { class: 'intro' }, r.description),
        r.context ? h('p', { class: 'muted small id-context' }, `${r.context.text}. ${r.context.scope_text}`) : null,
        summary ? h('p', { class: 'family-impact' }, summary) : null,
        h('div', { class: 'tablewrap' }, h('table', { 'aria-label': `${r.class_label} tanımlama kuralı` },
          h('thead', {}, h('tr', {}, h('th', { class: 'num' }, 'Öncelik'), h('th', {}, 'Kural'), h('th', {}, 'Köken'),
            h('th', { class: 'num' }, `Son ${DAYS} gün`))),
          h('tbody', {}, r.entries.map((e) => h('tr', {},
            h('td', { class: 'num' }, String(e.priority)),
            h('td', {}, h('span', { class: 'cell-primary' }, e.sentence), h('span', { class: 'cell-sub' }, e.attributes.join(' + '))),
            h('td', {}, e.evren_extension ? pill('Evren uzantısı', 'info') : pill('ServiceNow IRE', 'good')),
            h('td', { class: 'num' }, imp ? n(imp.entries[e.label]) : '—')))))));
    });
  }

  // ---------- Uzlaştırma ----------
  function roleBar(byRole, total) {
    const bar = h('div', { class: 'bar rolebar', role: 'img',
      'aria-label': Object.entries(byRole).map(([r, c]) => `${roleLabel[r] || r} ${c}`).join(', ') });
    Object.entries(byRole).forEach(([r, c]) => {
      const seg = h('i', { class: `r-${r}`, title: `${roleLabel[r] || r}: ${c}` });
      seg.style.width = `${(100 * c) / (total || 1)}%`; // CSSOM: CSP ile uyumlu
      bar.append(seg);
    });
    return bar;
  }

  function reconciliation() {
    const head = h('tr', {}, h('th', { scope: 'col' }, 'Sınıf ve öznitelikler'),
      roleOrder.map((r) => h('th', { scope: 'col', class: 'role' }, roleLabel[r],
        h('small', {}, sv.sources.filter((x) => x.role === r).map((x) => x.name).join(', ') || '—'))));
    const body = rules.reconciliation.map((g) => {
      const best = Math.min(...Object.values(g.priorities));
      return h('tr', {},
        h('td', {}, h('span', { class: 'cell-primary' }, g.description), h('span', { class: 'cell-sub' }, `${g.class_label} · ${g.applies_to}`),
          h('span', { class: 'attrs-list' }, g.attributes.map((a) => a.label).join(', '))),
        roleOrder.map((r) => {
          const p = g.priorities[r];
          return h('td', { class: `p${p === undefined ? ' none' : p === best ? ' top' : ''}`,
            title: p === undefined ? `${roleLabel[r]} bu alanlara yazamaz` : `${roleLabel[r]}: öncelik ${p}` }, p === undefined ? '·' : String(p));
        }));
    });
    const groups = impact?.reconciliation.groups;
    const origin = groups ? h('section', { class: 'panel', 'aria-labelledby': 'originH' },
      h('h2', { id: 'originH' }, 'Bu değer nereden geldi?'),
      h('p', { class: 'intro' }, 'Bugünkü kayıtlarda her kuralın belirlediği değerler ve kazanan kaynak rolü. Ayrışma: kaynaklar farklı değer verdi, kural karar verdi. Engellenen: yetkisi olmayan bir kaynak yazmaya çalıştı.'),
      h('div', { class: 'tablewrap' }, h('table', { id: 'originTable', 'aria-label': 'Kural başına değerlerin kaynağı' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Kural'), h('th', { class: 'num' }, 'Değer'), h('th', {}, 'Kazanan rol'),
          h('th', { class: 'num' }, 'Ayrışma'), h('th', { class: 'num' }, 'Engellenen'),
          canDraft ? h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')) : null)),
        h('tbody', {}, rules.reconciliation.map((g, i) => {
          const x = groups[i];
          return h('tr', {},
            h('td', {}, h('span', { class: 'cell-primary' }, g.description), h('span', { class: 'cell-sub' }, g.sentence)),
            h('td', { class: 'num' }, n(x.values)),
            h('td', {}, x.values ? [roleBar(x.by_role, x.values),
              h('span', { class: 'cell-sub' }, Object.entries(x.by_role).map(([r, c]) => `${roleLabel[r] || r} ${n(c)}`).join(' · '))] : '—'),
            h('td', { class: 'num' }, n(x.conflicts)), h('td', { class: 'num' }, n(x.blocked)),
            canDraft ? h('td', {}, editBtn(`recEdit-${i}`, 'Değiştir…', (opener) => editReconciliation({ group: g, cls: g.applies_to,
              classLabel: g.class_label, roles: sv.roles, governance, opener }))) : null);
        }))))) : null;
    return [
      h('p', { class: 'notice' }, 'Sütun başlığının altında o rolü bugün dolduran ürün görünür. Ürün değişirse sütun aynı kalır; yalnızca alttaki ad değişir. ',
        'Nokta (·): rol bu alanlara hiç yazamaz; örneğin keşif ve izleme araçları sahiplik ve destek grubunu ezemez.'),
      h('div', { class: 'tablewrap' }, h('table', { class: 'rulegrid', id: 'ruleGrid', 'aria-label': 'Uzlaştırma kuralları: sınıf ve rol öncelikleri' },
        h('thead', {}, head), h('tbody', {}, body))),
      origin,
      gaps(),
    ];
  }

  // ---------- Tazeleme ve eskime ----------
  function refresh() {
    const ref = impact?.reconciliation.refresh;
    const st = impact?.staleness.by_rule || {};
    return [
      h('section', { class: 'panel' }, h('h2', {}, 'Veri tazeleme'),
        h('p', { class: 'intro' }, 'Yüksek öncelikli rolün verisi bu süreden eskiyse sıradaki yetkili kaynağın daha taze verisi kabul edilir.'),
        h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Veri tazeleme kuralları', id: 'refreshTable' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Sınıf'), h('th', {}, 'Rol'), h('th', {}, 'Kural'), h('th', { class: 'num' }, 'Bugün devrede'),
            canDraft ? h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')) : null)),
          h('tbody', {}, rules.refresh.map((r, i) => h('tr', {}, h('td', {}, r.class_label), h('td', {}, srcChip(roleLabel[r.role], r.role)),
            h('td', {}, r.sentence), h('td', { class: 'num' }, ref ? n(ref[i].applied) : '—'),
            canDraft ? h('td', {}, editBtn(`refEdit-${i}`, 'Değiştir…', (opener) => editRefresh({ rule: r, roles: sv.roles, opener }))) : null)))))),
      h('section', { class: 'panel' }, h('h2', {}, 'Eskime'),
        h('p', { class: 'intro' }, 'Hiçbir yetkili kaynak CI\'ı bu sürede görmezse durum önerisi üretilir; kararı Veri sorumlusu verir. Devre kesici sağlıklı değilse eskime işletilmez; CI silinmez.'),
        h('div', { class: 'tablewrap' }, h('table', { 'aria-label': 'Eskime kuralları', id: 'stalenessTable' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Sınıf'), h('th', {}, 'Kural'),
            h('th', { class: 'num' }, `Yeni vaka (${DAYS} gün)`), h('th', { class: 'num' }, 'Karar bekleyen'), h('th', { class: 'num' }, 'Emekliye ayrılan'),
            canDraft ? h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')) : null)),
          h('tbody', {}, rules.staleness.map((r, i) => {
            const x = st[r.applies_to];
            return h('tr', {}, h('td', {}, r.class_label), h('td', {}, r.sentence),
              h('td', { class: 'num' }, x ? n(x.opened) : '—'), h('td', { class: 'num' }, x ? n(x.open_now) : '—'),
              h('td', { class: 'num' }, x ? n(x.retired) : '—'),
              canDraft ? h('td', {}, editBtn(`staleEdit-${i}`, 'Değiştir…', (opener) => editStaleness({ rule: r, roles: sv.roles, opener }))) : null);
          }))))),
    ];
  }

  // Kurallar bugün metadata'dadır; kullanıcı neyi nerede değiştireceğini ilk bakışta görsün (proje sahibinin tespiti, 28.11.2026).
  const readOnly = h('div', { class: 'notice info', role: 'note', id: 'rulesReadOnly' },
    h('strong', {}, canDraft ? 'Kurallar değişiklik setiyle değişir. ' : 'Bu kurallar sizin için salt okunur. '),
    canDraft
      ? '"Değiştir…" önce etkiyi gösterir (bugünkü kayıtlarda kuru çalıştırma), sonra taslak oluşturur; hazırlayan dışında biri onaylar ve yayınlar. '
      : 'Değişikliği Şema tasarımcısı hazırlar, başka biri onaylar ve yayınlar; yayın dosyası dağıtımda uygulanır. ',
    'Kalite ve kapsam kuralları bugün de panelden tanımlanır: ',
    h('a', { href: '#/saglik/kurallar', id: 'rulesQualityLink' }, 'CMDB Sağlığı → Kurallar'), '.');

  function render() {
    append(clear(box), [
      readOnly,
      tabs([{ id: 'ozet', label: 'Özet' },
        { id: 'tanimlama', label: 'Tanımlama (IRE)', count: rules.identification.length },
        { id: 'uzlastirma', label: 'Uzlaştırma', count: rules.reconciliation.length },
        { id: 'tazeleme', label: 'Tazeleme ve eskime' },
        { id: 'alma', label: 'CMDB\'ye alma' },
        { id: 'istisnalar', label: 'İstisnalar', count: impact ? impact.exceptions.pending + impact.exceptions.active : undefined }],
      tab, (t) => { tab = t; history.replaceState(null, '', `#/kurallar/${t}`); render(); }, 'Kural ailesi'),
      tab === 'ozet' ? overview() : tab === 'tanimlama' ? identification() : tab === 'uzlastirma' ? reconciliation()
        : tab === 'istisnalar' ? exceptionsPanel({ onRules: () => go('uzlastirma') })
          : tab === 'alma' ? admissionPanel() : refresh(),
    ]);
  }
  view.append(box);
  render();
  // #/kurallar özetle açılır; aynı sayfada başka sekmedeyken de (gezinme çubuğundan dönüş)
  return { update: (p) => { const t = TABS.includes(p) ? p : 'ozet'; if (t !== tab) { tab = t; render(); } } };
}
