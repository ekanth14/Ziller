/* ZILLERS strategy controllers (Bots page): per-strategy switch, budget, max positions and coins, applied live.
   Admin only; a controller can only block or shrink a strategy's new entries. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ago = t => { if (!t) return '—'; const s = Date.now() / 1000 - t; return s < 3600 ? `${Math.max(1, Math.round(s / 60))}m ago` : s < 86400 ? `${(s / 3600).toFixed(1)}h ago` : `${(s / 86400).toFixed(1)}d ago`; };
let user = null, admin = false;

async function me() {
  try { const r = await fetch('/api/auth/me'); user = r.ok ? await r.json() : null; } catch { user = null; }
}

async function save(strategy, settings) {
  await me();
  if (!user || user.role !== 'admin') { $('ctl-meta').textContent = 'admin sign-in required'; return; }
  const res = await fetch('/api/controllers', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': user.csrf_token},
                                                body: JSON.stringify({strategy, settings})});
  const out = await res.json().catch(() => ({}));
  $('ctl-meta').textContent = res.ok ? `saved ${strategy}: applied to the next entry` : (out.error || `failed (${res.status})`);
  load();
}

function offNote(c) {
  if (c.enabled) return c.size_mult < 1 ? ` <span class="muted" title="${esc(c.auto_note || '')}">x${(+c.size_mult).toFixed(2)}</span>` : '';
  const who = c.off_by === 'admin' ? 'off by admin' : 'off by learning';
  const retry = c.off_by !== 'admin' && c.retry_at ? `, paper retry ${new Date(c.retry_at * 1000).toLocaleString()}` : '';
  return ` <span class="warn" title="${esc(c.auto_note || '')}">${who}${retry}</span>`;
}

async function load() {
  let d;
  try { d = await fetch('/api/controllers').then(r => r.json()); } catch { return; }
  admin = !!d.admin;
  const rows = d.controllers || [];
  $('ctl-tbl').innerHTML = rows.length ? '<thead><tr><th>Strategy</th><th>Ideas sent</th><th>Last idea</th><th>On</th><th title="Paper only: the learning agent shrinks a losing strategy to minimum size instead of switching it off">Pinned</th><th>Budget %</th><th>Max positions</th><th>Coins (empty = all)</th><th></th></tr></thead><tbody>' +
    rows.map((c, i) => `<tr data-s="${esc(c.strategy)}" data-on="${c.enabled ? 1 : 0}"><td><b>${esc(c.strategy)}</b></td><td class="num">${c.intents}</td><td class="muted">${ago(c.last_intent)}</td>` +
      `<td><input type="checkbox" data-k="enabled" ${c.enabled ? 'checked' : ''} ${admin ? '' : 'disabled'}>${offNote(c)}</td>` +
      `<td><input type="checkbox" data-k="pinned" ${c.pinned ? 'checked' : ''} ${admin ? '' : 'disabled'}></td>` +
      `<td><input type="number" data-k="budget_pct" min="0" max="100" step="5" value="${Math.round(c.budget_pct * 100)}" style="width:70px" ${admin ? '' : 'disabled'}></td>` +
      `<td><input type="number" data-k="max_positions" min="0" max="100" value="${c.max_positions}" style="width:60px" ${admin ? '' : 'disabled'}></td>` +
      `<td><input data-k="symbols" value="${esc((c.symbols || []).join(','))}" placeholder="BTCUSDT,ETHUSDT" style="width:180px" ${admin ? '' : 'disabled'}></td>` +
      `<td>${admin ? '<button class="btn" data-save>SAVE</button>' : ''}</td></tr>`).join('') + '</tbody>'
    : '<tr><td class="empty">No strategy has sent a trade idea yet.</td></tr>';
  if (!admin) $('ctl-meta').textContent = 'sign in as admin to change controllers';
}

$('ctl-tbl').addEventListener('click', e => {
  if (!e.target.matches('[data-save]')) return;
  const tr = e.target.closest('tr');
  const v = k => tr.querySelector(`[data-k="${k}"]`);
  // send the switch only when the admin changed it: saving a budget must not turn "off by learning" into "off by admin"
  const sw = v('enabled').checked !== (tr.dataset.on === '1') ? {enabled: v('enabled').checked} : {};
  save(tr.dataset.s, {...sw, pinned: v('pinned').checked, budget_pct: Math.min(100, Math.max(0, +v('budget_pct').value)) / 100,
                      max_positions: Math.max(0, Math.round(+v('max_positions').value)),
                      symbols: v('symbols').value.split(',').map(s => s.trim().toUpperCase()).filter(Boolean)});
});
me().then(load);
setInterval(load, 30000);
})();
