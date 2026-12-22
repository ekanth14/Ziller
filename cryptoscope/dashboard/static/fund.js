/* ZILLERS P&L: fund-size profile (execution/fund_profile.py). How the fleet's positions, order size, liquidity caps
   and cost bar fit the account's size, plus the same coins at other fund sizes. Display only; RiskBot applies it. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const usd = v => v == null ? '—' : '$' + (+v).toLocaleString(undefined, {maximumFractionDigits: v >= 100 ? 0 : 2});
const cell = (l, v, c = '') => `<div><span>${esc(l)}</span><b class="${c}">${v}</b></div>`;

async function load(refresh) {
  const nav = $('fund-nav').value;
  const q = new URLSearchParams();
  if (nav) q.set('nav', nav);
  if (refresh) q.set('refresh', '1');
  for (let i = 0; i < 60; i++) {
    let d;
    try { d = await fetch('/api/fund/profile?' + q).then(r => r.json()); }
    catch { $('fund-kpis').textContent = 'fund profile unavailable'; return; }
    if (d.job === 'RUNNING') { $('fund-kpis').innerHTML = `<span class="muted">${esc(d.progress || 'computing…')}</span>`; await new Promise(r => setTimeout(r, 1500)); q.delete('refresh'); continue; }
    if (d.status !== 'OK') { $('fund-kpis').textContent = d.error || 'fund profile unavailable'; return; }
    const p = d.profile;
    if (!nav) $('fund-nav').placeholder = Math.round(p.nav);
    $('fund-kpis').innerHTML = [
      cell('Fund size', `${usd(p.nav)} · ${p.tier}`), cell('Max positions', p.max_positions),
      cell('Order size', `${usd(p.order_usd)} (${(p.order_share * 100).toFixed(1)}%)`),
      cell('Risk to stop per trade', (p.risk_per_trade * 100).toFixed(2) + '%'),
      cell('Smallest position', usd(p.min_position_usd)), cell('Capacity in these coins', usd(p.capacity_usd)),
      cell('Timeframes that pay', p.intervals_ok.join(' · ') || 'none', p.intervals_ok.length ? '' : 'dn'),
      cell('Applied', d.mode === 'apply' ? 'yes (veto / shrink)' : 'report only', d.mode === 'apply' ? 'up' : 'muted')].join('');
    $('fund-notes').textContent = p.notes.join(' · ');
    $('fund-ladder').innerHTML = '<thead><tr><th>Fund</th><th>Tier</th><th>Positions</th><th>Order</th><th>Risk / trade</th><th>Capacity</th><th>Coins tradable</th><th>Timeframes that pay</th></tr></thead><tbody>' +
      d.ladder.map(r => `<tr${r.tier === p.tier ? ' class="sel"' : ''}><td class="num">${usd(r.nav)}</td><td>${esc(r.tier)}</td><td class="num">${r.max_positions}</td>` +
        `<td class="num">${usd(r.order_usd)}</td><td class="num">${(r.risk_per_trade * 100).toFixed(2)}%</td><td class="num">${usd(r.capacity_usd)}</td>` +
        `<td class="num">${r.tradable_coins}</td><td>${esc(r.intervals_ok.join(' · '))}</td></tr>`).join('') + '</tbody>';
    const coins = Object.entries(p.coins).sort((a, b) => a[1].round_trip_bps - b[1].round_trip_bps);
    $('fund-coins').innerHTML = coins.length ? '<thead><tr><th>Coin</th><th>Tradable</th><th>Max order</th><th>Liquidity cap</th><th>Impact</th><th>Round trip</th><th>Timeframes that pay</th></tr></thead><tbody>' +
      coins.map(([s, c]) => `<tr><td>${esc(s)}</td><td>${c.tradable ? 'yes' : `<span class="warn" title="${esc(c.why)}">no</span>`}</td>` +
        `<td class="num">${usd(c.max_order_usd)}</td><td class="num">${usd(c.liquidity_cap_usd)}</td><td class="num">${(+c.impact_bps).toFixed(1)} bp</td>` +
        `<td class="num">${(+c.round_trip_bps).toFixed(1)} bp</td><td>${esc(c.intervals_ok.join(' · ') || '—')}</td></tr>`).join('') + '</tbody>'
      : '<tr><td class="empty">No liquidity data yet: it is fetched on the first load and refreshed by the learning agent every 6 h.</td></tr>';
    $('fund-method').textContent = d.method || '';
    return;
  }
}
$('fund-run').addEventListener('click', () => load(true));
$('fund-nav').addEventListener('keydown', e => { if (e.key === 'Enter') load(true); });
load(false);
})();
