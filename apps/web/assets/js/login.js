// Yerel giriş sayfası (C1.2, ADR-0083). Entra kurulumunda /auth/login kimlik sağlayıcıya yönlendirir; bu sayfa
// yalnız yerel modda kullanılır. Parola tarayıcıda saklanmaz; istek gövdesiyle bir kez gönderilir.
import { append } from './lib/dom.js';
import { icon } from './lib/icons.js';

const $ = (id) => document.getElementById(id);
let needsNew = false;

function showError(text, details = []) {
  const box = $('loginError');
  box.textContent = text;
  if (details.length) {
    const ul = document.createElement('ul');
    for (const d of details) {
      const li = document.createElement('li');
      li.textContent = d;
      ul.append(li);
    }
    box.append(ul);
  }
  box.hidden = false;
}

function askNewPassword(message) {
  needsNew = true;
  $('newPasswordBox').hidden = false;
  $('newPassword').required = true;
  $('newPassword2').required = true;
  $('loginSubmit').textContent = 'Parolayı belirle ve giriş yap';
  $('loginError').hidden = true;   // açıklama yeni parola kutusunun üstünde (message: sunucunun aynı uyarısı)
  $('newPasswordHelp').dataset.reason = message;
  $('newPassword').focus();
}

async function submit(ev) {
  ev.preventDefault();
  const box = $('loginError');
  box.hidden = true;
  box.className = 'notice bad';
  const username = $('username').value.trim();
  const password = $('password').value;
  if (!username || !password) {
    showError('Kullanıcı adı ve parola gerekli.');
    (username ? $('password') : $('username')).focus();
    return;
  }
  const body = { username, password };
  if (needsNew) {
    const a = $('newPassword').value;
    if (a.length < 12) { showError('Yeni parola en az 12 karakter olmalı.'); $('newPassword').focus(); return; }
    if (a !== $('newPassword2').value) { showError('Yeni parolalar aynı değil.'); $('newPassword2').focus(); return; }
    body.new_password = a;
  }
  const button = $('loginSubmit');
  button.disabled = true;
  try {
    const res = await fetch('/auth/local/login', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-Evren-Request': '1' },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => null);
    if (res.ok) { location.replace('/'); return; }
    const err = data?.error || {};
    if (res.status === 409 && err.code === 'parola_degisimi_gerekli') { askNewPassword(err.message); return; }
    const details = (err.details || []).map((d) => d.sorun || d.kural).filter(Boolean);
    showError(err.message || `Giriş yapılamadı (HTTP ${res.status}).`, res.status === 422 ? [] : details);
    if (res.status === 422) $('newPassword').focus();
    else $('password').select();
  } catch {
    showError('Sunucuya ulaşılamadı; bağlantınızı denetleyip yeniden deneyin.');
  } finally {
    button.disabled = false;
  }
}

async function start() {
  append($('loginMark'), icon('orbit'));
  $('loginForm').addEventListener('submit', submit);
  const backend = await fetch('/content/backend.json', { cache: 'no-store' }).then((r) => r.json()).catch(() => null);
  if (!backend || backend.mode !== 'api') {
    $('loginSub').textContent = 'Bu önizlemede oturum açılmaz; uygulamaya doğrudan gidin.';
    $('loginForm').hidden = true;
    const a = document.createElement('a');
    a.href = '/';
    a.textContent = 'Uygulamaya git';
    $('loginSub').after(a);
    return;
  }
  if (backend.auth_mode !== 'local') { location.replace('/auth/login'); return; }
  const me = await fetch('/api/v1/me', { credentials: 'same-origin', cache: 'no-store' }).catch(() => null);
  if (me?.ok) { location.replace('/'); return; }
  $('username').focus();
}

start();
