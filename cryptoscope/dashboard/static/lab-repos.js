/* ZILLERS Lab: order-flow footprint (flowsurface idea), arbitrage scanner (ccxt + Jane Street ETC idea) and the
   factor-mining agent (Microsoft RD-Agent idea). Research only: nothing here places, sizes or promotes a trade. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num = (v, d = 2) => v == null ? '—' : (+v).toFixed(d);
const bps = v => v == null ? '—' : `${v >= 0 ? '+' : ''}${(+v).toFixed(2)} bp`;
const cls = v => v == null ? '' : v > 0 ? 'up' : v < 0 ? 'dn' : '';
const sym = () => ($('symbol').value || 'BTCUSDT').trim().toUpperCase();
const kpis = items => `<div class="tool-kpis">${items.map(([k, v]) => `<div><span>${esc(k)}</span><b>${v}</b></div>`).join('')}</div>`;

async function poll(url, onTick) {
  for (let i = 0; i < 900; i++) {
    const r = await fetch(url).then(x => x.json());
    if (r.job !== 'RUNNING') return r;
    onTick(r.same_request === false ? `busy with ${(r.for || []).join(' ')} — waiting…` : `running: ${r.progress || '…'}`);
    await new Promise(res => setTimeout(res, 2000));
    url = url.replace(/[?&]refresh=1/, '');
  }
  throw new Error('timed out');
}

// ------------------------------------------------------------------ footprint
function drawFootprint(d) {
  const cv = $('fp-canvas');
  cv.style.display = '';
  const W = cv.clientWidth || 1200, H = 360;
  const dpr = window.devicePixelRatio || 1;
  cv.width = W * dpr; cv.height = H * dpr;
  const g = cv.getContext('2d');
  g.scale(dpr, dpr);
  g.clearRect(0, 0, W, H);
  const bars = d.bars.slice(-60);
  if (!bars.length) return;
  const hi = Math.max(...bars.map(b => b.high)), lo = Math.min(...bars.map(b => b.low));
  const axis = 70, foot = 22, colW = (W - axis) / bars.length;
  const rows = Math.max(1, Math.round((hi - lo) / d.step) + 1);
  const rowH = (H - foot) / rows;
  const y = p => (hi - p) / d.step * rowH;
  const maxVol = Math.max(...bars.flatMap(b => b.levels.map(l => l.buy + l.sell)), 1e-12);
  g.font = '10px ui-monospace, monospace';
  bars.forEach((b, i) => {
    const x = axis + i * colW;
    for (const l of b.levels) {
      const v = l.buy + l.sell, imb = v > 0 ? (l.buy - l.sell) / v : 0;
      const a = 0.15 + 0.85 * Math.sqrt(v / maxVol);
      g.fillStyle = imb >= 0 ? `rgba(34,227,155,${(a * (0.35 + 0.65 * imb)).toFixed(3)})` : `rgba(255,92,108,${(a * (0.35 - 0.65 * imb)).toFixed(3)})`;
      g.fillRect(x + 1, y(l.price) - rowH + 1, colW - 2, Math.max(1, rowH - 1));
      if (l.buy_imb || l.sell_imb) { g.fillStyle = l.buy_imb ? '#22e39b' : '#ff5c6c'; g.fillRect(x + (l.buy_imb ? colW - 4 : 1), y(l.price) - rowH + 1, 3, Math.max(1, rowH - 1)); }
    }
    g.strokeStyle = '#e8c547'; g.lineWidth = 1;
    g.strokeRect(x + 1, y(b.poc) - rowH + 1, colW - 2, Math.max(1, rowH - 1));
    g.fillStyle = b.delta >= 0 ? '#22e39b' : '#ff5c6c';
    g.textAlign = 'center';
    if (colW > 26) g.fillText(Math.abs(b.delta) >= 100 ? b.delta.toFixed(0) : b.delta.toFixed(2), x + colW / 2, H - 6);
    if (b.absorption) { g.fillStyle = '#e8c547'; g.fillText('◆', x + colW / 2, H - foot + 2); }
  });
  g.fillStyle = '#8b949e'; g.textAlign = 'right';
  for (let k = 0; k <= 6; k++) { const p = hi - (hi - lo) * k / 6; g.fillText(p.toPrecision(7), axis - 6, y(p) + 3); }
}

async function runFootprint() {
  const btn = $('fp-run');
  btn.disabled = true;
  try {
    const d = await poll(`/api/orderflow/footprint?symbol=${encodeURIComponent(sym())}&minutes=${$('fp-min').value}&bar=${$('fp-bar').value}&refresh=1`,
                         t => { $('fp-sum').textContent = t; });
    if (d.status !== 'OK') { $('fp-sum').textContent = d.error || d.status || 'No trades'; return; }
    const s = d.summary || {};
    $('fp-sum').innerHTML = kpis([
      ['TRADES', `${d.trades.toLocaleString()} in ${num(d.covered_minutes, 1)} min${d.truncated ? ' <span class="warn">(cut)</span>' : ''}`],
      ['ROW SIZE', num(d.step, 8).replace(/0+$/, '').replace(/\.$/, '')], ['BUYER-INITIATED', s.buy_share == null ? '—' : Math.round(s.buy_share * 100) + '%'],
      ['CVD', `<span class="${cls(s.cvd)}">${num(s.cvd, 3)}</span>`], ['LAST POC', num(s.last_poc, 6)],
      ['STACKED BUY / SELL', `${s.stacked_buy_bars} / ${s.stacked_sell_bars}`], ['ABSORPTION BARS', s.absorption_bars],
      ['CVD DIVERGENCE (5 bars)', s.recent_cvd_divergence ? `<span class="warn">${esc(s.recent_cvd_divergence)}</span>` : 'none']]);
    $('fp-method').textContent = d.method;
    drawFootprint(d);
  } catch (e) { $('fp-sum').textContent = 'Footprint failed: ' + e.message; }
  finally { btn.disabled = false; }
}
$('fp-run').addEventListener('click', runFootprint);

// ------------------------------------------------------------------ arbitrage
async function runArb(refresh = true) {
  const btn = $('arb-run');
  btn.disabled = true;
  try {
    const d = await poll('/api/arb/scan' + (refresh ? '?refresh=1' : ''), t => { $('arb-sum').textContent = t; });
    if (d.status !== 'OK') { $('arb-sum').textContent = d.error || 'Scan failed'; return; }
    const h = d.history || {}, tri = d.triangular || {};
    const errs = Object.keys(d.venue_errors || {});
    $('arb-sum').innerHTML = kpis([
      ['VENUES', `${d.venues_ok.length}${errs.length ? ` <span class="warn">(${errs.map(esc).join(', ')} failed)</span>` : ''}`],
      ['BEST CROSS-VENUE', d.cross[0] ? `<span class="${cls(d.cross[0].net_bps)}">${bps(d.cross[0].net_bps)}</span> ${esc(d.cross[0].coin)}` : '—'],
      ['TRIANGULAR LOOPS', `${tri.loops_checked || 0} · ${tri.positive || 0} positive`],
      ['SCANS LOGGED', h.scans || 0], ['EVER POSITIVE (CROSS)', h.cross_positive_share == null ? '—' : Math.round(h.cross_positive_share * 100) + '%'],
      ['EVER POSITIVE (TRI)', h.tri_positive_share == null ? '—' : Math.round(h.tri_positive_share * 100) + '%']]);
    $('arb-tbl').innerHTML = '<thead><tr><th>Coin</th><th>Buy on</th><th>Sell on</th><th>Gross</th><th>Fees</th><th>Net</th><th>Venues</th><th>Mid spread</th></tr></thead><tbody>' +
      d.cross.map(r => `<tr><td>${esc(r.coin)}${r.quote_mismatch ? ' <span class="warn" title="USD vs USDT: basis risk">$</span>' : ''}</td><td>${esc(r.buy_on)}</td><td>${esc(r.sell_on)}</td>` +
        `<td class="num">${bps(r.gross_bps)}</td><td class="num">${num(r.fees_bps)} bp</td><td class="num ${cls(r.net_bps)}">${bps(r.net_bps)}</td>` +
        `<td class="num">${r.venues}</td><td class="num">${num(r.mid_dispersion_bps)} bp</td></tr>`).join('') + '</tbody>';
    $('tri-tbl').innerHTML = '<thead><tr><th>Binance loop</th><th>Markets</th><th>Gross</th><th>Net (3 fees)</th><th>Top-of-book size</th></tr></thead><tbody>' +
      (tri.best || []).map(r => `<tr><td>${esc(r.path)}</td><td class="muted">${r.markets.map(esc).join(' · ')}</td><td class="num">${bps(r.gross_bps)}</td>` +
        `<td class="num ${cls(r.net_bps)}">${bps(r.net_bps)}</td><td class="num">$${num(r.capacity_usdt, 0)}</td></tr>`).join('') + '</tbody>';
    $('arb-method').textContent = d.method;
  } catch (e) { $('arb-sum').textContent = 'Scan failed: ' + e.message; }
  finally { btn.disabled = false; }
}
$('arb-run').addEventListener('click', () => runArb(true));

// ------------------------------------------------------------------ factor agent
function drawFactors(s, added) {
  const fresh = new Set((added || []).map(r => r.expr));
  const rows = s.leaderboard || [];
  $('fa-tbl').innerHTML = '<thead><tr><th>Factor</th><th>From</th><th>IC train</th><th>IC test</th><th>t test</th><th>Bar</th><th>Verdict</th></tr></thead><tbody>' +
    rows.map(r => `<tr${fresh.has(r.expr) ? ' class="sel"' : ''}><td style="white-space:normal;min-width:240px"><code>${esc(r.expr)}</code><div class="muted" style="font-size:10.5px">${esc(r.hypothesis)}</div></td>` +
      `<td>${esc(r.source)} · ${esc(r.interval)}</td><td class="num ${cls(r.ic_train)}">${num(r.ic_train, 4)}</td><td class="num ${cls(r.ic_test)}">${num(r.ic_test, 4)}</td>` +
      `<td class="num">${num(r.t_test)}</td><td class="num">${num(r.bar_needed)}</td><td>${r.passed ? '<span class="tag ok">PASSES</span>' : '<span class="tag">no</span>'}</td></tr>`).join('') + '</tbody>';
}
async function loadLedger() {
  try {
    const s = await fetch('/api/lab/factor-agent/ledger').then(r => r.json());
    $('fa-method').textContent = s.method || '';
    if (s.trials) {
      $('fa-sum').innerHTML = kpis([['FACTORS TRIED', s.trials], ['PASSED', s.passed], ['FROM THE LLM', s.from_llm]]);
      drawFactors(s, []);
    }
  } catch { /* the ledger is optional */ }
}
async function runFactors() {
  const btn = $('fa-run');
  btn.disabled = true;
  try {
    const d = await poll(`/api/lab/factor-agent?interval=${$('fa-iv').value}&rounds=${$('fa-rounds').value}&refresh=1`, t => { $('fa-sum').textContent = t; });
    if (d.status !== 'OK') { $('fa-sum').textContent = d.error || 'Run failed'; return; }
    const s = d.summary;
    $('fa-sum').innerHTML = kpis([['THIS RUN', `${d.added.length} new · ${d.added.filter(r => r.passed).length} pass`],
      ['PROPOSER', d.source === 'llm' ? 'local LLM' : 'random grammar (LLM busy or off)'], ['REJECTED BY GRAMMAR', d.rejected.length],
      ['FACTORS TRIED', s.trials], ['PASSED (ALL TIME)', s.passed]]);
    drawFactors(s, d.added);
  } catch (e) { $('fa-sum').textContent = 'Run failed: ' + e.message; }
  finally { btn.disabled = false; }
}
$('fa-run').addEventListener('click', runFactors);
loadLedger();
})();
