// CMDB'ye alma (V1, F1-50, ADR-0103): kaynak kaydının CI olup olmayacağına karar veren kurallar ve bugün alınmayan ya da
// bekletilen kayıtlar. Kural yalnız yeni CI açılmasını durdurur; var olan CI'a dokunmaz. Kural değişikliği Politikalar →
// CMDB'ye alma'dadır (etki provası, dört göz). Kayıt listesi bağlayıcıları gören rollere açıktır.
import { h, append, clear, pill, formatDateTime, formatNumber } from '../lib/dom.js';
import { admissionView, srcChip } from '../lib/data.js';

const n = (v) => formatNumber(v || 0);

export function admissionPanel() {
  const box = h('div', { id: 'admissionBox' }, h('p', { class: 'muted small' }, 'Yükleniyor…'));
  let rule = '';

  async function load() {
    let data;
    try {
      data = await admissionView(rule);
    } catch (err) {
      clear(box).append(h('p', { class: 'notice bad', role: 'alert' }, `Yüklenemedi: ${err.message}`));
      return;
    }
    if (!data) {
      clear(box).append(h('p', { class: 'notice', id: 'admissionDemo' },
        'CMDB\'ye alınmayan kayıtlar gerçek kurulumda (API modunda) görünür. Kurallar Politikalar → CMDB\'ye alma\'dadır.'));
      return;
    }
    const filter = (id) => { rule = rule === id ? '' : id; load(); };
    const ruleRows = data.rules.map((r) => h('tr', { id: `adm-${r.id}` },
      h('td', {}, h('span', { class: 'cell-primary' }, r.label), r.sentence ? h('span', { class: 'cell-sub' }, r.sentence) : null),
      h('td', {}, r.removed ? pill('Politikadan kaldırıldı', 'neutral') : pill(r.enabled ? 'Açık' : 'Kapalı', r.enabled ? 'good' : 'neutral')),
      h('td', {}, r.action_label || '—', r.wait_hours ? h('span', { class: 'cell-sub' }, `${n(r.wait_hours)} saat`) : null),
      h('td', { class: 'num' }, n(r.count)),
      h('td', {}, data.can_list && r.count ? h('button', { class: 'btn ghost small', type: 'button', id: `admShow-${r.id}`,
        'aria-pressed': rule === r.id ? 'true' : 'false', onclick: () => filter(r.id) },
      rule === r.id ? 'Tümünü göster' : 'Kayıtları göster') : null)));
    const items = data.items || [];
    append(clear(box), [
      h('div', { class: 'notice info', role: 'note', id: 'admissionHelp' },
        h('strong', {}, 'Kaynak kaydının CI olup olmayacağına bu kurallar karar verir. '),
        'Alınmayan kayıt saklanır, CI açılmaz; "görülmeye devam ederse alınır" kuralı kısa ömürlü kayıtları bekletir. ',
        'Kural yalnız yeni CI açılmasını durdurur: var olan CI\'a dokunmaz, kimlikle var olan CI\'a bağlanan kayıt yine bağlanır. ',
        'Kuralları ', h('a', { href: '#/politikalar/admission', id: 'admissionPolicyLink' }, 'Politikalar → CMDB\'ye alma'),
        '\'da değiştirin; "Etkiyi gör" bekleyenlerden kaçının alınacağını söyler.'),
      h('div', { class: 'tablewrap' }, h('table', { id: 'admissionRules', 'aria-label': 'CMDB\'ye alma kuralları' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Kural'), h('th', {}, 'Durum'), h('th', {}, 'Eylem'),
          h('th', { class: 'num' }, 'Bekleyen kayıt'), h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')))),
        h('tbody', {}, ruleRows))),
      data.can_list
        ? (items.length
          ? h('div', { class: 'tablewrap' }, h('table', { id: 'admissionItems', 'aria-label': 'CMDB\'ye alınmayan kayıtlar' },
            h('thead', {}, h('tr', {}, h('th', {}, 'Kayıt'), h('th', {}, 'Kaynak'), h('th', {}, 'Kural ve neden'),
              h('th', {}, 'Bekletildi'))),
            h('tbody', {}, items.map((x) => h('tr', {},
              h('td', {}, h('span', { class: 'cell-primary' }, x.name), h('span', { class: 'cell-sub' }, `${x.class_label} · ${x.source_key}`)),
              h('td', {}, srcChip(x.data_source), x.missing ? h('span', { class: 'cell-sub' }, 'Son çalışmada görülmedi') : null),
              h('td', {}, h('span', { class: 'cell-primary' }, x.rule_label), h('span', { class: 'cell-sub' }, x.reason)),
              h('td', {}, formatDateTime(x.first_held),
                x.until ? h('span', { class: 'cell-sub' }, `${formatDateTime(x.until)} sonrasında hâlâ görülürse alınır`) : null))))))
          : h('p', { class: 'muted', id: 'admissionEmpty' }, rule ? 'Bu kuralla bekleyen kayıt yok.' : 'Bugün CMDB\'ye alınmayan kayıt yok.'))
        : h('p', { class: 'muted small', id: 'admissionNoList' },
          `Bugün ${n(data.total)} kayıt CMDB'ye alınmadı. Kayıt listesi bağlayıcıları gören rollere (Veri sorumlusu, Denetçi) açıktır.`),
    ]);
  }
  load();
  return box;
}
