// İlişki modeli değişikliği (F1-22, ADR-0049): Veri modeli → İlişki kuralları'ndan izinli ilişki kuralı ekleme/kaldırma,
// ilişki tipi ekleme ve tipin etki yönünü (ADR-0030) veya Türkçe adını değiştirme. Akış kural değişikliğiyle aynı:
// "Etkiyi gör" (doğrulama + bugünkü ilişkilerde sayım, yazmaz) → "Taslak oluştur" (değişiklik seti) → onay → yayın;
// hazırlayan onaylayamaz (kural 6). Tip adı ServiceNow anahtarıdır; değişmez.
import { h } from '../lib/dom.js';
import { validateChangeSet } from '../lib/data.js';
import { openFlow } from './rule-edit.js';

// Uygulama kipi (C2.4): çekirdekteki ENFORCEMENT_TR / ENFORCEMENT_HELP ile aynı anlam
export const ENF_TR = { off: 'Kapalı', warn: 'Uyar', enforce: 'Zorla' };
export const ENF_TEXT = {
  off: 'Kurallar denetlenmez: kaynak ve elle ilişki olduğu gibi yazılır, "izinli olmayan ilişki" bulgusu açılmaz.',
  warn: 'Kaynaktan gelen izinsiz ilişki yazılır ve kalite bulgusu olur; elle izinsiz ilişki girilemez.',
  enforce: 'Kaynaktan gelen izinsiz ilişki yazılmaz; var olan izinsiz kaynak ilişkisi bildirilmediği için ilişki yaşam '
    + 'döngüsüyle (tam ve sağlıklı çalışmada) kalkar. Elle izinsiz ilişki girilemez.',
};
export const IMPACT_TR = { parent: 'Ebeveyn çocuğa bağımlı', child: 'Çocuk ebeveyne bağımlı', none: 'Bağımlılık yok' };
const IMPACT_HELP = {
  parent: 'Çocuk düşerse ebeveyn etkilenir (ör. uygulama "Runs on" sunucu: sunucu düşerse uygulama etkilenir).',
  child: 'Ebeveyn düşerse çocuk etkilenir (ör. örnek "Contains" veritabanı).',
  none: 'Etki taşımaz (fiziksel bağlantı, sahiplik).',
};

function impactBox(res) {
  if (!res.ok) {
    return h('div', { class: 'notice bad', role: 'alert', id: 'rulePreviewErrors' },
      h('strong', {}, 'Bu değişiklik kurallara uymuyor. '), h('ul', {}, res.errors.map((e) => h('li', {}, e))));
  }
  const items = res.impact || [];
  const high = items.some((i) => i.high);
  return h('div', { class: high ? 'notice warn' : 'notice', id: 'rulePreviewResult', role: 'status' },
    h('ul', { class: 'mini', id: 'rulePreviewNotes' }, items.flatMap((i) => i.notes || []).map((n) => h('li', {}, n))),
    high ? h('p', { class: 'small' }, h('strong', {}, 'Yüksek etki: '), 'onaylayan kişi gerekçe yazmadan onaylayamaz.') : null);
}

function field(label, input, hint) {
  return h('label', { class: 'field' }, h('span', {}, label), input, hint ? h('span', { class: 'cell-sub' }, hint) : null);
}

function classSelect(id, classes, label) {
  return h('select', { id, 'aria-label': label },
    h('option', { value: '' }, 'Seçin…'),
    classes.map((c) => h('option', { value: c.name }, `${c.label_tr} (${c.name})`)));
}

function typeSelect(id, types) {
  return h('select', { id, 'aria-label': 'İlişki tipi' },
    h('option', { value: '' }, 'Seçin…'),
    types.map((t) => h('option', { value: t.name }, `${t.label_tr || t.name} — ${t.name}`)));
}

function impactSelect(id, value) {
  return h('select', { id, 'aria-label': 'Etki yönü' },
    Object.entries(IMPACT_TR).map(([v, label]) => h('option', { value: v, selected: v === value }, label)));
}

const flow = (spec, opener) => openFlow({ preview: validateChangeSet, render: impactBox,
  done: 'İlişki değişikliği taslak olarak kaydedildi.', ...spec }, {}, opener);

/** İzinli ilişki kuralı ekle: ebeveyn sınıf --tip--> çocuk sınıf (kural alt sınıflara kalıtılır). */
export function addRelationRule({ classes, types, opener }) {
  const sorted = [...classes].sort((a, b) => a.label_tr.localeCompare(b.label_tr, 'tr'));
  const parent = classSelect('relParent', sorted, 'Ebeveyn sınıf');
  const type = typeSelect('relType', types);
  const child = classSelect('relChild', sorted, 'Çocuk sınıf');
  const desc = h('input', { type: 'text', id: 'relDesc', maxlength: '200', 'aria-label': 'Açıklama',
    placeholder: 'Ör. Uygulama veritabanını kullanır' });
  flow({
    title: 'İzinli ilişki kuralı ekle',
    intro: 'Hangi sınıfın hangi ilişkiyle hangi sınıfa bağlanabileceğini tanımlar. Yön, ilişki adının ilk yarısından okunur: '
      + '"uygulama Runs on sunucu". Kural alt sınıflara da uygulanır.',
    fields: [field('Ebeveyn sınıf', parent), field('İlişki tipi', type), field('Çocuk sınıf', child),
      field('Açıklama', desc, 'İsteğe bağlı; ekranda ve değişiklik dosyasında görünür.')],
    focus: parent,
    read: () => {
      if (!parent.value || !type.value || !child.value) return { error: 'Ebeveyn sınıf, ilişki tipi ve çocuk sınıfı seçin.' };
      const payload = { parent: parent.value, type: type.value, child: child.value };
      if (desc.value.trim()) payload.description = desc.value.trim();
      return { change: { op: 'add_relation_rule', table: 'cmdb_rel_rule', payload },
        name: `İzinli ilişki: ${parent.value} → ${type.value.split('::')[0]} → ${child.value}`.slice(0, 120) };
    },
  }, opener);
}

/** İzinli ilişki kuralını kaldır. Var olan ilişkiler silinmez; izinsiz sayılırlar. */
export function removeRelationRule({ rule, opener }) {
  const reason = h('input', { type: 'text', id: 'relReason', maxlength: '300', 'aria-label': 'Gerekçe',
    placeholder: 'Ör. Bu yön ServiceNow önerisiyle çelişiyor' });
  flow({
    title: 'İzinli ilişki kuralını kaldır',
    intro: `${rule.parent} --${rule.type}--> ${rule.child}. Kural kalkınca bu ilişkiler izinsiz sayılır; var olan ilişkiler `
      + 'silinmez. Etki provası kaç ilişkinin etkileneceğini gösterir.',
    fields: [field('Gerekçe', reason, 'Değişiklik setinin açıklamasına yazılır; onaylayan okur.')],
    focus: reason,
    read: () => {
      if (reason.value.trim().length < 5) return { error: 'Gerekçe yazın (en az 5 karakter).' };
      return { change: { op: 'remove_relation_rule', table: 'cmdb_rel_rule',
        payload: { parent: rule.parent, type: rule.type, child: rule.child } },
      name: `İzinli ilişki kaldırılır: ${rule.parent} → ${rule.type.split('::')[0]} → ${rule.child}`.slice(0, 120),
      description: reason.value.trim() };
    },
  }, opener);
}

/** İlişki tipinin etki yönünü veya Türkçe adını değiştir (tip adı ServiceNow anahtarıdır, değişmez). */
export function editRelationType({ type, opener }) {
  const impact = impactSelect('relImpact', type.impact || 'none');
  const label = h('input', { type: 'text', id: 'relLabel', maxlength: '83', value: type.label_tr || '',
    'aria-label': 'Türkçe ad' });
  const help = h('p', { class: 'muted small', id: 'relImpactHelp' }, IMPACT_HELP[impact.value]);
  impact.addEventListener('change', () => { help.textContent = IMPACT_HELP[impact.value]; });
  flow({
    title: `İlişki tipini değiştir: ${type.name}`,
    intro: 'Etki yönü, etki analizinin ve görev önceliğinin (taşıdığı hizmet) bu ilişkide hangi yöne yürüyeceğini belirler. '
      + 'Tip adı ServiceNow anahtarıdır, değişmez.',
    fields: [field('Etki yönü', impact), help, field('Türkçe ad', label, '"ebeveyn::çocuk" biçiminde')],
    focus: impact,
    read: () => {
      const payload = {};
      if (impact.value !== (type.impact || 'none')) payload.impact = impact.value;
      if (label.value.trim() && label.value.trim() !== (type.label_tr || '')) payload.label_tr = label.value.trim();
      if (!Object.keys(payload).length) return { error: 'Değişiklik yok: etki yönünü veya Türkçe adı değiştirin.' };
      return { change: { op: 'modify_relationship_type', table: 'cmdb_rel_type', element: type.name, payload },
        name: `İlişki tipi değişir: ${type.name}`.slice(0, 120) };
    },
  }, opener);
}

/** Yeni ilişki tipi (ServiceNow'daki cmdb_rel_type adıyla birebir). */
export function addRelationType({ opener }) {
  const name = h('input', { type: 'text', id: 'relTypeName', maxlength: '83', 'aria-label': 'Tip adı',
    placeholder: 'Ör. Backs up::Backed up by' });
  const label = h('input', { type: 'text', id: 'relTypeLabel', maxlength: '83', 'aria-label': 'Türkçe ad',
    placeholder: 'Ör. Yedekler::Yedeklenir' });
  const impact = impactSelect('relTypeImpact', 'parent');
  flow({
    title: 'İlişki tipi ekle',
    intro: 'Tip adı ServiceNow\'daki ilişki tipi adıyla birebir aynı olmalı ("ebeveyn tanımlayıcı::çocuk tanımlayıcı"). '
      + 'Tip eklendikten sonra izinli ilişki kuralı da eklenmelidir.',
    fields: [field('Tip adı', name, 'ServiceNow cmdb_rel_type adı'), field('Türkçe ad', label, '"ebeveyn::çocuk" biçiminde'),
      field('Etki yönü', impact)],
    focus: name,
    read: () => {
      if (!name.value.includes('::') || !label.value.includes('::')) {
        return { error: 'Tip adı ve Türkçe ad "ebeveyn::çocuk" biçiminde olmalı.' };
      }
      return { change: { op: 'add_relationship_type', table: 'cmdb_rel_type', element: name.value.trim(),
        payload: { label_tr: label.value.trim(), impact: impact.value } },
      name: `İlişki tipi eklenir: ${name.value.trim()}`.slice(0, 120) };
    },
  }, opener);
}

/** İlişki kurallarının uygulama kipi (C2.4): kapalı, uyar, zorla. Etki provası bugünkü izinsiz ilişkileri sayar. */
export function setRelationEnforcement({ current, opener }) {
  const mode = h('select', { id: 'relEnfMode', 'aria-label': 'Uygulama kipi' },
    Object.entries(ENF_TR).map(([v, label]) => h('option', { value: v, selected: v === current }, label)));
  const help = h('p', { class: 'muted small', id: 'relEnfHelp' }, ENF_TEXT[mode.value]);
  mode.addEventListener('change', () => { help.textContent = ENF_TEXT[mode.value]; });
  const reason = h('input', { type: 'text', id: 'relEnfReason', maxlength: '300', 'aria-label': 'Gerekçe',
    placeholder: 'Ör. Eksik kurallar tamamlandı; izinsiz ilişki artık yazılmasın' });
  flow({
    title: 'İlişki kurallarının uygulama kipi',
    intro: `Bugün: ${ENF_TR[current]}. Kip, kaynaktan ve elle gelen ilişkilere izinli ilişki kurallarının nasıl `
      + 'uygulanacağını belirler. Etki provası bugünkü izinsiz ilişkileri sayar.',
    fields: [field('Kip', mode), help, field('Gerekçe', reason, 'Değişiklik setinin açıklamasına yazılır; onaylayan okur.')],
    focus: mode,
    read: () => {
      if (mode.value === current) return { error: 'Kip değişmedi: başka bir kip seçin.' };
      if (reason.value.trim().length < 5) return { error: 'Gerekçe yazın (en az 5 karakter).' };
      return { change: { op: 'set_relation_enforcement', table: 'cmdb_rel_rule', payload: { enforcement: mode.value } },
        name: `İlişki kuralları: uygulama kipi ${ENF_TR[mode.value]}`, description: reason.value.trim() };
    },
  }, opener);
}
