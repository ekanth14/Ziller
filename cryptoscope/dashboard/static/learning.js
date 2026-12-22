/* ZILLERS learning agent panel (P&L page): what the fleet's past decisions taught it, and what RiskBot enforces. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct = (v, d = 2) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const cls = v => v == null ? '' : v >= 0 ? 'up' : 'dn';
const ago = t => { if (!t) return '—'; const s = Date.now() / 1000 - t; return s < 0 ? `in ${Math.round(-s / 60)}m` : s < 3600 ? `${Math.round(s / 60)}m ago` : s < 86400 ? `${(s / 3600).toFixed(1)}h ago` : `${(s / 86400).toFixed(1)}d ago`; };
const table = (id, head, rows, empty) => {
  $(id).innerHTML = rows.length ? `<tr>${head.map(h => `<th class="${h[1] || ''}">${h[0]}</th>`).join('')}</tr>` + rows.join('')
    : `<tr><td class="empty">${empty}</td></tr>`;
};
let user = null;

function render(d) {
  const s = d.summary || {}, all = s.all || {}, ap = s.approved || {}, ve = s.vetoed || {};
  const lessons = d.lessons || [];
  const n = st => lessons.filter(l => l.status === st).length;
  const last = d.last_run || {};
  $('lr-when').textContent = d.running ? 'reviewing now…' : `last review ${ago(last.at)} · next ${ago(d.next_run)} · every ${d.every_min} min`;
  $('lr-kpis').innerHTML = [
    ['DECISIONS SCORED', `${d.scored}${d.pending ? ` <span class="muted">(+${d.pending} due)</span>` : ''}`],
    ['ALL DECISIONS', `<span class="${cls(all.mean)}">${pct(all.mean)}</span> <span class="muted">win ${pct(all.win_rate, 0)}</span>`],
    ['TAKEN (APPROVED)', `<span class="${cls(ap.mean)}">${pct(ap.mean)}</span> <span class="muted">n ${ap.n || 0}</span>`],
    ['VETOED (WOULD HAVE)', `<span class="${cls(ve.mean)}">${pct(ve.mean)}</span> <span class="muted">n ${ve.n || 0}</span>`],
    ['ACTIVE (VETO)', `<span class="lr-tag ACTIVE">${n('ACTIVE')}</span>`],
    ['CAUTION (½ SIZE)', `<span class="lr-tag CAUTION">${n('CAUTION')}</span>`],
    ['RETIRED', n('RETIRED')],
    ['LAST RUN', last.status === 'ERROR' ? `<span class="dn" title="${esc(last.error)}">error</span>` : esc(last.status || 'not yet')]]
    .map(([k, v]) => `<div><span>${k}</span><b>${v}</b></div>`).join('');
  const ci = all.ci95;
  $('lr-edge').innerHTML = !all.n ? '<span class="muted">No decision has finished its time limit yet; the first review scores them.</span>'
    : ci && ci[1] < 0 ? `<b class="dn">No edge yet:</b> across ${all.n} decisions taking every trade would have averaged ${pct(all.mean)} after fees ` +
      `(95% range ${pct(ci[0])} to ${pct(ci[1])}). Lessons can cut the worst contexts; a profitable fleet still needs a strategy that passes the Lab gate.`
    : ci && ci[0] > 0 ? `<b class="up">Positive so far:</b> decisions averaged ${pct(all.mean)} (95% range ${pct(ci[0])} to ${pct(ci[1])}).`
    : `Decisions averaged ${pct(all.mean)}; not distinguishable from zero yet (${all.n} scored).`;
  table('lr-lessons', [['Status'], ['Lesson (context)'], ['Decisions', 'num'], ['Days', 'num'], ['Avg here', 'num'], ['Avg elsewhere', 'num'],
                       ['q (FDR)', 'num'], ['Newest 30%', 'num'], ['Since learned', 'num'], ['Learned']],
    lessons.map(l => `<tr><td><span class="lr-tag ${esc(l.status)}">${esc(l.status)}</span></td><td class="wrap">${esc(l.text)}</td>` +
      `<td class="num">${l.n}</td><td class="num">${l.days ?? '—'}</td><td class="num ${cls(l.mean)}">${pct(l.mean)}</td>` +
      `<td class="num ${cls(l.rest_mean)}">${pct(l.rest_mean)}</td><td class="num">${(l.q ?? 1).toFixed(3)}</td>` +
      `<td class="num ${cls(l.oos_mean)}">${pct(l.oos_mean)}</td>` +
      `<td class="num">${l.post_n ? `<span class="${cls(l.post_mean)}">${pct(l.post_mean)}</span> <span class="muted">n ${l.post_n}</span>` : '—'}</td>` +
      `<td class="muted">${ago(l.learned_at || l.since)}</td></tr>`),
    'No lessons yet. They need at least 12 losing decisions in one context (20 and 3 different days to veto).');
  table('lr-watch', [['Context'], ['Decisions', 'num'], ['Avg here', 'num'], ['Avg elsewhere', 'num'], ['p', 'num'], ['q', 'num']],
    (d.watching || []).map(c => `<tr><td class="wrap">${esc(c.text)}</td><td class="num">${c.n}</td><td class="num ${cls(c.mean)}">${pct(c.mean)}</td>` +
      `<td class="num ${cls(c.rest_mean)}">${pct(c.rest_mean)}</td><td class="num">${c.p.toFixed(3)}</td><td class="num">${c.q.toFixed(3)}</td></tr>`),
    'Nothing close to a lesson.');
  table('lr-gates', [['Veto reason'], ['Blocked', 'num'], ['Blocked trades avg', 'num'], ['Their win rate', 'num'], ['Approved avg', 'num'], ['Verdict']],
    (d.gate_audit || []).map(g => `<tr><td>${esc(g.reason)}</td><td class="num">${g.blocked}</td><td class="num ${cls(g.blocked_mean)}">${pct(g.blocked_mean)}</td>` +
      `<td class="num">${pct(g.blocked_win_rate, 0)}</td><td class="num ${cls(g.approved_mean)}">${pct(g.approved_mean)}</td>` +
      `<td><span class="lr-tag ${g.verdict === 'helped' ? 'ok' : g.verdict.startsWith('cost') ? 'CAUTION' : 'RETIRED'}">${esc(g.verdict)}</span></td></tr>`),
    'No vetoed decisions scored yet.');
  table('lr-changes', [['When'], ['Lesson'], ['Change'], ['Why']],
    (d.changes || []).map(c => `<tr><td class="muted">${ago(c.at)}</td><td class="wrap">${esc(c.text)}</td>` +
      `<td>${esc(c.from_status || 'new')} → <span class="lr-tag ${esc(c.to_status)}">${esc(c.to_status)}</span></td><td class="wrap muted">${esc(c.why)}</td></tr>`),
    'No changes yet.');
  const ad = d.adapt || {}, rg = ad.regime || {}, sc = ad.scalp_search;
  $('lr-regime').textContent = rg.regime ? `market regime ${rg.regime.toUpperCase()} · strategy budgets x${rg.budget_factor}` : 'market regime: not measured yet';
  const dmd = (ad.last || {}).decision_model || {}, mm = (ad.last || {}).meta_models || {};
  if (dmd.status) $('lr-regime').textContent += ` · ZILLERS decision model ${dmd.enforced ? 'ENFORCED' : 'shadow'}` +
    ` (${(dmd.evidence || {}).why || dmd.status})` + ` · THX-02/Laya ${mm.enforce ? 'ENFORCED' : 'shadow'}`;
  const st = (ad.last || {}).strategies || {};
  table('lr-adapt', [['Strategy'], ['On'], ['Size'], ['Scale-out'], ['Closed trades', 'num'], ['Avg / trade', 'num'], ['t', 'num'], ['Why (last automatic change)']],
    (ad.controllers || []).map(c => { const s = st[c.strategy] || {};
      return `<tr><td><b>${esc(c.strategy)}</b></td><td>${c.enabled ? 'on' : '<span class="dn">off</span>'}</td>` +
        `<td class="num ${c.size_mult > 1 ? 'up' : c.size_mult < 1 ? 'dn' : ''}">x${(+c.size_mult || 1).toFixed(2)}</td><td>${c.scale_out ? 'on' : 'off'}</td>` +
        `<td class="num">${s.n ?? 0}</td><td class="num ${cls(s.mean)}">${s.n ? pct(s.mean) : '—'}</td><td class="num">${s.n ? (+s.t).toFixed(1) : '—'}</td>` +
        `<td class="wrap muted">${esc(c.auto_note || '')}</td></tr>`; }),
    'No strategy has traded yet.');
  $('lr-scalp').textContent = sc ? `Scalper search ${ago(sc.at)}: ${sc.tested} tests on ${(sc.symbols || []).join(', ')} (5m and 1m bars) · ` +
    (sc.passed && sc.passed.length ? `passed: ${sc.passed.join(', ')}` : 'none passed the gate (after fees they lose money), so none trades') : 'Scalper search: runs once a day.';
  const ss = ad.strategy_search;
  if (ss) {
    const reg = Object.entries(ss.regime_now || {}).map(([k, v]) => `${k.replace('USDT', '')} ${v}`).join(' · ');
    const close = Object.entries(ss.closest || {}).map(([k, v]) => `${k.split(':')[0].replace('USDT', '')}: ${(v[0] || {}).key || '—'} ${v[0] && v[0].expectancy != null ? pct(v[0].expectancy, 3) : ''}`).join(' · ');
    $('lr-scalp').textContent += ` | Strategy search ${ago(ss.at)} (15m, ${ss.tested} tests incl. regime variants): ` +
      (ss.passed && ss.passed.length ? `promoted ${ss.passed.join(', ')}` : 'none passed the gate') + `. Regime now: ${reg || '—'}. Closest per coin: ${close || '—'}.`;
  }
  $('lr-method').textContent = d.method || '';
}

async function load() {
  try {
    const d = await fetch('/api/learning').then(r => r.json());
    if (d.status === 'OK') render(d);
    else $('lr-kpis').textContent = 'Learning agent unavailable: ' + (d.error || '');
  } catch { /* the P&L page shows OFFLINE itself */ }
}

$('lr-run').addEventListener('click', async () => {
  try { const r = await fetch('/api/auth/me'); user = r.ok ? await r.json() : null; } catch { user = null; }
  if (!user || user.role !== 'admin') { $('lr-when').textContent = 'sign in as admin (Desk or System page) to run a review'; return; }
  const res = await fetch('/api/learning/run', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': user.csrf_token}, body: '{}'});
  $('lr-when').textContent = res.status === 202 ? 'review started…' : res.status === 409 ? 'a review is already running' : `could not start (${res.status})`;
  setTimeout(load, 3000);
});
load();
setInterval(load, 30000);
})();
