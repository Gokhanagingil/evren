// "Ya şöyle olursa?" (Z1.2, F3-08, ADR-0066): seçilen CI'lar ve/veya bir konumdaki bütün CI'lar düşerse hangi hizmetler
// kesilir, hangileri kapasite kaybıyla çalışır (yedekli grupta üye kalıyor). Yalnız okur; hiçbir şey değişmez.
// Görülemeyen CI ve hizmetin adı yazılmaz, sayısı söylenir. Kullanıcı sayısı CMDB'de yok, tahmin edilmez.
// Z1.2b: her hizmet için "neden" (gerekçe zinciri), sonucun güvenilirliği (bağsız CI, bayat veri, kritiklik, yedeklilik),
// varsayım ve yöntem, öneriler; "Temizle" senaryoyu sıfırlar.
import { h, append, clear, metric, pill, section } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { backend, ciDetail, ciSearch, refSearch, scenarioRun } from '../lib/data.js';

const STATE_TONE = { down: 'bad', degraded: 'warn' };

const CONF_TONE = { high: 'good', medium: 'warn', low: 'bad' };

/** Gerekçe zinciri: senaryoda düşen CI'dan hizmete; görülemeyen halkanın adı yazılmaz (API). */
function chainList(path) {
  return h('ol', { class: 'chain', 'aria-label': 'Gerekçe zinciri' }, path.map((x) => h('li', {},
    x.sys_id ? h('a', { href: `#/ci/${x.sys_id}` }, x.name) : h('span', { class: 'muted' }, x.name),
    x.note ? h('span', { class: 'cell-sub' }, ` (${x.note})`) : null)));
}

function serviceItem(s) {
  return h('li', {},
    h('div', { class: 'pills' }, pill(s.state_tr, STATE_TONE[s.state] || 'neutral'), s.production ? pill('Üretim', 'good') : null,
      s.criticality ? pill(`Kritiklik ${s.criticality}`, s.impact === 1 ? 'bad' : 'neutral') : pill('Kritiklik girilmemiş', 'warn')),
    h('a', { href: `#/ci/${s.sys_id}` }, s.name),
    h('div', { class: 'cell-sub' }, [s.class_label, s.owner ? `sahip ${s.owner}` : null,
      s.support_group ? `destek ${s.support_group}` : null].filter(Boolean).join(' · ')),
    h('p', { class: 'small reason' }, h('strong', {}, 'Neden: '), s.reason),
    s.path?.length > 1 ? chainList(s.path) : null);
}

function briefList(items, id, label) {
  return h('ul', { class: 'mini', id, 'aria-label': label }, items.map((x) => h('li', {},
    h('a', { href: `#/ci/${x.sys_id}` }, x.name), h('span', { class: 'cell-sub' }, ` ${x.class_label}${x.state_tr ? ` · ${x.state_tr}` : ''}`))));
}

function groupItem(g) {
  return h('li', {},
    h('div', { class: 'pills' }, pill(g.state_tr, STATE_TONE[g.state] || 'neutral')),
    h('a', { href: `#/ci/${g.sys_id}` }, g.name),
    h('div', { class: 'cell-sub' }, `${g.class_label} · ${g.members_total} üyeden ${g.members_down} tanesi düşüyor; en az ${g.min_up} üye gerekir`));
}

export async function renderScenario(view, param) {
  setHeader({ title: 'Ya şöyle olursa?', sub: 'Kesinti senaryosu: neler kesilir, neler kapasite kaybıyla çalışır.', crumbs: [['Senaryo']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Senaryo canlı ilişki grafından hesaplanır; yalnız canlı API\'de çalışır.'));
    return {};
  }
  const chosen = new Map();   // sys_id → ad
  const intro = h('p', { class: 'muted' }, 'Bir veya birkaç CI seçin ya da bir konum (veri merkezi, oda) seçin: o konumdaki bütün CI\'lar düşmüş sayılır. '
    + 'Etki ilişki tiplerinin yönünden yukarı doğru yayılır. Küme gibi yedekli bir grupta üye kalıyorsa grup ve ona bağlı hizmet kesilmez, '
    + 'kapasite kaybıyla çalışır. Hiçbir kayıt değişmez.');
  // Aranarak seçim: CI'lar birden çok (çip), konum tek. Enter ilk sonucu seçer, Esc sonuçları kapatır.
  function picker({ id, placeholder, label, find }) {
    const input = h('input', { type: 'search', class: 'searchbar', id, placeholder, 'aria-label': label, autocomplete: 'off' });
    const list = h('ul', { class: 'mini', id: `${id}Results`, 'aria-label': `${label}: sonuçlar` });
    let typing = null;
    input.addEventListener('input', () => {
      clearTimeout(typing);
      typing = setTimeout(async () => {
        const q = input.value.trim();
        if (q.length < 2) { clear(list); return; }
        const items = await find(q).catch(() => null);
        if (items === null) { clear(list).append(h('li', { class: 'muted' }, 'Arama yapılamadı.')); return; }
        clear(list).append(...items.map((x) => h('li', {},
          h('button', { class: 'btn ghost small', type: 'button', disabled: x.disabled, onclick: () => x.pick() }, x.name),
          x.sub ? h('span', { class: 'cell-sub' }, ` ${x.sub}`) : null)));
        if (!items.length) list.append(h('li', { class: 'muted' }, 'Eşleşen kayıt yok.'));
      }, 250);
    });
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') { input.value = ''; clear(list); }
      if (ev.key === 'Enter') { ev.preventDefault(); list.querySelector('button:not([disabled])')?.click(); }
    });
    const reset = () => { input.value = ''; clear(list); input.focus(); };
    return { input, list, reset };
  }
  let place = null;           // seçilen konum {sys_id, name}
  const ciPick = picker({ id: 'scenarioSearch', placeholder: 'CI adı (en az 2 harf)', label: 'Senaryoya CI ekle',
    find: async (q) => (await ciSearch({ q, limit: 8 })).items.map((c) => ({ name: c.name, sub: c.class_label,
      disabled: chosen.has(c.sys_id), pick: () => add(c.sys_id, c.name) })) });
  const locPick = picker({ id: 'scenarioLocation', placeholder: 'Konum adı (en az 2 harf)', label: 'Konum seç',
    find: async (q) => (await refSearch('cmn_location', q, 8)).items.map((x) => ({ name: x.name,
      pick: () => { place = x; paintChips(); locPick.reset(); } })) });
  const search = ciPick.input;
  const chips = h('div', { class: 'pills', id: 'scenarioChosen', 'aria-label': 'Senaryodaki CI\'lar ve konum', 'aria-live': 'polite' });
  const run = h('button', { class: 'btn primary', type: 'button', id: 'scenarioRun' }, 'Simüle et');
  const reset = h('button', { class: 'btn ghost', type: 'button', id: 'scenarioClear' }, 'Temizle');
  const status = h('p', { class: 'muted small', id: 'scenarioStatus', 'aria-live': 'polite' });
  const out = h('div', { id: 'scenarioResult' });
  append(view, [intro,
    h('div', { class: 'toolbar' }, ciPick.input, locPick.input, run, reset),
    ciPick.list, locPick.list, chips, status, out]);

  function paintChips() {
    clear(chips);
    if (!chosen.size && !place) { chips.append(h('span', { class: 'muted small' }, 'Henüz CI ya da konum seçilmedi.')); return; }
    chosen.forEach((name, id) => chips.append(h('button', { class: 'btn secondary small', type: 'button',
      'aria-label': `${name} senaryodan çıkar`, onclick: () => { chosen.delete(id); paintChips(); search.focus(); } }, `${name} ×`)));
    if (place) {
      chips.append(h('button', { class: 'btn secondary small', type: 'button', id: 'scenarioPlace',
        'aria-label': `${place.name} konumunu senaryodan çıkar`, onclick: () => { place = null; paintChips(); locPick.input.focus(); } },
      `Konum: ${place.name} ×`));
    }
  }
  function add(id, name) {
    chosen.set(id, name);
    paintChips();
    ciPick.reset();
  }

  function paint(d) {
    const c = d.counts;
    const sc = d.scenario;
    const conf = d.confidence;
    append(clear(out), [
      h('div', { class: `notice ${c.services_down ? 'bad' : c.services_degraded ? 'warn' : ''}`.trim(), id: 'scenarioSummary', role: 'status' }, d.summary),
      h('div', { class: 'cards five', id: 'scenarioCards' },
        metric({ label: 'Senaryodaki CI', value: c.failed, foot: sc.location ? `Konum: ${sc.location.name}` : 'Seçilen CI\'lar' }),
        metric({ label: 'Kesilen hizmet', value: c.services_down, tone: c.services_down ? 'bad' : 'good' }),
        metric({ label: 'Kapasite kaybı', value: c.services_degraded, tone: c.services_degraded ? 'warn' : 'good', foot: 'Yedekli grupta üye kalıyor' }),
        metric({ label: 'Etkilenen CI', value: c.affected_down + c.affected_degraded, foot: `${c.affected_down} kesilir · ${c.affected_degraded} kapasite kaybı` }),
        metric({ label: 'Hizmete bağsız', value: c.unlinked, tone: c.unlinked ? 'warn' : 'good', foot: 'Etkisi bilinmiyor' })),
      h('div', { class: 'confidence', id: 'scenarioConfidence' },
        h('div', { class: 'pills' }, pill(`Güvenilirlik: ${conf.level_tr}`, CONF_TONE[conf.level] || 'neutral')),
        conf.reasons.length ? h('ul', { class: 'small', 'aria-label': 'Güvenilirliği düşüren nedenler' }, conf.reasons.map((r) => h('li', {}, r)))
          : h('p', { class: 'small muted' }, 'Senaryodaki CI\'lar hizmetlere bağlı, veriler güncel, iş kritikliği girilmiş.')),
      section('Neyi analiz ettik?',
        h('p', { class: 'small', id: 'scenarioScope' }, `Varsayım: ${sc.cis} CI aynı anda çalışmıyor`,
          sc.location ? ` (${sc.location.name} konumundaki bütün CI'lar)` : '', '.'),
        h('div', { class: 'pills', 'aria-label': 'Senaryodaki CI\'ların sınıfları' }, sc.by_class.map((b) => pill(`${b.count} ${b.class_label}`, 'neutral'))),
        h('details', { class: 'inherited' }, h('summary', {}, 'Nasıl hesaplandı?'), h('p', { class: 'small' }, sc.method),
          h('p', { class: 'small muted' }, d.note))),
      section('Etkilenen hizmetler', d.services.length
        ? h('ul', { class: 'mini', id: 'scenarioServices', 'aria-label': 'Etkilenen hizmetler' }, d.services.map(serviceItem))
        : h('p', { class: 'muted' }, d.services_hidden ? 'Etkilenen hizmetlerin hiçbirini görme yetkiniz yok.' : 'Hiçbir hizmet etkilenmiyor.'),
      d.services_hidden ? h('p', { class: 'muted small' }, `${d.services_hidden} hizmet görme yetkiniz dışında; sayılara dahildir.`) : null),
      d.groups.length ? section('Yedekli gruplar', h('ul', { class: 'mini', id: 'scenarioGroups', 'aria-label': 'Yedekli gruplar' }, d.groups.map(groupItem))) : null,
      section('Ne yapmalı?', h('ul', { id: 'scenarioActions', class: 'small' }, d.recommendations.map((r) => h('li', {}, r)))),
      d.affected_other.length ? h('details', { class: 'inherited', id: 'scenarioOther' },
        h('summary', {}, `Etkilenen öteki CI'lar (${d.affected_other.length})`),
        briefList(d.affected_other, 'scenarioOtherList', 'Etkilenen öteki CI\'lar')) : null,
      d.unlinked_cis.length ? h('details', { class: 'inherited', id: 'scenarioUnlinked' },
        h('summary', {}, `Hiçbir hizmete bağlı olmayan CI'lar (${c.unlinked})`),
        h('p', { class: 'small muted' }, 'Bu CI\'ların hizmet ilişkisi yok; düşmeleri neyi etkiler bilinmiyor. İlişkiler tamamlanınca sonuç güçlenir.'),
        briefList(d.unlinked_cis, 'scenarioUnlinkedList', 'Hizmete bağlı olmayan CI\'lar')) : null]);
  }

  reset.addEventListener('click', () => {
    chosen.clear();
    place = null;
    clear(out);
    status.textContent = 'Senaryo temizlendi.';
    locPick.input.value = '';
    clear(locPick.list);
    paintChips();
    if (location.hash !== '#/senaryo') history.replaceState(null, '', '#/senaryo');
    ciPick.reset();
  });

  run.addEventListener('click', async () => {
    if (!chosen.size && !place) { status.textContent = 'En az bir CI ya da bir konum seçin.'; search.focus(); return; }
    run.disabled = true;
    status.textContent = 'Hesaplanıyor…';
    try {
      const d = await scenarioRun({ cis: [...chosen.keys()], location: place?.sys_id || null });
      status.textContent = d.truncated ? 'Yayılım sınıra ulaştı; sonuç eksik olabilir.' : '';
      paint(d);
    } catch (err) {
      clear(out).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
      status.textContent = '';
    } finally {
      run.disabled = false;
    }
  });

  paintChips();
  if (param && /^[0-9a-f]{32}$/.test(param)) {
    const c = await ciDetail(param).catch(() => null);
    if (c) { add(c.sys_id, c.name); run.click(); }
  }
  return {};
}

/** CI panelindeki "Tek hata noktaları" bölümü (hizmet ve iş uygulamalarında). */
export function spofView(doc) {
  const parts = [h('p', { class: `small ${doc.items.length ? '' : 'muted'}`.trim(), id: 'ciSpofText' }, doc.text)];
  if (doc.items.length) {
    parts.push(h('ul', { class: 'mini', id: 'ciSpof', 'aria-label': 'Tek hata noktaları' }, doc.items.slice(0, 15).map((i) => h('li', {},
      h('div', { class: 'pills' }, pill(i.class_label, 'neutral'), i.group ? pill('Yedekli grup', 'info') : null,
        i.depth > 1 ? pill(`${i.depth}. düzey`, 'neutral') : null),
      h('a', { href: `#/ci/${i.sys_id}` }, i.name),
      h('div', { class: 'cell-sub' }, i.via?.length ? `Üzerinden: ${i.via.join(' → ')}` : 'Hizmete doğrudan bağlı')))));
    if (doc.items.length > 15) parts.push(h('p', { class: 'muted small' }, `İlk 15 gösteriliyor (toplam ${doc.items.length}).`));
  }
  return parts;
}
