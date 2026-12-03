// Ana veriler (X1, F1-53, ADR-0105): CI'ların başvurduğu kayıtlar ve değer listeleri tek alanda. Önceden üç ayrı yerdeydi
// (Yönetim → Referans verileri, Veri modeli → Değer listeleri, CMDB → İşletim sistemleri). Ekranlar kendi modüllerinde
// kalır; bu sayfa onları tek sekme dizisinde toplar ve her türün yetkili kaynağını (kural 13) ve bakımının nasıl
// yapıldığını tek tabloda söyler. Yetki API'dedir: sekmeyi görmek düzenleme yetkisi vermez.
import { h, append, clear, dataTable, formatNumber, pill, tabs } from '../lib/dom.js';
import { closeDetail, setHeader } from '../lib/shell.js';
import { backend, dataModel, refdataSummary } from '../lib/data.js';
import { SLUG, renderRefdata } from './refdata.js';
import { renderOsCatalog } from './os-catalog.js';
import { valueListsView } from './model.js';

// Sekme sırası: önce Evren'de girilen tek ana veri (konum), sonra kaynaktan gelenler, en sonda değer listeleri ve katalog
const TABLE_ORDER = ['cmn_location', 'sys_user_group', 'cmn_department', 'cmn_cost_center', 'core_company'];
// Demo modunda (API yok) ve özet alınamazsa kullanılan adlar; yetkili kaynak metni API'de evren_core.refdata'dadır
const TABLE_TR = {
  cmn_location: ['Konumlar', 'Evren'], sys_user_group: ['Destek grupları', 'Kurum dizini (Entra ID)'],
  cmn_department: ['Departmanlar', 'Kurumun yetkili sistemi'], cmn_cost_center: ['Maliyet merkezleri', 'Kurumun yetkili sistemi'],
  core_company: ['Şirketler', 'ServiceNow (ileride CRM)'],
};
const EXTRA = [
  { id: 'secim-listeleri', label: 'Seçim listeleri' },
  { id: 'isletim-sistemleri', label: 'İşletim sistemleri' },
];
const BY_SLUG = Object.fromEntries(Object.entries(SLUG).map(([t, s]) => [s, t]));
const LABEL = Object.fromEntries([...Object.entries(TABLE_TR).map(([t, [l]]) => [t, l]), ...EXTRA.map((x) => [x.id, x.label]), ['ozet', 'Özet']]);

/** Rotadaki parametre → sekme kimliği (tablo adı ya da ek sekme); bilinmeyen parametre özete düşer. */
function tabOf(param) {
  if (!param) return 'ozet';
  if (BY_SLUG[param]) return BY_SLUG[param];
  return EXTRA.some((x) => x.id === param) ? param : 'ozet';
}
const slugOf = (tab) => (tab === 'ozet' ? '' : SLUG[tab] || tab);

function overviewRows(summary) {
  const spec = (t) => summary?.tables.find((x) => x.table === t);
  const maint = (s) => (s?.evren_owned ?? false)
    ? 'Konfigürasyon yöneticisi elle ya da CSV ile girer; başka bir yönetici onaylar (dört göz).'
    : 'Evren\'de girilmez, değişmez; kaynaktan alımla gelir. Kaynaktaki mükerrer kanonik kayda eşlenebilir.';
  return [
    ...TABLE_ORDER.map((t) => {
      const s = spec(t);
      return { id: t, label: s?.label || TABLE_TR[t][0], href: `#/ana-veriler/${SLUG[t]}`, authority: s?.authority || TABLE_TR[t][1],
        owned: t === 'cmn_location', count: s ? s.total : null, maint: maint(s || { evren_owned: t === 'cmn_location' }) };
    }),
    { id: 'kisiler', label: 'Kişiler ve grup üyelikleri', href: '#/kullanicilar', authority: 'Kurum dizini (Entra ID)', owned: false,
      count: null, maint: 'Evren\'de açılmaz; dizinden gelir. Evren\'deki rol atamaları Yönetim → Kullanıcılar ve Roller\'dedir.' },
    { id: 'secim-listeleri', label: 'Seçim listeleri', href: '#/ana-veriler/secim-listeleri', authority: 'Evren veri modeli', owned: true,
      count: null, maint: 'Şema tasarımcısı değişiklik setiyle hazırlar, başka biri onaylar; ServiceNow\'un sys_choice değerleriyle aynı.' },
    { id: 'isletim-sistemleri', label: 'İşletim sistemi ve üretici kataloğu', href: '#/ana-veriler/isletim-sistemleri',
      authority: 'Kurum politikası (normalleştirme)', owned: true, count: null,
      maint: 'Politika yöneticisi politika setiyle düzenler, başka biri onaylar; kaynağın yazdığı değer değişmez, okuma anında eşlenir.' },
  ];
}

function overview(box, summary, demo) {
  const rows = overviewRows(summary);
  append(clear(box), [
    h('p', { class: 'lead', id: 'masterLead' }, 'CI\'ların başvurduğu kayıtlar ve değer listeleri. Ana veri Evren\'de yaratılmaz: ',
      'her türün yetkili kaynağı vardır ve kayıt orada değişir. Tek istisna konumdur; konumun yetkili kaynağı Evren\'dir.'),
    demo ? h('p', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '), 'Kayıt sayıları canlı API ile görünür.') : null,
    h('div', { id: 'masterDirectory' }, dataTable({
      label: 'Ana veri türleri ve yetkili kaynakları', rows, idOf: (r) => r.id,
      columns: [
        { key: 'label', label: 'Tür', render: (r) => h('a', { href: r.href, dataset: { id: r.id } }, h('strong', {}, r.label)) },
        { key: 'authority', label: 'Yetkili kaynak', render: (r) => [pill(r.owned ? 'Evren\'de' : 'Dış kaynakta', r.owned ? '' : 'neutral'), ' ',
          r.authority === 'Evren' ? 'Evren (kurum kararı; ana veride tek istisna)' : r.authority] },
        { key: 'count', label: 'Kayıt', num: true, sortValue: (r) => String(r.count ?? -1).padStart(9, '0'),
          render: (r) => (r.count === null ? '—' : formatNumber(r.count)) },
        { key: 'maint', label: 'Bakım', sortable: false, render: (r) => h('span', { class: 'small' }, r.maint) },
      ],
    })),
    h('p', { class: 'muted small', id: 'masterOther' }, 'Öteki kurum katalogları (yaşam sonu, lisans, maliyet) ',
      h('a', { href: '#/politikalar' }, 'Politikalar'), '\'dadır; sınıflar ve alanlar ', h('a', { href: '#/veri-modeli' }, 'Veri modeli'), '\'ndedir.'),
  ]);
}

async function values(box) {
  const m = await dataModel();
  append(clear(box), [
    h('p', { class: 'muted small', id: 'masterChoiceNote' }, 'Seçim listeli alanların değerleri (yaşam döngüsü, kullanım amacı, kategori…). ',
      'Değer ekleme, etiket ya da sıra değişikliği ve kaynakların liste dışı yazımlarının eşlenmesi değişiklik setiyle yapılır; ',
      'yayınlanınca eşlenen kayıtlar yeniden uzlaştırılır.'),
    ...valueListsView(m),
  ]);
}

export async function renderMasterData(view, param) {
  const { mode } = await backend();
  let tab = tabOf(param);
  let summary = null;
  if (mode === 'api') summary = await refdataSummary().catch(() => null);
  const tabBox = h('div', { id: 'masterTabs' });
  const body = h('div', { id: 'masterBody' });
  view.append(tabBox, body);

  const header = () => setHeader({ title: 'Ana veriler',
    sub: 'Konumlar, destek grupları, departmanlar, maliyet merkezleri, şirketler, seçim listeleri ve işletim sistemi kataloğu.',
    crumbs: tab === 'ozet' ? [['CMDB', '#/cmdb'], ['Ana veriler']] : [['CMDB', '#/cmdb'], ['Ana veriler', '#/ana-veriler'], [LABEL[tab]]] });

  function paintTabs() {
    const count = (t) => summary?.tables.find((x) => x.table === t)?.total;
    const items = [{ id: 'ozet', label: 'Özet' },
      ...TABLE_ORDER.map((t) => ({ id: t, label: summary?.tables.find((x) => x.table === t)?.label || TABLE_TR[t][0], count: count(t) })),
      ...EXTRA];
    clear(tabBox).append(tabs(items, tab, (id) => { if (id !== tab) select(id, true); }, 'Ana veri türü'));
  }

  let seq = 0;
  async function paint() {
    const my = ++seq;
    header();
    paintTabs();
    const box = h('div', { id: `master-${tab}` });
    clear(body).append(box);
    try {
      if (tab === 'ozet') overview(box, summary, mode !== 'api');
      else if (tab === 'secim-listeleri') await values(box);
      else if (tab === 'isletim-sistemleri') await renderOsCatalog(box);
      else await renderRefdata(box, SLUG[tab]);
    } catch (err) {
      if (my === seq) clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, err.message));
    }
  }

  function select(id, push) {
    closeDetail({ silent: true });
    tab = id;
    const want = `#/ana-veriler${slugOf(tab) ? `/${slugOf(tab)}` : ''}`;
    if (push && location.hash !== want) history.replaceState(null, '', want);
    paint();
    if (push) document.getElementById(`tab-${id}`)?.focus();
  }

  await paint();
  return {
    // Aynı sayfada başka bir sekmeye giden bağlantı (ör. özet tablosu) sayfayı yeniden kurmaz
    update: (p) => { const next = tabOf(p); if (next !== tab) select(next, false); },
  };
}
