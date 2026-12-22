/* ZILLERS Live Tradebot view.
 * One tile per coin the fleet trades (S / M / L tile size; the page scrolls), the bot workflow (each pipeline stage
 * over the last hour with its bots' heartbeats), the newest trades of every bot and the paper grid / DCA bots.
 * /api/live/stream pushes marks, per-coin P&L, trades and bot health every second; candles come from
 * /api/live/candles (refreshed every 60 s, and at once when that coin trades) and the forming bar follows the live
 * price in between. Click a tile or a trade (or open /live#SYMBOL) for the full chart and that coin's P&L. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store = (k, d) => { try { return localStorage.getItem(k) || d; } catch { return d; } };
const save = (k, v) => { try { localStorage.setItem(k, v); } catch {} };
const IV_SEC = {'1m': 60, '5m': 300, '15m': 900, '1h': 3600, '4h': 14400};
const SIZES = {S: [232, 226], M: [300, 272], L: [410, 340]};          // tile min width, tile height (px)
const S = {tz: store('desk.tz', 'IST'), ccy: store('desk.ccy', 'INR'), tileIv: store('live.iv', '15m'), size: store('live.size', 'M'),
           fx: null, data: null, tiles: new Map(), open: null, big: null, bigIv: store('live.bigiv', '5m'), es: null, lastMsg: 0,
           seen: null, feedSig: null};
if (!SIZES[S.size]) S.size = 'M';
window.__live = S;   // read by live-admin.js

const inr = () => S.ccy === 'INR' && S.fx;
const k = () => inr() ? S.fx.rate : 1;
const money = (v, sign = false) => {                 // no paise / cents from 1,000 up: they only add noise
  if (v == null || !isFinite(v)) return '—';
  const x = v * k(), a = Math.abs(x), d = a >= 1000 ? 0 : 2;
  const s = a.toLocaleString(inr() ? 'en-IN' : 'en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
  return (x < 0 ? '-' : sign && x > 0 ? '+' : '') + (inr() ? '₹' : '$') + s;
};
// about five significant digits: 44,210.37 · 134.27 · 5.474 · 0.04543 · 0.00001234
const dec = v => { const a = Math.abs(+v); return !a || !isFinite(a) ? 2 : Math.max(2, Math.min(10, 4 - Math.floor(Math.log10(a)))); };
const px = v => v == null ? '—' : (inr() ? '₹' : '$') + (v * k()).toLocaleString(inr() ? 'en-IN' : 'en-US',
  {minimumFractionDigits: Math.min(2, dec(v * k())), maximumFractionDigits: dec(v * k())});
const raw = v => v == null ? '—' : (+v).toLocaleString('en-US', {maximumFractionDigits: dec(v)});
const pct = (v, d = 2) => v == null || !isFinite(v) ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;
const cls = v => v == null || v === 0 ? '' : v > 0 ? 'up' : 'dn';
const num = v => v == null ? '—' : (+v).toLocaleString('en-US');
const off = () => S.tz === 'IST' ? 19800 : 0;
const when = t => t ? new Date((+t + off()) * 1000).toISOString().replace('T', ' ').slice(5, 16) + ' ' + S.tz : '—';
const clock = t => {                                  // today: 14:03:27 · older: 12-05 14:03
  if (!t) return '—';
  const iso = new Date((+t + off()) * 1000).toISOString(), now = S.data ? S.data.generated_at : Date.now() / 1000;
  return now - t < 20 * 3600 ? iso.slice(11, 19) : iso.slice(5, 10) + ' ' + iso.slice(11, 16);
};
const dur = s => s == null ? '—' : s < 3600 ? `${Math.max(1, Math.round(s / 60))}m` : s < 86400 ? `${(s / 3600).toFixed(1)}h` : `${(s / 86400).toFixed(1)}d`;
const ago = t => t && S.data ? dur(Math.max(0, S.data.generated_at - t)) + ' ago' : '';
const badge = c => {                                  // [class, short label, full text for the tooltip]
  const st = c.status || '';
  if (c.exit_only) return ['ex', 'EXIT ONLY', 'Dropped from the coin list while held: the bot only manages this exit'];
  if (st === 'IN POSITION') return ['in', 'LONG', 'In position'];
  const k = (st.match(/^(BLOCKED|PAUSED|FULL|SKIPPED):\s*(.*)$/) || []);
  if (k[1]) return [{BLOCKED: 'blk', PAUSED: 'pau', FULL: 'full', SKIPPED: 'skp'}[k[1]], k[1], ({
    BLOCKED: 'Entries stopped by a switch or fault that needs you: ',
    PAUSED: 'Safety pause, ends by itself: ',
    FULL: 'Book full, waits for a free slot (a position must close first): ',
    SKIPPED: 'Last signal not worth taking (cost, lesson, model, debate, stop or size): '})[k[1]] + k[2]];
  return ['', st || '…', st];
};
const setHTML = (el, html) => { if (el._h !== html) { el.innerHTML = html; el._h = html; } };
const table = (id, head, rows, empty) => {
  $(id).innerHTML = rows.length ? `<tr>${head.map(h => `<th class="${h[1] || ''}">${h[0]}</th>`).join('')}</tr>` + rows.join('')
    : `<tr><td class="empty">${empty}</td></tr>`;
};

// ------------------------------------------------------------------ charts
const LC = window.LightweightCharts;
const chartBase = (small) => ({
  autoSize: true,
  layout: {background: {color: 'transparent'}, textColor: '#8b919e', fontFamily: 'Consolas, monospace', fontSize: small ? 9 : 11, attributionLogo: false},
  grid: {vertLines: {color: 'rgba(220,225,235,0.05)'}, horzLines: {color: 'rgba(220,225,235,0.05)'}},
  rightPriceScale: {borderColor: 'rgba(220,225,235,0.14)', scaleMargins: {top: 0.1, bottom: 0.08}},
  timeScale: {borderColor: 'rgba(220,225,235,0.14)', timeVisible: true, secondsVisible: false, rightOffset: small ? 2 : 6,
              tickMarkFormatter: t => new Date((t + off()) * 1000).toISOString().slice(11, 16)},
  crosshair: {mode: 0}, handleScroll: !small, handleScale: !small,
  localization: {timeFormatter: t => new Date((t + off()) * 1000).toISOString().slice(11, 16)},
});
const candleOpts = {upColor: '#2ee6a6', downColor: '#ff5d7d', borderVisible: false, wickUpColor: '#2ee6a6', wickDownColor: '#ff5d7d',
  priceFormat: {type: 'price', precision: 6, minMove: 0.000001}};

// Keep entry / stop / target inside the price scale (unless one sits more than 20 % away from the price).
const widen = (r, holder) => {
  const lv = holder.levels || [], bars = holder.bars || [];
  if (!r || !lv.length || !bars.length) return r;
  const ref = bars[bars.length - 1].close;
  let lo = r.priceRange.minValue, hi = r.priceRange.maxValue;
  for (const v of lv) if (v > 0 && Math.abs(v / ref - 1) < 0.2) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
  return {...r, priceRange: {minValue: lo, maxValue: hi}};
};
function setLines(holder, pos, titled) {
  const series = holder.series;
  for (const l of holder.lines.splice(0)) series.removePriceLine(l);
  holder.levels = pos ? [pos.entry, pos.stop, pos.target].map(Number).filter(x => x > 0) : [];
  if (!pos) return;
  const add = (price, color, title, style) => price && holder.lines.push(series.createPriceLine({price: +price, color, lineWidth: 1,
    lineStyle: style, axisLabelVisible: !!titled, title: titled ? title : ''}));
  add(pos.entry, '#d9dde6', 'entry', 2);
  add(pos.stop, '#ff5d7d', 'stop', 0);
  add(pos.target, '#2ee6a6', 'target', 0);
}

function liveBar(bars, series, ivSec, price) {
  if (!bars.length || price == null) return;
  const t = Math.floor(Date.now() / 1000 / ivSec) * ivSec;
  const last = bars[bars.length - 1];
  if (t === last.time) {
    last.close = price; last.high = Math.max(last.high, price); last.low = Math.min(last.low, price);
    series.update(last);
  } else if (t > last.time) {
    const b = {time: t, open: last.close, high: Math.max(last.close, price), low: Math.min(last.close, price), close: price};
    bars.push(b); series.update(b);
  }
}

async function loadCandles(sym, iv, limit) {
  const r = await fetch(`/api/live/candles?symbol=${encodeURIComponent(sym)}&interval=${iv}&limit=${limit}`);
  if (!r.ok) throw new Error(r.status);
  const d = await r.json();
  d.bars = d.candles.map(c => ({time: Math.floor(c.open_time), open: c.open, high: c.high, low: c.low, close: c.close}));
  return d;
}

// Buys from the fills, exits from the closed trades (the journal books a sell as a close, with its P&L).
function markers(d, ivSec) {
  const m = (d.fills || []).filter(f => f.side === 'BUY').map(f => ({t: +f.timestamp, buy: true}));
  for (const x of d.closed || []) m.push({t: +x.timestamp, buy: false, pnl: +x.pnl_usd});
  const first = (d.bars[0] || {}).time || 0;
  return m.sort((a, b) => a.t - b.t).map(x => ({time: Math.floor(x.t / ivSec) * ivSec,
    position: x.buy ? 'belowBar' : 'aboveBar', shape: x.buy ? 'arrowUp' : 'arrowDown',
    color: x.buy || x.pnl >= 0 ? '#2ee6a6' : '#ff5d7d', text: x.buy ? 'B' : 'S'})).filter(x => x.time >= first);
}

function applyCandles(holder, d, iv) {
  holder.bars = d.bars; holder.iv = iv; holder.fetched = Date.now();
  const p = dec(d.bars.length ? d.bars[d.bars.length - 1].close : 1);
  holder.series.applyOptions({priceFormat: {type: 'price', precision: p, minMove: Math.pow(10, -p)}});
  holder.series.setData(holder.bars);
  holder.series.setMarkers(markers(d, IV_SEC[iv]));
  holder.chart.timeScale().fitContent();
}

// ------------------------------------------------------------------ tiles
function makeTile(sym) {
  const el = document.createElement('article');
  el.className = 'tile'; el.tabIndex = 0; el.dataset.sym = sym;
  el.setAttribute('aria-label', `${sym} chart, open details`);
  el.innerHTML = `<div class="th"><span class="sym">${esc(sym.replace(/USDT$/, ''))}<small>/USDT</small></span>
    <span class="px">—</span><span class="chg">—</span><span class="badge">…</span></div>
    <div class="tmeta">&nbsp;</div>
    <div class="tc"></div>
    <div class="tf"><div><span>INVESTED</span><b class="inv">—</b></div><div><span>VALUE</span><b class="val">—</b></div>
    <div><span>P&amp;L</span><b class="pl">—</b></div><div><span>P&amp;L %</span><b class="plp">—</b></div></div>`;
  const box = el.querySelector('.tc');
  const chart = LC.createChart(box, chartBase(true));
  const series = chart.addCandlestickSeries(candleOpts);
  const t = {sym, el, chart, series, bars: [], lines: [], levels: [], iv: null, fetched: 0, pos: null, busy: false, again: false,
             lastTrade: null};
  series.applyOptions({autoscaleInfoProvider: orig => widen(orig(), t)});
  new ResizeObserver(() => requestAnimationFrame(() => chart.timeScale().fitContent())).observe(box);
  el.addEventListener('click', () => openCoin(sym));
  el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openCoin(sym); } });
  S.tiles.set(sym, t);
  return t;
}

async function refreshTileCandles(t, force = false) {
  if (t.busy) { t.again = t.again || force; return; }          // a forced refresh (new trade) runs right after
  if (!force && t.iv === S.tileIv && Date.now() - t.fetched < 60000) return;
  t.busy = true;
  try { applyCandles(t, await loadCandles(t.sym, S.tileIv, 120), S.tileIv); }
  catch (e) { /* keep the last good chart; the next refresh retries */ }
  t.busy = false;
  if (t.again) { t.again = false; refreshTileCandles(t, true); }
}

function tileMeta(c) {
  const p = c.position, L = c.last || {};
  if (p) return [`${p.strategy || '—'} · held ${dur(c.held_s)}`, `stop ${pct(c.to_stop, 1)}`, `tgt ${pct(c.to_target, 1)}`]
    .join(' · ');
  const sig = L.signal, risk = L.risk;
  const veto = /^(BLOCKED|PAUSED|FULL|SKIPPED):/.test(c.status) ? c.status.replace(/^[A-Z]+:\s*/, '') : '';
  if (!sig) return veto || 'no signal yet';
  return `${sig.direction} ${(+sig.confidence).toFixed(2)} · ${sig.strategy_id || '?'} · ${ago(sig.timestamp)}` +
    (veto && risk && risk.timestamp >= sig.timestamp - 60 ? ` · ${veto}` : '');
}

function renderTile(t, c) {
  const q = s => t.el.querySelector(s);
  q('.px').textContent = px(c.price);
  q('.chg').textContent = pct(c.change_24h); q('.chg').className = 'chg ' + cls(c.change_24h);
  const [bc, bt, tip] = badge(c); const b = q('.badge'); b.className = 'badge ' + bc; b.textContent = bt; b.title = tip;
  const pos = c.position || null;
  t.el.classList.toggle('pos', !!pos); t.el.classList.toggle('loss', !!pos && (c.upnl || 0) < 0);
  t.el.classList.toggle('exit', !!c.exit_only);
  const meta = tileMeta(c); q('.tmeta').textContent = meta; q('.tmeta').title = meta;
  q('.inv').textContent = pos ? money(c.invested) : '—';
  q('.val').textContent = pos ? money(c.value) : '—';
  q('.pl').textContent = pos ? money(c.upnl, true) : (c.realized ? money(c.realized, true) : '—');
  q('.pl').className = 'pl ' + cls(pos ? c.upnl : c.realized);
  q('.plp').textContent = pos ? pct(c.upnl_pct) : (c.closed_trades ? `${c.closed_trades} closed` : 'no trade');
  q('.plp').className = 'plp ' + (pos ? cls(c.upnl_pct) : '');
  const key = pos ? `${pos.entry}|${pos.stop}|${pos.target}` : '';
  if (key !== t.pos) { setLines(t, pos, false); t.pos = key; }
  // A new fill or close on this coin: flash the tile and reload its candles so the B / S marker shows at once.
  const lt = +c.last_trade_at || 0;
  if (t.lastTrade != null && lt > t.lastTrade) {
    t.el.classList.remove('flash', 'sold'); void t.el.offsetWidth;
    t.el.classList.add('flash'); t.el.classList.toggle('sold', !pos);
    refreshTileCandles(t, true);
    if (S.open === c.symbol) loadBig(true);
  }
  t.lastTrade = lt;
  liveBar(t.bars, t.series, IV_SEC[t.iv || S.tileIv], c.price);
}

function applySize() {
  const [w, h] = SIZES[S.size];
  $('grid').style.setProperty('--tile-w', w + 'px');
  $('grid').style.setProperty('--tile-h', h + 'px');
}

function renderGrid() {
  const d = S.data, grid = $('grid');
  const coins = d && d.coins || [];
  if (!coins.length) {
    for (const t of S.tiles.values()) t.chart.remove();
    S.tiles.clear();
    grid.innerHTML = `<div class="empty-live panel"><b>${d && d.running ? 'The fleet has no coins right now' : 'The trading fleet is not running'}</b>` +
      `Release the kill switch if needed, then press START ALL on the <a href="/system">System</a> page. Coins appear here as soon as the bot trades them.</div>`;
    return;
  }
  const want = coins.map(c => c.symbol);
  for (const [sym, t] of S.tiles) if (!want.includes(sym)) { t.chart.remove(); t.el.remove(); S.tiles.delete(sym); }
  if (grid.querySelector('.empty-live')) grid.innerHTML = '';
  want.forEach((sym, i) => {
    const t = S.tiles.get(sym) || makeTile(sym);
    if (grid.children[i] !== t.el) grid.insertBefore(t.el, grid.children[i] || null);
  });
  coins.forEach(c => { const t = S.tiles.get(c.symbol); renderTile(t, c); refreshTileCandles(t); });
}

function renderTotals() {
  const d = S.data; if (!d) return;
  const t = d.totals, f = d.funnel || {}, pb = d.paper_bots || {};
  setHTML($('totals'), [
    ['NET P&L', money(t.net, true), 'open + closed trades', cls(t.net), 'hero'],
    ['UNREALISED', money(t.upnl, true), 'after fees + est. exit fee', cls(t.upnl)],
    ['REALISED', money(t.realized, true), 'closed trades, these coins', cls(t.realized)],
    ['INVESTED', money(t.invested), `${t.in_position} open position${t.in_position === 1 ? '' : 's'} · value ${money(t.value)}`, ''],
    ['BUYS / EXITS · 1H', `${num(f.fills)} / ${num(f.closes)}`, `${num(f.actionable)} buy/sell signals · ${num(f.approved)} approved · exits ${money(f.closed_pnl, true)}`, ''],
    ['PAPER BOTS', pb.running ? money(pb.pnl, true) : '—', pb.running ? `${pb.running} grid / DCA running · equity ${money(pb.equity)}` : 'none running', cls(pb.pnl)],
    ['COINS', `${t.coins}`, d.running ? `${d.mode} fleet · since ${when(d.started_at)}` : 'fleet off', ''],
  ].map(([k1, v, s, c, x]) => `<div class="kpi ${x || ''}"><div class="k">${k1}</div><div class="v ${c}">${v}</div><div class="s" title="${esc(s)}">${s}</div></div>`).join(''));
  const ew = d.entry_watch || {}, ewEl = $('entry-watch');      // entries stuck? (execution/entry_watchdog.py)
  if (ewEl) {
    const cls2 = {ALERT: '', PAUSED: 'pau', FULL: 'full', LESSONS: 'pau', PRICES: 'pau'}[ew.status];
    ewEl.hidden = !d.running || cls2 === undefined;
    if (!ewEl.hidden) { ewEl.className = 'ewatch ' + cls2; ewEl.textContent = ({ALERT: '⚠ ENTRIES STUCK · ', PAUSED: 'SAFETY PAUSE · ', FULL: 'BOOK FULL · ', LESSONS: 'SITTING OUT · ', PRICES: 'TESTNET PRICES OFF · '})[ew.status] + (ew.text || ''); }
  }
  $('fleet').textContent = d.running ? `FLEET ${d.mode}` + (d.paused ? ' · PAUSED' : '') : 'FLEET OFF';
  $('fleet').className = 'gov ' + (d.running ? (d.paused ? '' : 'ok') : '');
  $('updated').textContent = 'updated ' + when(d.generated_at).slice(6);
}

// ------------------------------------------------------------------ bot workflow
const LEVEL = {HEALTHY: 'ok', INITIALIZING: 'warn', DEGRADED: 'warn', CRITICAL: 'bad', STOPPED: 'bad'};
const RANK = {ok: 0, warn: 1, bad: 2};
function renderFlow() {
  const d = S.data; if (!d) return;
  const f = d.funnel || {}, w = d.workflow, B = (w && w.bots) || {};
  const det = n => (B[n] && B[n].details) || {};
  const len = v => Array.isArray(v) ? v.length : v;
  const src = Object.fromEntries((f.sources || []).map(s => [s.source, s]));
  const sig = (id, label, extra) => { const s = src[id]; return `${label} <b>${s ? num(s.BUY) : 0}</b> buy · <b>${s ? num(s.SELL) : 0}</b> sell${extra || ''}`; };
  const lab = det('lab_signal_bot'), quant = det('quant_bot'), strat = det('strategy_bot'), ex = det('execution_bot');
  const otherSrc = (f.sources || []).filter(s => !['trend_structure', 'quant_alpha'].includes(s.source));
  const veto = (f.veto_top || [])[0];
  const exitOnly = len(det('data_bot').exit_only) || 0;
  const L = (w && w.loop_lag) || {};       // orchestrator/loop_lag.py: how late the loop runs that checks the stops
  const lag = L.p99_ms == null ? '&nbsp;' : `loop delay <b class="${L.status === 'OK' ? '' : 'dn'}">${L.p99_ms.toFixed(0)} ms</b>` +
    (L.status === 'OK' ? '' : ` · longest ${(L.max_ms / 1000).toFixed(1)} s`);
  const stages = [
    ['DATA', ['data_bot'], `${len(det('data_bot').symbols) ?? '—'} coins`,
      [exitOnly ? `<b>${exitOnly}</b> held coin${exitOnly === 1 ? '' : 's'} exit-only` : '15m bars + live price, every 15 s']],
    ['SIGNALS', ['analyst_bot', 'quant_bot', 'lab_signal_bot'], `${num(f.actionable)} buy/sell`,
      [sig('trend_structure', 'trend'), sig('quant_alpha', 'quant', quant.trading === false ? ' · shadow' : ''),
       otherSrc.length ? otherSrc.map(s => `${esc(s.source)} <b>${num(s.BUY)}</b>`).join(' · ')
         : `lab <b>${num(lab.promoted_total ?? 0)}</b> promoted strateg${lab.promoted_total === 1 ? 'y' : 'ies'}`]],
    ['PROPOSALS', ['strategy_bot'], num(f.intents),
      [`skipped held <b>${num(strat.suppressed_held ?? 0)}</b> · shorts <b>${num(strat.suppressed_shorts ?? 0)}</b>`,
       `shadow <b>${num(strat.shadow_signals ?? 0)}</b> · repeats <b>${num(strat.suppressed_repeats ?? 0)}</b>`]],
    ['AI DEBATE', ['debate_bot'], num(f.debates),
      [`approve <b>${num((f.verdicts || {}).APPROVE || 0)}</b> · reject <b>${num((f.verdicts || {}).REJECT || 0)}</b>`]],
    ['RISK', ['risk_bot'], `${num(f.approved)} ok`,
      [`vetoed <b>${num(f.vetoed)}</b>${veto ? ` · top <b>${esc(veto[0])}</b> ×${veto[1]}` : ''}`,
       (f.veto_top || []).slice(1, 3).map(v => esc(v[0]) + ' ×' + v[1]).join(' · ') || '&nbsp;']],
    ['EXECUTION', ['execution_bot'], `${num(f.fills)} buys`,
      [`exits <b>${num(f.closes)}</b> · P&L <b class="${cls(f.closed_pnl)}">${money(f.closed_pnl, true)}</b>`,
       `open positions <b>${ex.active_positions_count ?? '—'}</b>`]],
    ['JOURNAL · ALERTS', ['journal_bot', 'notifier_bot', 'command_bot'], w ? (w.status || '—') : '—',
      [w ? `uptime <b>${dur(w.uptime_s)}</b> · commands <b>${num(det('command_bot').handled ?? 0)}</b>` : 'no heartbeat', lag]],
  ];
  setHTML($('flow'), stages.map(([name, bots, v, lines]) => {
    const lv = bots.map(b => B[b] ? (LEVEL[B[b].status] || 'warn') : null).filter(Boolean);
    const level = lv.length ? lv.reduce((a, b) => RANK[b] > RANK[a] ? b : a) : '';
    const tip = bots.map(b => B[b] ? `${b}: ${B[b].status}, heartbeat ${B[b].heartbeat_age_s ?? '—'} s ago, ${num(B[b].events)} events, ${num(B[b].errors)} errors`
      : `${b}: no report`).join('\n');
    return `<div class="st" title="${esc(tip)}"><div class="n"><i class="${level}"></i>${name}</div><div class="v">${v}</div>` +
      lines.map(l => `<div class="l">${l}</div>`).join('') + '</div>';
  }).join(''));
  const age = w && w.updated_at ? d.generated_at - w.updated_at : null;
  $('flow-note').textContent = !d.running ? 'fleet off' : !w
    ? 'no bot heartbeat yet: the fleet reports every 5 s (a fleet started before this update has to be restarted)'
    : `counts from the trade journal · heartbeat ${Math.max(0, Math.round(age))} s ago · ${w.restarts && Object.keys(w.restarts).length ? 'bot restarts: ' + Object.entries(w.restarts).map(([b, n]) => b + ' ×' + n).join(', ') : 'no bot restarts'}`;
}

// ------------------------------------------------------------------ live trades of every bot
const tradeKey = x => `${x.ts}|${x.source}|${x.kind}|${x.symbol}`;
function renderFeed(force) {
  const tr = (S.data && S.data.trades) || [];
  const sig = tr.map(tradeKey).join(',') + '|' + S.ccy + S.tz;
  if (sig === S.feedSig && !force) return;
  S.feedSig = sig;
  const first = !S.seen;
  S.seen = S.seen || new Set();
  $('feed-n').textContent = tr.length ? `newest ${tr.length}` : '';
  if (!tr.length) { $('feed').innerHTML = '<li class="empty">No trades yet. Fleet buys and exits and the paper grid / DCA bots\' fills appear here the moment they happen.</li>'; return; }
  $('feed').innerHTML = tr.map(x => {
    const isNew = !first && !S.seen.has(tradeKey(x));
    const kc = x.kind === 'CLOSE' ? cls(x.pnl) : x.kind === 'BUY' ? 'up' : 'dn';
    const label = x.kind === 'CLOSE' ? 'EXIT' : x.kind;
    const chip = `<span class="src ${x.source}">${x.source === 'fleet' ? 'FLEET' : esc(x.source.toUpperCase())}</span>`;
    const right = x.kind === 'CLOSE' ? `<span class="${cls(x.pnl)}">${money(x.pnl, true)} ${pct(x.pnl_pct, 1)}</span>` : money(x.value);
    const detail = x.kind === 'CLOSE'
      ? `@ ${raw(x.price)} (in ${raw(x.entry)}) · ${esc(String(x.reason || '').replace(/_/g, ' ').toLowerCase())} · held ${dur(x.held_s)}`
      : `@ ${raw(x.price)} · ${x.source === 'fleet' ? esc(x.strategy || 'manual') : esc(x.reason || '')}`;
    return `<li class="${isNew ? 'new' : ''}" data-sym="${esc(x.symbol)}" title="${esc(when(x.ts))}"><span class="t">${clock(x.ts)}</span>` +
      `<span class="k ${kc}">${label}</span><span class="s">${chip}${esc(x.symbol.replace(/USDT$/, ''))}</span><span class="r">${right}</span>` +
      `<span class="x">${detail}</span></li>`;
  }).join('');
  tr.forEach(x => S.seen.add(tradeKey(x)));
}
$('feed').addEventListener('click', e => {
  const li = e.target.closest('li[data-sym]'); if (!li) return;
  const sym = li.dataset.sym;
  if (S.data && S.data.coins.some(c => c.symbol === sym)) openCoin(sym); else location.href = '/bots';
});

// ------------------------------------------------------------------ paper grid / DCA bots
function renderBots() {
  const p = S.data && S.data.paper_bots;
  if (!p || !p.bots.length) { setHTML($('pbots'), '<div class="note">No paper grid or DCA bots. Start one on the <a href="/bots">Bots</a> page.</div>'); return; }
  setHTML($('pbots'), p.bots.map(b => {
    const grid = b.kind === 'GRID';
    const state = b.status + (b.status === 'RUNNING' && grid ? (b.in_range ? ' · IN RANGE' : ' · OUT OF RANGE') : '');
    const vsHold = b.hold_pnl_pct == null ? null : b.pnl_pct - b.hold_pnl_pct;
    return `<div class="pbc"><div class="h"><span class="src ${b.kind.toLowerCase()}">${esc(b.kind)}</span>${esc(b.symbol.replace(/USDT$/, ''))}` +
      `<span class="muted">@ ${raw(b.mark)}</span><em>${esc(state)}</em></div><div class="g">` +
      `<div><span>EQUITY</span><b>${money(b.equity)}</b></div>` +
      `<div><span>P&amp;L</span><b class="${cls(b.pnl)}">${money(b.pnl, true)}</b></div>` +
      `<div><span>RETURN</span><b class="${cls(b.pnl_pct)}">${pct(b.pnl_pct, 1)}</b></div>` +
      `<div><span>VS HOLDING</span><b class="${cls(vsHold)}" title="this bot's return minus buy-and-hold since it started">${pct(vsHold, 1)}</b></div>` +
      `<div><span>${grid ? 'ROUND TRIPS' : 'CYCLES'}</span><b>${num(grid ? b.round_trips : b.cycles)}</b></div>` +
      `<div><span>${grid ? 'OPEN ORDERS' : 'SAFETY LEFT'}</span><b>${num(grid ? b.open_orders : b.safety_left)}</b></div>` +
      '</div></div>';
  }).join(''));
}

// ------------------------------------------------------------------ expanded coin view
function openCoin(sym) {
  S.open = sym;
  if (location.hash !== '#' + sym) history.replaceState(null, '', '#' + sym);
  $('ov').classList.add('open'); document.body.style.overflow = 'hidden';
  if (!S.big) {
    const chart = LC.createChart($('big'), chartBase(false));
    const big = {chart, series: chart.addCandlestickSeries(candleOpts), bars: [], lines: [], levels: [], iv: null, sym: null, fetched: 0, pos: null};
    big.series.applyOptions({autoscaleInfoProvider: orig => widen(orig(), big)});
    S.big = big;
    new ResizeObserver(() => requestAnimationFrame(() => chart.timeScale().fitContent())).observe($('big'));
  }
  S.big.sym = null;
  loadBig(true);
  renderOpen();
  $('ov-close').focus();
}

function closeCoin() {
  S.open = null; $('ov').classList.remove('open'); document.body.style.overflow = '';
  history.replaceState(null, '', location.pathname);
  const t = S.tiles.get(document.activeElement?.dataset?.sym); if (t) t.el.focus();
}

async function loadBig(force) {
  const b = S.big, sym = S.open;
  if (!b || !sym) return;
  if (!force && b.sym === sym && b.iv === S.bigIv && Date.now() - b.fetched < 30000) return;
  try {
    const d = await loadCandles(sym, S.bigIv, 400);
    if (S.open !== sym) return;
    applyCandles(b, d, S.bigIv); b.sym = sym; b.detail = d; b.pos = null;
    renderOpen();
  } catch (e) { $('ov-pos').innerHTML = '<div class="wide note">Chart data unavailable right now; retrying.</div>'; }
  document.querySelectorAll('#ov-iv button').forEach(x => x.classList.toggle('on', x.dataset.iv === S.bigIv));
}

function renderOpen() {
  if (!S.open || !S.data) return;
  const c = S.data.coins.find(x => x.symbol === S.open);
  if (!c) { $('ov-badge').textContent = 'NO LONGER TRADED'; return; }
  const p = c.position, L = c.last || {}, b = S.big;
  $('ov-sym').textContent = c.symbol; $('ov-px').textContent = px(c.price);
  $('ov-chg').innerHTML = `<span class="${cls(c.change_24h)}">${pct(c.change_24h)} 24h</span>`;
  const [bc, bt, tip] = badge(c); $('ov-badge').className = 'badge ' + bc; $('ov-badge').textContent = bt; $('ov-badge').title = tip;
  if (b && b.sym === c.symbol) {
    const key = p ? `${p.entry}|${p.stop}|${p.target}` : '';
    if (key !== b.pos) { setLines(b, p, true); b.pos = key; }
    liveBar(b.bars, b.series, IV_SEC[b.iv], c.price);
  }
  const kv = rows => rows.map(([k1, v, c2, wide]) => `<div class="${wide ? 'wide' : ''}"><span>${k1}</span><b class="${c2 || ''}">${v}</b></div>`).join('');
  if (p) {
    const span = p.target - p.stop, at = span > 0 && c.price ? Math.max(0, Math.min(1, (c.price - p.stop) / span)) : 0.5;
    $('ov-pos').innerHTML = kv([
      ['INVESTED', money(c.invested)], ['CURRENT VALUE', money(c.value)],
      ['UNREALISED P&L', money(c.upnl, true), cls(c.upnl)], ['RETURN', pct(c.upnl_pct), cls(c.upnl_pct)],
      ['QUANTITY', `${(+p.quantity).toLocaleString('en-US', {maximumFractionDigits: 6})}`], ['ENTRY (avg)', `${raw(p.entry)} USDT`],
      ['STOP', `${raw(p.stop)} · ${pct(c.to_stop)}`, 'dn'], ['TARGET', `${raw(p.target)} · ${pct(c.to_target)}`, 'up'],
      ['FEES PAID', money(p.entry_fees)], ['HELD FOR', dur(c.held_s)],
      ['OPENED', when(p.opened_at)], ['MODE · FILLS', `${p.mode} · ${p.fills}`],
      ['OPENED BY', esc(p.strategy || 'manual') + (c.exit_only ? ' · exit only' : ''), '', true],
    ]) + `<div class="wide"><span>PRICE BETWEEN STOP AND TARGET</span><div class="bar"><div class="stop"></div><div class="tgt"></div><i style="left:calc(${(at * 100).toFixed(1)}% - 1px)"></i></div></div>`;
  } else {
    $('ov-pos').innerHTML = `<div class="wide note">No open position. The bot is ${esc(c.status.toLowerCase())}; P&amp;L shows here when it buys.</div>`;
  }
  const winRate = c.closed_trades ? Math.round(c.wins / c.closed_trades * 100) + '%' : '—';
  $('ov-hist').innerHTML = kv([
    ['REALISED P&L', money(c.realized, true), cls(c.realized)], ['CLOSED TRADES', `${c.closed_trades}`],
    ['WIN RATE', winRate], ['SIGNALS · DEBATES', `${(c.counts || {}).signals ?? '—'} · ${(c.counts || {}).debates ?? '—'}`],
  ]);
  const deb = L.debate, meta = L.meta, risk = L.risk, sig = L.signal;
  $('ov-dec').innerHTML = kv([
    ['LAST SIGNAL', sig ? `${esc(sig.direction)} · ${esc(sig.strategy_id)} · ${when(sig.timestamp)}` : '—', '', true],
    ['LLM DEBATE', deb ? `${esc(deb.verdict)} · conviction ${(+deb.conviction_score).toFixed(1)}` : '—', deb && deb.verdict === 'APPROVE' ? 'up' : 'dn'],
    ['THX-02 · LAYA', meta ? `${meta.thx02_p == null ? '—' : Math.round(meta.thx02_p * 100) + '%'} · ${meta.laya_p == null ? '—' : Math.round(meta.laya_p * 100) + '%'}${meta.enforced ? '' : ' (shadow)'}` : '—'],
    ['RISK', risk ? `${esc(risk.decision)}${risk.position_size_usd ? ' · ' + money(+risk.position_size_usd) : ''}` : '—', risk && risk.decision === 'APPROVED' ? 'up' : 'dn'],
    ['WHY', risk && risk.veto_reasons ? esc(String(risk.veto_reasons).split('; ').slice(0, 2).join(' · ')) : '—', '', true],
  ]);
  const det = b && b.detail;
  if (det && b.sym === c.symbol) {
    table('ov-fills', [['TIME'], ['SIDE'], ['PRICE', 'num'], ['QTY', 'num'], ['VALUE', 'num'], ['FEE', 'num']],
      det.fills.slice(0, 30).map(f => `<tr><td class="muted">${when(f.timestamp)}</td><td class="${f.side === 'BUY' ? 'up' : 'dn'}">${esc(f.side)}</td>` +
        `<td class="num">${raw(f.fill_price)}</td><td class="num">${(+f.quantity).toPrecision(6)}</td><td class="num">${money(f.fill_price * f.quantity)}</td><td class="num">${money(f.fee_usd)}</td></tr>`),
      'No fills for this coin yet.');
  }
  const closed = (c.detail && c.detail.closed) || (det && det.closed) || [];
  if (closed.length || (det && b.sym === c.symbol)) {
    table('ov-closed', [['CLOSED'], ['ENTRY', 'num'], ['EXIT', 'num'], ['P&L', 'num'], ['%', 'num'], ['HELD', 'num'], ['WHY']],
      closed.slice(0, 20).map(x => `<tr><td class="muted">${when(x.timestamp)}</td><td class="num">${raw(x.entry_price)}</td><td class="num">${raw(x.exit_price)}</td>` +
        `<td class="num ${cls(x.pnl_usd)}">${money(x.pnl_usd, true)}</td><td class="num ${cls(x.pnl_pct)}">${pct(x.pnl_pct / 100)}</td><td class="num">${dur(x.duration_seconds)}</td><td>${esc(x.exit_reason)}</td></tr>`),
      'No closed trades for this coin yet.');
  }
}

// ------------------------------------------------------------------ stream
function connect() {
  if (S.es) S.es.close();
  const url = '/api/live/stream' + (S.open ? '?symbol=' + encodeURIComponent(S.open) : '');
  S.es = new EventSource(url);
  S.es.onmessage = ev => {
    try { S.data = JSON.parse(ev.data); } catch { return; }
    S.lastMsg = Date.now();
    $('live-dot').className = 'dot'; $('live-label').textContent = 'LIVE';
    renderTotals(); renderFlow(); renderGrid(); renderFeed(); renderBots(); renderOpen();
    document.dispatchEvent(new CustomEvent('live:data'));
  };
  S.es.onerror = () => { $('live-dot').className = 'dot off'; $('live-label').textContent = 'RECONNECTING'; };
}
// Stream stalled (laptop sleep, proxy): reconnect.
setInterval(() => { if (S.lastMsg && Date.now() - S.lastMsg > 8000) connect(); }, 4000);
setInterval(() => { for (const t of S.tiles.values()) refreshTileCandles(t); loadBig(false); }, 15000);

// ------------------------------------------------------------------ controls
function toggles() {
  document.querySelectorAll('#tz-seg button').forEach(b => b.classList.toggle('on', b.dataset.tz === S.tz));
  document.querySelectorAll('#iv-seg button').forEach(b => b.classList.toggle('on', b.dataset.iv === S.tileIv));
  document.querySelectorAll('#sz-seg button').forEach(b => b.classList.toggle('on', b.dataset.sz === S.size));
  document.querySelectorAll('#ccy-seg button').forEach(b => {
    b.classList.toggle('on', b.dataset.ccy === (inr() ? 'INR' : 'USD'));
    if (b.dataset.ccy === 'INR') b.disabled = !S.fx;
  });
  $('fx').textContent = S.fx ? `₹${S.fx.rate.toFixed(2)}/USD` : '';
}
const rerender = () => {
  toggles(); renderTotals(); renderFlow(); renderBots(); renderFeed(true);
  if (S.data) S.data.coins.forEach(c => { const t = S.tiles.get(c.symbol); if (t) renderTile(t, c); });
  renderOpen();
};
document.querySelectorAll('#tz-seg button').forEach(b => b.addEventListener('click', () => { S.tz = b.dataset.tz; save('desk.tz', S.tz); rerender(); }));
document.querySelectorAll('#ccy-seg button').forEach(b => b.addEventListener('click', () => { S.ccy = b.dataset.ccy; save('desk.ccy', S.ccy); rerender(); }));
document.querySelectorAll('#sz-seg button').forEach(b => b.addEventListener('click', () => { S.size = b.dataset.sz; save('live.size', S.size); applySize(); toggles(); }));
document.querySelectorAll('#iv-seg button').forEach(b => b.addEventListener('click', () => {
  S.tileIv = b.dataset.iv; save('live.iv', S.tileIv); toggles();
  for (const t of S.tiles.values()) refreshTileCandles(t, true);
}));
document.querySelectorAll('#ov-iv button').forEach(b => b.addEventListener('click', () => { S.bigIv = b.dataset.iv; save('live.bigiv', S.bigIv); loadBig(true); }));
$('ov-close').addEventListener('click', closeCoin);
$('ov').addEventListener('click', e => { if (e.target === $('ov')) closeCoin(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && S.open) closeCoin(); });
window.addEventListener('hashchange', () => { const s = location.hash.slice(1).toUpperCase(); if (s && s !== S.open) openCoin(s); });

fetch('/api/fx/rate').then(r => r.json()).then(r => { S.fx = (r.status === 'available' || r.status === 'stale') && r.rate > 0 ? r : null; rerender(); }).catch(toggles);
applySize();
toggles();
connect();
const h = location.hash.slice(1).toUpperCase(); if (h) openCoin(h);
})();
