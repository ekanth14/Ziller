/* ZILLERS Lab: strategy discovery panel. Shows the schedule, the current run's progress and every rule
   found so far with its gate result. Running it, switching auto mode and removing a rule need an admin
   session (the server checks the session and the CSRF token). */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct = (v, d = 2) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const short = t => t ? new Date(t * 1000).toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}) : '—';
let user = null, data = null, timer = null, toastTimer = null, wasRunning = false;

function toast(msg, ok = true) {
  const t = $('toast');
  t.textContent = msg; t.className = 'toast show ' + (ok ? 'ok' : 'bad');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.className = 'toast'; }, 8000);
}
async function loadUser() {
  try { const r = await fetch('/api/auth/me'); user = r.ok ? await r.json() : null; } catch { user = null; }
  $('disc-who').innerHTML = user ? esc(`${user.email} · ${user.role}`) : '<a href="#" id="disc-signin">sign in (admin)</a>';
  const a = $('disc-signin');
  if (a) a.addEventListener('click', e => { e.preventDefault(); $('li-err').textContent = ''; $('dlg-login').showModal(); });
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

function marketCells(c) {
  const ms = Object.entries(c.markets || {});
  if (!ms.length) return '<td class="muted">—</td>';
  return '<td>' + ms.map(([sym, m]) => {
    const tip = m.error ? m.error : `${m.oos_trades ?? 0} OOS trades · expectancy ${pct(m.expectancy)} · DSR p ${m.dsr_p == null ? '—' : m.dsr_p.toFixed(3)}` +
      (m.reasons && m.reasons.length ? ` · ${m.reasons.join(' · ')}` : '');
    return `<span title="${esc(tip)}" class="${m.passed ? 'gate-ok' : 'gate-no'}">${esc(sym.replace('USDT', ''))} ${m.passed ? '✓' : '✗'}</span>`;
  }).join(' ') + '</td>';
}
function best(c, key) {
  const vals = Object.values(c.markets || {}).map(m => m[key]).filter(v => v != null);
  return vals.length ? Math.max(...vals) : null;
}

function render() {
  const d = data; if (!d) return;
  const s = d.schedule || {}, p = d.progress || {}, runs = d.runs || [];
  $('disc-auto').checked = !!s.enabled;
  const last = runs[0];
  const tile = (k, v, c = '') => `<div><span>${k}</span><b class="${c}">${v}</b></div>`;
  $('disc-top').innerHTML = tile('LAST RUN', short(s.last_run)) +
    tile('NEXT RUN', s.enabled ? (s.next_run && s.next_run > Date.now() / 1000 ? short(s.next_run) : 'due (within 10 min)') : 'auto off') +
    tile('RULES TESTED', d.total_trials) + tile('PASSING', d.passed, d.passed ? 'gate-ok' : '') +
    tile('TEST MARKETS', `${esc((d.markets || []).map(m => m.replace('USDT', '')).join(' · '))} · ${esc(d.interval)}`);
  $('disc-last').textContent = last ? `Last run (${last.trigger}, ${last.seconds}s): ${last.ideas} new ideas online, ` +
    `${last.llm_rules} turned into rules by the LLM, ${last.generated} generated, ${last.tested} tested, ${last.passed} passed.` : '';
  $('disc-run').disabled = !!p.running;
  $('disc-run').textContent = p.running ? `RUNNING — ${String(p.stage || '').toUpperCase()}` : 'RUN DISCOVERY NOW';
  $('disc-prog').textContent = (p.log || []).slice(-12).join('\n');
  const all = d.candidates || [], filter = $('disc-filter').value;
  const cands = filter === 'all' ? all : all.filter(c => c.status === filter);
  const n = st => all.filter(c => c.status === st).length;
  $('disc-count').textContent = all.length ? `${all.length} rules · ${n('PASSED')} passing · ${n('FAILED')} failed` + (n('REMOVED') ? ` · ${n('REMOVED')} removed` : '') : '';
  $('disc-tbl').innerHTML = cands.length ? '<thead><tr><th>Status</th><th>Rule</th><th>Family</th><th>Source</th><th>Markets</th>' +
    '<th class="num">Best OOS trades</th><th class="num">Best expectancy</th><th>Result</th><th>Tested</th><th></th></tr></thead><tbody>' +
    cands.map(c => {
      const src = c.source || {};
      const link = src.url ? `<a href="${esc(src.url)}" target="_blank" rel="noopener noreferrer" title="${esc(src.title)}">${esc(src.kind)}</a>` : esc(src.kind || '—');
      return `<tr><td><span class="st ${esc(c.status)}">${esc(c.status)}</span></td>` +
        `<td class="disc-rule"><b>${esc(c.spec.name)}</b><br>${esc(c.rule)}</td>` +
        `<td>${esc(c.spec.family)}</td><td>${link}</td>${marketCells(c)}` +
        `<td class="num">${best(c, 'oos_trades') ?? '—'}</td><td class="num">${pct(best(c, 'expectancy'))}</td>` +
        `<td class="disc-why">${esc(c.summary || '')}</td>` +
        `<td class="muted" title="Tested ${c.times_tested || 1}×">${short(c.last_tested)}</td>` +
        `<td>${c.status !== 'REMOVED' ? `<button class="btn sm" data-rm="${esc(c.id)}" title="Remove this rule from the Lab">REMOVE</button>` : ''}</td></tr>`;
    }).join('') + '</tbody>'
    : `<tbody><tr><td class="muted">${all.length ? 'No rules match this filter.' : 'No rules yet. Press RUN DISCOVERY NOW (takes a few minutes: the local LLM reads each idea).'}</td></tr></tbody>`;
  if (wasRunning && !p.running) toast(last ? `Discovery finished: ${last.tested} rules tested, ${last.passed} passed` : 'Discovery finished', !!last);
  wasRunning = !!p.running;
  clearTimeout(timer);
  timer = setTimeout(load, p.running ? 3000 : 60000);
}
async function load() {
  try { data = await fetch('/api/lab/discovery').then(r => r.json()); render(); }
  catch { clearTimeout(timer); timer = setTimeout(load, 15000); }
}

$('disc-filter').addEventListener('change', render);
$('disc-run').addEventListener('click', async () => {
  if (!needAdmin()) return;
  try { await post('/api/lab/discovery/run', {}); toast('Discovery started'); wasRunning = true; load(); }
  catch (err) { toast(err.message, false); }
});
$('disc-auto').addEventListener('change', async e => {
  const want = e.target.checked;
  if (!needAdmin()) { e.target.checked = !want; return; }
  try { await post('/api/lab/discovery/schedule', {enabled: want}); toast(want ? 'Auto discovery every 3 days: ON' : 'Auto discovery: OFF'); load(); }
  catch (err) { e.target.checked = !want; toast(err.message, false); }
});
$('disc-tbl').addEventListener('click', async e => {
  const b = e.target.closest('[data-rm]'); if (!b) return;
  if (!needAdmin() || !confirm('Remove this rule? It leaves the Lab and is not re-tested.')) return;
  try { await post('/api/lab/discovery/remove', {id: b.dataset.rm}); toast('Rule removed'); load(); }
  catch (err) { toast(err.message, false); }
});
document.querySelectorAll('dialog [data-close]').forEach(b => b.addEventListener('click', () => b.closest('dialog').close()));
$('f-login').addEventListener('submit', async e => {
  e.preventDefault();
  try {
    await post('/api/auth/login', {email: $('li-email').value, password: $('li-pass').value});
    $('li-pass').value = ''; $('dlg-login').close(); await loadUser();
  } catch (err) { $('li-err').textContent = err.message; }
});

loadUser().then(load);
})();
