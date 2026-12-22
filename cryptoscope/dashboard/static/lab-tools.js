/* ZILLERS Lab tools: bias check (freqtrade ideas), parameter robustness map (backtesting.py / vectorbt ideas)
   and the QuantConnect LEAN cross-check. All three read the coin / interval / fee chosen at the top of the Lab. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct = (v, d = 1) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const num = (v, d = 2) => v == null ? '—' : (+v).toFixed(d);
const sym = () => ($('symbol').value || 'BTCUSDT').trim().toUpperCase();
const iv = () => $('interval').value;
const kpis = items => `<div class="tool-kpis">${items.map(([k, v]) => `<div><span>${esc(k)}</span><b>${v}</b></div>`).join('')}</div>`;

/* Poll a background-job URL until it is done; `onTick` shows progress. */
async function poll(url, onTick) {
  for (let i = 0; i < 600; i++) {
    const r = await fetch(url).then(x => x.json());
    if (r.job !== 'RUNNING') return r;
    onTick(r.same_request === false ? `busy with ${(r.for || []).join(' ')} — waiting…` : `running: ${r.progress || '…'}`);
    await new Promise(res => setTimeout(res, 2000));
    url = url.replace(/[?&]refresh=1/, '');
  }
  throw new Error('timed out');
}

// ------------------------------------------------------------------ bias check
async function runBias(refresh) {
  const btn = $('bias-run');
  btn.disabled = true;
  try {
    const d = await poll(`/api/lab/bias?symbol=${encodeURIComponent(sym())}&interval=${iv()}${refresh ? '&refresh=1' : ''}`,
                         t => { $('bias-sum').textContent = t; });
    if (d.status !== 'OK') { $('bias-sum').textContent = d.error || 'Bias check unavailable'; return; }
    const rows = d.rows.slice().sort((a, b) => rank(b) - rank(a) || (b.startup?.startup_bars || 0) - (a.startup?.startup_bars || 0));
    $('bias-sum').innerHTML = kpis([
      ['CHECKED', `${d.checked} on ${esc(d.symbol)} ${esc(d.interval)}`],
      ['LOOKAHEAD', d.lookahead_failures.length ? `<span class="dn">${d.lookahead_failures.length} FAIL</span>` : '<span class="up">none found</span>'],
      ['STARTUP-UNSTABLE', d.unstable.length ? `<span class="warn">${d.unstable.length}</span>` : '<span class="up">none</span>'],
      ['BARS', d.bars]]);
    $('bias-tbl').innerHTML = '<thead><tr><th>Strategy</th><th>Lookahead</th><th>Startup bars</th><th>Startup</th><th>Time</th></tr></thead><tbody>' +
      rows.map(r => {
        if (r.error) return `<tr><td>${esc(r.label)}</td><td colspan="4" class="dn">error: ${esc(r.error)}</td></tr>`;
        const la = r.lookahead, st = r.startup;
        const laTag = la.status === 'PASS' ? '<span class="tag ok">PASS</span>'
          : `<span class="tag bad" title="${esc(JSON.stringify(la.biased_cuts || la.detail))}">${esc(la.status)}</span>`;
        const stTag = st.status === 'OK' ? '<span class="tag ok">OK</span>'
          : `<span class="tag warn" title="decisions still differ ${pct(st.mismatch_after_limit)} of the time after ${d.settle_limit} bars">UNSTABLE</span>`;
        return `<tr><td>${esc(r.label)}</td><td>${laTag}</td><td>${st.startup_bars}</td><td>${stTag}</td><td class="muted">${(r.ms / 1000).toFixed(1)} s</td></tr>`;
      }).join('') + '</tbody>';
  } catch (e) {
    $('bias-sum').textContent = 'Bias check failed: ' + e.message;
  } finally { btn.disabled = false; }
}
const rank = r => r.error ? 3 : (r.lookahead?.status !== 'PASS' ? 2 : r.startup?.status !== 'OK' ? 1 : 0);
$('bias-run').addEventListener('click', e => runBias(e.shiftKey));

// ------------------------------------------------------------------ parameter robustness map
fetch('/api/lab/params').then(r => r.json()).then(d => {
  $('pm-strat').innerHTML = (d.strategies || []).map(s => `<option value="${esc(s.key)}">${esc(s.label)} (${esc(s.x)} × ${esc(s.y)})</option>`).join('');
}).catch(() => {});
let pmData = null;

function cellColour(v, metric, lo, hi) {
  if (v == null) return 'transparent';
  if (metric === 'trades') { const a = hi > lo ? (v - lo) / (hi - lo) : 0.5; return `rgba(74,168,255,${0.1 + a * 0.5})`; }
  const scale = metric === 'sharpe' ? 1.0 : metric === 'max_drawdown' ? 0.5 : 1.0;
  const a = Math.min(1, Math.abs(v) / scale) * 0.6 + 0.06;
  const good = metric === 'max_drawdown' ? v > -0.25 : v >= 0;
  return good ? `rgba(46,230,166,${a})` : `rgba(255,93,125,${a})`;
}

function drawMap() {
  const d = pmData;
  if (!d) return;
  const m = $('pm-metric').value;
  const fmt = v => v == null ? '—' : m === 'sharpe' ? num(v) : m === 'trades' ? v : pct(v, 0);
  const vals = d.cells.filter(c => c.valid).map(c => c[m]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const at = (x, y) => d.cells.find(c => c[d.x.name] === x && c[d.y.name] === y);
  const isDef = c => c && c[d.x.name] === d.default[d.x.name] && c[d.y.name] === d.default[d.y.name];
  const isBest = c => c && d.best_cell && c[d.x.name] === d.best_cell[d.x.name] && c[d.y.name] === d.best_cell[d.y.name];
  $('pm-tbl').innerHTML = `<thead><tr><th>${esc(d.y.name)} ↓ / ${esc(d.x.name)} →</th>${d.x.values.map(x => `<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>` +
    d.y.values.map(y => `<tr><th>${esc(y)}</th>${d.x.values.map(x => {
      const c = at(x, y);
      if (!c || !c.valid) return '<td class="muted">·</td>';
      const tip = `${d.x.name}=${x} ${d.y.name}=${y} · Sharpe ${num(c.sharpe)} · return ${pct(c.total_return)} · max DD ${pct(c.max_drawdown)} · ${c.trades} trades`;
      return `<td class="${isDef(c) ? 'def' : ''}${isBest(c) ? ' best' : ''}" style="background:${cellColour(c[m], m, lo, hi)}" title="${esc(tip)}">${fmt(c[m])}</td>`;
    }).join('')}</tr>`).join('') + '</tbody>';
}

async function runMap() {
  const btn = $('pm-run');
  btn.disabled = true;
  $('pm-sum').textContent = 'Running the grid…';
  try {
    const q = new URLSearchParams({symbol: sym(), interval: iv(), fee_bps: $('fee').value, strategy: $('pm-strat').value});
    const d = await fetch('/api/lab/params?' + q).then(r => r.json());
    if (d.status !== 'OK') { $('pm-sum').textContent = d.error || `Not enough data (${d.bars || 0} bars)`; $('pm-tbl').innerHTML = ''; return; }
    pmData = d;
    const v = d.verdict, cls = v === 'ROBUST' ? 'ok' : v === 'FRAGILE' ? 'warn' : 'bad';
    const def = d.default_cell || {}, best = d.best_cell || {};
    $('pm-sum').innerHTML = kpis([
      ['VERDICT', `<span class="tag ${cls}">${esc(v)}</span>`],
      ['DEFAULT', `${esc(d.x.name)} ${esc(d.default[d.x.name])} · ${esc(d.y.name)} ${esc(d.default[d.y.name])}`],
      ['DEFAULT SHARPE', `${num(def.sharpe)} <span class="muted">(beats ${pct(d.default_percentile, 0)} of cells)</span>`],
      ['PLATEAU', d.plateau == null ? '—' : num(d.plateau)],
      ['CELLS SHARPE > 0', pct(d.positive_share, 0)],
      ['BEST CELL', `${num(best.sharpe)} @ ${esc(best[d.x.name])}/${esc(best[d.y.name])}`],
      ['BEST CELL DSR p', `<span class="${d.best_dsr_p < 0.05 ? 'up' : 'dn'}">${num(d.best_dsr_p)}</span> <span class="muted">(${d.trials} cells searched)</span>`]]) +
      `<p class="muted" style="font-size:11px;margin:0 0 6px">Outlined cell = the Lab's default · ★ = best cell. ${d.best_dsr_p >= 0.05
        ? 'Even the best cell is consistent with luck once the search is counted (DSR p ≥ 0.05): picking it would be overfitting.'
        : 'The best cell survives the search penalty (DSR p < 0.05); it still has to pass the promotion gate like any candidate.'}</p>`;
    drawMap();
  } catch (e) {
    $('pm-sum').textContent = 'Map failed: ' + e.message;
  } finally { btn.disabled = false; }
}
$('pm-run').addEventListener('click', runMap);
$('pm-metric').addEventListener('change', drawMap);

async function runWalkForward() {
  const btn = $('wf-run');
  btn.disabled = true;
  $('wf-sum').textContent = 'Walk-forward running…';
  try {
    const q = new URLSearchParams({symbol: sym(), interval: iv(), fee_bps: $('fee').value, strategy: $('pm-strat').value});
    const d = await fetch('/api/lab/walkforward?' + q).then(r => r.json());
    if (d.status !== 'OK') { $('wf-sum').textContent = d.error || `Not enough data (${d.bars || 0} bars)`; $('wf-tbl').innerHTML = ''; return; }
    const cls = d.verdict === 'OPTIMISATION HELPS' ? 'ok' : d.verdict.startsWith('BETTER') ? 'warn' : 'bad';
    $('wf-sum').innerHTML = kpis([
      ['WALK-FORWARD', `<span class="tag ${cls}">${esc(d.verdict)}</span>`],
      ['OPTIMISED OOS', `${pct(d.oos_return)} <span class="muted">Sharpe ${num(d.oos_sharpe)}</span>`],
      ['DEFAULTS OOS', `${pct(d.default_oos_return)} <span class="muted">Sharpe ${num(d.default_oos_sharpe)}</span>`],
      ['WF EFFICIENCY', num(d.efficiency)], ['PARAM CHANGES', `${d.param_changes} / ${d.folds - 1}`],
      ['DSR p', `<span class="${d.dsr_p < 0.05 ? 'up' : 'dn'}">${num(d.dsr_p)}</span> <span class="muted">(${d.cells} cells)</span>`]]);
    const day = t => new Date(t * 1000).toISOString().slice(0, 10);
    $('wf-tbl').innerHTML = '<thead><tr><th>Test window</th><th>Chosen on the past</th><th>Train Sharpe</th><th>Test return</th><th>Test Sharpe</th><th>Defaults return</th></tr></thead><tbody>' +
      d.windows.map(w => `<tr><td>${day(w.from)} → ${day(w.to)}</td><td>${esc(Object.entries(w.params).map(([k, v]) => k + ' ' + v).join(', '))}</td>` +
        `<td class="num">${num(w.train_sharpe)}</td><td class="num ${w.test_return >= 0 ? 'up' : 'dn'}">${pct(w.test_return)}</td>` +
        `<td class="num">${num(w.test_sharpe)}</td><td class="num ${w.default_test_return >= 0 ? 'up' : 'dn'}">${pct(w.default_test_return)}</td></tr>`).join('') + '</tbody>';
  } catch (e) {
    $('wf-sum').textContent = 'Walk-forward failed: ' + e.message;
  } finally { btn.disabled = false; }
}
$('wf-run').addEventListener('click', runWalkForward);

// ------------------------------------------------------------------ intrabar (1-minute) check of the report strategy
$('ib-run').addEventListener('click', async () => {
  const btn = $('ib-run');
  btn.disabled = true;
  try {
    const key = $('rep-strat').value;
    const d = await poll(`/api/lab/intrabar?symbol=${encodeURIComponent(sym())}&interval=${iv()}&strategy=${encodeURIComponent(key)}`,
                         t => { $('ib-out').textContent = t; });
    if (d.status !== 'OK') { $('ib-out').textContent = d.error || 'Intrabar check failed'; return; }
    $('ib-out').innerHTML = `<b>${esc(d.label)}</b>: ${d.trades} bracket trades · ${d.ambiguous} bars touched both stop and target · ` +
      `${d.checked} replayed on 1-minute candles · <b>${d.target_first}</b> really hit the target first · expectancy ` +
      `<span class="${(d.expectancy_before || 0) >= 0 ? 'up' : 'dn'}">${pct(d.expectancy_before, 3)}</span> → ` +
      `<span class="${(d.expectancy_after || 0) >= 0 ? 'up' : 'dn'}">${pct(d.expectancy_after, 3)}</span> · win rate ` +
      `${pct(d.win_rate_before, 0)} → ${pct(d.win_rate_after, 0)} <span class="muted">(the gate keeps the conservative stop-first rule)</span>`;
  } catch (e) {
    $('ib-out').textContent = 'Intrabar check failed: ' + e.message;
  } finally { btn.disabled = false; }
});

// ------------------------------------------------------------------ QuantConnect LEAN cross-check
let leanReady = null;
fetch('/api/lab/lean').then(r => r.json()).then(d => {
  leanReady = !!d.available;
  if (!leanReady) $('ln-sum').textContent = 'LEAN is not installed on this machine (~/lean with the .NET 10 SDK; in WSL on Windows). See docs/LEAN_CROSSCHECK.md.';
}).catch(() => {});
// strategy list = the Lab's candidates once the Lab has loaded
const fillLeanStrategies = setInterval(() => {
  const d = window.__lab && window.__lab.data;
  if (!d || !d.results) return;
  const cur = $('ln-strat').value;
  $('ln-strat').innerHTML = d.results.filter(r => !r.error).map(r => `<option value="${esc(r.key)}">${esc(r.label)}</option>`).join('');
  if (cur) $('ln-strat').value = cur;
  if ($('ln-strat').options.length) clearInterval(fillLeanStrategies);
}, 1000);

async function runLean(refresh) {
  if (!['1h', '1d'].includes(iv())) { $('ln-sum').textContent = 'The LEAN cross-check supports 1h and 1d bars: pick one of them in the interval box above.'; return; }
  if (leanReady === false) return;
  const btn = $('ln-run');
  btn.disabled = true;
  try {
    const q = new URLSearchParams({symbol: sym(), interval: iv(), fee_bps: $('fee').value, strategy: $('ln-strat').value});
    if (refresh) q.set('refresh', '1');
    const d = await poll('/api/lab/lean?' + q, t => { $('ln-sum').textContent = t; });
    if (d.status !== 'OK') { $('ln-sum').textContent = d.error || 'LEAN cross-check failed'; $('ln-tbl').innerHTML = ''; return; }
    const m = d.comparison, st = d.lean_statistics || {};
    const agree = m.trades.lab === m.trades.lean && m.trades.matched === m.trades.lab && (m.max_gap ?? 1) < 0.002;
    $('ln-sum').innerHTML = kpis([
      ['VERDICT', `<span class="tag ${agree ? 'ok' : 'warn'}">${agree ? 'ENGINES AGREE' : 'DIFFERENCES'}</span>`],
      ['TRADES lab / LEAN / matched', `${m.trades.lab} / ${m.trades.lean} / ${m.trades.matched}`],
      ['RETURN lab', pct(m.return.lab, 2)], ['RETURN LEAN', pct(m.return.lean, 2)],
      ['MAX GAP / TRADE', pct(m.max_gap, 3)], ['SAME WIN/LOSS', pct(m.same_sign, 0)],
      // LEAN's own Sharpe is for its whole (mostly idle) cash account, so it says nothing about the strategy: not shown
      ['LEAN FEES', `${num(m.lean_fees)} USDT`], ['LEAN ORDERS', esc(st['Total Orders'] || '—')],
      ['PERIOD', `${esc(d.period[0])} → ${esc(d.period[1])}`]]) +
      `<p class="muted" style="font-size:11px;margin:0 0 6px">${esc(d.label)} on ${esc(d.symbol)} ${esc(d.interval)} · ${esc(d.engine)} · ${d.seconds} s` +
      `${d.excluded_today ? ` · today's ${d.excluded_today} bar(s) left out (LEAN backtests end yesterday)` : ''}` +
      `${d.open_trade && (d.open_trade.lab || d.open_trade.lean) ? ` · open at the end: Lab ${esc(d.open_trade.lab || 'none')}, LEAN ${esc(d.open_trade.lean || 'none')}` : ''}</p>`;
    $('ln-tbl').innerHTML = '<thead><tr><th>Signal bar (UTC)</th><th>Lab entry</th><th>LEAN entry</th><th>Lab exit</th><th>LEAN exit</th><th>Lab net</th><th>LEAN net</th><th>Gap</th><th>LEAN fees</th></tr></thead><tbody>' +
      m.pairs.slice().reverse().map(p => {
        const gap = p.lean_net == null ? null : p.lean_net - p.lab_net;
        return `<tr><td>${esc(p.signal)}</td><td class="num">${num(p.lab_entry, 4)}</td><td class="num">${p.lean_entry == null ? '—' : num(p.lean_entry, 4)}</td>` +
          `<td class="num">${num(p.lab_exit, 4)}</td><td class="num">${p.lean_exit == null ? '—' : num(p.lean_exit, 4)}</td>` +
          `<td class="num ${p.lab_net >= 0 ? 'up' : 'dn'}">${pct(p.lab_net, 2)}</td><td class="num ${p.lean_net == null ? '' : p.lean_net >= 0 ? 'up' : 'dn'}">${p.lean_net == null ? '<span class="dn">missing</span>' : pct(p.lean_net, 2)}</td>` +
          `<td class="num">${gap == null ? '—' : pct(gap, 3)}</td><td class="num">${p.lean_fees == null ? '—' : num(p.lean_fees)}</td></tr>`;
      }).join('') + '</tbody>';
    $('ln-method').textContent = d.method;
  } catch (e) {
    $('ln-sum').textContent = 'LEAN cross-check failed: ' + e.message;
  } finally { btn.disabled = false; }
}
$('ln-run').addEventListener('click', e => runLean(e.shiftKey));

// ------------------------------------------------------------------ microstructure & HFT lab
const bp = v => v == null ? '—' : `${(v * 10000).toFixed(2)} bp`;
async function runMicro() {
  const btn = $('mi-run');
  btn.disabled = true;
  try {
    const d = await poll(`/api/lab/micro?symbol=${encodeURIComponent(sym())}&refresh=1`, t => { $('mi-sum').textContent = t; });
    if (d.status !== 'OK') { $('mi-sum').textContent = d.error || 'Measurement failed'; return; }
    const b = d.book, t = d.trades || {}, k = d.kyle || {}, as = d.avellaneda_stoikov || {}, ac = d.almgren_chriss_example;
    $('mi-sum').innerHTML = kpis([
      ['LATENCY (REST)', `${d.latency_ms.median.toFixed(0)} ms <span class="muted">p95 ${d.latency_ms.p95.toFixed(0)}</span>`],
      ['CLOCK OFFSET', `${d.clock_offset_ms.toFixed(0)} ms`],
      ['SPREAD', bp(b.spread)], ['MICROPRICE − MID', bp(b.microprice / b.mid - 1)],
      ['L1 IMBALANCE', num(b.l1_imbalance)],
      ['DEPTH ±10 bp', `$${Math.round(b.depth_usd_10bp.bid).toLocaleString()} / $${Math.round(b.depth_usd_10bp.ask).toLocaleString()}`],
      ['OFI (15 s)', num(d.ofi.sum, 3)],
      ['KYLE λ', k.lambda == null ? '—' : `${num(k.lambda, 4)} <span class="muted">t ${num(k.t, 1)}</span>`],
      ['EFFECTIVE SPREAD', bp(t.effective_spread)], ['REALISED SPREAD (5 s)', bp(t.realized_spread)], ['PRICE IMPACT (5 s)', bp(t.price_impact)],
      ['TRADE-SIGN AUTOCORR', num(t.trade_sign_autocorr)], ['BURSTINESS', num(t.burstiness)], ['BUYER-INITIATED', t.buy_share == null ? '—' : Math.round(t.buy_share * 100) + '%'],
      ['MEAN 1-S MOVE', bp(d.typical_1s_move)], ['A-S QUOTES', as.bid_quote ? `${num(as.bid_quote, 2)} / ${num(as.ask_quote, 2)}` : '—'],
      ['AC $10k SELL COST', ac ? `$${num(ac.risk_averse.expected_cost_usdt)} ± ${num(ac.risk_averse.cost_sd_usdt)}` : '—'],
      ['HFT VIABLE HERE', d.feasibility.hft_viable ? '<span class="tag ok">YES</span>' : '<span class="tag bad">NO</span>']]) +
      `<p class="muted" style="font-size:11px;margin:0 0 6px">${esc(d.feasibility.summary)} · ${t.trades || 0} trades in ${d.seconds} s on ${esc(d.symbol)}</p>`;
    $('mi-feas').innerHTML = '<thead><tr><th>Requirement</th><th>Measured</th><th>Verdict</th><th>Why</th></tr></thead><tbody>' +
      d.feasibility.checks.map(c => `<tr><td>${esc(c.item)}</td><td class="num">${c.item.includes('ms') ? num(c.value, 0) + ' ms' : pct(c.value, 3)}</td>` +
        `<td><span class="tag ${c.verdict === 'fast' ? 'ok' : 'bad'}">${esc(c.verdict)}</span></td><td class="muted">${esc(c.note)}</td></tr>`).join('') + '</tbody>';
    $('mi-method').textContent = d.method;
  } catch (e) {
    $('mi-sum').textContent = 'Measurement failed: ' + e.message;
  } finally { btn.disabled = false; }
}
$('mi-run').addEventListener('click', runMicro);

// ------------------------------------------------------------------ quant catalog
let qc = null;
function drawCatalog() {
  if (!qc) return;
  const cat = $('qc-cat').value, st = $('qc-status').value;
  const rows = (qc.catalog[cat] || []).filter(e => !st || e.status === st);
  const tag = s => s === 'added' ? '<span class="tag ok">ADDED</span>' : s === 'existing' ? '<span class="tag">EXISTING</span>' : '<span class="tag warn">NOT HERE</span>';
  $('qc-tbl').innerHTML = '<thead><tr><th>#</th><th>Name</th><th>Formula / idea</th><th>Source</th><th>Status</th><th>Where / why not</th></tr></thead><tbody>' +
    rows.map((e, i) => `<tr><td class="muted">${i + 1}</td><td>${esc(e.name)}</td><td class="muted" style="white-space:normal;min-width:220px">${esc(e.formula)}</td>` +
      `<td class="muted" style="white-space:normal">${esc(e.source)}</td><td>${tag(e.status)}</td><td class="muted" style="white-space:normal;min-width:200px">${esc(e.where)}</td></tr>`).join('') + '</tbody>';
}
fetch('/api/catalog').then(r => r.json()).then(d => {
  qc = d;
  $('qc-cat').innerHTML = Object.keys(d.catalog).map(k => `<option>${esc(k)}</option>`).join('');
  $('qc-sum').innerHTML = Object.entries(d.summary).map(([k, v]) =>
    `<div><span>${esc(k.toUpperCase())}</span><b>${v.total}</b> <span class="muted" style="display:inline">${v.existing || 0} existing · ${v.added || 0} added · ${v.no || 0} not here</span></div>`).join('');
  drawCatalog();
}).catch(() => {});
$('qc-cat').addEventListener('change', drawCatalog);
$('qc-status').addEventListener('change', drawCatalog);
})();
