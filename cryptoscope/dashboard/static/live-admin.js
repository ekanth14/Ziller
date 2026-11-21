/* ZILLERS Live page admin controls: manual trades, close / edit positions, pause / resume bot entries,
   and the coins the bot trades. Every action needs an admin session (sign in) AND the admin password
   again; the server re-checks both, plus the CSRF token. Reads live state from window.__live (live.js). */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const L = () => window.__live || {};
let user = null, pinned = [], toastTimer = null, pending = null, lastPos = '';

function toast(msg, ok = true) {
  const t = $('toast');
  t.textContent = msg; t.className = 'toast show ' + (ok ? 'ok' : 'bad');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.className = 'toast'; }, 9000);
}
async function loadUser() {
  try { const r = await fetch('/api/auth/me'); user = r.ok ? await r.json() : null; } catch { user = null; }
  $('who').textContent = user ? `${user.email} · ${user.role}` : 'not signed in';
  $('btn-signin').textContent = user ? 'SIGN OUT' : 'SIGN IN';
}
async function post(path, body) {
  const headers = {'Content-Type': 'application/json'};
  if (user && user.csrf_token) headers['X-CSRF-Token'] = user.csrf_token;
  const res = await fetch(path, {method: 'POST', headers, body: JSON.stringify(body || {})});
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
}
function needAdmin() {
  if (user && user.role === 'admin') return true;
  $('li-err').textContent = user ? 'This account is not an admin.' : '';
  $('dlg-login').showModal();
  return false;
}
async function track(cid, label) {
  if (!cid) return;
  toast(`${label}: sent to the bot…`);
  for (let i = 0; i < 60; i++) {
    await new Promise(r => setTimeout(r, 1000));
    try {
      const c = await fetch(`/api/live/commands/${cid}`).then(r => r.json());
      if (c.status && c.status !== 'PENDING') { toast(`${label}: ${c.status} — ${c.result || ''}`, c.status === 'DONE'); return; }
    } catch { /* keep polling */ }
  }
  toast(`${label}: still waiting for the fleet; check again shortly`, false);
}
document.querySelectorAll('dialog [data-close]').forEach(b => b.addEventListener('click', () => b.closest('dialog').close()));

// ---- sign in / out
$('btn-signin').addEventListener('click', async () => {
  if (user) { try { await post('/api/auth/logout', {}); } catch { /* ignore */ } await loadUser(); return; }
  $('li-err').textContent = ''; $('dlg-login').showModal();
});
$('f-login').addEventListener('submit', async e => {
  e.preventDefault();
  try {
    await post('/api/auth/login', {email: $('li-email').value, password: $('li-pass').value});
    $('li-pass').value = ''; $('dlg-login').close(); await loadUser();
  } catch (err) { $('li-err').textContent = err.message; }
});

// ---- manual trade
$('btn-manual').addEventListener('click', () => {
  if (!needAdmin()) return;
  const d = L().data || {};
  $('mt-mode').textContent = d.running ? d.mode : 'fleet off';
  $('mt-syms').innerHTML = (d.symbols || []).map(s => `<option value="${esc(s)}">`).join('');
  if (L().open) $('mt-sym').value = L().open;
  $('mt-err').textContent = ''; $('dlg-manual').showModal();
});
$('f-manual').addEventListener('submit', async e => {
  e.preventDefault();
  const sym = $('mt-sym').value.trim().toUpperCase();
  try {
    const r = await post('/api/live/manual', {symbol: sym, usd: +$('mt-usd').value, stop_pct: +$('mt-stop').value,
                                              target_pct: +$('mt-target').value, password: $('mt-pass').value});
    $('mt-pass').value = ''; $('dlg-manual').close(); track(r.command_id, `Manual buy ${sym}`);
  } catch (err) { $('mt-err').textContent = err.message; }
});

// ---- password confirmation for single actions
function confirmWith(title, text, fn) {
  if (!needAdmin()) return;
  pending = fn; $('pw-title').textContent = title; $('pw-text').textContent = text; $('pw-err').textContent = '';
  $('dlg-pass').showModal();
}
$('f-pass').addEventListener('submit', async e => {
  e.preventDefault();
  try { await pending($('pw-pass').value); $('pw-pass').value = ''; $('dlg-pass').close(); }
  catch (err) { $('pw-err').textContent = err.message; }
});

// ---- pause / resume bot entries
$('btn-pause').addEventListener('click', () => {
  const paused = (L().data || {}).paused;
  confirmWith(paused ? 'Resume bot entries' : 'Pause bot entries',
    paused ? 'The bot will start opening new positions again.'
           : 'The bot stops opening NEW positions. Open positions keep their stop, target and time limit.',
    async pw => {
      const r = await post('/api/live/bot', {action: paused ? 'resume' : 'pause', password: pw});
      track(r.command_id, paused ? 'Resume' : 'Pause');
    });
});

// ---- coins the bot trades
function renderPinned() {
  $('co-pinned').innerHTML = pinned.length
    ? pinned.map(s => `<button type="button" data-s="${esc(s)}" title="Remove">${esc(s)} ✕</button>`).join('')
    : '<span class="muted">No pinned coins: the scanner picks every coin.</span>';
}
$('co-pinned').addEventListener('click', e => {
  const b = e.target.closest('button[data-s]');
  if (b) { pinned = pinned.filter(x => x !== b.dataset.s); renderPinned(); }
});
function addCoin() {
  const s = $('co-add').value.trim().toUpperCase();
  if (s && !pinned.includes(s)) { pinned.push(s); renderPinned(); }
  $('co-add').value = '';
}
$('co-add').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); addCoin(); } });
$('co-add').addEventListener('change', addCoin);
$('btn-coins').addEventListener('click', async () => {
  if (!needAdmin()) return;
  try {
    const d = await fetch('/api/live/coins').then(r => r.json());
    pinned = d.pinned || []; $('co-picks').value = d.scanner_picks; $('co-max').textContent = d.max_fleet_symbols;
    $('co-now').textContent = (d.fleet_symbols || []).length
      ? `Trading now (${d.fleet_symbols.length}): ${d.fleet_symbols.join(', ')}` : 'The fleet is not running.';
    const all = await fetch('/api/desk/symbols').then(r => r.json()).catch(() => ({symbols: []}));
    $('co-syms').innerHTML = (all.symbols || []).map(s => `<option value="${esc(s.symbol || s)}">`).join('');
  } catch { /* show the dialog with what we have */ }
  renderPinned(); $('co-err').textContent = ''; $('dlg-coins').showModal();
});
$('f-coins').addEventListener('submit', async e => {
  e.preventDefault(); addCoin();
  try {
    const r = await post('/api/live/coins', {pinned, scanner_picks: +$('co-picks').value, password: $('co-pass').value});
    $('co-pass').value = ''; $('dlg-coins').close();
    if (r.command_id) track(r.command_id, 'Add coins');
    else toast(`Saved: ${pinned.length} pinned, ${r.settings.scanner_picks} scanner picks (applied when the fleet runs).`);
  } catch (err) { $('co-err').textContent = err.message; }
});

// ---- per-coin controls in the expanded view
function syncOpen() {
  const S = L(), c = S.data && S.open ? S.data.coins.find(x => x.symbol === S.open) : null;
  const p = c && c.position;
  $('ov-ctl').style.display = p ? '' : 'none';
  if (!p) return;
  const key = `${S.open}|${p.stop}|${p.target}`;
  if (key !== lastPos && document.activeElement !== $('ed-stop') && document.activeElement !== $('ed-target')) {
    $('ed-stop').value = p.stop; $('ed-target').value = p.target; lastPos = key;
  }
  $('btn-edit').disabled = S.data.mode !== 'PAPER';
  $('ctl-note').textContent = S.data.mode !== 'PAPER'
    ? 'Editing stop/target is PAPER-only (TESTNET stops are exchange orders); closing works in both.' : '';
}
$('btn-close').addEventListener('click', () => {
  const sym = L().open;
  confirmWith(`Close ${sym}`, `Sell the whole ${sym} position at market now.`, async pw => {
    const r = await post('/api/live/position', {action: 'close', symbol: sym, password: pw});
    track(r.command_id, `Close ${sym}`);
  });
});
$('btn-edit').addEventListener('click', () => {
  const sym = L().open, stop = +$('ed-stop').value, target = +$('ed-target').value;
  confirmWith(`Edit ${sym}`, `Set stop ${stop} and target ${target}.`, async pw => {
    const r = await post('/api/live/position', {action: 'modify', symbol: sym, stop, target, password: pw});
    track(r.command_id, `Edit ${sym}`);
  });
});

document.addEventListener('live:data', () => {
  const d = L().data || {};
  $('btn-pause').textContent = d.paused ? 'RESUME BOT ENTRIES' : 'PAUSE BOT ENTRIES';
  $('bot-state').textContent = !d.running ? 'FLEET OFF' : d.paused ? 'BOT ENTRIES PAUSED' : 'BOT TRADING';
  $('bot-state').className = 'chip-s' + (d.paused ? ' on' : '');
  $('btn-coins').textContent = `COINS (${(d.symbols || []).length})`;
  syncOpen();
});
loadUser();
})();
