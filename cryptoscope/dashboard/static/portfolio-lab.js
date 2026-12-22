/* ZILLERS Portfolio Lab: backtest crypto mixes with periodic rebalancing (GET /api/lab/portfolio). */
(() => {
'use strict';
const $ = id => document.getElementById(id);
if (!$('pf-run')) return;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const pct = (v, d = 1) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const cls = v => v == null ? '' : v >= 0 ? 'up' : 'dn';
const COLORS = {equal: '#22e39b', inverse_vol: '#4aa8ff', hrp: '#3fd0d4', erc: '#ff6b8a', vol_target: '#e8d44d', trend: '#ffb547', hold_mix: '#a98bff', btc_only: '#8b919e'};
let chart = null, series = [];

function draw(d) {
  if (!window.LightweightCharts) return;
  const el = $('pf-chart');
  if (!chart) {
    chart = LightweightCharts.createChart(el, {autoSize: true,
      layout: {background: {color: 'transparent'}, textColor: '#8b919e', fontFamily: 'Consolas, monospace', fontSize: 10, attributionLogo: false},
      grid: {vertLines: {color: 'rgba(220,225,235,0.06)'}, horzLines: {color: 'rgba(220,225,235,0.06)'}},
      rightPriceScale: {borderColor: 'rgba(220,225,235,0.16)'}, timeScale: {borderColor: 'rgba(220,225,235,0.16)'}});
  }
  series.forEach(s => chart.removeSeries(s));
  series = d.results.map(r => {
    const s = chart.addLineSeries({color: COLORS[r.mix] || '#d4d8e0', lineWidth: r.mix === 'btc_only' ? 1 : 2,
      lineStyle: r.mix === 'btc_only' ? 2 : 0, priceLineVisible: false, lastValueVisible: false, title: r.label});
    s.setData(r.curve.map((v, i) => ({time: d.times[i], value: (v - 1) * 100})));
    return s;
  });
  chart.timeScale().fitContent();
}

function render(d) {
  const day = t => new Date(t * 1000).toISOString().slice(0, 10);
  $('pf-meta').textContent = `${d.assets.join(' · ')} · ${d.days} days (${day(d.from)} → ${day(d.to)}) · rebalance ${d.rebalance} · ${Math.round(d.cash * 100)}% cash · ${d.fee_bps} bp/side`;
  const best = Math.max(...d.results.map(r => r.sharpe));
  $('pf-tbl').innerHTML = '<tr><th></th><th>MIX</th><th class="num">RETURN</th><th class="num">CAGR</th><th class="num">VOL</th><th class="num">SHARPE</th>' +
    '<th class="num">MAX DD</th><th class="num">CALMAR</th><th class="num">REBALANCES</th><th class="num" title="Sum of |weight changes| per year">TURNOVER/YR</th>' +
    '<th class="num" title="Fees as % of starting equity">FEES</th><th>FINAL WEIGHTS</th></tr>' +
    d.results.map(r => `<tr><td><span class="sw" style="background:${COLORS[r.mix] || '#d4d8e0'}"></span></td>` +
      `<td><b>${esc(r.label)}</b>${r.sharpe === best ? ' <span class="up" title="best Sharpe">★</span>' : ''}</td>` +
      `<td class="num ${cls(r.total_return)}">${pct(r.total_return)}</td><td class="num ${cls(r.cagr)}">${pct(r.cagr)}</td>` +
      `<td class="num">${pct(r.vol, 0).replace('+', '')}</td><td class="num">${r.sharpe.toFixed(2)}</td><td class="num dn">${pct(r.max_drawdown)}</td>` +
      `<td class="num">${r.calmar == null ? '—' : r.calmar.toFixed(2)}</td><td class="num">${r.rebalances}</td>` +
      `<td class="num">${r.turnover_per_year == null ? '—' : r.turnover_per_year.toFixed(2) + '×'}</td><td class="num">${(r.fees_paid * 100).toFixed(2)}%</td>` +
      `<td class="muted">${Object.entries(r.final_weights).filter(([, w]) => w > 0.0005).map(([a, w]) => `${esc(a)} ${Math.round(w * 100)}%`).join(' · ')}</td></tr>`).join('');
  $('pf-method').textContent = d.method;
  draw(d);
}

async function run() {
  $('pf-run').disabled = true; $('pf-meta').textContent = 'running…';
  try {
    const q = new URLSearchParams({assets: $('pf-assets').value, rebalance: $('pf-rebalance').value, cash: $('pf-cash').value, fee_bps: $('pf-fee').value});
    const d = await (await fetch(`/api/lab/portfolio?${q}`)).json();
    if (d.status === 'INSUFFICIENT_DATA') throw new Error(`only ${d.days} shared days (needs ${d.required})`);
    if (d.status !== 'OK') throw new Error(d.error || d.status);
    render(d);
  } catch (e) { $('pf-meta').textContent = `failed: ${e.message}`; }
  $('pf-run').disabled = false;
}
$('pf-run').addEventListener('click', run);
$('pf-assets').addEventListener('keydown', e => { if (e.key === 'Enter') run(); });
// Run once the section scrolls into view, so the Lab's own first run is not slowed down.
new IntersectionObserver((entries, obs) => { if (entries.some(e => e.isIntersecting)) { obs.disconnect(); run(); } }).observe($('portfolio'));
})();
