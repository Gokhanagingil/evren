// Uygulama kabuğu servisleri: sayfa başlığı, sağ detay paneli, iletişim kutusu, arama paleti, bildirim.
// Görsel dil GRC Platformu (tedarik) ile aynı: üst çubukta Ctrl+K, sağda detay paneli; gezinme uygulama çubuğu ve sekmelerle (ADR-0041).
import { h, append, clear, fold } from './dom.js';

const $ = (id) => document.getElementById(id);

let detailState = null; // { onClose, opener }
let overlay = null; // { el, close }

// ---------- detay paneli genişliği (sürükle-bırak ve klavye). Genişlik oturum boyunca bellekte kalır; tarayıcıya
// yazılmaz (ADR-0041). Dar ekranda panel tam genişliktir ve tutamaç gizlidir.
const DETAIL_MIN = 380;
const DETAIL_STEP = 40;
const detailMax = () => Math.max(DETAIL_MIN, Math.min(1400, window.innerWidth - 120));

function setDetailWidth(px) {
  const panel = $('detail');
  const handle = $('detailResize');
  if (px === null) {
    panel.style.removeProperty('width');
  } else {
    panel.style.width = `${Math.round(Math.min(detailMax(), Math.max(DETAIL_MIN, px)))}px`; // CSSOM: CSP ile uyumlu
  }
  const now = Math.round(panel.getBoundingClientRect().width || DETAIL_MIN);
  handle.setAttribute('aria-valuemin', String(DETAIL_MIN));
  handle.setAttribute('aria-valuemax', String(detailMax()));
  handle.setAttribute('aria-valuenow', String(now));
  handle.setAttribute('aria-valuetext', `${now} piksel`);
}

function setupDetailResize() {
  const handle = $('detailResize');
  if (!handle) return;
  const width = () => $('detail').getBoundingClientRect().width;
  handle.addEventListener('pointerdown', (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    handle.setPointerCapture(ev.pointerId);
    handle.classList.add('dragging');
    document.body.classList.add('resizing');
  });
  handle.addEventListener('pointermove', (ev) => {
    if (!handle.hasPointerCapture(ev.pointerId)) return;
    setDetailWidth(window.innerWidth - ev.clientX);
  });
  const stop = (ev) => {
    if (handle.hasPointerCapture?.(ev.pointerId)) handle.releasePointerCapture(ev.pointerId);
    handle.classList.remove('dragging');
    document.body.classList.remove('resizing');
  };
  handle.addEventListener('pointerup', stop);
  handle.addEventListener('pointercancel', stop);
  handle.addEventListener('dblclick', () => setDetailWidth(null));
  handle.addEventListener('keydown', (ev) => {
    const keys = { ArrowLeft: width() + DETAIL_STEP, ArrowRight: width() - DETAIL_STEP, Home: DETAIL_MIN, End: detailMax() };
    if (!(ev.key in keys)) return;
    ev.preventDefault();
    setDetailWidth(keys[ev.key]);
  });
  window.addEventListener('resize', () => { if ($('detail').style.width) setDetailWidth(width()); });
  setDetailWidth(null);
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setupDetailResize); else setupDetailResize();

export function setHeader({ title, sub = '', crumbs = [], actions = [] }) {
  $('pageTitle').textContent = title;
  append(clear($('pageSub')), sub);
  const c = clear($('crumbs'));
  const trail = [['Evren', '#/genel-bakis'], ...crumbs];
  trail.forEach(([label, href], i) => {
    if (i) c.append(' / ');
    c.append(href && i < trail.length - 1 ? h('a', { href }, label) : h('span', {}, label));
  });
  append(clear($('topActions')), actions);
  document.title = `${title} · Evren CMDB`;
}

export function openDetail({ kicker = '', title, body, footer = [], onClose, opener }) {
  const panel = $('detail');
  const wasOpen = panel.classList.contains('open');
  detailState = { onClose, opener: opener || (wasOpen ? detailState?.opener : document.activeElement) };
  $('detailKicker').textContent = kicker;
  $('detailTitle').textContent = title;
  append(clear($('detailContent')), body);
  append(clear($('detailFooter')), footer);
  $('detailContent').scrollTop = 0;
  panel.classList.add('open');
  panel.removeAttribute('inert');
  panel.setAttribute('aria-hidden', 'false');
  // Açık bir pencere varken (ör. arka planda yenilenen panel) odak pencerede kalır; panel odağı çalmaz.
  if (!overlay) $('detailTitle').focus({ preventScroll: true });
}

export function isDetailOpen() {
  return $('detail').classList.contains('open');
}

/** Paneli kapatır. ``silent``: sayfa değişiminde çağrılır; onClose ve odak iadesi yapılmaz. */
export function closeDetail({ silent = false } = {}) {
  const panel = $('detail');
  if (!panel.classList.contains('open')) return;
  panel.classList.remove('open');
  panel.setAttribute('inert', '');
  panel.setAttribute('aria-hidden', 'true');
  const state = detailState;
  detailState = null;
  if (silent || !state) return;
  state.onClose?.();
  if (state.opener && document.contains(state.opener)) state.opener.focus({ preventScroll: true });
}

let toastTimer = null;
export function toast(message) {
  const el = $('toast');
  el.textContent = message;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 4200);
}

function openOverlay(dialog, onClose) {
  closeOverlay();
  const opener = document.activeElement;
  const el = h('div', { class: 'overlay', onclick: (ev) => { if (ev.target === el) closeOverlay(); } }, dialog);
  document.body.append(el);
  // Odak açan öğeye döner; sayfa bu arada yeniden çizildiyse aynı kimlikli yeni öğeye (ör. onaydan sonra yenilenen liste)
  const back = () => (opener && document.contains(opener) ? opener : opener?.id ? document.getElementById(opener.id) : null);
  overlay = { el, close: () => { el.remove(); onClose?.(); back()?.focus(); } };
  return overlay;
}

export function closeOverlay() {
  if (!overlay) return false;
  const o = overlay;
  overlay = null;
  o.close();
  return true;
}

export function isOverlayOpen() {
  return overlay !== null;
}

/** İletişim kutusu. ``footer``: eylem düğmeleri; ``focus``: açılınca odaklanacak öğe (yoksa Kapat);
 * ``onClose``: nasıl kapanırsa kapansın (Esc, ✕, dış tıklama, düğme) bir kez çağrılır. */
export function dialog({ title, body, footer = [], focus = null, onClose = null, wide = false }) {
  const close = h('button', { class: 'btn ghost', type: 'button', 'aria-label': 'Kapat', onclick: closeOverlay }, '✕');
  const box = h('div', { class: wide ? 'dialog wide' : 'dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'dialogTitle' },
    h('header', {}, h('h2', { id: 'dialogTitle' }, title), close),
    h('div', { class: 'body' }, body),
    footer.length ? h('footer', {}, footer) : null);
  openOverlay(box, onClose);
  (focus || close).focus();
}

/**
 * Arama paleti (Ctrl+K). ``items``: [{group, label, sub, kind, href, matched?}] — yalnızca arama anında üretilir.
 */
export function palette(buildItems) {
  const input = h('input', {
    class: 'palette-input', type: 'search', id: 'paletteInput', placeholder: 'CI adı, IP, kaynak veya sayfa…',
    'aria-label': 'Ara', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'paletteList', autocomplete: 'off',
  });
  const list = h('ul', { class: 'pal-list', id: 'paletteList', role: 'listbox', 'aria-label': 'Sonuçlar' });
  const box = h('div', { class: 'dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Hızlı arama' }, input, list);
  let results = [];
  let active = 0;

  function go(item) {
    closeOverlay();
    // Eylem (X1): pencere açan görevler sayfa değiştirmeden çalışır; öbürleri ilgili ekrana gider
    if (item.run) item.run();
    else location.hash = item.href;
  }
  function paint() {
    clear(list);
    let group = null;
    results.forEach((it, i) => {
      if (it.group !== group) {
        group = it.group;
        list.append(h('li', { class: 'pal-group', role: 'presentation' }, group));
      }
      list.append(h('li', {
        role: 'option', id: `pal-${i}`, 'aria-selected': i === active ? 'true' : 'false',
        onclick: () => go(it), onmousemove: () => { if (active !== i) { active = i; mark(); } },
      }, h('span', {}, it.label, it.sub ? h('span', { class: 'cell-sub' }, it.sub) : null), h('span', { class: 'kind' }, it.kind)));
    });
    if (!results.length) list.append(h('li', { class: 'pal-group', role: 'presentation' }, 'Sonuç yok'));
    mark();
  }
  function mark() {
    list.querySelectorAll('[role=option]').forEach((li) => li.setAttribute('aria-selected', li.id === `pal-${active}` ? 'true' : 'false'));
    input.setAttribute('aria-activedescendant', results.length ? `pal-${active}` : '');
    list.querySelector(`#pal-${active}`)?.scrollIntoView({ block: 'nearest' });
  }
  let seq = 0;
  async function search() {
    const raw = input.value.trim();
    const q = fold(raw);
    const my = ++seq;
    const all = await buildItems(raw);
    if (my !== seq) return; // eski yanıt yeni aramayı ezmesin
    // Arama motorunun bulduğu öğeler (``matched``) yeniden süzülmez: yazım hatası ve önek eşleşmeleri korunur.
    results = (q ? all.filter((it) => it.matched || fold(`${it.label} ${it.sub || ''} ${it.keywords || ''}`).includes(q))
      : all.filter((it) => it.group === 'Sayfalar'))
      .slice(0, 40);
    active = 0;
    paint();
  }
  input.addEventListener('input', search);
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') { ev.preventDefault(); active = Math.min(results.length - 1, active + 1); mark(); }
    if (ev.key === 'ArrowUp') { ev.preventDefault(); active = Math.max(0, active - 1); mark(); }
    if (ev.key === 'Enter' && results[active]) { ev.preventDefault(); go(results[active]); }
  });
  openOverlay(box);
  input.focus();
  search();
}
