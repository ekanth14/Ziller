/* System page: pair a phone (password, code, the same six digits on both screens) and remove it. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const when = t => new Date(t * 1000).toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
let me = null, poll = null, until = 0;

async function call(path, body) {
  const res = await fetch('/api/phone/' + path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me?.csrf_token || ''}, body: JSON.stringify(body)});
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
}
async function admin() {
  const res = await fetch('/api/auth/me');
  me = res.ok ? await res.json() : null;
  if (me?.role === 'admin') return true;
  $('login-err').textContent = 'Sign in as admin to pair or remove a phone.';
  $('login').showModal();
  return false;
}
async function load() {
  try {
    const s = await call('status'), p = s.paired;
    $('phone-remove').hidden = !p;
    $('phone-pair').textContent = p ? 'PAIR ANOTHER PHONE' : 'PAIR PHONE';
    $('phone-state').textContent = p === true ? 'paired' : p ? `${p.name} · paired ${when(p.created_at)}` +
      (p.last_used_at ? ` · last used ${when(p.last_used_at)}` : '') : 'no phone paired';
    $('phone-link').hidden = s.link !== false;
  } catch { $('phone-state').textContent = ''; }
}

function step(name, ok) {
  for (const s of ['ask', 'code', 'check']) $('pair-' + s).hidden = s !== name;
  $('pair-ok').hidden = !ok;
  if (ok) $('pair-ok').textContent = ok;
  $('pair-password').required = name === 'ask';
}
async function watch() {
  try {
    const {pairing} = await call('status');
    if (!$('pair-dlg').open) return;
    if (!pairing) { step('ask', 'Show a new code'); $('pair-err').textContent = 'The code has expired.'; return; }
    if (pairing.number && $('pair-check').hidden) {
      $('pair-name').textContent = pairing.name;
      $('pair-number').textContent = pairing.number.replace(/(...)(...)/, '$1 $2');
      step('check', 'Same number, pair it');
    }
    $('pair-left').textContent = `Valid for ${Math.max(0, Math.round(until - Date.now() / 1000))} seconds`;
  } catch (e) { $('pair-err').textContent = e.message; }
  poll = setTimeout(watch, 1000);
}

$('phone-pair').addEventListener('click', async () => {
  if (!await admin()) return;
  $('pair-err').textContent = $('pair-password').value = '';
  step('ask', 'Show code');
  $('pair-dlg').showModal();
});
$('pair-form').addEventListener('submit', async e => {
  e.preventDefault();
  $('pair-err').textContent = '';
  clearTimeout(poll);
  try {
    if (!$('pair-check').hidden) { await call('confirm', {}); $('pair-dlg').close('paired'); return; }
    const code = await call('pair', {password: $('pair-password').value});
    $('pair-password').value = '';
    $('pair-qr').src = code.qr;
    until = code.expires_at;
    step('code');
    watch();
  } catch (err) { $('pair-err').textContent = err.message; }
});
$('pair-cancel').addEventListener('click', () => $('pair-dlg').close());
$('pair-dlg').addEventListener('close', () => {
  clearTimeout(poll);
  $('pair-qr').removeAttribute('src');
  const paired = $('pair-dlg').returnValue === 'paired';
  $('pair-dlg').returnValue = '';
  (paired ? Promise.resolve() : call('cancel', {}).catch(() => {})).then(load);
});

$('phone-remove').addEventListener('click', async () => {
  if (!await admin()) return;
  $('unpair-err').textContent = $('unpair-password').value = '';
  $('unpair-dlg').showModal();
});
$('unpair-cancel').addEventListener('click', () => $('unpair-dlg').close());
$('unpair-form').addEventListener('submit', async e => {
  e.preventDefault();
  try { await call('remove', {password: $('unpair-password').value}); $('unpair-password').value = ''; $('unpair-dlg').close(); load(); }
  catch (err) { $('unpair-err').textContent = err.message; }
});
$('phone-pair').disabled = false;            // off in the page itself: without this script it would do nothing
load();
setInterval(load, 15000);
})();
