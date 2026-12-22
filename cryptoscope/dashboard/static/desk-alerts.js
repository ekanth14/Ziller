/* ZILLERS Desk: price alerts for the coin on the chart (trader-skill trader-alerts idea). Admin only; an alert
   sends one Telegram message when the price crosses its level and never places an order. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = v => v == null ? '—' : (+v).toLocaleString('en-US', {maximumFractionDigits: v >= 1 ? 4 : 8});
const ago = t => { const s = Date.now() / 1000 - t; return s < 3600 ? `${Math.max(1, Math.round(s / 60))}m ago` : s < 86400 ? `${(s / 3600).toFixed(1)}h ago` : `${(s / 86400).toFixed(1)}d ago`; };
const sym = () => ($('symbol').value || 'BTCUSDT').trim().toUpperCase();
let user = null;

async function me() {
  try { const r = await fetch('/api/auth/me'); user = r.ok ? await r.json() : null; } catch { user = null; }
  return user;
}
async function post(path, body) {
  const headers = {'Content-Type': 'application/json'};
  if (user && user.csrf_token) headers['X-CSRF-Token'] = user.csrf_token;
  const res = await fetch(path, {method: 'POST', headers, body: JSON.stringify(body)});
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
}

async function load() {
  let d;
  try { d = await fetch('/api/alerts').then(r => r.json()); } catch { return; }
  const admin = !!d.admin;
  $('al-form').style.display = admin ? '' : 'none';
  if (!admin) {
    $('al-meta').textContent = 'sign in as admin to set alerts';
    $('al-tbl').innerHTML = '';
    return;
  }
  $('al-meta').textContent = `${d.active.length} active · checked every ${d.interval_s}s · Telegram`;
  const rows = d.active.map(a => `<tr><td><b>${esc(a.symbol)}</b></td><td>${a.direction === 'above' ? '<span class="up">▲ above</span>' : '<span class="dn">▼ below</span>'}</td>` +
      `<td class="num">${fmt(a.level)}</td><td class="muted">${esc(a.note)}</td><td><button class="btn" data-rm="${esc(a.id)}" title="Remove">✕</button></td></tr>`)
    .concat(d.fired.slice(0, 5).map(f => `<tr class="muted"><td>${esc(f.symbol)}</td><td>fired ${f.direction === 'above' ? '▲' : '▼'}</td>` +
      `<td class="num">${fmt(f.level)} → ${fmt(f.price)}</td><td>${esc(f.note)} · ${ago(f.fired_at)}</td><td>${f.sent === false ? '<span class="dn" title="Telegram not configured or failed">✉✕</span>' : ''}</td></tr>`));
  $('al-tbl').innerHTML = rows.length ? rows.join('') : '<tr><td class="muted">No alerts yet. Pick the coin on the chart, a level, and ADD.</td></tr>';
}

$('al-form').addEventListener('submit', async e => {
  e.preventDefault();
  if (!(await me()) || user.role !== 'admin') { $('al-meta').textContent = 'admin sign-in required'; return; }
  try {
    await post('/api/alerts/add', {symbol: sym(), direction: $('al-dir').value, level: +$('al-level').value, note: $('al-note').value});
    $('al-level').value = ''; $('al-note').value = '';
    load();
  } catch (err) { $('al-meta').textContent = err.message; }
});
$('al-tbl').addEventListener('click', async e => {
  const id = e.target.closest('[data-rm]')?.dataset.rm;
  if (!id) return;
  if (!(await me())) return;
  try { await post('/api/alerts/remove', {id}); load(); } catch (err) { $('al-meta').textContent = err.message; }
});
me().then(load);
setInterval(() => me().then(load), 20000);
})();
