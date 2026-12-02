// Son açılan CI'lar (C1.3b): yalnız bu tarayıcıda, kişiye özel kolaylık. Saklama hata verirse (gizli pencere, engelli
// depolama) sessizce boş döner; hiçbir ekran buna dayanmaz.
const KEY = 'evren.recentCis';
const MAX = 8;

export function readRecent() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || '[]');
    return Array.isArray(v) ? v.filter((x) => x && /^[0-9a-f]{32}$/.test(x.sys_id) && typeof x.name === 'string').slice(0, MAX) : [];
  } catch {
    return [];
  }
}

export function rememberCi(ci) {
  if (!ci?.sys_id || !ci.name) return;
  try {
    const list = [{ sys_id: ci.sys_id, name: String(ci.name).slice(0, 120), class_label: String(ci.class_label || '').slice(0, 80) },
      ...readRecent().filter((x) => x.sys_id !== ci.sys_id)].slice(0, MAX);
    localStorage.setItem(KEY, JSON.stringify(list));
  } catch { /* depolama yok: önemli değil */ }
}
