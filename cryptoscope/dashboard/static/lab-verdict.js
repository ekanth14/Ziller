/* Strategy verdict (trial ledger, nulls, clock gauntlet, deflated Sharpe, sealed forward holdout) and the factor IC lab.
   Reads the coin / interval / fee chosen at the top of the Lab. */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const pct = (x, d = 2) => x == null || !isFinite(x) ? '—' : `${(x * 100).toFixed(d)}%`;
  const num = (x, d = 2) => x == null || !isFinite(x) ? '—' : Number(x).toLocaleString(undefined, {maximumFractionDigits: d});
  const cls = x => x == null ? '' : (x > 0 ? 'up' : x < 0 ? 'down' : '');
  const when = t => t ? new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ') : '—';
  const sym = () => ($('symbol').value || 'BTCUSDT').trim().toUpperCase();
  const iv = () => $('interval').value;
  const fee = () => $('fee').value;
  const LADDER = [['LOSES_AFTER_COSTS', 'After costs'], ['FAILS_NULLS', 'Beats nulls'], ['IN_SAMPLE_ONLY', 'Out of sample'],
                  ['HOLDS_OOS', 'Deflated Sharpe'], ['PASSES_DSR', 'Sealed holdout']];
  let busy = false;

  const fill = setInterval(() => {                     // same strategy list as the strategy report
    const src = $('rep-strat');
    if (src && src.options.length && !$('vd-strat').options.length) {
      $('vd-strat').innerHTML = src.innerHTML;
      $('vd-strat').value = src.value;
    }
    if ($('vd-strat').options.length) clearInterval(fill);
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

  // ------------------------------------------------------------------ verdict
  function ladder(rung, holdout) {
    $('vd-ladder').innerHTML = LADDER.map(([, name], i) => {
      let state = i < rung ? 'pass' : i === rung ? 'fail' : 'not reached';
      if (i === 4) state = holdout ? (holdout.pass ? 'pass' : 'fail') : rung >= 4 ? 'seal to test' : 'not reached';
      const c = state === 'pass' ? 'up' : state === 'fail' ? 'down' : 'muted';
      return `<div class="kpi"><span>${i + 1}. ${esc(name)}</span><b class="${c}">${esc(state)}</b></div>`;
    }).join('');
  }

  function renderVerdict(d) {
    const k = d.checks;
    const hold = d.seal && d.seal.holdout ? d.seal.holdout : null;
    ladder(d.rung, hold);
    $('vd-sum').innerHTML = `<b>${esc(d.label)}</b> · ${esc(d.symbol)} ${esc(d.interval)} · ${d.bars} bars ${when(d.from)} → ${when(d.to)} · ` +
      `verdict <b class="${d.rung >= 3 ? 'up' : 'down'}">${esc(d.verdict.replace(/_/g, ' ').toLowerCase())}</b> · ` +
      `${k.deflated_sharpe.trials} strategies tried on this market so far · data ${esc(d.data_hash)} · result ${esc(d.result_hash)}` +
      (d.notes.length ? ` · <span class="down">${d.notes.map(esc).join(' · ')}</span>` : '') +
      (d.seal ? ` · sealed ${when(d.seal.sealed_at)}${hold ? ` · holdout ${esc(hold.verdict.replace(/_/g, ' ').toLowerCase())} (${pct(hold.return)} vs hold ${pct(hold.buy_hold)})` : ''}` : '') +
      (d.sealed_on_market > 1 ? ` · ${d.sealed_on_market} strategies sealed on this market` : '');
    const g = d.gauntlet;
    const rows = [
      ['After costs', k.after_costs.pass, `return <span class="${cls(k.after_costs.total_return)}">${pct(k.after_costs.total_return)}</span> in ${k.after_costs.trades} trades · buy &amp; hold ${pct(k.after_costs.buy_hold)}`],
      ['Nulls', k.nulls.pass, `flipped twin ${pct(k.nulls.flipped_return)} · ${k.nulls.random_draws} random placements: median ${pct(k.nulls.random_median)}, p = ${num(k.nulls.random_p, 3)} (need ≤ 0.05)`],
      ['Out of sample', k.out_of_sample.pass, `first 70% ${pct(k.out_of_sample.in_sample_return)} · last 30% <span class="${cls(k.out_of_sample.out_of_sample_return)}">${pct(k.out_of_sample.out_of_sample_return)}</span>`],
      ['Deflated Sharpe', k.deflated_sharpe.pass, `DSR ${num(k.deflated_sharpe.dsr, 3)} (need ≥ 0.95) · per-trade Sharpe ${num(k.deflated_sharpe.trade_sharpe, 3)} · ${k.deflated_sharpe.trials} trials counted`],
    ];
    let html = '<thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead><tbody>' +
      rows.map(([n, ok, t]) => `<tr><td>${n}</td><td class="${ok ? 'up' : 'down'}">${ok ? 'pass' : 'fail'}</td><td>${t}</td></tr>`).join('');
    if (g && g.phases && g.phases.length) {
      html += `<tr><td>Clock gauntlet</td><td class="${g.clock_luck ? 'down' : 'up'}">${g.clock_luck ? 'clock luck' : 'stable'}</td><td>${esc(d.interval)} bars rebuilt from ${esc(g.built_from)}: ` +
        g.phases.map(p => `+${Math.round(p.shift_s / 60)} min <span class="${cls(p.total_return)}">${pct(p.total_return, 1)}</span>`).join(' · ') + '</td></tr>';
    } else if (g && g.note) {
      html += `<tr><td>Clock gauntlet</td><td class="muted">—</td><td>${esc(g.note)}</td></tr>`;
    }
    $('vd-tbl').innerHTML = html + '</tbody>';
  }

  async function verdict(refresh) {
    if (busy) return;
    busy = true;
    $('vd-tbl').innerHTML = '';
    const q = new URLSearchParams({symbol: sym(), interval: iv(), fee_bps: fee(), strategy: $('vd-strat').value, ...(refresh ? {refresh: 1} : {})});
    try {
      const d = await poll('/api/lab/verdict?' + q, t => { $('vd-sum').textContent = t; });
      if (d.status !== 'OK') { $('vd-sum').textContent = d.error || d.status; return; }
      renderVerdict(d);
      ledger();
    } catch (e) {
      $('vd-sum').textContent = e.message;
    } finally {
      busy = false;
    }
  }

  async function post(path) {
    let me;
    try { const r = await fetch('/api/auth/me'); me = r.ok ? await r.json() : null; } catch { me = null; }
    if (!me || me.role !== 'admin') { $('vd-sum').textContent = 'Sign in as admin to seal or open a holdout.'; return; }
    $('vd-sum').textContent = path.endsWith('seal') ? 'sealing …' : 'opening the holdout …';
    const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token},
      body: JSON.stringify({symbol: sym(), interval: iv(), fee_bps: Number(fee()), strategy: $('vd-strat').value})});
    const d = await r.json();
    if (!r.ok || (d.status !== 'OK')) {
      $('vd-sum').textContent = d.error || d.status || `HTTP ${r.status}`;
      if (d.status === 'WAIT') $('vd-sum').textContent += ` · ready about ${when(d.ready_at)} UTC`;
      return;
    }
    if (d.verdict) renderVerdict(d.verdict);
    if (d.sealed) $('vd-sum').innerHTML += ` · <b>sealed</b> ${when(d.sealed.sealed_at)}${d.sealed.already ? ' (was already sealed)' : ''}: only bars closing after this can open its holdout`;
    if (d.seal) {
      const h = d.seal.holdout;
      ladder(4, h);
      $('vd-sum').innerHTML = `<b>Holdout</b> · ${esc(d.seal.strategy)} · ${h.bars} bars after the seal (${when(h.from)} → ${when(h.to)}) · ` +
        `<b class="${h.pass ? 'up' : 'down'}">${esc(h.verdict.replace(/_/g, ' ').toLowerCase())}</b> · return <span class="${cls(h.return)}">${pct(h.return)}</span> ` +
        `vs buy &amp; hold ${pct(h.buy_hold)} · ${h.entries} entries` + (h.code_changed ? ' · <span class="down">the strategy code changed after the seal</span>' : '') +
        (d.repeat ? ` · ${esc(d.note)}` : '') + (h.sealed_on_market > 1 ? ` · ${h.sealed_on_market} strategies sealed on this market` : '');
    }
    ledger();
  }

  async function ledger() {
    try {
      const d = await (await fetch('/api/lab/trials?symbol=' + encodeURIComponent(sym()))).json();
      const m = (d.markets || []).map(x => `${esc(x.interval)}: ${x.trials} strategies tried (${x.runs} runs)`).join(' · ');
      $('vd-ledger').innerHTML = `<b>Trial ledger ${esc(sym())}</b> · ${m || 'nothing tried yet'}` +
        ((d.seals || []).length ? ` · sealed: ${d.seals.map(s => `${esc(s.strategy)} ${esc(s.interval)}${s.holdout ? ` → ${esc(s.holdout.verdict.replace(/_/g, ' ').toLowerCase())}` : ' (waiting)'}`).join(', ')}` : '');
    } catch { /* ledger line is optional */ }
  }

  $('vd-run').addEventListener('click', e => verdict(e.shiftKey));
  $('vd-seal').addEventListener('click', () => post('/api/lab/verdict/seal'));
  $('vd-open').addEventListener('click', () => post('/api/lab/verdict/open'));
  setTimeout(ledger, 1500);

  // ------------------------------------------------------------------ factor IC
  let fbusy = false;
  async function factors(refresh) {
    if (fbusy) return;
    fbusy = true;
    $('fi-tbl').innerHTML = '';
    const q = new URLSearchParams({interval: $('fi-iv').value, top: $('fi-top').value, ...(refresh ? {refresh: 1} : {})});
    try {
      const d = await poll('/api/lab/factors?' + q, t => { $('fi-sum').textContent = t; });
      if (d.status !== 'OK') { $('fi-sum').textContent = d.error || d.status; return; }
      $('fi-method').textContent = d.method || '';
      $('fi-sum').innerHTML = `${d.coins.length} coins · ${d.bars} common ${esc(d.interval)} bars (${when(d.from_t)} → ${when(d.to_t)}) · ` +
        `significant (|t| ≥ 3): <b>${d.significant.length ? esc(d.significant.join(', ')) : 'none'}</b>` +
        (d.dropped.length ? ` · left out (too young or pegged): ${esc(d.dropped.join(', '))}` : '') +
        ' · IC is a ranking edge across coins, before fees; quintile columns show which end carries it';
      const hz = d.horizons;
      $('fi-tbl').innerHTML = '<thead><tr><th>Factor</th><th>Direction</th>' + hz.map(h => `<th>IC ${h}</th>`).join('') +
        '<th>Best h</th><th>ICIR</th><th>t</th><th>Win</th><th title="Coins with the highest factor value, minus the universe mean, per period">Highest 20%</th><th title="Coins with the lowest factor value, minus the universe mean, per period">Lowest 20%</th><th>Half-life</th><th>Today: best 5</th></tr></thead><tbody>' +
        d.factors.map(f => {
          const b = f.by_horizon[f.best_horizon] || {};
          return `<tr${f.significant ? ' class="hl"' : ''}><td><b>${esc(f.factor)}</b></td><td>${esc(f.direction || '')}</td>` +
            hz.map(h => { const x = f.by_horizon[h]; return `<td class="num ${cls(x && x.ic)}">${x ? num(x.ic, 3) : '—'}</td>`; }).join('') +
            `<td class="num">${f.best_horizon ?? '—'}</td><td class="num">${num(b.icir, 2)}</td><td class="num ${Math.abs(b.t || 0) >= 3 ? 'up' : ''}">${num(b.t, 2)}</td>` +
            `<td class="num">${pct(b.win_rate, 0)}</td><td class="num ${cls(b.top_q_excess)}">${pct(b.top_q_excess, 2)}</td>` +
            `<td class="num ${cls(b.bottom_q_excess)}">${pct(b.bottom_q_excess, 2)}</td><td class="num">${f.half_life ?? '> 10'}</td>` +
            `<td>${esc((f.today_top || []).map(s => s.replace(/USDT$/, '')).join(' '))}</td></tr>`;
        }).join('') + '</tbody>';
    } catch (e) {
      $('fi-sum').textContent = e.message;
    } finally {
      fbusy = false;
    }
  }
  $('fi-run').addEventListener('click', e => factors(e.shiftKey));
})();
