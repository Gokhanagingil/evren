// Süreç tanımı (E1.4b, F4-06, ADR-0081): kayıt türünün durum kuralları (duruma girerken zorunlu alanlar, iş süresi
// etkisi), durum geçişleri ve formu. Her düzenleme ortak akıştan geçer: değiştir → "Etkiyi gör" (açık kayıtlara etki
// provası; yazmaz) → "Taslak oluştur" (şema değişiklik seti, set_process). Hazırlayan dışında biri onaylar; yayın
// değişiklik dosyası olur ve dağıtımla yürürlüğe girer. Durum eklenip kaldırılmaz (ServiceNow seçim değeri).
import { h, append, clear, pill, section, tabs } from '../lib/dom.js';
import { setHeader } from '../lib/shell.js';
import { backend, processPreview, processView } from '../lib/data.js';
import { openFlow } from './rule-edit.js';

const SLA_OPTIONS = [['', 'Saat işler'], ['pause', 'Saat durur'], ['stop', 'Süre tamamlanır'], ['cancel', 'Süre iptal olur']];
const KIND_TONE = { approval: 'warn', reopen: 'neutral', when: 'info' };
const clone = (v) => JSON.parse(JSON.stringify(v ?? null));

function labelled(text, control, hint) {
  return h('div', { class: 'field-block' }, h('label', { class: 'field', for: control.id }, text), control,
    hint ? h('p', { class: 'muted small' }, hint) : null);
}

/** Prova sonucu: doğrulama hataları ya da notlar ve etkilenen kayıt örnekleri (bağlantı). */
function previewBox(res) {
  if (!res.ok) {
    return h('div', { class: 'notice bad', role: 'alert', id: 'rulePreviewErrors' },
      h('strong', {}, 'Bu değişiklik süreç kurallarına uymuyor. '), h('ul', {}, res.errors.map((e) => h('li', {}, e))));
  }
  const d = res.dry_run;
  const samples = d.classes.flatMap((c) => [...c.transitions, ...c.requires, ...c.sla].flatMap((x) => x.samples || []));
  return h('div', { class: d.high ? 'notice warn' : 'notice', id: 'rulePreviewResult', role: 'status' },
    h('ul', { class: 'mini', id: 'processPreviewNotes' }, d.notes.map((n) => h('li', {}, n))),
    samples.length ? h('p', { class: 'small' }, 'Örnek kayıtlar: ', [...new Set(samples)].slice(0, 6).map((n, i) => [i ? ', ' : '',
      h('a', { href: `#/kayitlar/${encodeURIComponent(n)}` }, n)])) : null,
    d.high ? h('p', { class: 'small' }, `Etki yüksek (${d.affected} açık kayıt): onaylayan kişi gerekçe yazmalı.`) : null);
}

export async function renderProcess(view, param) {
  setHeader({ title: 'Süreç tanımı', sub: 'Kayıt türlerinin durum kuralları, geçişleri ve formu.',
    crumbs: [['Yönetim', '#/yonetim'], ['Süreç tanımı']] });
  const { mode } = await backend();
  if (mode !== 'api') {
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Süreç tanımı canlı API ile çalışır.'));
    return {};
  }
  let cls = param ? decodeURIComponent(param) : '';
  let d = null;
  const box = h('div', { id: 'processBox' });
  append(view, [h('p', { class: 'muted' }, 'Her kayıt türünün hangi durumdan hangisine geçilebileceği, duruma girerken hangi '
    + 'alanların dolu olması gerektiği, durumun iş süresine etkisi ve formu. Bir değeri değiştirince "Etkiyi gör" açık kayıtlara '
    + 'etkisini gösterir; "Taslak oluştur" şema değişiklik seti açar. Başka biri onaylayıp yayınlar; değişiklik dağıtımla '
    + 'yürürlüğe girer ve her kaydın bir sonraki güncellemesinde uygulanır.'), box]);

  const flow = (spec, opener) => openFlow({ preview: processPreview, render: previewBox, after: () => load(),
    done: 'Süreç değişikliği taslak olarak kaydedildi.', ...spec }, {}, opener);
  const change = (element, value, name) => ({ change: { op: 'set_process', table: d.class, element, payload: { value } }, name });

  // ---------------------------------------------------------------------------------------- durum kuralı
  function editState(st, opener) {
    const def = d.definition;
    const current = new Set(st.requires.map((r) => r.name));
    // Durumun kendisi (state) zorunlu alan olamaz; seçenekler Türkçe sırayla
    const options = def.fields.filter((f) => f.name !== 'state' && ((f.writable && f.in_form) || current.has(f.name)))
      .sort((a, b) => a.label.localeCompare(b.label, 'tr'));
    const boxes = options.map((f) => h('label', { class: 'check' },
      h('input', { type: 'checkbox', id: `pr-req-${f.name}`, value: f.name, checked: current.has(f.name) }), ` ${f.label}`));
    const sla = h('select', { id: 'pr-sla' }, SLA_OPTIONS.map(([v, t]) => h('option', { value: v, selected: (st.sla || '') === v }, t)));
    flow({
      title: `${def.label} · '${st.label}' durumu`,
      intro: 'Bu duruma girerken (ve bu durumdayken güncellenirken) dolu olması gereken alanlar ve durumun iş süresine etkisi. '
        + 'Formda olmayan alan zorunlu yapılamaz; önce forma ekleyin.',
      fields: [h('fieldset', { class: 'checks', id: 'prRequires' }, h('legend', {}, 'Girerken zorunlu alanlar'), boxes),
        labelled('İş süresine etkisi', sla, st.initial ? 'İlk durum süreyi tamamlayamaz ya da iptal edemez.' : 'Örnek: Beklemede saati durdurur, Kapandı süreyi tamamlar.')],
      focus: boxes[0]?.querySelector('input') || sla,
      read: () => {
        const value = clone(def.raw.states);
        const row = value.find((x) => x.value === st.value);
        row.requires = options.map((f) => f.name).filter((n) => document.getElementById(`pr-req-${n}`)?.checked);
        // Formda olmayan eski zorunlu alan seçenekte yoksa korunur
        for (const n of current) if (!options.some((f) => f.name === n)) row.requires.push(n);
        row.sla = sla.value || null;
        if (JSON.stringify(value) === JSON.stringify(def.raw.states)) return { error: 'Hiçbir değer değişmedi.' };
        return change('states', value, `${def.label} süreci: '${st.label}' durum kuralı değişir`);
      },
    }, opener);
  }

  // ---------------------------------------------------------------------------------------- geçişler
  function editTransitions(st, opener) {
    const def = d.definition;
    const plain = new Set(st.plain.map((x) => x.value));
    const boxes = def.states.filter((x) => x.value !== st.value).map((x) => h('label', { class: 'check' },
      h('input', { type: 'checkbox', id: `pr-to-${String(x.value).replace('-', 'm')}`, value: String(x.value), checked: plain.has(x.value) }),
      ` ${x.label}`, x.inactive ? h('span', { class: 'cell-sub' }, ' (kapalı)') : null));
    flow({
      title: `${def.label} · '${st.label}' durumundan geçişler`,
      intro: 'Bu durumdan elle geçilebilen durumlar. Onayla, türe göre ve yeniden açma geçişleri burada değişmez. Açık bir '
        + 'durumdan hiçbir geçiş kalmazsa o durumdaki kayıtlar mahsur kalacağı için değişiklik reddedilir.',
      fields: [h('fieldset', { class: 'checks', id: 'prTargets' }, h('legend', {}, 'Elle geçilebilen durumlar'), boxes),
        st.special.length ? h('p', { class: 'small muted', id: 'prSpecial' }, 'Değişmeyen: ',
          st.special.map((x, i) => [i ? '; ' : '', `${x.text} → ${x.targets.map((t) => t.label).join(', ')}`])) : null],
      focus: boxes[0]?.querySelector('input'),
      read: () => {
        const chosen = boxes.map((b) => b.querySelector('input')).filter((i) => i.checked).map((i) => Number(i.value));
        const value = [];
        for (const t of clone(def.raw.transitions)) {
          if (t.when || t.approval || t.reopen) { value.push(t); continue; }
          const from = t.from.filter((v) => v !== st.value);
          if (from.length) value.push({ ...t, from });
        }
        if (chosen.length) value.push({ from: [st.value], to: def.states.map((x) => x.value).filter((v) => chosen.includes(v)) });
        const same = chosen.length === plain.size && chosen.every((v) => plain.has(v));
        if (same) return { error: 'Hiçbir geçiş değişmedi.' };
        return change('transitions', value, `${def.label} süreci: '${st.label}' durumundan geçişler değişir`);
      },
    }, opener);
  }

  // ---------------------------------------------------------------------------------------- form
  function editSection(index, opener) {
    const def = d.definition;
    const form = clone(def.raw.form);
    const sec = index === null ? { title: '', fields: [] } : form[index];
    const label = Object.fromEntries(def.fields.map((f) => [f.name, f.label]));
    const used = new Set(form.flatMap((s, i) => (i === index ? [] : s.fields)));
    let fields = [...sec.fields];
    const title = h('input', { type: 'text', id: 'pr-sec-title', maxlength: '60', value: sec.title, autocomplete: 'off' });
    const list = h('ol', { class: 'mini reorder', id: 'prSecFields', 'aria-label': 'Bölümün alanları, sırayla' });
    const add = h('select', { id: 'pr-sec-add', 'aria-label': 'Eklenecek alan' });
    const changed = () => list.dispatchEvent(new Event('change', { bubbles: true }));
    const move = (i, j) => { const [x] = fields.splice(i, 1); fields.splice(j, 0, x); paintList(); changed(); };
    function paintList() {
      clear(list).append(...fields.map((n, i) => h('li', {}, h('span', {}, label[n] || n),
        h('span', { class: 'row-actions' },
          h('button', { class: 'btn ghost small', type: 'button', disabled: i === 0, 'aria-label': `${label[n] || n}: yukarı`, onclick: () => move(i, i - 1) }, '↑'),
          h('button', { class: 'btn ghost small', type: 'button', disabled: i === fields.length - 1, 'aria-label': `${label[n] || n}: aşağı`, onclick: () => move(i, i + 1) }, '↓'),
          h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `${label[n] || n}: bölümden çıkar`,
            onclick: () => { fields.splice(i, 1); paintList(); changed(); } }, 'Çıkar')))));
      const free = def.fields.filter((f) => !used.has(f.name) && !fields.includes(f.name))
        .sort((a, b) => a.label.localeCompare(b.label, 'tr'));
      clear(add).append(h('option', { value: '' }, free.length ? 'Alan seçin…' : 'Eklenecek alan yok'),
        ...free.map((f) => h('option', { value: f.name }, f.label + (f.writable ? '' : ' (salt okunur)'))));
    }
    paintList();
    const addBtn = h('button', { class: 'btn secondary small', type: 'button', id: 'pr-sec-add-btn', onclick: () => {
      if (!add.value) return;
      fields.push(add.value); paintList(); changed(); add.focus();
    } }, 'Ekle');
    flow({
      title: index === null ? `${def.label} · yeni form bölümü` : `${def.label} · '${sec.title}' bölümü`,
      intro: 'Bölüm başlığı ve alanların sırası. Zorunlu alan ve bir durumun istediği alan formdan çıkarılamaz (ekrandan '
        + 'doldurulamaz olurdu). Formdan çıkan alanın değeri kayıtta kalır.',
      fields: [labelled('Bölüm başlığı', title), h('div', { class: 'field-block' }, h('p', { class: 'field' }, 'Alanlar'), list),
        h('div', { class: 'toolbar' }, add, addBtn)],
      focus: title,
      read: () => {
        const t = title.value.trim();
        if (!t) return { error: 'Bölüm başlığını yazın.' };
        if (!fields.length) return { error: 'Bölümde en az bir alan olmalı.' };
        const next = clone(def.raw.form);
        if (index === null) next.push({ title: t, fields }); else next[index] = { title: t, fields };
        if (JSON.stringify(next) === JSON.stringify(def.raw.form)) return { error: 'Hiçbir değer değişmedi.' };
        return change('form', next, `${def.label} süreci: form ${index === null ? `'${t}' bölümü eklenir` : `'${sec.title}' bölümü değişir`}`);
      },
    }, opener);
  }

  function removeSection(index, opener) {
    const def = d.definition;
    const sec = def.raw.form[index];
    flow({
      title: `${def.label} · '${sec.title}' bölümünü kaldır`,
      intro: 'Bölüm ve alanları formdan çıkar; değerler kayıtlarda kalır. Zorunlu alan ya da bir durumun istediği alan bu bölümdeyse '
        + 'değişiklik reddedilir: önce o alanı başka bir bölüme taşıyın.',
      fields: [],
      read: () => change('form', clone(def.raw.form).filter((_s, i) => i !== index), `${def.label} süreci: '${sec.title}' bölümü kaldırılır`),
    }, opener);
  }

  // ---------------------------------------------------------------------------------------- çizim
  function paint() {
    const def = d.definition;
    const can = d.can.draft;
    const btn = (id, text, onclick, aria) => (can ? h('button', { class: 'btn ghost small', type: 'button', id, 'aria-label': aria, onclick }, text) : null);
    const inherit = (sec) => (def.inherits[sec] ? h('p', { class: 'small muted' }, `Bu bölüm ${def.inherits[sec]} türünden kalıtılıyor; `
      + 'değiştirirseniz bu türe özgü kopya olur.') : null);
    const stateRows = def.states.map((st) => h('tr', { dataset: { state: String(st.value) } },
      h('td', {}, h('strong', {}, st.label), h('div', { class: 'pills' },
        st.initial ? pill('ilk durum', 'info') : null, st.inactive ? pill('kapalı', 'neutral') : null,
        st.approval ? pill('onay ister', 'warn') : null, st.reachable ? null : pill('girilemez', 'bad'))),
      h('td', { class: 'num' }, String(st.open)),
      h('td', {}, st.requires.length ? st.requires.map((r) => r.label).join(', ') : h('span', { class: 'muted' }, '—')),
      h('td', {}, st.sla_label),
      h('td', {}, btn(`prState-${st.value}`, 'Düzenle…', (ev) => editState(st, ev.currentTarget), `'${st.label}' durum kuralını düzenle`))));
    const transRows = def.states.map((st) => h('tr', { dataset: { state: String(st.value) } },
      h('td', {}, h('strong', {}, st.label)),
      h('td', {}, st.plain.length ? h('div', { class: 'pills' }, st.plain.map((x) => pill(x.label, 'neutral')))
        : h('span', { class: 'muted' }, st.inactive ? 'kapalı durum' : '—')),
      h('td', {}, st.special.length ? h('div', { class: 'pills' }, st.special.map((x) => pill(`${x.text} → ${x.targets.map((t) => t.label).join(', ')}`,
        KIND_TONE[x.kind] || 'neutral'))) : h('span', { class: 'muted' }, '—')),
      h('td', {}, st.inactive ? null : btn(`prTrans-${st.value}`, 'Düzenle…', (ev) => editTransitions(st, ev.currentTarget),
        `'${st.label}' durumundan geçişleri düzenle`))));
    const formRows = def.form.map((sec, i) => h('li', { class: 'policy-section', dataset: { section: String(i) } },
      h('div', { class: 'policy-section-head' },
        h('div', {}, h('strong', {}, sec.title), h('div', { class: 'pills' }, sec.fields.map((f) => pill(
          f.label + (f.mandatory ? ' *' : '') + (f.required_by.length ? ' †' : ''), f.read_only ? 'neutral' : 'info')))),
        can ? h('div', { class: 'row-actions' }, btn(`prSec-${i}`, 'Düzenle…', (ev) => editSection(i, ev.currentTarget), `'${sec.title}' bölümünü düzenle`),
          btn(`prSecDel-${i}`, 'Kaldır…', (ev) => removeSection(i, ev.currentTarget), `'${sec.title}' bölümünü kaldır`)) : null)));
    clear(box).append(...[
      tabs(d.classes.map((c) => ({ id: c.name, label: c.label, count: c.open || undefined })), d.class,
        (id) => { cls = id; history.replaceState(null, '', `#/surec-tanimi/${id}`); load(); }, 'Kayıt türleri'),
      d.pending.length ? h('div', { class: 'notice', role: 'note', id: 'processPending' }, h('strong', {}, 'Bekleyen değişiklikler. '),
        'Onaylanıp yayınlanınca dağıtımla yürürlüğe girer.', h('ul', { class: 'mini' }, d.pending.map((s) => h('li', {},
          pill(s.state_label, 'warn'), ' ', h('a', { href: `#/sema/${s.id}` }, s.name), h('span', { class: 'cell-sub' }, ` ${s.sections.join(', ')}${s.mine ? ' · sizin' : ''}`))))) : null,
      d.undeployed.length ? h('div', { class: 'notice warn', role: 'note', id: 'processUndeployed' }, h('strong', {}, 'Yayınlandı, dağıtım bekliyor. '),
        'Aşağıdaki tanım çalışan sürümündür; yayınlanan değişiklik dosyası dağıtılınca geçerli olur: ',
        d.undeployed.map((s, i) => [i ? ', ' : '', h('a', { href: `#/sema/${s.id}` }, s.name)])) : null,
      can ? null : h('p', { class: 'notice', role: 'note' }, 'Süreç tanımını değiştirmek için Şema tasarımcısı rolü gerekir; hazırlanan '
        + 'değişikliği Şema onaylayıcısı onaylar (hazırlayan onaylayamaz).'),
      section(`Durumlar ve kurallar · ${def.open} açık kayıt`, inherit('states'),
        h('div', { class: 'tablewrap' }, h('table', { id: 'procStates', 'aria-label': 'Durumlar ve durum kuralları' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Durum'), h('th', { class: 'num' }, 'Açık kayıt'), h('th', {}, 'Girerken zorunlu'),
            h('th', {}, 'İş süresi'), h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')))),
          h('tbody', {}, stateRows)))),
      section('Durum geçişleri', inherit('transitions'),
        h('div', { class: 'tablewrap' }, h('table', { id: 'procTransitions', 'aria-label': 'Durum geçişleri' },
          h('thead', {}, h('tr', {}, h('th', {}, 'Durumdan'), h('th', {}, 'Elle geçilebilen'), h('th', {}, 'Özel (onay, koşul, yeniden açma)'),
            h('th', {}, h('span', { class: 'sr-only' }, 'İşlem')))),
          h('tbody', {}, transRows)))),
      section('Form', inherit('form'), h('p', { class: 'small muted' }, '* zorunlu alan · † bir durumun girerken istediği alan'),
        h('ul', { class: 'policy-sections', id: 'procForm' }, formRows),
        can ? h('p', {}, h('button', { class: 'btn secondary small', type: 'button', id: 'prSecAdd',
          onclick: (ev) => editSection(null, ev.currentTarget) }, 'Bölüm ekle…')) : null),
    ].filter(Boolean));   // Element.append boş değeri "null" metni yapar
  }

  async function load() {
    clear(box).append(h('p', { class: 'muted' }, 'Yükleniyor…'));
    d = await processView(cls);
    cls = d.class;
    paint();
  }
  await load();
  return { update(p) { const n = p ? decodeURIComponent(p) : ''; if (n && n !== cls) { cls = n; load(); } } };
}
