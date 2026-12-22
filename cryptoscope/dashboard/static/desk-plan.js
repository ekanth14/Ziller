/* ZILLERS Desk: the chart digest the AI debate reads (tradingview-indicator-for-ai-agents idea) and the daily plan
   for the fleet's coins (day-trader-skill idea). Both are read-only descriptions; neither places or sizes a trade. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct = (v, d = 2) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const sym = () => (($('symbol') || {}).value || 'BTCUSDT').trim().toUpperCase();

async function digest() {
  const s = sym();
  try {
    const d = await fetch(`/api/agent/chart-digest?symbol=${encodeURIComponent(s)}&interval=15m`).then(r => r.json());
    if (d.status !== 'OK') { $('dg-text').textContent = d.error || 'digest unavailable'; return; }
    $('dg-meta').textContent = `${d.symbol} 15m · ${d.bars} closed bars`;
    $('dg-text').innerHTML = d.facts.map(f => `<span class="tag" style="margin:0 4px 4px 0;display:inline-block">${esc(f)}</span>`).join('');
  } catch (e) { $('dg-text').textContent = 'digest unavailable'; }
}

const vcls = v => v === 'LONG BIAS' ? 'ok' : v === 'STAND ASIDE' ? 'bad' : v === 'CAUTION' ? 'warn' : '';
async function plan(refresh) {
  for (let i = 0; i < 60; i++) {
    let d;
    try { d = await fetch('/api/desk/day-plan' + (refresh && i === 0 ? '?refresh=1' : '')).then(r => r.json()); }
    catch { $('dp-meta').textContent = 'plan unavailable'; return; }
    if (d.job === 'RUNNING') { $('dp-meta').textContent = `building: ${d.progress || '…'}`; await new Promise(r => setTimeout(r, 2000)); continue; }
    if (d.status !== 'OK') { $('dp-meta').textContent = d.error || 'plan unavailable'; return; }
    $('dp-meta').textContent = `${d.date_utc} UTC · regime ${d.regime || '—'} · describes, never trades`;
    $('dp-tbl').innerHTML = '<thead><tr><th>Coin</th><th>Plan</th><th>ATR</th><th>Nearest levels</th><th>Why / conditions</th></tr></thead><tbody>' +
      d.coins.map(p => {
        if (p.status !== 'OK') return `<tr><td>${esc(p.symbol)}</td><td class="muted" colspan="4">${esc(p.status)} ${esc(p.error || '')}</td></tr>`;
        const near = (p.levels || []).slice().sort((a, b) => Math.abs(a.dist) - Math.abs(b.dist)).slice(0, 3)
          .map(l => `${esc(l.name)} <span class="muted">${pct(l.dist)}</span>`).join('<br>');
        const why = (p.conditions || []).concat(p.why || []).map(esc).join('<br>');
        return `<tr${p.symbol === sym() ? ' class="sel"' : ''}><td>${esc(p.symbol)}</td><td><span class="tag ${vcls(p.verdict)}">${esc(p.verdict)}</span></td>` +
          `<td class="num">${pct(p.atr_pct, 1)}</td><td style="white-space:normal;font-size:11px">${near}</td>` +
          `<td class="muted" style="white-space:normal;font-size:11px;min-width:160px">${why}</td></tr>`;
      }).join('') + '</tbody>';
    return;
  }
}

digest();
plan(false);
setInterval(digest, 60000);
setInterval(() => plan(false), 600000);
const s = $('symbol');
if (s) s.addEventListener('change', digest);
document.addEventListener('click', e => { if (e.target.closest && e.target.closest('#intervals, #go, .sym-btn')) setTimeout(digest, 500); });
})();
