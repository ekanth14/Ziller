/* Research engines panel: VectorBT sweep, NautilusTrader cross-check, HftBacktest market making (Avellaneda-Stoikov),
   market selection and TensorTrade PPO. Reads the coin / interval / fee chosen at the top of the Lab. */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const pct = (x, d = 2) => x == null || !isFinite(x) ? '—' : `${(x * 100).toFixed(d)}%`;
  const num = (x, d = 2) => x == null || !isFinite(x) ? '—' : Number(x).toLocaleString(undefined, {maximumFractionDigits: d});
  const cls = x => x == null ? '' : (x > 0 ? 'up' : x < 0 ? 'down' : '');
  const sym = () => ($('symbol').value || 'BTCUSDT').trim().toUpperCase();
  const iv = () => $('interval').value;
  const fee = () => $('fee').value;
  let installed = {};
  let busy = false;

  fetch('/api/lab/engines').then(r => r.json()).then(d => {
    installed = Object.fromEntries(Object.entries(d.engines || {}).map(([k, v]) => [k, v.installed]));
    const missing = Object.entries(d.engines || {}).filter(([, v]) => !v.installed).map(([k]) => k);
    $('en-status').textContent = missing.length
      ? `Not installed here: ${missing.join(', ')} — run: python scripts/setup_engines.py`
      : 'All engines are installed. Uses the coin, interval and fee chosen above.';
  }).catch(() => {});

  const fill = setInterval(() => {                     // same strategy list as the strategy report
    const src = $('rep-strat');
    if (src && src.options.length && !$('en-strat').options.length) {
      $('en-strat').innerHTML = src.innerHTML;
      $('en-strat').value = src.value;
    }
    if ($('en-strat').options.length) clearInterval(fill);
  }, 500);

  async function poll(url, tick) {
    for (;;) {
      const r = await fetch(url);
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
      if (d.job !== 'RUNNING') return d;
      tick(`${d.progress || 'working'} …`);
      await new Promise(res => setTimeout(res, 2000));
      url = url.replace('&refresh=1', '');
    }
  }

  async function run(kind, extra, render, engine) {
    if (busy) return;
    if (engine && installed[engine] === false) { $('en-sum').textContent = `${engine} is not installed: python scripts/setup_engines.py ${engine}`; return; }
    busy = true;
    $('en-tbl').innerHTML = '';
    $('en-sum').textContent = 'starting …';
    const q = new URLSearchParams({kind, symbol: sym(), interval: iv(), fee_bps: fee(), ...extra});
    try {
      const d = await poll('/api/lab/engine?' + q, t => { $('en-sum').textContent = t; });
      if (d.status !== 'OK') { $('en-sum').textContent = d.error || d.status || 'failed'; return; }
      render(d);
    } catch (e) {
      $('en-sum').textContent = e.message;
    } finally {
      busy = false;
    }
  }

  const metricRow = (label, m) => `<td>${label}</td><td class="num ${cls(m.total_return)}">${pct(m.total_return)}</td>` +
    `<td class="num">${num(m.sharpe)}</td><td class="num">${pct(m.max_drawdown)}</td><td class="num">${m.trades}</td><td class="num">${pct(m.win_rate, 0)}</td>`;

  function renderVbt(d) {
    $('en-sum').innerHTML = `<b>VectorBT ${esc(d.vectorbt)}</b> · ${d.bars} bars of ${esc(d.symbol)} ${esc(d.interval)} · fee ${num(d.fee_bps)} bp/side · ` +
      `in sample ${esc(d.in_sample[0].slice(0, 10))} → ${esc(d.in_sample[1].slice(0, 10))}, out of sample to ${esc(d.out_of_sample[1].slice(0, 10))} · ` +
      `buy &amp; hold out of sample <span class="${cls(d.buy_and_hold.out_of_sample)}">${pct(d.buy_and_hold.out_of_sample)}</span> · ${num(d.took_s, 0)} s`;
    let h = '<thead><tr><th>Grid</th><th>Cells</th><th>Best in sample</th><th>Window</th><th>Return</th><th>Sharpe</th><th>Max DD</th><th>Trades</th><th>Win</th><th>Cells positive out of sample</th><th>IS↔OOS rank corr</th></tr></thead><tbody>';
    for (const [, f] of Object.entries(d.families)) {
      if (f.status !== 'OK') { h += `<tr><td>${esc(f.label)}</td><td class="num">${f.cells}</td><td colspan="9" class="muted">no cell traded 5 times in sample</td></tr>`; continue; }
      const rc = f.is_oos_rank_corr;
      h += `<tr><td rowspan="2">${esc(f.label)}</td><td class="num" rowspan="2">${f.cells}</td><td rowspan="2">${esc(f.best_params.join(', '))}</td>${metricRow('in sample', f.in_sample)}` +
        `<td class="num" rowspan="2">${pct(f.oos_positive_share, 0)}</td><td class="num ${rc != null && rc < 0.2 ? 'down' : ''}" rowspan="2" title="near 0 or negative: the grid's best cell is noise">${num(rc)}</td></tr>` +
        `<tr>${metricRow('<b>out of sample</b>', f.out_of_sample)}</tr>`;
    }
    $('en-tbl').innerHTML = h + '</tbody>';
  }

  function renderNautilus(d) {
    const m = d.comparison;
    const agree = m.trades.lab === m.trades.engine && m.trades.matched === m.trades.lab && (m.max_gap ?? 1) < 0.002;
    $('en-sum').innerHTML = `<b>NautilusTrader ${esc(d.nautilus)}</b> · ${esc(d.label)} on ${esc(d.symbol)} ${esc(d.interval)} · ` +
      `<span class="${agree ? 'up' : 'down'}">${agree ? 'engines agree' : 'engines differ'}</span> · trades Lab / Nautilus / matched ${m.trades.lab} / ${m.trades.engine} / ${m.trades.matched} · ` +
      `return Lab <span class="${cls(m.return.lab)}">${pct(m.return.lab)}</span>, Nautilus <span class="${cls(m.return.engine)}">${pct(m.return.engine)}</span> · ` +
      `largest per-trade gap ${pct(m.max_gap, 3)} · Nautilus fees ${num(m.engine_fees)} USDT · ${num(d.took_s, 0)} s`;
    $('en-tbl').innerHTML = '<thead><tr><th>Signal bar (UTC)</th><th>Lab entry</th><th>Nautilus entry</th><th>Lab exit</th><th>Nautilus exit</th><th>Lab net</th><th>Nautilus net</th><th>Gap</th></tr></thead><tbody>' +
      m.pairs.slice().reverse().map(p => `<tr><td>${esc(p.signal)}</td><td class="num">${num(p.lab_entry, 6)}</td><td class="num">${num(p.engine_entry, 6)}</td>` +
        `<td class="num">${num(p.lab_exit, 6)}</td><td class="num">${num(p.engine_exit, 6)}</td><td class="num ${cls(p.lab_net)}">${pct(p.lab_net)}</td>` +
        `<td class="num ${cls(p.engine_net)}">${pct(p.engine_net)}</td><td class="num">${p.engine_net == null ? '—' : pct(p.engine_net - p.lab_net, 3)}</td></tr>`).join('') + '</tbody>';
  }

  function renderMM(d) {
    const n = d.net, g = d.gross, r = d.recording;
    $('en-sum').innerHTML = `<b>HftBacktest</b> · Avellaneda-Stoikov quotes on ${esc(d.symbol)} · ${num(d.recorded_seconds, 0)} s of recorded book ` +
      `(${r.depth} book updates, ${r.trade} trades, tick ${r.tick_size}) · quote size ${num(n.order_qty, 6)} (${num(n.order_notional)} USDT) · ` +
      `latency ${d.params.entry_latency_ms} ms · queue model: power probability · ${num(d.took_s, 0)} s`;
    const row = (label, x) => `<tr><td>${label}</td><td class="num">${num(x.fee_bps)}</td><td class="num">${x.fills}</td><td class="num">${num(x.traded_value)}</td>` +
      `<td class="num">${num(x.fees_paid, 4)}</td><td class="num ${cls(x.pnl)}">${num(x.pnl, 4)}</td><td class="num ${cls(x.pnl_bps_of_quote)}">${num(x.pnl_bps_of_quote, 1)}</td>` +
      `<td class="num">${num(x.max_inventory_units, 1)}</td><td class="num">${num(x.quoted_spread_bps, 1)}</td><td class="num">${num(x.sigma_bps_per_sqrt_s, 2)}</td>` +
      `<td class="num">${num(x.kappa_per_bps, 2)}${x.kappa_fitted ? '' : ' (default)'}</td></tr>`;
    $('en-tbl').innerHTML = '<thead><tr><th>Run</th><th>Maker fee bp</th><th>Fills</th><th>Traded USDT</th><th>Fees USDT</th><th>P&amp;L USDT</th><th>P&amp;L bp of quote</th><th>Max inventory (quotes)</th><th>Quoted spread bp</th><th>σ bp/√s</th><th>κ per bp</th></tr></thead><tbody>' +
      row('with the maker fee', n) + row('no fee (gross edge)', g) + '</tbody>';
  }

  function renderSelect(d) {
    $('en-sum').innerHTML = `<b>Market selection</b> (KalshiMarketMaker idea) · maker fee ${num(d.maker_fee_bps)} bp/side · ` +
      `worth quoting: ${d.worth_quoting.length ? esc(d.worth_quoting.join(', ')) : 'none — no pair pays two maker fees'} · a screen only: run MARKET MAKING on a pair for the queue-aware test`;
    $('en-tbl').innerHTML = '<thead><tr><th>Pair</th><th>Live spread bp</th><th>σ bp/√s</th><th>A-S spread bp</th><th>Edge after fees bp</th><th>24h volume USDT</th></tr></thead><tbody>' +
      d.pairs.map(p => `<tr><td>${esc(p.symbol)}</td><td class="num">${num(p.spread_bps, 2)}</td><td class="num">${num(p.sigma_bps_per_sqrt_s, 2)}</td>` +
        `<td class="num">${num(p.model_spread_bps, 1)}</td><td class="num ${cls(p.edge_bps)}">${num(p.edge_bps, 1)}</td><td class="num">${num(p.quote_volume, 0)}</td></tr>`).join('') + '</tbody>';
  }

  function renderRL(d) {
    $('en-sum').innerHTML = `<b>TensorTrade ${esc(d.tensortrade)} + PPO</b> · ${esc(d.symbol)} ${esc(d.interval)} · trained on ${d.train_bars} bars, judged on the next ${d.test_bars} · ` +
      `${d.timesteps.toLocaleString()} steps × ${d.seeds} seeds · out of sample mean <span class="${cls(d.oos_mean)}">${pct(d.oos_mean)}</span> ` +
      `(range ${pct(d.oos_min)} to ${pct(d.oos_max)}) vs buy &amp; hold <span class="${cls(d.buy_and_hold_oos)}">${pct(d.buy_and_hold_oos)}</span> · ` +
      `${d.beat_buy_and_hold}/${d.seeds} seeds beat it · a wide range between seeds means the result is mostly luck · ${num(d.took_s, 0)} s`;
    $('en-tbl').innerHTML = '<thead><tr><th>Seed</th><th>In sample</th><th>Out of sample</th><th>Max DD</th><th>Time in market</th><th>Position changes</th></tr></thead><tbody>' +
      d.runs.map(r => `<tr><td>${r.seed}</td><td class="num ${cls(r.in_sample_return)}">${pct(r.in_sample_return)}</td><td class="num ${cls(r.out_of_sample_return)}">${pct(r.out_of_sample_return)}</td>` +
        `<td class="num">${pct(r.max_drawdown)}</td><td class="num">${pct(r.time_in_market, 0)}</td><td class="num">${r.position_changes}</td></tr>`).join('') + '</tbody>';
  }

  function renderChronos(d) {
    const last = d.latest[d.latest.length - 1];
    const sig = d.hit_p_value != null && d.hit_p_value < 0.05;
    $('en-sum').innerHTML = `<b>${esc(d.model)}</b> (Hugging Face, zero-shot${d.model.includes('Kronos') ? ', 8 sampled paths per origin' : ''}) ·${esc(d.symbol)} ${esc(d.interval)} · ${d.horizon} bars ahead · ` +
      `${d.origins} forecasts on the last 30% of bars (${d.n_effective} independent) · direction right <b>${pct(d.hit_rate, 1)}</b> ` +
      `(p ${num(d.hit_p_value, 3)} vs a coin flip${sig ? '' : ' — not proven'}) · rank IC ${num(d.rank_ic, 3)} · ` +
      `error vs a no-change forecast <span class="${cls(d.mae_skill)}">${pct(d.mae_skill, 1)}</span> · 80% band held ${pct(d.coverage_80, 0)} · ` +
      `long-only rule (median forecast beats ${pct(d.rule.threshold, 2)} round trip) <span class="${cls(d.rule.return)}">${pct(d.rule.return)}</span> ` +
      `in ${d.rule.trades} trades vs buy &amp; hold <span class="${cls(d.rule.buy_hold)}">${pct(d.rule.buy_hold)}</span> · ` +
      `next ${d.horizon} bars: median ${num(last.q50, 4)} (80%: ${num(last.q10, 4)} – ${num(last.q90, 4)}) from ${num(d.last_close, 4)} · ${num(d.took_s, 0)} s`;
    $('en-tbl').innerHTML = '<thead><tr><th>Origin bar</th><th>Forecast (median)</th><th>80% band</th><th>Actual</th><th>Direction</th></tr></thead><tbody>' +
      d.recent.slice().reverse().map(r => `<tr><td class="num">#${r.t}</td><td class="num ${cls(r.pred)}">${pct(r.pred)}</td>` +
        `<td class="num">${pct(r.lo)} – ${pct(r.hi)}</td><td class="num ${cls(r.real)}">${pct(r.real)}</td>` +
        `<td>${(r.pred > 0) === (r.real > 0) ? '✓' : '✗'}</td></tr>`).join('') + '</tbody>';
  }

  $('en-chronos').addEventListener('click', e => {
    const model = $('en-model').value;
    run('chronos', {horizon: $('en-hz').value, model, ...(e.shiftKey ? {refresh: 1} : {})}, renderChronos,
        model.startsWith('NeoQuasar/Kronos') ? 'kronos' : 'chronos');
  });
  $('en-vbt').addEventListener('click', e => run('vectorbt', e.shiftKey ? {refresh: 1} : {}, renderVbt, 'vectorbt'));
  $('en-naut').addEventListener('click', e => run('nautilus', {strategy: $('en-strat').value, ...(e.shiftKey ? {refresh: 1} : {})}, renderNautilus, 'nautilus'));
  $('en-mm').addEventListener('click', e => run('mm', {seconds: $('en-secs').value, ...(e.shiftKey ? {refresh: 1} : {})}, renderMM, 'hftbacktest'));
  $('en-sel').addEventListener('click', e => run('select', e.shiftKey ? {refresh: 1} : {}, renderSelect, null));
  $('en-rl').addEventListener('click', e => run('rl', {timesteps: $('en-steps').value, ...(e.shiftKey ? {refresh: 1} : {})}, renderRL, 'tensortrade'));
})();
