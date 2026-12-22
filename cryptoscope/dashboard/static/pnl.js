/* ZILLERS P&L dashboard: renders /api/pnl (fleet realised + unrealised, paper bots, funnel). */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store = (k, d) => { try { return localStorage.getItem(k) || d; } catch { return d; } };
const save = (k, v) => { try { localStorage.setItem(k, v); } catch {} };
const state = {tz: store('desk.tz', 'IST'), ccy: store('desk.ccy', 'INR'), fx: null, data: null, charts: null, dailyLog: null};

const inr = () => state.ccy === 'INR' && state.fx;
const k = () => inr() ? state.fx.rate : 1;
const money = (v, sign = false) => {
  if (v == null) return '—';
  const x = v * k(), a = Math.abs(x);
  const s = a.toLocaleString(inr() ? 'en-IN' : 'en-US', {minimumFractionDigits: 2, maximumFractionDigits: a >= 1 ? 2 : 6});
  return (x < 0 ? '-' : sign && x > 0 ? '+' : '') + (inr() ? '₹' : '$') + s;
};
const price = v => v == null ? '—' : (inr() ? '₹' : '$') + (v * k()).toLocaleString(inr() ? 'en-IN' : 'en-US', {maximumFractionDigits: v * k() >= 1 ? 4 : 8});
const pct = (v, d = 2) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const cls = v => v == null || v === 0 ? '' : v > 0 ? 'up' : 'dn';
const off = () => state.tz === 'IST' ? 19800 : 0;
const when = t => t ? new Date((t + off()) * 1000).toISOString().replace('T', ' ').slice(0, 16) + ' ' + state.tz : '—';
const dur = s => s == null ? '—' : s < 3600 ? `${Math.round(s / 60)}m` : s < 86400 ? `${(s / 3600).toFixed(1)}h` : `${(s / 86400).toFixed(1)}d`;
const table = (id, head, rows, empty) => {
  $(id).innerHTML = rows.length ? `<tr>${head.map(h => `<th class="${h[1] || ''}">${h[0]}</th>`).join('')}</tr>` + rows.join('')
    : `<tr><td class="empty">${empty}</td></tr>`;
};

function charts() {
  if (state.charts) return state.charts;
  const LC = window.LightweightCharts;
  const base = {layout: {background: {color: 'transparent'}, textColor: '#8b919e', fontFamily: 'Consolas, monospace', fontSize: 10, attributionLogo: false},
    grid: {vertLines: {color: 'rgba(220,225,235,0.06)'}, horzLines: {color: 'rgba(220,225,235,0.06)'}},
    rightPriceScale: {borderColor: 'rgba(220,225,235,0.16)'}, timeScale: {borderColor: 'rgba(220,225,235,0.16)', timeVisible: true}};
  const mk = id => { const el = $(id), c = LC.createChart(el, {...base, width: el.clientWidth, height: el.clientHeight});
    new ResizeObserver(() => c.applyOptions({width: el.clientWidth})).observe(el); return c; };
  const eq = mk('eq'), daily = mk('daily');
  state.charts = {
    eq: eq.addAreaSeries({lineColor: '#e4e7ee', topColor: 'rgba(228,231,238,.28)', bottomColor: 'rgba(228,231,238,0)', lineWidth: 2, priceLineVisible: false}),
    start: null, eqChart: eq,
    daily: daily.addHistogramSeries({priceLineVisible: false}), dailyChart: daily,
  };
  return state.charts;
}

// Shrink a card value that would wrap (e.g. crore-sized ₹ amounts) down to 11px; below that the CSS lets it wrap.
function fitKpis() {
  document.querySelectorAll('#kpis .kpi .v').forEach(v => {
    v.style.fontSize = '';
    let size = parseFloat(getComputedStyle(v).fontSize);
    const lines = () => v.getBoundingClientRect().height / parseFloat(getComputedStyle(v).lineHeight);
    while (lines() > 1.5 && size > 11) { size -= 1; v.style.fontSize = size + 'px'; }
  });
}
new ResizeObserver(fitKpis).observe($('kpis'));

function render() {
  const d = state.data; if (!d) return;
  const t = d.totals, s = d.stats;
  $('kpis').innerHTML = [
    ['NET P&L', money(t.net, true), 'fleet + paper bots', cls(t.net), 'hero'],
    ['FLEET EQUITY', money(t.fleet_equity), `${pct(t.fleet_return)} on ${money(d.start_nav)} start`, cls(t.fleet_return)],
    ['REALISED', money(t.fleet_realized, true), `${s.trades} closed trades`, cls(t.fleet_realized)],
    ['UNREALISED', money(t.fleet_unrealized, true), `${d.open_positions.length} open · exposure ${money(t.exposure)}`, cls(t.fleet_unrealized)],
    ['PAPER BOTS', money(t.paper_bots, true), t.bots_invested ? `${pct(t.bots_return)} on ${money(t.bots_invested)}` : 'no bots', cls(t.paper_bots)],
    ['FEES PAID', money(t.fees), 'fleet fills', ''],
    ['WIN RATE', s.win_rate == null ? '—' : Math.round(s.win_rate * 100) + '%', `${s.wins} W · ${s.losses} L · break-even ${s.breakeven_win_rate == null ? '—' : Math.round(s.breakeven_win_rate * 100) + '%'}`,
     s.win_rate != null && s.breakeven_win_rate != null ? (s.win_rate >= s.breakeven_win_rate ? 'up' : 'dn') : ''],
    ['MAX DRAWDOWN', pct(s.max_drawdown), 'realised equity curve', s.max_drawdown < 0 ? 'dn' : ''],
  ].map(([k1, v, sub, c, extra]) => `<div class="kpi ${extra || ''}"><div class="k">${k1}</div><div class="v ${c}">${v}</div><div class="s">${sub}</div></div>`).join('');
  fitKpis();

  $('periods').innerHTML = [['TODAY', 'today'], ['7 DAYS', '7d'], ['30 DAYS', '30d'], ['ALL TIME', 'all']].map(([l, key]) =>
    `<div><span>${l}</span><b class="${cls(d.periods[key].pnl)}">${money(d.periods[key].pnl, true)}</b> <em>${d.periods[key].trades} trades</em></div>`).join('');

  $('stats').innerHTML = [
    ['Profit factor', s.profit_factor == null ? (s.wins && !s.losses ? 'no losses' : '—') : s.profit_factor.toFixed(2)],
    ['Expectancy / trade', money(s.expectancy, true)], ['Avg win', money(s.avg_win, true)], ['Avg loss', money(s.avg_loss, true)],
    ['Best trade', money(s.best, true)], ['Worst trade', money(s.worst, true)], ['Avg hold', dur(s.avg_hold_s)],
    ['Streak', s.streak ? `${s.streak.count} ${s.streak.kind}${s.streak.count > 1 ? (s.streak.kind === 'loss' ? 'es' : 's') : ''}` : '—'],
  ].map(([a, b]) => `<div><span>${a}</span><b>${b}</b></div>`).join('');

  const c = charts();
  const ct = x => Math.round(x + off());
  $('eq-empty').hidden = d.equity_curve.length > 0;
  $('eq').style.display = d.equity_curve.length ? '' : 'none';
  const pts = d.equity_curve.length ? [{time: ct(d.equity_curve[0].time) - 60, value: d.start_nav * k()},
    ...d.equity_curve.map(p => ({time: ct(p.time), value: p.equity * k()}))] : [];
  const uniq = []; pts.forEach(p => { if (uniq.length && uniq[uniq.length - 1].time >= p.time) p.time = uniq[uniq.length - 1].time + 1; uniq.push(p); });
  c.eq.setData(uniq);
  c.eqChart.timeScale().fitContent();
  $('daily-empty').hidden = d.daily.length > 0;
  $('daily').style.display = d.daily.length ? '' : 'none';
  c.daily.setData(d.daily.map(p => ({time: ct(p.time), value: p.pnl * k(), color: p.pnl >= 0 ? '#2ee6a6' : '#ff5d7d'})));
  c.dailyChart.timeScale().fitContent();

  table('open', [['COIN'], ['MODE'], ['QTY', 'num'], ['ENTRY', 'num'], ['MARK', 'num'], ['VALUE', 'num'], ['P&L', 'num'], ['P&L %', 'num'], ['TO STOP', 'num'], ['TO TARGET', 'num'], ['OPENED']],
    d.open_positions.map(p => `<tr><td><a href="/?symbol=${esc(p.symbol)}"><b>${esc(p.symbol)}</b></a></td><td class="muted">${esc(p.mode || '')}</td>` +
      `<td class="num">${(+p.quantity).toPrecision(6)}</td><td class="num">${price(p.entry_price)}</td><td class="num">${price(p.mark)}</td>` +
      `<td class="num">${money(p.value)}</td><td class="num ${cls(p.upnl)}">${money(p.upnl, true)}</td><td class="num ${cls(p.upnl_pct)}">${pct(p.upnl_pct)}</td>` +
      `<td class="num dn">${pct(p.to_stop_pct)}</td><td class="num up">${pct(p.to_target_pct)}</td><td class="muted">${when(p.created_at)}</td></tr>`),
    'No open positions.');

  table('bysym', [['COIN'], ['TRADES', 'num'], ['WIN', 'num'], ['P&L', 'num']],
    [...d.by_symbol].reverse().map(r => `<tr><td><b>${esc(r.symbol)}</b></td><td class="num">${r.trades}</td><td class="num">${Math.round(r.wins / r.trades * 100)}%</td><td class="num ${cls(r.pnl)}">${money(r.pnl, true)}</td></tr>`),
    'No closed trades yet.');
  table('byreason', [['EXIT'], ['TRADES', 'num'], ['P&L', 'num']],
    d.by_exit_reason.map(r => `<tr><td>${esc(r.reason)}</td><td class="num">${r.trades}</td><td class="num ${cls(r.pnl)}">${money(r.pnl, true)}</td></tr>`), '—');
  const rate = v => v == null ? '—' : Math.round(v * 100) + '%';
  const ml = d.meta_label;
  if (ml) {
    $('metamode').textContent = `THX-02 + Laya · ${ml.enforced ? 'ENFORCED veto' : 'shadow (logged only)'} · skip below ${Math.round(ml.min_p * 100)}% · ${ml.answered} answers`;
    $('metaverdict').textContent = ml.verdict;
    table('bymeta', [['MODEL'], ['SAID'], ['TRADES', 'num'], ['WIN', 'num'], ['AVG / TRADE', 'num'], ['P&L', 'num']],
      ml.rows.filter(r => r.trades > 0 || r.group !== 'no opinion').map(r => `<tr><td><b>${esc(r.model)}</b></td><td>${esc(r.group.toUpperCase())}</td>` +
        `<td class="num">${r.trades}</td><td class="num">${r.win_rate == null ? '—' : Math.round(r.win_rate * 100) + '%'}</td>` +
        `<td class="num ${cls(r.expectancy)}">${money(r.expectancy, true)}</td><td class="num ${cls(r.realized)}">${money(r.realized, true)}</td></tr>`),
      'No closed trades yet.');
  }
  table('bytier', [['TIER'], ['TRADES', 'num'], ['WIN', 'num'], ['BREAK-EVEN', 'num'], ['P&L', 'num']],
    (d.by_tier || []).map(r => `<tr><td><b>${esc(r.tier.replace('_', '-'))}</b></td><td class="num">${r.trades}</td>` +
      `<td class="num ${r.win_rate != null && r.breakeven_win_rate != null ? (r.win_rate >= r.breakeven_win_rate ? 'up' : 'dn') : ''}">${rate(r.win_rate)}</td>` +
      `<td class="num muted">${rate(r.breakeven_win_rate)}</td><td class="num ${cls(r.realized)}">${money(r.realized, true)}</td></tr>`),
    'No closed trades yet. Tiers are recorded each time the autopilot starts or rotates.');

  table('bots', [['BOT'], ['STATUS'], ['INVESTED', 'num'], ['EQUITY', 'num'], ['P&L', 'num'], ['VS HOLD', 'num'], ['FILLS', 'num']],
    d.paper_bots.map(b => `<tr><td><b>${esc(b.kind)}</b> ${esc(b.symbol)}</td><td class="muted">${esc(b.status)}</td><td class="num">${money(b.investment)}</td>` +
      `<td class="num">${money(b.equity)}</td><td class="num ${cls(b.pnl)}">${money(b.pnl, true)} <span class="muted">${pct(b.pnl_pct)}</span></td>` +
      `<td class="num ${cls(b.hold_pnl_pct)}">${pct(b.hold_pnl_pct)}</td><td class="num">${b.fills ?? 0}</td></tr>`),
    'No paper bots. Start one on the BOTS page.');

  table('trades', [['CLOSED'], ['COIN'], ['ENTRY', 'num'], ['EXIT', 'num'], ['QTY', 'num'], ['P&L', 'num'], ['P&L %', 'num'], ['HELD', 'num'], ['EXIT REASON']],
    d.recent_trades.map(x => `<tr><td class="muted">${when(x.timestamp)}</td><td><b>${esc(x.symbol)}</b></td><td class="num">${price(x.entry_price)}</td>` +
      `<td class="num">${price(x.exit_price)}</td><td class="num">${(+x.quantity).toPrecision(6)}</td><td class="num ${cls(x.pnl_usd)}">${money(x.pnl_usd, true)}</td>` +
      `<td class="num ${cls(x.pnl_pct)}">${pct(x.pnl_pct / 100)}</td><td class="num">${dur(x.duration_seconds)}</td><td class="muted">${esc(x.exit_reason)}</td></tr>`),
    'No closed fleet trades yet.');

  const f = d.funnel, top = Math.max(1, f.signals);
  $('funnel').innerHTML = [['Signals', f.signals], ['Trade ideas', f.intents], ['Debated', f.debates], ['Debate approved', f.debate_approved],
    ['Risk approved', f.risk_approved], ['Orders', f.orders], ['Fills', f.fills], ['Closed trades', f.closed]].map(([l, n]) =>
    `<div class="frow"><span>${l}</span><span class="track"><span class="fill" style="display:block;width:${Math.max(n ? 1.5 : 0, n / top * 100)}%"></span></span><span class="n">${n.toLocaleString()}</span></div>`).join('') +
    `<p class="note">${f.risk_vetoed.toLocaleString()} ideas vetoed by risk. Only approved, filled trades can make or lose money.</p>`;
  $('last-sig').textContent = d.last_signal_at ? 'last signal ' + when(d.last_signal_at) : '';

  table('vetoes', [['REASON'], ['COUNT', 'num']], d.top_vetoes.map(v => `<tr><td>${esc(v.reason)}</td><td class="num">${v.count}</td></tr>`), 'No vetoes.');
  table('fills', [['TIME'], ['COIN'], ['SIDE'], ['PRICE', 'num'], ['QTY', 'num'], ['FEE', 'num'], ['SLIP', 'num']],
    d.recent_fills.map(x => `<tr><td class="muted">${when(x.timestamp)}</td><td>${esc(x.symbol)}</td><td class="${x.side === 'BUY' ? 'up' : 'dn'}">${esc(x.side)}</td>` +
      `<td class="num">${price(x.fill_price)}</td><td class="num">${(+x.quantity).toPrecision(6)}</td><td class="num">${money(x.fee_usd)}</td><td class="num">${pct(x.slippage_pct / 100, 3)}</td></tr>`),
    'No fills yet.');

  const fl = d.fleet || {};
  $('fleet').textContent = fl.running ? `FLEET ${fl.mode} · ${(fl.symbols || []).join(' ')}` : 'FLEET OFF';
  $('fleet').className = 'gov ' + (fl.running ? 'ok' : '');
  $('halt').innerHTML = d.halted ? '<span class="dn">KILL SWITCH ENGAGED — no new trades</span>' : '';
  $('updated').textContent = 'updated ' + when(d.generated_at).slice(11);
  renderTax(d.india_tax);
  renderDaily();
  renderRuin(d.risk_of_ruin);
  const wr = r => r.win_rate == null ? '—' : Math.round(r.win_rate * 100) + '%';
  table('byhour', [['HOUR (UTC)'], ['TRADES', 'num'], ['WIN', 'num'], ['P&L', 'num']],
    (d.by_hour || []).map(r => `<tr><td>${String(r.hour).padStart(2, '0')}:00</td><td class="num">${r.trades}</td><td class="num">${wr(r)}</td>` +
      `<td class="num ${cls(r.pnl)}">${money(r.pnl, true)}</td></tr>`), 'No closed trades yet.');
  table('byday', [['DAY'], ['TRADES', 'num'], ['WIN', 'num'], ['P&L', 'num']],
    (d.by_weekday || []).map(r => `<tr><td>${esc(r.day)}</td><td class="num">${r.trades}</td><td class="num">${wr(r)}</td>` +
      `<td class="num ${cls(r.pnl)}">${money(r.pnl, true)}</td></tr>`), 'No closed trades yet.');
}

// DAILY: /api/pnl/daily buckets days in the chosen time zone on the server, so a tz switch refetches.
const hm = t => t ? new Date((t + off()) * 1000).toISOString().slice(11, 16) : '—';
function renderDaily() {
  const d = state.dailyLog;
  if (!d || d.tz !== state.tz) return;
  const out = {logout: 'logout', expired: 'session expired', revoked: 'signed out (password change)'};
  table('daily-log', [[`DAY (${esc(d.tz)})`], ['REALISED', 'num'], ['TRADES', 'num'], ['W / L', 'num'], ['WIN', 'num'], ['FEES', 'num'],
    ['BOT FILLS', 'num'], ['LOGIN'], ['LOGOUT']],
    d.days.map(r => `<tr><td><b>${esc(r.date)}</b>${r.today ? ' <span class="muted">today</span>' : ''}` +
      `${r.previous_account ? '<span class="prev" title="before the current paper account started">prev. account</span>' : ''}</td>` +
      `<td class="num ${r.trades ? cls(r.realized) : 'muted'}">${r.trades ? money(r.realized, true) : '—'}</td>` +
      `<td class="num">${r.trades || '—'}</td><td class="num">${r.trades ? `${r.wins} / ${r.losses}` : '—'}</td>` +
      `<td class="num">${r.win_rate == null ? '—' : Math.round(r.win_rate * 100) + '%'}</td>` +
      `<td class="num">${r.fills ? money(r.fees) : '—'}</td>` +
      `<td class="num">${r.bot_fills ? `${r.bot_fills} <span class="muted">${money(r.bot_fees)}</span>` : '—'}</td>` +
      `<td class="ev">${r.login ? hm(r.login) + (r.logins > 1 ? ` <span class="muted">+${r.logins - 1} more</span>` : '') : '—'}</td>` +
      `<td class="ev">${r.logout ? hm(r.logout) + (r.logout_event !== 'logout' ? ` <span class="muted">${out[r.logout_event] || esc(r.logout_event)}</span>` : '') : '—'}</td></tr>`),
    'No trades, fills or sign-ins recorded yet.');
  $('dl-note').textContent = 'Realised P&L, wins / losses and win rate count fleet trades by the day they closed; fees are fleet fills that day; ' +
    'bot fills are grid / DCA paper-bot fills and their fees. LOGIN is the first dashboard sign-in that day, LOGOUT the last sign-out ' +
    '(or the moment an idle session ran out after 7 days). Sign-outs are recorded from this version on; "—" means nothing was recorded.';
}
async function loadDaily() {
  const tz = state.tz;
  try {
    const r = await fetch('/api/pnl/daily?tz=' + encodeURIComponent(tz));
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (d.tz === state.tz) { state.dailyLog = d; renderDaily(); }
  } catch (e) {
    if (!state.dailyLog) table('daily-log', [], [], 'Daily log unavailable.');
  }
}

function renderRuin(r) {
  if (!r || r.status !== 'OK') {
    $('ruin').innerHTML = `<div><span>Monte Carlo</span><b class="muted">needs ${r ? r.required : 20} closed trades (have ${r ? r.trades : 0})</b></div>`;
    return;
  }
  const cell = (l, v, c = '') => `<div><span>${l}</span><b class="${c}">${v}</b></div>`;
  $('ruin').innerHTML = [
    cell('Median result', pct(r.final_return.p50), cls(r.final_return.p50)),
    cell('Bad case (5%)', pct(r.final_return.p05), cls(r.final_return.p05)),
    cell('Good case (95%)', pct(r.final_return.p95), cls(r.final_return.p95)),
    cell('Chance of a loss', Math.round(r.p_loss * 100) + '%', r.p_loss > 0.5 ? 'dn' : ''),
    cell('Chance of a 20% drawdown', Math.round(r.p_drawdown_20 * 100) + '%', r.p_drawdown_20 > 0.2 ? 'dn' : ''),
    cell('Chance of losing half', Math.round(r.p_ruin_50 * 100) + '%', r.p_ruin_50 > 0.01 ? 'dn' : ''),
    cell('Typical worst drawdown', pct(r.max_drawdown.p50), 'dn'),
  ].join('');
  $('ruin-note').textContent = `Based on ${r.trades_sampled} closed trades, ${r.sims.toLocaleString()} simulations of ${r.horizon} trades. ` +
    'Shows how much luck alone can move the result with the same trades; it is not a forecast.';
}

function renderTax(tx) {
  if (!tx || tx.status !== 'OK') { table('tax', [], [], 'Tax view unavailable.'); $('tax-note').textContent = ''; return; }
  const rows = tx.years.map(y => `<tr><td><b>${esc(y.fy)}</b></td><td class="num">${y.transfers} <span class="muted">(${y.winning} won)</span></td>` +
    `<td class="num">${money(y.consideration)}</td><td class="num up">${money(y.gains)}</td><td class="num dn">${money(y.losses_disallowed)}</td>` +
    `<td class="num ${cls(y.net_pnl)}">${money(y.net_pnl, true)}</td><td class="num dn">${money(-y.tax)}</td>` +
    `<td class="num ${cls(y.after_tax_pnl)}"><b>${money(y.after_tax_pnl, true)}</b></td>` +
    `<td class="num">${y.tax_on_net == null ? (y.tax > 0 ? '<span class="dn">tax on a net loss</span>' : '—') : pct(y.tax_on_net, 0)}</td>` +
    `<td class="num">${money(y.tds)}</td><td class="num">${money(y.tds_refund_due)}</td></tr>`);
  table('tax', [['Financial year'], ['Transfers', 'num'], ['Sale value', 'num'], ['Taxable gains', 'num'], ['Losses (no set-off)', 'num'],
                ['Net P&amp;L', 'num'], [`Tax ${(tx.rate * 100).toFixed(1)}%`, 'num'], ['After tax', 'num'], ['Tax / net', 'num'],
                ['TDS 1% (Indian exch.)', 'num'], ['TDS refund due', 'num']], rows, 'No closed fleet trades yet.');
  $('tax-note').textContent = 'Each winning sale is taxed on its own gain (sale value minus cost; fees are not deductible); ' +
    'losing sales cannot be set off or carried forward. TDS is withheld only by Indian exchanges and is credited against the tax. ' +
    'Paper trades, surcharge not modelled — an estimate, not tax advice.';
}

function toggles() {
  document.querySelectorAll('#tz-seg button').forEach(b => b.classList.toggle('on', b.dataset.tz === state.tz));
  document.querySelectorAll('#ccy-seg button').forEach(b => {
    b.classList.toggle('on', b.dataset.ccy === (inr() ? 'INR' : 'USD'));
    if (b.dataset.ccy === 'INR') b.disabled = !state.fx;
  });
  $('fx').textContent = state.fx ? `₹${state.fx.rate.toFixed(2)}/USD` : '';
}

async function load() {
  try {
    const r = await fetch('/api/pnl');
    if (!r.ok) throw new Error(r.status);
    state.data = await r.json();
    render();
    $('live-dot').className = 'dot'; $('live-label').textContent = 'LIVE';
  } catch (e) {
    $('live-dot').className = 'dot off'; $('live-label').textContent = 'OFFLINE';
  }
}

document.querySelectorAll('#tz-seg button').forEach(b => b.addEventListener('click', () => { state.tz = b.dataset.tz; save('desk.tz', state.tz); toggles(); render(); loadDaily(); }));
document.querySelectorAll('#ccy-seg button').forEach(b => b.addEventListener('click', () => { state.ccy = b.dataset.ccy; save('desk.ccy', state.ccy); toggles(); render(); }));
fetch('/api/fx/rate').then(r => r.json()).then(r => { state.fx = (r.status === 'available' || r.status === 'stale') && r.rate > 0 ? r : null; toggles(); render(); }).catch(toggles);
toggles();
load();
setInterval(load, 15000);
loadDaily();
setInterval(loadDaily, 60000);
async function insights() {
  try {
    const d = await fetch('/api/insights/scores').then(r => r.json());
    const rate = v => v == null ? '—' : Math.round(v * 100) + '%';
    table('insights', [['SOURCE'], ['SIGNALS', 'num'], ['RIGHT', 'num'], ['MARKET UP', 'num'], ['EDGE', 'num'], ['AVG 4H MOVE', 'num']],
      (d.sources || []).map(r => `<tr><td><b>${esc(r.source)}</b> <span class="muted">${r.coins} coins</span></td><td class="num">${r.signals}</td>` +
        `<td class="num">${rate(r.direction_score)}</td><td class="num muted">${rate(r.base_rate)}</td>` +
        `<td class="num ${cls(r.edge)}">${r.edge == null ? '—' : (r.edge >= 0 ? '+' : '') + Math.round(r.edge * 100) + ' pts'}</td>` +
        `<td class="num ${cls(r.avg_fwd_return)}">${pct(r.avg_fwd_return)}</td></tr>`),
      `No scored signals yet: a signal is scored once ${d.horizon_hours || 4} h have passed (${d.skipped || 0} waiting or outside the price history).`);
  } catch (e) { /* the panel is informational */ }
}
insights();
setInterval(insights, 300000);
})();
