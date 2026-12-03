// Kullanıcılar ve roller (U8.3, ADR-0034, F1-10): kişiler, gruplar, rol–yetki matrisi ve yetki geçmişi tek sayfada.
// Koşullu izinler (ABAC; S1.6, ADR-0054): koşul cümlesi, düzenleyici ve kişiye göre prova; kaydetme gerekçelidir.
// Rol verme ve geri alma gerekçelidir; yetkili roller süreli verilir; kimse kendine rol veremez; görevler ayrılığı
// API'de denetlenir, arayüz çatışmayı önceden söyler. Atamalar her istekte okunur: verilen rol hemen geçerli olur.
import { h, append, clear, dataTable, formatDate, formatDateTime, fromIstanbulInput, kv, pill, section, tabs } from '../lib/dom.js';
import { closeDetail, closeOverlay, dialog, openDetail, setHeader, toast } from '../lib/shell.js';
import {
  backend, iamBindGroup, iamCondition, iamConditionPreview, iamConditionSave, iamCreatePerson, iamEvents, iamGrant,
  iamGroups, iamLoginActive, iamLoginIssue, iamPeople, iamPerson, iamRevoke, iamRoles, iamUpdatePerson,
} from '../lib/data.js';

const SOURCE_TR = { servicenow: 'ServiceNow', entra: 'Entra', evren: 'Evren' };
const TABS = [['kisiler', 'Kişiler'], ['gruplar', 'Gruplar'], ['roller', 'Roller ve yetkiler'], ['gecmis', 'Yetki geçmişi']];
const SYSID = /^[0-9a-f]{32}$/;

function rolePill(a) {
  const tone = a.expired ? 'neutral' : a.elevated ? 'warn' : 'good';
  const extra = a.via === 'group' ? ` · ${a.group} grubu` : a.expires_at ? ` · ${formatDate(a.expires_at.slice(0, 10))}'e kadar` : '';
  return pill(`${a.label_tr}${extra}`, tone);
}

function until(a) {
  if (!a.expires_at) return 'Süresiz';
  return a.expired ? `Süresi doldu (${formatDateTime(a.expires_at)})` : `${formatDateTime(a.expires_at)} tarihine kadar`;
}

function fieldError(box, message) {
  clear(box).append(h('div', { class: 'notice bad', role: 'alert' }, message));
}

/** Doğrulama hatasını alana göre Türkçe açıklar (sunucu girdi değerini yansıtmaz, yalnızca alan adını verir). */
function explain(err, fields) {
  if (err.code !== 'gecersiz_istek') return err.message;
  const hit = err.details.map((d) => fields[String(d.field || '').split('.').pop()]).find(Boolean);
  return hit || 'Alanları kontrol edin.';
}

function requireText(input, min, box, message) {
  if (input.value.trim().length >= min) return true;
  input.setAttribute('aria-invalid', 'true');
  fieldError(box, message);
  input.focus();
  return false;
}

function enterSubmits(inputs, button, errorBox = null) {
  for (const el of inputs) {
    el.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); button.click(); } });
    el.addEventListener('input', () => { el.removeAttribute('aria-invalid'); if (errorBox) clear(errorBox); });
  }
}

const isoDay = (d) => d.toISOString().slice(0, 10);

/** Rol ver penceresi. target: {type, sys_id, name, roles: mevcut roller}. */
function openGrantDialog(meta, target, onDone) {
  const current = new Set((target.roles || []).filter((a) => !a.expired).map((a) => a.role));
  const options = meta.roles.filter((r) => !r.machine);
  const role = h('select', { id: 'grantRole', 'aria-describedby': 'grantRoleInfo' },
    h('option', { value: '' }, '— rol seçin —'), options.map((r) => h('option', { value: r.name }, r.label_tr + (r.elevated ? ' (yetkili, süreli)' : ''))));
  const info = h('div', { id: 'grantRoleInfo', 'aria-live': 'polite' });
  const expiry = h('input', { type: 'date', id: 'grantExpiry', 'aria-describedby': 'grantExpiryHelp' });
  const expiryHelp = h('p', { class: 'muted small', id: 'grantExpiryHelp' }, 'Boş bırakılırsa süresizdir. Süre dolunca rol kendiliğinden düşer.');
  const why = h('input', { type: 'text', id: 'grantWhy', maxlength: '500', placeholder: 'Ör. TALEP-1234: ekip değişikliği, Veri Yönetimi birimi',
    'aria-describedby': 'grantWhyHelp' });
  const error = h('div', { id: 'grantError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'grantSend' }, 'Rolü ver');
  const today = new Date();
  let limitDays = 730;
  /** Seçilen günün sonu (İstanbul), sınırı aşıyorsa sınırın bir dakika öncesi (ör. break-glass: en çok 24 saat). */
  const expiresAt = () => {
    if (!expiry.value) return null;
    const end = new Date(fromIstanbulInput(`${expiry.value}T23:59`));
    const cap = new Date(Date.now() + limitDays * 86400000 - 60000);
    return (end > cap ? cap : end).toISOString();
  };

  function describe() {
    const r = options.find((x) => x.name === role.value);
    clear(info);
    clear(error);
    send.disabled = false;
    if (!r) { expiry.required = false; return; }
    limitDays = r.elevated ? (meta.policy.break_glass_max_days[r.name] || meta.policy.elevated_max_days) : 730;
    const limit = limitDays;
    expiry.min = isoDay(today);
    expiry.max = isoDay(new Date(today.getTime() + limit * 86400000));
    expiry.required = r.elevated;
    expiryHelp.textContent = r.elevated
      ? `Yetkili rol: bitiş tarihi zorunlu, en çok ${limit} gün.`
      : 'Boş bırakılırsa süresizdir. Süre dolunca rol kendiliğinden düşer.';
    if (r.elevated && !expiry.value) expiry.value = expiry.max;
    const conflicts = r.sod.filter((s) => current.has(s.role));
    const ops = [...new Set(r.permissions.filter((p) => p.effect === 'allow').map((p) => p.operation_tr))];
    append(info, [
      h('p', { class: 'small' }, r.description || ''),
      h('p', { class: 'muted small' }, `Yapabildikleri: ${ops.join(', ') || '—'}`),
      current.has(r.name) ? h('p', { class: 'notice' }, 'Bu rol zaten var: gönderirseniz süresi ve gerekçesi yenilenir.') : null,
      conflicts.length ? h('div', { class: 'notice bad', role: 'alert' }, h('strong', {}, 'Görevler ayrılığı: '),
        conflicts.map((c) => `${c.label_tr} rolüyle birleşemez (${c.description}).`).join(' '),
        ' Önce o rolü geri alın veya başka birine verin.') : null]);
    send.disabled = conflicts.length > 0;  // sunucu da reddeder; boşuna istek gönderilmez
  }
  role.addEventListener('change', describe);
  send.addEventListener('click', async () => {
    clear(error);
    if (!role.value) { fieldError(error, 'Bir rol seçin.'); role.focus(); return; }
    if (expiry.required && !expiry.value) { fieldError(error, 'Yetkili rol için bitiş tarihi seçin.'); expiry.focus(); return; }
    if (!requireText(why, meta.policy.min_text, error, `Gerekçe en az ${meta.policy.min_text} karakter olmalı (talep numarası ve neden).`)) return;
    send.disabled = true;
    try {
      const res = await iamGrant({ principal_type: target.type, target: target.sys_id, role: role.value,
        expires_at: expiresAt(), justification: why.value.trim() });
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      fieldError(error, err.message);
    }
  });
  enterSubmits([why, expiry], send, error);
  dialog({
    title: `Rol ver: ${target.name}`,
    body: [
      h('label', { class: 'field', for: 'grantRole' }, 'Rol'), role, info,
      h('label', { class: 'field', for: 'grantExpiry' }, 'Bitiş tarihi'), expiry, expiryHelp,
      h('label', { class: 'field', for: 'grantWhy' }, 'Gerekçe'), why,
      h('p', { class: 'muted small', id: 'grantWhyHelp' }, 'Gerekçe ve sizin adınız yetki geçmişine yazılır; denetçi görür.'),
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: role,
  });
}

/** Yerel giriş durumu (ADR-0083): ``login`` alanı yalnız yerel kurulumda gelir (null: hesap yok). */
function loginPill(r) {
  if (!r.active) return pill('Pasif', 'neutral');
  if (r.login === undefined) return r.can_sign_in ? pill('Girebilir', 'good') : pill('Entra kimliği yok', 'warn');
  if (!r.login) return pill('Giriş hesabı yok', 'warn');
  if (!r.login.active) return pill('Giriş kapalı', 'neutral');
  if (r.login.locked) return pill('Kilitli', 'bad');
  return r.login.must_change ? pill('İlk giriş bekliyor', 'warn') : pill('Girebilir', 'good');
}

function openLoginIssue(person, onDone) {
  const reset = !!person.login;
  const send = h('button', { class: 'btn', type: 'button', id: 'loginIssueSend' }, reset ? 'Parolayı sıfırla' : 'Hesabı aç');
  const error = h('div', { id: 'loginIssueError' });
  send.addEventListener('click', async () => {
    send.disabled = true;
    try {
      const res = await iamLoginIssue(person.sys_id);
      const code = h('p', { class: 'temp-password', id: 'tempPassword' }, res.temporary_password);
      const copy = h('button', { class: 'btn secondary', type: 'button', id: 'tempCopy', onclick: async () => {
        try { await navigator.clipboard.writeText(res.temporary_password); toast('Geçici parola kopyalandı.'); } catch { toast('Kopyalanamadı; elle seçin.'); }
      } }, 'Kopyala');
      closeOverlay();
      dialog({
        title: `Geçici parola: ${person.name}`,
        body: [h('p', {}, `Kullanıcı adı: `, h('strong', {}, res.username)), code,
          h('p', { class: 'notice warn' }, 'Bu parola bir daha gösterilmez. Kişiye güvenli bir yoldan iletin (e-postayla göndermeyin); ilk girişte kendi parolasını belirler.')],
        footer: [copy, h('button', { class: 'btn', type: 'button', id: 'tempDone', onclick: closeOverlay }, 'Tamam')],
        focus: copy, onClose: onDone,
      });
    } catch (err) {
      send.disabled = false;
      fieldError(error, err.message);
    }
  });
  dialog({
    title: reset ? `Parolayı sıfırla: ${person.name}` : `Giriş hesabı aç: ${person.name}`,
    body: [h('p', {}, reset
      ? 'Yeni bir geçici parola üretilir; kişinin açık oturumları kapanır, kilit kalkar ve ilk girişte kendi parolasını belirler.'
      : `${person.user_name} kullanıcı adıyla yerel giriş hesabı açılır ve geçici parola üretilir. Rolleri bu ekrandan verirsiniz.`),
    error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: send,
  });
}

function openLoginActive(meta, person, onDone) {
  const enable = !person.login.active;
  const why = h('input', { type: 'text', id: 'loginWhy', maxlength: '500', placeholder: 'Ör. görev değişti, TALEP-5678' });
  const error = h('div', { id: 'loginActiveError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'loginActiveSend' }, enable ? 'Girişi aç' : 'Girişi kapat');
  send.addEventListener('click', async () => {
    if (!requireText(why, meta.policy.min_text, error, `Gerekçe en az ${meta.policy.min_text} karakter olmalı.`)) return;
    send.disabled = true;
    try {
      const res = await iamLoginActive(person.sys_id, enable, why.value.trim());
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      fieldError(error, err.message);
    }
  });
  enterSubmits([why], send, error);
  dialog({
    title: enable ? `Girişi aç: ${person.name}` : `Girişi kapat: ${person.name}`,
    body: [h('p', {}, enable ? 'Kişi mevcut parolasıyla yeniden girebilir.'
      : 'Kişinin açık oturumları hemen kapanır; hesap silinmez, rolleri yerinde kalır.'),
    h('label', { class: 'field', for: 'loginWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: why,
  });
}

function openRevokeDialog(meta, target, assignment, onDone) {
  const why = h('input', { type: 'text', id: 'revokeWhy', maxlength: '500', placeholder: 'Ör. görev değişti, TALEP-5678' });
  const error = h('div', { id: 'revokeError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'revokeSend' }, 'Geri al');
  send.addEventListener('click', async () => {
    if (!requireText(why, meta.policy.min_text, error, `Gerekçe en az ${meta.policy.min_text} karakter olmalı.`)) return;
    send.disabled = true;
    try {
      const res = await iamRevoke({ principal_type: target.type, target: target.sys_id, role: assignment.role, reason: why.value.trim() });
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      fieldError(error, err.message);
    }
  });
  enterSubmits([why], send, error);
  dialog({
    title: `Rolü geri al: ${assignment.label_tr}`,
    body: [h('p', {}, `${target.name} bu rolü bir sonraki işleminde kaybeder.`),
      h('label', { class: 'field', for: 'revokeWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: why,
  });
}

function openAddDialog(meta, onDone) {
  const user = h('input', { type: 'text', id: 'newUser', maxlength: '120', autocomplete: 'off', placeholder: 'ayse.demir@kurum.com.tr',
    'aria-describedby': 'newUserHelp' });
  const name = h('input', { type: 'text', id: 'newName', maxlength: '120', placeholder: 'Ayşe Demir' });
  const email = h('input', { type: 'email', id: 'newEmail', maxlength: '254', placeholder: 'ayse.demir@kurum.com.tr' });
  const oid = h('input', { type: 'text', id: 'newOid', maxlength: '36', autocomplete: 'off', placeholder: 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx',
    'aria-describedby': 'newOidHelp' });
  const error = h('div', { id: 'newError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'newSend' }, 'Kişiyi ekle');
  send.addEventListener('click', async () => {
    clear(error);
    if (!requireText(user, 2, error, 'Kullanıcı adı zorunludur.') || !requireText(name, 2, error, 'Ad soyad zorunludur.')) return;
    send.disabled = true;
    try {
      const res = await iamCreatePerson({ user_name: user.value.trim(), name: name.value.trim(),
        email: email.value.trim() || null, entra_oid: oid.value.trim() || null });
      closeOverlay();
      toast(res.message);
      onDone(res.sys_id);
    } catch (err) {
      send.disabled = false;
      fieldError(error, explain(err, { entra_oid: 'Entra nesne kimliği GUID biçiminde olmalı (ör. 1b2c3d4e-…).',
        user_name: 'Kullanıcı adı 2–120 karakter olmalı.', name: 'Ad soyad 2–120 karakter olmalı.' }));
    }
  });
  enterSubmits([user, name, email, oid], send, error);
  dialog({
    title: 'Kişi ekle',
    body: [
      h('p', { class: 'muted small' }, 'ServiceNow veya Entra eşitlemesinde henüz olmayan bir kişi için. Kişi önce eklenir, sonra rol verilir.'),
      h('label', { class: 'field', for: 'newUser' }, 'Kullanıcı adı (zorunlu)'), user,
      h('p', { class: 'muted small', id: 'newUserHelp' }, 'Kişinin Entra\'daki oturum adı.'),
      h('label', { class: 'field', for: 'newName' }, 'Ad soyad (zorunlu)'), name,
      h('label', { class: 'field', for: 'newEmail' }, 'E-posta'), email,
      h('label', { class: 'field', for: 'newOid' }, 'Entra nesne kimliği'), oid,
      h('p', { class: 'muted small', id: 'newOidHelp' }, meta.policy.principal_key === 'entra_oid'
        ? 'Kişinin Evren\'e girebilmesi ve rol alabilmesi için gerekir (Entra yönetim merkezinde "Object ID").'
        : 'Geliştirme ortamında rol kullanıcı adına verilir; canlı kurulumda bu kimlik gerekir.'),
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: user,
  });
}

function openEditDialog(meta, person, onDone) {
  const own = person.source === 'evren';
  const dataEditable = own && meta.person_entry; // ad ve e-posta: Entra kipinde kurum dizininde değişir
  const name = h('input', { type: 'text', id: 'editName', maxlength: '120', value: person.name || '' });
  const email = h('input', { type: 'email', id: 'editEmail', maxlength: '254', value: person.email || '' });
  const oid = h('input', { type: 'text', id: 'editOid', maxlength: '36', value: person.entra_oid || '', autocomplete: 'off' });
  const active = h('input', { type: 'checkbox', id: 'editActive', checked: person.active });
  const why = h('input', { type: 'text', id: 'editWhy', maxlength: '500', placeholder: 'Ör. İK bildirimi İK-42; Entra eşlemesi TALEP-7',
    'aria-describedby': 'editWhyHelp' });
  const error = h('div', { id: 'editError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'editSend' }, 'Kaydet');
  send.addEventListener('click', async () => {
    clear(error);
    const body = {};
    if (own) {
      if (dataEditable && name.value.trim() !== (person.name || '')) body.name = name.value.trim();
      if (dataEditable && email.value.trim() !== (person.email || '')) body.email = email.value.trim();
      if (active.checked !== person.active) body.active = active.checked;
    }
    const newOid = oid.value.trim();
    if (newOid !== (person.entra_oid || '')) {
      if (newOid) body.entra_oid = newOid; else body.clear_entra_oid = true;
    }
    if (!Object.keys(body).length) { fieldError(error, 'Değişiklik yok.'); return; }
    const needsWhy = 'entra_oid' in body || body.clear_entra_oid || body.active === false;
    if (needsWhy && !requireText(why, meta.policy.min_text, error,
      `Entra kimliği değişikliği ve pasifleştirme için en az ${meta.policy.min_text} karakterlik gerekçe yazın.`)) return;
    if (why.value.trim()) body.reason = why.value.trim();
    send.disabled = true;
    try {
      const res = await iamUpdatePerson(person.sys_id, body);
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      fieldError(error, explain(err, { entra_oid: 'Entra nesne kimliği GUID biçiminde olmalı.', name: 'Ad soyad 2–120 karakter olmalı.' }));
    }
  });
  enterSubmits([name, email, oid, why], send, error);
  dialog({
    title: `Kişiyi düzenle: ${person.name}`,
    body: [
      own ? null : h('p', { class: 'notice' }, `Bu kişi ${SOURCE_TR[person.source] || person.source}'dan geliyor: ad, e-posta ve durum orada değişir. Burada yalnızca Entra nesne kimliği bağlanır; dizin eşitlemesi açılınca kişi kimliğiyle dizine devralınır.`),
      own && !dataEditable ? h('p', { class: 'notice', id: 'editLegacy' }, 'Kişinin yetkili kaynağı kurum dizinidir (Entra ID): ad ve e-posta orada değişir. Bu kayıt kural değişmeden önce Evren\'de açılmıştı; Entra nesne kimliğini bağlayın ya da pasifleştirin.') : null,
      dataEditable ? [h('label', { class: 'field', for: 'editName' }, 'Ad soyad'), name, h('label', { class: 'field', for: 'editEmail' }, 'E-posta'), email] : null,
      h('label', { class: 'field', for: 'editOid' }, 'Entra nesne kimliği'), oid,
      own ? h('label', { class: 'check', for: 'editActive' }, active, ' Etkin (pasifleşen kişinin doğrudan rolleri geri alınır)') : null,
      h('label', { class: 'field', for: 'editWhy' }, 'Gerekçe'), why,
      h('p', { class: 'muted small', id: 'editWhyHelp' }, 'Entra kimliği değişince eski kimliğe verilmiş roller geri alınır; yeniden verin.'),
      error,
    ],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: own ? name : oid,
  });
}

function openBindDialog(meta, group, onDone) {
  const gid = h('input', { type: 'text', id: 'bindGid', maxlength: '36', value: group.entra_group_id || '', autocomplete: 'off',
    placeholder: 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx' });
  const why = h('input', { type: 'text', id: 'bindWhy', maxlength: '500', placeholder: 'Ör. Entra grubu eşlemesi, TALEP-12' });
  const error = h('div', { id: 'bindError' });
  const send = h('button', { class: 'btn', type: 'button', id: 'bindSend' }, 'Kaydet');
  send.addEventListener('click', async () => {
    if (!requireText(why, meta.policy.min_text, error, `Gerekçe en az ${meta.policy.min_text} karakter olmalı.`)) return;
    send.disabled = true;
    try {
      const res = await iamBindGroup(group.sys_id, { entra_group_id: gid.value.trim() || null, reason: why.value.trim() });
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      send.disabled = false;
      fieldError(error, explain(err, { entra_group_id: 'Entra grup kimliği GUID biçiminde olmalı.' }));
    }
  });
  enterSubmits([gid, why], send, error);
  dialog({
    title: `Entra grubunu bağla: ${group.name}`,
    body: [h('p', { class: 'muted small' }, 'Grup rolleri Entra grup kimliğine verilir; grubun üyeleri oturum açınca rolü alır.'),
      h('label', { class: 'field', for: 'bindGid' }, 'Entra grup kimliği'), gid,
      h('label', { class: 'field', for: 'bindWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), send],
    focus: gid,
  });
}

// Koşullu izin düzenleyicisi (ABAC; S1.6, ADR-0054) ------------------------------------------------------------
const VALUE_KINDS = { in: [['const', 'Sabit değerler'], ['$user.groups', 'Kişinin grupları']],
  eq: [['const', 'Sabit değer'], ['$user.sys_id', 'Kişinin kendisi'], ['$user.department', 'Kişinin departmanı']] };
VALUE_KINDS.not_in = VALUE_KINDS.in;
VALUE_KINDS.ne = VALUE_KINDS.eq;
const NO_VALUE = new Set(['empty', 'not_empty']);
const MAX_LEAVES = 10;

/** Düz koşul (tek karşılaştırma veya tek düzey hepsi/biri) düzenlenir; iç içe koşul yalnızca gösterilir. */
function flatten(cond) {
  const leaf = (c) => c && typeof c.field === 'string';
  if (leaf(cond)) return { join: 'all', rows: [cond] };
  const join = Array.isArray(cond.all) ? 'all' : Array.isArray(cond.any) ? 'any' : null;
  if (!join || !cond[join].every(leaf)) return null;
  return { join, rows: cond[join] };
}

function rowState(c) {
  const v = c.value;
  const kind = typeof v === 'string' && v.startsWith('$user.') ? v : 'const';
  return { field: c.field, op: c.op, kind, value: kind === 'const' ? v : undefined };
}

async function openConditionDialog(perm, onDone) {
  let ed;
  try { ed = await iamCondition(perm.sys_id); } catch (err) { toast(err.message); return; }
  const fields = new Map(ed.fields.map((f) => [f.name, f]));
  const flat = flatten(ed.condition);
  const editable = ed.editable && flat !== null;
  const state = flat ? { join: flat.join, rows: flat.rows.map(rowState) } : null;
  let groups = null;
  const error = h('div', { id: 'condError' });
  const rowsBox = h('div', { id: 'condRows', class: 'cond-rows' });
  const result = h('div', { id: 'condPreview', 'aria-live': 'polite' });

  const needsGroups = () => state.rows.some((r) => r.kind === 'const' && fields.get(r.field)?.reference === 'sys_user_group');
  async function ensureGroups() {
    if (groups || !needsGroups()) return;
    groups = (await iamGroups()).items.filter((g) => g.active);
  }

  function valueControl(r, i) {
    const f = fields.get(r.field) || { type: 'string' };
    const multi = r.op === 'in' || r.op === 'not_in';
    const label = `${i + 1}. koşulun değeri`;
    const options = f.choices ? f.choices : f.reference === 'sys_user_group' && groups ? groups.map((g) => ({ value: g.sys_id, label: g.name })) : null;
    if (options) {
      const chosen = new Set((Array.isArray(r.value) ? r.value : [r.value]).map(String));
      const sel = h('select', { id: `condValue${i}`, 'aria-label': label, ...(multi ? { multiple: 'multiple', size: '4' } : {}) },
        multi ? null : h('option', { value: '' }, '— seçin —'),
        options.map((o) => h('option', { value: o.value, ...(chosen.has(String(o.value)) ? { selected: 'selected' } : {}) }, o.label)));
      sel.addEventListener('change', () => {
        r.value = multi ? [...sel.selectedOptions].map((o) => o.value) : sel.value;
        clear(error);
      });
      return sel;
    }
    if (f.type === 'boolean') {
      const sel = h('select', { id: `condValue${i}`, 'aria-label': label },
        [['true', 'Evet'], ['false', 'Hayır']].map(([v, t]) => h('option', { value: v, ...(String(r.value) === v ? { selected: 'selected' } : {}) }, t)));
      if (r.value === undefined) r.value = true;
      sel.addEventListener('change', () => { r.value = sel.value === 'true'; });
      return sel;
    }
    const shown = Array.isArray(r.value) ? r.value.join(', ') : r.value ?? '';
    const input = h('input', { type: 'text', id: `condValue${i}`, 'aria-label': label, maxlength: '2000', value: String(shown),
      placeholder: multi ? 'Virgülle ayırın' : 'Değer' });
    input.addEventListener('input', () => {
      const parts = input.value.split(',').map((x) => x.trim()).filter(Boolean);
      const num = (x) => (f.type === 'integer' || f.type === 'decimal') && x !== '' && !Number.isNaN(Number(x)) ? Number(x) : x;
      r.value = multi ? parts.map(num) : num(input.value.trim());
      clear(error);
    });
    return input;
  }

  function paint() {
    clear(rowsBox);
    state.rows.forEach((r, i) => {
      const field = h('select', { id: `condField${i}`, 'aria-label': `${i + 1}. koşulun alanı` },
        ed.fields.map((f) => h('option', { value: f.name, ...(f.name === r.field ? { selected: 'selected' } : {}) }, f.label)));
      field.addEventListener('change', async () => { r.field = field.value; r.value = undefined; await ensureGroups(); paint(); });
      const op = h('select', { id: `condOp${i}`, 'aria-label': `${i + 1}. koşulun işlemi` },
        ed.ops.map((o) => h('option', { value: o.id, ...(o.id === r.op ? { selected: 'selected' } : {}) }, o.label)));
      op.addEventListener('change', () => {
        const wasMulti = r.op === 'in' || r.op === 'not_in';
        r.op = op.value;
        const isMulti = r.op === 'in' || r.op === 'not_in';
        if (wasMulti !== isMulti) { r.kind = 'const'; r.value = undefined; }
        paint();
      });
      const parts = [field, op];
      if (!NO_VALUE.has(r.op)) {
        const kinds = VALUE_KINDS[r.op];
        if (!kinds.some(([k]) => k === r.kind)) r.kind = 'const';
        const kind = h('select', { id: `condKind${i}`, 'aria-label': `${i + 1}. koşulun değer türü` },
          kinds.map(([k, t]) => h('option', { value: k, ...(k === r.kind ? { selected: 'selected' } : {}) }, t)));
        kind.addEventListener('change', async () => { r.kind = kind.value; r.value = undefined; await ensureGroups(); paint(); });
        parts.push(kind);
        if (r.kind === 'const') parts.push(valueControl(r, i));
      }
      const remove = h('button', { class: 'btn ghost small', type: 'button', 'aria-label': `${i + 1}. koşulu kaldır`,
        ...(state.rows.length === 1 ? { disabled: 'disabled' } : {}) }, 'Kaldır');
      remove.addEventListener('click', () => { state.rows.splice(i, 1); paint(); document.getElementById(`condField${Math.max(0, i - 1)}`)?.focus(); });
      rowsBox.append(h('div', { class: 'cond-row' }, parts, remove));
    });
  }

  function current() {
    const leaf = (r) => {
      const o = { field: r.field, op: r.op };
      if (!NO_VALUE.has(r.op)) o.value = r.kind === 'const' ? r.value : r.kind;
      return o;
    };
    const missing = state.rows.findIndex((r) => !NO_VALUE.has(r.op) && r.kind === 'const'
      && (r.value === undefined || r.value === '' || (Array.isArray(r.value) && !r.value.length)));
    if (missing >= 0) {
      fieldError(error, `${missing + 1}. koşulun değerini girin.`);
      document.getElementById(`condValue${missing}`)?.focus();
      return null;
    }
    return state.rows.length === 1 ? leaf(state.rows[0]) : { [state.join]: state.rows.map(leaf) };
  }

  const info = [
    h('p', {}, h('strong', {}, `${ed.role_tr} · ${ed.resource_tr} · ${ed.operation_tr}`)),
    kv([['Bugünkü koşul', ed.condition_tr],
      ...(ed.operation === 'write' ? [['Yazılabilen alanlar', ed.write_fields_tr ? ed.write_fields_tr.join(', ') : 'İznin bütün alanları']] : []),
      ['Görebildiği alanlar', `${ed.max_sensitivity_tr} hassasiyetine kadar`]]),
  ];
  if (!editable) {
    dialog({ title: 'Koşullu izin', body: [...info,
      h('div', { class: 'notice', role: 'note', id: 'condBlocked' },
        ed.blocked || (flat === null ? 'İç içe koşul burada düzenlenmez; yetki yöneticisi API ile düzenler.' : 'Salt okunur.'))],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Kapat')] });
    return;
  }
  await ensureGroups();
  const join = h('select', { id: 'condJoin', 'aria-label': 'Koşullar nasıl birleşir' },
    h('option', { value: 'all', ...(state.join === 'all' ? { selected: 'selected' } : {}) }, 'Hepsi sağlanmalı (ve)'),
    h('option', { value: 'any', ...(state.join === 'any' ? { selected: 'selected' } : {}) }, 'En az biri sağlanmalı (veya)'));
  join.addEventListener('change', () => { state.join = join.value; });
  const add = h('button', { class: 'btn secondary small', type: 'button', id: 'condAdd' }, 'Karşılaştırma ekle');
  add.addEventListener('click', () => {
    if (state.rows.length >= MAX_LEAVES) { fieldError(error, `En çok ${MAX_LEAVES} karşılaştırma.`); return; }
    state.rows.push({ field: ed.fields[0].name, op: 'eq', kind: 'const', value: undefined });
    paint();
    document.getElementById(`condField${state.rows.length - 1}`)?.focus();
  });
  let people = [];
  try { people = (await iamPeople({ limit: 200 })).items; } catch { people = []; }
  const person = h('select', { id: 'condPerson', 'aria-label': 'Prova için kişi' },
    h('option', { value: '' }, '— kişi seçin —'), people.map((p) => h('option', { value: p.sys_id }, p.name)));
  const tryBtn = h('button', { class: 'btn secondary', type: 'button', id: 'condTry' }, 'Prova');
  tryBtn.addEventListener('click', async () => {
    const cond = current();
    if (!cond) return;
    tryBtn.disabled = true;
    try {
      const pv = await iamConditionPreview(perm.sys_id, { condition: cond, person: person.value || null });
      const who = pv.person ? pv.person.name : 'kişi seçilmeden (kişi nitelikleri boş)';
      clear(result).append(h('div', { class: 'notice success', role: 'status' },
        h('div', {}, h('strong', {}, 'Yeni koşul: '), pv.condition_tr),
        h('div', {}, `${who}: ${pv.matched} / ${pv.total} CI koşulu sağlar.`),
        pv.sample.length ? h('div', { class: 'cell-sub' }, `Örnek: ${pv.sample.join(', ')}`) : null));
    } catch (err) {
      fieldError(error, err.message);
    } finally {
      tryBtn.disabled = false;
    }
  });
  const why = h('input', { type: 'text', id: 'condWhy', maxlength: '500', placeholder: 'Ör. TALEP-5678: yalnızca üretim dışı' });
  const save = h('button', { class: 'btn', type: 'button', id: 'condSave' }, 'Kaydet');
  save.addEventListener('click', async () => {
    const cond = current();
    if (!cond || !requireText(why, ed.min_text, error, `Gerekçe en az ${ed.min_text} karakter olmalı.`)) return;
    save.disabled = true;
    try {
      const res = await iamConditionSave(perm.sys_id, { condition: cond, reason: why.value.trim() });
      closeOverlay();
      toast(res.message);
      onDone();
    } catch (err) {
      save.disabled = false;
      fieldError(error, err.message);
    }
  });
  enterSubmits([why], save, error);
  paint();
  dialog({
    title: 'Koşulu düzenle', wide: true,
    body: [...info,
      h('p', { class: 'muted small' }, 'İzin yalnızca koşulu sağlayan CI\'larda geçerlidir. Kişinin grupları ServiceNow grup üyeliklerinden ve Entra gruplarından gelir; kişi kaydı yoksa koşul sağlanmaz. Koşul kaldırılamaz.'),
      h('div', { class: 'cond-head' }, h('label', { class: 'field', for: 'condJoin' }, 'Birleşim'), join), rowsBox, add,
      h('div', { class: 'cond-try' }, h('label', { class: 'field', for: 'condPerson' }, 'Prova: bu kişi hangi CI\'larda?'), person, tryBtn), result,
      h('label', { class: 'field', for: 'condWhy' }, 'Gerekçe'), why, error],
    footer: [h('button', { class: 'btn secondary', type: 'button', onclick: closeOverlay }, 'Vazgeç'), save],
    focus: rowsBox.querySelector('select') || join,
  });
}

function eventList(items) {
  if (!items.length) return h('p', { class: 'muted small' }, 'Kayıt yok.');
  return h('ul', { class: 'mini' }, items.map((e) => h('li', {},
    h('div', { class: 'pills' }, pill(e.action_tr, e.action === 'role_delete' ? 'bad' : e.action === 'role_insert' ? 'good' : 'neutral'),
      e.role_tr ? pill(e.role_tr, 'neutral') : null),
    h('div', { class: 'cell-sub' }, `${formatDateTime(e.at)} · ${e.actor}`),
    e.justification ? h('div', { class: 'small' }, `Gerekçe: ${e.justification}`) : null,
    e.reason ? h('div', { class: 'small' }, `Gerekçe: ${e.reason}`) : null)));
}

export async function renderUsers(view, param) {
  const { mode, me } = await backend();
  const head = { title: 'Kullanıcılar ve Roller',
    sub: 'Kim Evren\'de ne yapabilir.',
    crumbs: [['Yönetim', '#/yonetim'], ['Kullanıcılar ve Roller']] };
  if (mode !== 'api') {
    setHeader(head);
    view.append(h('div', { class: 'notice', role: 'note' }, h('strong', {}, 'Demo modu. '),
      'Kullanıcı ve rol yönetimi canlı API ile çalışır. Rollerin ne yaptığı Yönetim Paneli\'ndeki görevlerde ve kılavuzda anlatılır.'));
    return {};
  }
  if (!me.can.iam_read) {
    setHeader(head);
    view.append(h('div', { class: 'notice warn', role: 'note' }, 'Bu sayfayı Yetki yöneticisi ve Denetçi görür. Rol için yetki yöneticinize başvurun.'));
    return {};
  }
  const meta = await iamRoles();
  const admin = meta.can_admin;
  // Kural 13 (ADR-0098): Entra kipinde kişi kurum dizininden gelir; "Kişi ekle" yalnız yerel giriş ve geliştirmede
  const addBtn = admin && meta.person_entry ? h('button', { class: 'btn', type: 'button', id: 'iamAdd', onclick: () => openAddDialog(meta, (id) => {
    show('kisiler').then(() => openPerson(id));
  }) }, 'Kişi ekle') : null;
  setHeader({ ...head, actions: addBtn ? [addBtn] : [] });

  const tabBox = h('div', { id: 'iamTabs' });
  const body = h('div', { id: 'iamBody' });
  if (!admin) view.append(h('p', { class: 'notice', role: 'note', id: 'iamReadOnly' }, 'Salt okunur: rol verme ve geri alma Yetki yöneticisinindir.'));
  view.append(tabBox, body);
  let active = 'kisiler';
  let filters = { q: '', role: '', status: 'active', expiring: false };
  let reloadList = () => {};

  // Kişiler ----------------------------------------------------------------------------------------------------
  async function peopleTab() {
    const search = h('input', { type: 'search', class: 'searchbar', id: 'iamSearch', placeholder: 'Ad, kullanıcı adı veya e-posta',
      'aria-label': 'Kişi ara', value: filters.q });
    const roleSel = h('select', { id: 'iamRoleFilter', 'aria-label': 'Role göre süz' }, h('option', { value: '' }, 'Bütün roller'),
      meta.roles.map((r) => h('option', { value: r.name, selected: r.name === filters.role }, r.label_tr)));
    const statusSel = h('select', { id: 'iamStatus', 'aria-label': 'Durum' },
      [['active', 'Etkin kişiler'], ['inactive', 'Pasif kişiler'], ['all', 'Hepsi']].map(([v, l]) => h('option', { value: v, selected: v === filters.status }, l)));
    const count = h('span', { class: 'count', id: 'iamCount', 'aria-live': 'polite' });
    const list = h('div', { id: 'iamList' });
    const note = filters.expiring ? h('p', { class: 'notice', id: 'iamExpiring' }, 'Doğrudan verilmiş rolünün süresi 14 gün içinde dolacak kişiler. ',
      h('button', { class: 'linklike', type: 'button', onclick: () => { filters.expiring = false; show('kisiler'); } }, 'Bütün kişileri göster')) : null;
    clear(body).append(note || '', h('div', { class: 'toolbar' }, search, roleSel, statusSel, count), list);
    let timer = null;
    let table = null;
    async function load() {
      const res = await iamPeople(filters);
      count.textContent = `${res.total} kişi${res.more ? ' (ilk 100 gösteriliyor)' : ''}`;
      table = dataTable({
        label: 'Kişiler', idOf: (r) => r.sys_id, selectedId: () => selected,
        empty: filters.q || filters.role ? 'Süzgece uyan kişi yok.'
          : (meta.person_entry ? 'Kişi yok. "Kişi ekle" ile başlayın.' : 'Kişi yok. Kişiler kurum dizininden gelir; Veri sorumlusu referans verisi kaynağını çalıştırır.'),
        columns: [
          { key: 'name', label: 'Kişi', render: (r) => h('div', {}, h('strong', {}, r.name), h('div', { class: 'cell-sub' }, r.user_name)) },
          { key: 'roles', label: 'Roller', sortable: false, render: (r) => r.roles.length
            ? h('div', { class: 'pills' }, r.roles.map(rolePill)) : h('span', { class: 'muted small' }, 'Rol yok') },
          { key: 'source', label: 'Kaynak', render: (r) => SOURCE_TR[r.source] || r.source },
          { key: 'can_sign_in', label: 'Giriş', render: loginPill },
        ],
        rows: res.items, onOpen: (r, tr) => openPerson(r.sys_id, tr),
      });
      clear(list).append(table);
    }
    reloadList = load;
    search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { filters.q = search.value.trim(); load(); }, 250); });
    roleSel.addEventListener('change', () => { filters.role = roleSel.value; load(); });
    statusSel.addEventListener('change', () => { filters.status = statusSel.value; load(); });
    await load();
  }

  let selected = null;
  async function openPerson(id, opener) {
    selected = id;
    if (location.hash !== `#/kullanicilar/${id}`) history.replaceState(null, '', `#/kullanicilar/${id}`);
    let p;
    try { p = await iamPerson(id); } catch (err) { toast(err.message); return; }
    const refresh = async () => { await reloadList(); await openPerson(id); };
    const target = { type: 'user', sys_id: p.sys_id, name: p.name, roles: p.roles };
    const roles = p.roles.length ? h('ul', { class: 'mini', id: 'personRoles' }, p.roles.map((a) => h('li', { dataset: { role: a.role } },
      h('div', { class: 'pills' }, h('strong', {}, a.label_tr), a.elevated ? pill('yetkili', 'warn') : null,
        a.via === 'group' ? pill(`${a.group} grubu yoluyla`, 'neutral') : null, a.expired ? pill('süresi doldu', 'bad') : null),
      h('div', { class: 'cell-sub' }, `${until(a)} · veren: ${a.granted_by} · ${formatDateTime(a.granted_at)}`),
      a.justification ? h('div', { class: 'small' }, `Gerekçe: ${a.justification}`) : null,
      admin && a.via === 'direct' && !p.is_me ? h('button', { class: 'btn ghost small revoke-btn', type: 'button',
        onclick: () => openRevokeDialog(meta, target, a, refresh) }, 'Geri al') : null,
      a.via === 'group' ? h('div', { class: 'muted small' }, 'Grup rolü Gruplar sekmesinden yönetilir.') : null)))
      : h('p', { class: 'muted small', id: 'personRoles' }, 'Rolü yok: Evren\'e girerse hiçbir şey göremez.');
    const footer = [];
    const local = p.login !== undefined;
    if (admin && !p.is_me) {
      if (p.active && (p.can_sign_in || local)) {
        footer.push(h('button', { class: 'btn', type: 'button', id: 'grantOpen', onclick: () => openGrantDialog(meta, target, refresh) }, 'Rol ver'));
      }
      if (local && p.active) {
        footer.push(h('button', { class: 'btn secondary', type: 'button', id: 'loginIssue', onclick: () => openLoginIssue(p, refresh) },
          p.login ? 'Parolayı sıfırla' : 'Giriş hesabı aç'));
        if (p.login) {
          footer.push(h('button', { class: 'btn secondary', type: 'button', id: 'loginToggle', onclick: () => openLoginActive(meta, p, refresh) },
            p.login.active ? 'Girişi kapat' : 'Girişi aç'));
        }
      }
      // Dizinden eşitlenen kişi (ADR-0101): kimlik, ad, e-posta ve durum dizinde değişir; düzenlenecek alan yok
      if (p.source !== 'entra') footer.push(h('button', { class: 'btn secondary', type: 'button', id: 'personEdit', onclick: () => openEditDialog(meta, p, refresh) }, 'Düzenle'));
    }
    openDetail({
      kicker: 'Kişi', title: p.name, opener,
      onClose: () => { selected = null; history.replaceState(null, '', '#/kullanicilar'); },
      body: [
        p.is_me ? h('p', { class: 'notice' }, 'Bu sizsiniz: kendi rollerinizi değiştiremezsiniz; başka bir yetki yöneticisi yapmalı.') : null,
        local && p.active && !p.login ? h('p', { class: 'notice warn', id: 'loginMissing' }, 'Giriş hesabı yok: kişi Evren\'e giremez. "Giriş hesabı aç" geçici parola üretir.') : null,
        local && p.login?.locked ? h('p', { class: 'notice bad' }, 'Hesap art arda hatalı denemeler yüzünden geçici olarak kilitli. "Parolayı sıfırla" kilidi kaldırır.') : null,
        !local && !p.can_sign_in ? h('p', { class: 'notice warn' }, 'Entra nesne kimliği bağlı değil: kişi Evren\'e giremez ve rol alamaz. "Düzenle" ile bağlayın.') : null,
        !p.active ? h('p', { class: 'notice warn' }, 'Pasif kişi: rol verilmez.') : null,
        p.source === 'entra' ? h('p', { class: 'notice', id: 'personDirectory' }, 'Kurum dizininden (Entra ID) eşitleniyor: ad, e-posta, şirket ve durum dizinde değişir; dizinde kapatılan hesap burada da pasifleşir.') : null,
        section('Kişi', kv([['Kullanıcı adı', p.user_name], ['E-posta', p.email || '—'], ['Kaynak', SOURCE_TR[p.source] || p.source],
          ['Şirket', p.company ? (p.customer ? `${p.company} (müşteri)` : p.company) : '—'],
          ['Entra nesne kimliği', p.entra_oid ? h('span', { class: 'mono' }, p.entra_oid) : '—'], ['Durum', p.active ? 'Etkin' : 'Pasif'],
          ...(local ? [['Yerel giriş', loginPill(p)], ['Son giriş', p.login?.last_login_at ? formatDateTime(p.login.last_login_at) : '—']] : [])])),
        section('Roller', roles),
        section('Gruplar', p.groups.length ? h('ul', { class: 'mini' }, p.groups.map((g) => h('li', {}, g.name,
          g.source === 'servicenow' ? h('span', { class: 'cell-sub' }, ' · ServiceNow üyeliği: iş yönlendirmesi için, rol vermez')
            : g.entra_group_id ? null : h('span', { class: 'cell-sub' }, ' · Entra grubu bağlı değil')))) : h('p', { class: 'muted small' }, 'Grup üyeliği yok.')),
        section('Yetki geçmişi', eventList(p.events)),
      ],
      footer,
    });
  }

  // Gruplar -----------------------------------------------------------------------------------------------------
  async function groupsTab() {
    const res = await iamGroups();
    const table = dataTable({
      label: 'Gruplar', idOf: (g) => g.sys_id, empty: 'Grup yok. Gruplar ServiceNow veya Entra eşitlemesiyle gelir.',
      columns: [
        { key: 'name', label: 'Grup', render: (g) => h('strong', {}, g.name) },
        { key: 'members', label: 'Üye', num: true },
        { key: 'entra_group_id', label: 'Entra grubu', render: (g) => (g.entra_group_id ? pill('Bağlı', 'good') : pill('Bağlı değil', 'warn')) },
        { key: 'roles', label: 'Roller', sortable: false, render: (g) => (g.roles.length ? h('div', { class: 'pills' }, g.roles.map(rolePill)) : '—') },
      ],
      rows: res.items, onOpen: (g, tr) => openGroup(g, tr),
    });
    clear(body).append(h('p', { class: 'muted small' }, 'Grup rolü, Entra grubunun bütün üyelerine geçer. Rol vermeden önce grubun Entra grup kimliği bağlanmalıdır.'), table);
    reloadList = async () => { await groupsTab(); };
  }

  function openGroup(g, opener) {
    const target = { type: 'group', sys_id: g.sys_id, name: g.name, roles: g.roles };
    const refresh = async () => {
      const res = await iamGroups();
      await groupsTab();
      const again = res.items.find((x) => x.sys_id === g.sys_id);
      if (again) openGroup(again);
    };
    const footer = [];
    if (admin) {
      if (g.entra_group_id) footer.push(h('button', { class: 'btn', type: 'button', id: 'grantOpen', onclick: () => openGrantDialog(meta, target, refresh) }, 'Rol ver'));
      footer.push(h('button', { class: 'btn secondary', type: 'button', id: 'groupBind', onclick: () => openBindDialog(meta, g, refresh) },
        g.entra_group_id ? 'Entra grubunu değiştir' : 'Entra grubunu bağla'));
    }
    openDetail({
      kicker: 'Grup', title: g.name, opener,
      body: [
        g.entra_group_id ? null : h('p', { class: 'notice warn' }, 'Entra grup kimliği bağlı değil: bu gruba rol verilemez.'),
        section('Grup', kv([['Üye sayısı', String(g.members)], ['Kaynak', SOURCE_TR[g.source] || g.source],
          ['Entra grup kimliği', g.entra_group_id ? h('span', { class: 'mono' }, g.entra_group_id) : '—']])),
        section('Roller', g.roles.length ? h('ul', { class: 'mini', id: 'groupRoles' }, g.roles.map((a) => h('li', {},
          h('div', { class: 'pills' }, h('strong', {}, a.label_tr), a.elevated ? pill('yetkili', 'warn') : null),
          h('div', { class: 'cell-sub' }, until(a)), a.justification ? h('div', { class: 'small' }, `Gerekçe: ${a.justification}`) : null,
          admin ? h('button', { class: 'btn ghost small revoke-btn', type: 'button', onclick: () => openRevokeDialog(meta, target, a, refresh) }, 'Geri al') : null)))
          : h('p', { class: 'muted small' }, 'Rolü yok.')),
      ],
      footer,
    });
  }

  // Koşullu izinler (ABAC; ADR-0054): rolün kendi koşullu izinleri, cümlesiyle; düzenlenebiliyorsa düğme
  function conditionsSection() {
    const rows = [];
    for (const r of meta.roles) {
      for (const p of r.permissions) if (p.conditional && p.from === r.name && p.effect === 'allow') rows.push({ ...p, role_tr: r.label_tr });
    }
    if (!rows.length) return null;
    const reload = async () => { Object.assign(meta, await iamRoles()); rolesTab(); };
    return section('Koşullu izinler', h('p', { class: 'muted small' }, 'Koşullu izin yalnızca koşulu sağlayan CI\'larda geçerlidir; liste, ayrıntı, arama, Table API ve MCP aynı koşulu uygular. Kimse sahip olduğu rolün koşulunu değiştiremez.'),
      h('ul', { class: 'mini', id: 'condList' }, rows.map((p) => h('li', {},
        h('strong', {}, `${p.role_tr} · ${p.resource_tr} · ${p.operation_tr}`),
        h('div', {}, p.condition_tr),
        p.fields_tr ? h('div', { class: 'cell-sub' }, `Yalnızca şu alanlar: ${p.fields_tr.join(', ')}`) : null,
        admin && !p.condition_editable && p.condition_blocked ? h('div', { class: 'cell-sub' }, p.condition_blocked) : null,
        h('button', { class: 'btn secondary small', type: 'button', 'data-perm': p.sys_id,
          onclick: () => openConditionDialog(p, reload) }, p.condition_editable ? 'Koşulu düzenle' : 'Ayrıntı')))));
  }

  // Roller ve yetkiler (matris) -----------------------------------------------------------------------------------
  function rolesTab() {
    const human = meta.roles.filter((r) => !r.machine);
    const machine = meta.roles.filter((r) => r.machine);
    const used = meta.operations.filter((o) => meta.roles.some((r) => r.permissions.some((p) => p.operation === o.id && p.effect === 'allow')));
    const cell = (r, o) => {
      const ps = r.permissions.filter((p) => p.operation === o.id && p.effect === 'allow');
      if (!ps.length) return h('td', { class: 'mx-no' }, h('span', { class: 'sr-only' }, 'yok'), '·');
      const what = [...new Set(ps.map((p) => p.resource_tr))].join(', ');
      const inherited = ps.every((p) => p.from !== r.name);
      const cond = ps.every((p) => p.conditional);
      const note = `${inherited ? ', kalıtılan' : ''}${cond ? ', koşullu' : ''}`;
      return h('td', { class: `mx-yes${inherited ? ' mx-inh' : ''}${cond ? ' mx-cond' : ''}`,
        title: `${o.label}: ${what}${note ? ` (${note.slice(2)})` : ''}${cond ? ` — ${ps.map((p) => p.condition_tr).join('; ')}` : ''}` },
      h('span', { 'aria-hidden': 'true' }, cond ? '◐' : '✓'), h('span', { class: 'sr-only' }, `${what}${note}`));
    };
    const row = (r) => h('tr', {},
      h('th', { scope: 'row' }, h('button', { class: 'linklike role-link', type: 'button', onclick: (ev) => openRole(r, ev.currentTarget) }, r.label_tr),
        r.elevated ? h('span', { class: 'mx-tag' }, 'yetkili') : null),
      used.map((o) => cell(r, o)),
      h('td', { class: 'num' }, String(r.holders.user + r.holders.group)));
    const matrix = h('div', { class: 'tablewrap matrix-wrap' }, h('table', { class: 'matrix', id: 'roleMatrix', 'aria-label': 'Rol–yetki matrisi' },
      h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'Rol'), used.map((o) => h('th', { scope: 'col' }, h('span', {}, o.label))),
        h('th', { scope: 'col', class: 'num' }, 'Atama'))),
      h('tbody', {}, human.map(row))));
    const pairs = [];
    const seen = new Set();
    for (const r of meta.roles) {
      for (const s of r.sod) {
        const k = [r.name, s.role].sort().join('|');
        if (!seen.has(k)) { seen.add(k); pairs.push([r.label_tr, s.label_tr, s.description]); }
      }
    }
    clear(body).append(
      h('p', { class: 'muted small' }, 'Her satır bir rol, her sütun bir işlem. ✓ izin var (soluk ✓: alt rolden kalıtılan), ◐ koşullu izin (yalnızca koşulu sağlayan CI\'larda). Hücrenin üstüne gelince hangi kayıtlarda geçerli olduğu görünür. Rol adına tıklayın: ayrıntı ve rolü taşıyanlar.'),
      matrix,
      conditionsSection(),
      section('Görevler ayrılığı: birleşemeyen roller', h('ul', { class: 'mini', id: 'sodList' }, pairs.map(([a, b, d]) => h('li', {},
        h('strong', {}, `${a} ↔ ${b}`), h('div', { class: 'cell-sub' }, d))))),
      section('Makine hesabı rolleri', h('p', { class: 'muted small' }, `${machine.map((r) => r.label_tr).join(', ')}: kişiye veya gruba verilmez; bağlayıcı ve eşleme hesapları içindir.`)),
      section('Kurallar', h('ul', { class: 'mini' },
        h('li', {}, `Yetkili roller (${meta.roles.filter((r) => r.elevated).map((r) => r.label_tr).join(', ')}) en çok ${meta.policy.elevated_max_days} gün, break-glass en çok 1 gün süreyle verilir.`),
        h('li', {}, 'Her rol verme ve geri alma gerekçelidir ve yetki geçmişine yazılır.'),
        h('li', {}, 'Kimse kendine veya üyesi olduğu gruba rol veremez, kendi rolünü geri alamaz.'))));
  }

  function openRole(r, opener) {
    const byRes = new Map();
    for (const p of r.permissions.filter((x) => x.effect === 'allow')) {
      if (!byRes.has(p.resource_tr)) byRes.set(p.resource_tr, new Set());
      byRes.get(p.resource_tr).add(p.operation_tr);
    }
    openDetail({
      kicker: 'Rol', title: r.label_tr, opener,
      body: [
        h('p', {}, r.description || ''),
        h('div', { class: 'pills' }, r.elevated ? pill('Yetkili: süreli verilir', 'warn') : pill('Süresiz verilebilir', 'neutral'),
          r.machine ? pill('Makine hesabı', 'neutral') : null),
        section('Yapabildikleri', h('ul', { class: 'mini' }, [...byRes].map(([res, ops]) => h('li', {}, h('strong', {}, res), h('div', { class: 'cell-sub' }, [...ops].join(', ')))))),
        r.permissions.some((p) => p.conditional) ? section('Koşullar', h('ul', { class: 'mini', id: 'roleConditions' },
          r.permissions.filter((p) => p.conditional).map((p) => h('li', {}, h('strong', {}, `${p.resource_tr} · ${p.operation_tr}`),
            h('div', { class: 'cell-sub' }, p.condition_tr))))) : null,
        r.contains.length ? section('İçerdiği roller', h('p', { class: 'small' }, r.contains.map((c) => c.label_tr).join(', '))) : null,
        r.sod.length ? section('Birleşemediği roller', h('ul', { class: 'mini' }, r.sod.map((s) => h('li', {}, h('strong', {}, s.label_tr), h('div', { class: 'cell-sub' }, s.description))))) : null,
        section('Atamalar', h('p', { class: 'small' }, `${r.holders.user} kişi, ${r.holders.group} grup.`)),
      ],
      footer: r.machine ? [] : [h('button', { class: 'btn secondary', type: 'button', id: 'roleHolders', onclick: () => {
        closeDetail();
        filters = { q: '', role: r.name, status: 'active', expiring: false };
        show('kisiler');
      } }, 'Bu rolü taşıyan kişiler')],
    });
  }

  // Yetki geçmişi --------------------------------------------------------------------------------------------------
  async function eventsTab() {
    const res = await iamEvents();
    clear(body).append(h('p', { class: 'muted small' }, 'Rol verme, yenileme ve geri alma ile kişi kaydı değişiklikleri. Kayıtlar değiştirilemez (denetim izi).'),
      dataTable({
        label: 'Yetki geçmişi', idOf: (e) => `${e.at}${e.subject}${e.action}`, empty: 'Henüz kayıt yok.',
        columns: [
          { key: 'at', label: 'Zaman', render: (e) => formatDateTime(e.at) },
          { key: 'action_tr', label: 'İşlem', render: (e) => pill(e.action_tr, e.action === 'role_delete' ? 'bad' : e.action === 'role_insert' ? 'good' : 'neutral') },
          { key: 'subject', label: 'Kime' },
          { key: 'role_tr', label: 'Rol', render: (e) => e.role_tr || '—' },
          { key: 'actor', label: 'Yapan' },
          { key: 'why', label: 'Gerekçe', sortable: false, render: (e) => h('div', {}, e.justification || e.reason || '—',
            e.expires_at ? h('div', { class: 'cell-sub' }, `Bitiş: ${formatDateTime(e.expires_at)}`) : null) },
        ],
        rows: res.items,
      }));
    reloadList = eventsTab;
  }

  async function show(tab) {
    active = tab;
    clear(tabBox).append(tabs(TABS.map(([id, label]) => ({ id, label })), active, (id) => {
      if (id === 'kisiler') filters.expiring = false;
      history.replaceState(null, '', id === 'kisiler' ? '#/kullanicilar' : `#/kullanicilar/${id}`);
      show(id);
    }, 'Kullanıcılar ve roller'));
    if (tab === 'gruplar') await groupsTab();
    else if (tab === 'roller') rolesTab();
    else if (tab === 'gecmis') await eventsTab();
    else await peopleTab();
  }

  async function update(p) {
    if (p && SYSID.test(p)) {
      if (active !== 'kisiler' || !document.getElementById('iamList')) await show('kisiler');
      await openPerson(p);
      return;
    }
    closeDetail({ silent: true });
    if (p === 'suresi-yaklasan') { filters = { ...filters, expiring: true }; await show('kisiler'); return; }
    if (p === 'yeni') {
      await show('kisiler');
      if (admin) openAddDialog(meta, (id) => { show('kisiler').then(() => openPerson(id)); });
      return;
    }
    await show(TABS.some(([id]) => id === p) ? p : 'kisiler');
  }
  await update(param);
  return { update };
}
