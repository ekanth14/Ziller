/* ZILLERS Flow: who moves the price, estimated liquidations, funding between exchanges, order blocks, market profile,
 * large orders, how far the AI's probabilities can be trusted, and which losses to look at.
 * Data: /api/flow/<panel> (cryptoscope/derivatives, desk/zones.py, desk/profile.py, learning/). Information and paper only. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store = (k, d) => { try { return localStorage.getItem(k) || d; } catch { return d; } };
const keep = (k, v) => { try { localStorage.setItem(k, v); } catch {} };
const S = {user: null, fx: null, ccy: store('desk.ccy', 'INR'), sym: (new URLSearchParams(location.search).get('symbol') || store('flow.symbol', 'ETHUSDT')).toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 20), iv: store('flow.interval', '1h'), last: {}, turn: 0};
const inr = () => S.ccy === 'INR' && S.fx;
const sign = v => v < 0 ? '−' : '';
const pct = (v, d = 1, plus = true) => v == null ? '—' : `${v < 0 ? '−' : plus && v > 0 ? '+' : ''}${Math.abs(v * 100).toFixed(d)}%`;
const cls = v => v == null || v === 0 ? '' : v > 0 ? 'up' : 'dn';
function big(v) {
  if (v == null) return '—';
  const a = Math.abs(v) * (inr() ? S.fx.rate : 1), s = sign(v) + (inr() ? '₹' : '$');
  if (inr()) return a >= 1e7 ? `${s}${(a / 1e7).toLocaleString('en-IN', {maximumFractionDigits: a >= 1e9 ? 0 : 1})} Cr` : a >= 1e5 ? `${s}${(a / 1e5).toFixed(1)} L` : `${s}${a.toLocaleString('en-IN', {maximumFractionDigits: a >= 100 ? 0 : 2})}`;
  return a >= 1e9 ? `${s}${(a / 1e9).toFixed(2)}B` : a >= 1e6 ? `${s}${(a / 1e6).toFixed(1)}M` : a >= 1e4 ? `${s}${(a / 1e3).toFixed(0)}K` : `${s}${a.toLocaleString('en-US', {maximumFractionDigits: a >= 100 ? 0 : 2})}`;
}
const px = v => v == null ? '—' : v.toLocaleString('en-US', {maximumFractionDigits: v >= 1000 ? 1 : v >= 1 ? 3 : 8});   // prices stay in USDT, as on the exchange
const when = (t, o = {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false}) => new Date(t * 1000).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata', ...o});
const dur = h => h == null ? '—' : h < 1 ? `${Math.round(h * 60)} min` : h < 48 ? `${h.toFixed(h < 10 ? 1 : 0)} h` : `${(h / 24).toFixed(0)} days`;
const method = text => `<details><summary>How this is worked out</summary><pre class="method">${esc(text)}</pre></details>`;
const VENUE = {binance: 'Binance', bybit: 'Bybit', okx: 'OKX', bitget: 'Bitget', hyperliquid: 'Hyperliquid'};
const venue = v => VENUE[v] || esc(v);

// ------------------------------------------------------------------ tooltip
const tip = $('tip');
function showTip(e, html) {
  tip.innerHTML = html; tip.style.display = 'block';
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = `${e.clientX + 16 + w > innerWidth ? e.clientX - w - 12 : e.clientX + 16}px`;
  tip.style.top = `${Math.max(6, Math.min(innerHeight - h - 6, e.clientY - h / 2))}px`;
}
const hideTip = () => { tip.style.display = 'none'; };

// ------------------------------------------------------------------ requests
async function get(path) {
  const res = await fetch(path), out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
}
/* Slow panels run as a background job on the server: ask, then ask again until this very request is finished. */
async function job(path, el, stale) {
  const join = path.includes('?') ? '&' : '?';
  let r = await get(path), since = 0;
  if (path.includes('refresh=1')) { since = r.started_at || 0; path = path.replace(/[?&]refresh=1/, ''); }
  for (let n = 0; r.job === 'RUNNING' || (since && r.finished_at < since); n++) {
    if (stale()) return null;
    if (n > 150) throw new Error('This is taking too long. Try again.');
    if (r.job === 'RUNNING') el.innerHTML = `<p class="wait">${r.same_request === false ? 'Waiting for an earlier request' : 'Loading'} · ${esc(r.progress || '')}</p>`;
    await new Promise(ok => setTimeout(ok, 1000));
    r = await get(path);
  }
  if (stale()) return null;
  if (r.status === 'ERROR') throw new Error(r.error);
  return r;
}
const fail = (el, err) => { el.innerHTML = `<p class="wait bad">${esc(err.message)}</p>`; };

// ------------------------------------------------------------------ line charts that share one time axis
const PAD = {l: 2, r: 80, t: 8, b: 4};
function ticks(lo, hi, n = 3) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw || 1)), step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
  const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-12; v += step) out.push(v);
  return out;
}
const path = (xs, ys) => { let d = '', pen = false; ys.forEach((y, i) => { if (y == null || !isFinite(y)) { pen = false; return; } d += `${pen ? 'L' : 'M'}${xs[i].toFixed(1)},${y.toFixed(1)}`; pen = true; }); return d; };
function timeAxis(t, X, y) {
  const n = Math.max(2, Math.floor(X(t.length - 1) / 130)), out = [];
  for (let k = 0; k < n; k++) { const i = Math.round((k + .5) * (t.length - 1) / n); out.push(`<text x="${X(i)}" y="${y}" text-anchor="middle">${when(t[i])}</text>`); }
  return out.join('');
}
function stack(el, t, panels) {
  const W = Math.max(280, el.clientWidth), X = i => PAD.l + i / (t.length - 1) * (W - PAD.l - PAD.r), xs = t.map((_, i) => X(i));
  const built = panels.map((p, k) => {
    const last = k === panels.length - 1, H = p.h + (last ? 16 : 0), all = p.series.flatMap(s => s.v).filter(v => v != null);
    let lo = Math.min(...all), hi = Math.max(...all); if (p.zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); } if (lo === hi) { hi += Math.abs(hi) * .01 || 1; }
    const Y = v => PAD.t + (hi - v) / (hi - lo) * (p.h - PAD.t - PAD.b);
    const k0 = p.fmt === big && inr() ? S.fx.rate : 1;           // round steps in the currency shown
    const grid = ticks(lo * k0, hi * k0).map(v => v / k0).map(v => `<line x1="0" x2="${W - PAD.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--grid)"/><text x="${W - PAD.r + 6}" y="${Y(v) + 3}">${p.fmt(v)}</text>`).join('');
    const legend = p.series.length > 1 ? p.series.map(s => `<span class="key"><i style="background:${s.c}"></i>${s.n}</span>`).join('') : '';
    return {p, Y, html: `<div class="cap"><span>${p.title}</span>${legend}</div><svg class="c" viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(p.title)}">${grid}` +
      (p.zero && lo < 0 ? `<line x1="0" x2="${W - PAD.r}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--muted)" stroke-opacity=".5"/>` : '') +
      p.series.map(s => `<path d="${path(xs, s.v.map(v => v == null ? null : Y(v)))}" fill="none" stroke="${s.c}" stroke-width="2" stroke-linejoin="round"/>`).join('') +
      `<g class="xh" visibility="hidden"><line y1="0" y2="${p.h}" stroke="var(--muted)"/>${p.series.map(s => `<circle r="4" fill="${s.c}" stroke="#141519" stroke-width="2"/>`).join('')}</g>` +
      (last ? timeAxis(t, X, p.h + 13) : '') + '</svg>'};
  });
  el.innerHTML = built.map(b => b.html).join('');
  const svgs = [...el.querySelectorAll('svg.c')];
  el.onpointermove = e => {
    const box = svgs[0].getBoundingClientRect(), i = Math.round(((e.clientX - box.left) * W / box.width - PAD.l) / (W - PAD.l - PAD.r) * (t.length - 1));
    if (i < 0 || i >= t.length) return el.onpointerleave();
    svgs.forEach((s, k) => {
      const g = s.querySelector('.xh'); g.setAttribute('visibility', 'visible');
      const ln = g.querySelector('line'); ln.setAttribute('x1', xs[i]); ln.setAttribute('x2', xs[i]);
      g.querySelectorAll('circle').forEach((c, j) => { const v = built[k].p.series[j].v[i]; c.setAttribute('visibility', v == null ? 'hidden' : 'inherit'); if (v != null) { c.setAttribute('cx', xs[i]); c.setAttribute('cy', built[k].Y(v)); } });
    });
    showTip(e, `${when(t[i])}<br>` + panels.flatMap(p => p.series.map(s => `<i style="background:${s.c}"></i>${s.n} <b>${s.v[i] == null ? '—' : p.fmt(s.v[i])}</b>`)).join('<br>'));
  };
  el.onpointerleave = () => { svgs.forEach(s => s.querySelector('.xh').setAttribute('visibility', 'hidden')); hideTip(); };
}

// ------------------------------------------------------------------ who moves the price
const DIR = {1: ['up', 'rising'], 0: ['', 'flat'], [-1]: ['dn', 'falling']}, FLOW = {1: 'strong', 0: 'nothing unusual', [-1]: 'strong'};
function drawRegime(d) {
  const c = d.changes || {}, sg = d.signs || {}, s = d.series, hours = d.window * ({'5m': 5, '15m': 15, '1h': 60}[d.interval]) / 60;
  $('rg-meta').textContent = `${d.symbol} · last ${dur(hours)} · ${[...new Set(d.venues || [])].map(v => VENUE[v] || v).join(' + ')} order flow`;
  const fact = (n, v, k, f) => `<span>${n}<b class="${DIR[sg[k]]?.[0] || ''}">${f(v)}</b> ${(k === 'spot' || k === 'perp' ? FLOW[sg[k]] : DIR[sg[k]]?.[1]) || ''}</span>`;
  $('rg-body').innerHTML = `<p class="lead">${esc(d.title)}</p><p class="say">${esc(d.meaning)}${d.since ? ` <span class="muted">Since ${when(d.since)} IST.</span>` : ''}</p>` +
    `<div class="facts">${fact('Price', c.price, 'price', v => pct(v, 2))}${fact('Open interest', c.oi, 'oi', v => pct(v, 2))}${fact(c.spot < 0 ? 'Spot net selling' : 'Spot net buying', c.spot, 'spot', big)}${fact(c.perp < 0 ? 'Perp net selling' : 'Perp net buying', c.perp, 'perp', big)}</div>` +
    (d.note ? `<p class="muted">${esc(d.note)}</p>` : '') + '<div id="rg-chart"></div>' +
    `<details><summary>Last 24 bars as a table</summary><div class="tbl-wrap"><table class="tbl"><tr><th>TIME, IST</th><th class="num">PRICE</th><th class="num">OPEN INTEREST</th><th class="num">SPOT CVD</th><th class="num">PERP CVD</th></tr>` +
    s.t.slice(-24).map((t, i) => { const k = s.t.length - Math.min(24, s.t.length) + i; return `<tr><td>${when(t)}</td><td class="num">${px(s.close[k])}</td><td class="num">${s.oi[k] == null ? '—' : big(s.oi[k] * s.close[k])}</td><td class="num">${big(s.spot[k])}</td><td class="num">${big(s.perp[k])}</td></tr>`; }).reverse().join('') + '</table></div></details>' + method(d.method);
  stack($('rg-chart'), s.t, [
    {title: `Price, USDT`, h: 170, fmt: px, series: [{n: 'Price', c: 'var(--ink)', v: s.close}]},
    {title: 'Net buying since the start of the chart (CVD)', h: 190, fmt: big, zero: true, series: [{n: 'Spot', c: 'var(--s1)', v: s.spot}, {n: 'Perpetuals', c: 'var(--s2)', v: s.perp}]},
    {title: 'Open interest: money in open perpetual positions', h: 130, fmt: big, series: [{n: 'Open interest', c: 'var(--s2)', v: s.oi.map((v, i) => v == null ? null : v * s.close[i])}]}]);
  const o = d.concentration || {}, fund = Object.fromEntries((d.funding || []).map(f => [f.venue, f])), share = Object.entries(o.share || {});
  $('oi-body').innerHTML = share.length ? `<div class="facts"><span>Total<b>${big(o.total_usd)}</b></span><span>Concentration<b>${o.hhi.toFixed(2)}</b> ${esc(o.note)}</span></div>` +
    `<div class="oi">${share.map(([v, x]) => `<span>${venue(v)}</span><span title="${big(x * o.total_usd)}"><span class="b" style="display:block;width:${(x / share[0][1] * 100).toFixed(1)}%"></span></span><span class="n">${pct(x, 0, false)}</span>`).join('')}</div>` +
    `<table class="tbl" style="margin-top:12px"><tr><th>FUNDING</th><th class="num">RATE</th><th class="num">EVERY</th><th class="num">PER YEAR</th></tr>${Object.values(fund).map(f => `<tr><td>${venue(f.venue)}</td><td class="num">${pct(f.rate, 4)}</td><td class="num">${f.interval_h} h</td><td class="num">${pct(f.apr, 1)}</td></tr>`).join('')}</table>`
    : '<p class="wait">No perpetual contract with open-interest data for this coin.</p>';
  const h = d.history || [];
  $('hist-body').innerHTML = `<p class="say">${h.some(x => x.edge) ? 'Marked patterns were followed by a move larger than chance explains.' : 'No pattern was followed by a move that chance would not explain, so none of them is used to trade.'}</p>` +
    `<div class="tbl-wrap"><table class="tbl"><tr><th>PATTERN</th><th class="num">TIMES</th><th class="num">AVG MOVE AFTER</th><th class="num">USUAL MOVE</th></tr>${h.map(x => `<tr><td>${esc(x.title)} ${x.edge ? '<span class="tag ok">stands out</span>' : ''}</td><td class="num">${x.episodes}</td><td class="num ${cls(x.mean)}">${pct(x.mean, 2)}</td><td class="num">${pct(x.baseline, 2)}</td></tr>`).join('')}</table></div>`;
  drawMap(d.map);
}

// ------------------------------------------------------------------ estimated liquidation map
const RAMP = [[23, 35, 58], [36, 80, 140], [57, 135, 229], [169, 204, 247], [242, 247, 254]];
const shade = v => { const p = Math.min(.9999, Math.max(0, v)) * (RAMP.length - 1), i = Math.floor(p), f = p - i; return `rgb(${RAMP[i].map((a, k) => Math.round(a + (RAMP[i + 1][k] - a) * f)).join()})`; };
function drawMap(m) {
  if (!m) { $('map-meta').textContent = ''; $('map-body').innerHTML = '<p class="wait">Not enough history for a map of this coin.</p>'; return; }
  $('map-meta').textContent = 'a model, not exchange data';
  const list = (rows, label) => `<div><b>${label}</b><table class="tbl"><tr><th>PRICE</th><th class="num">AWAY</th><th class="num">ESTIMATE</th></tr>${rows.map(r => `<tr><td>${px(r.price)}</td><td class="num">${pct(r.distance)}</td><td class="num">${big(r.usd)}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">none in range</td></tr>'}</table></div>`;
  const g = m.magnet || {};
  $('map-body').innerHTML = `<p class="say">Where leveraged traders would be forced out if the price got there. Above the price line these are shorts, below it longs. ` +
    `<b>Tested on this coin: ${esc(g.verdict)}.</b>${g.n ? ` The price reached the largest cluster ${pct(g.reached, 0, false)} of the time and an equally distant price without one ${pct(g.mirror, 0, false)}.` : ''}</p>` +
    `<div class="cap"><span class="key"><span class="ramp"></span> small to large, up to ${big(m.max)} per price step</span><span class="key"><i style="background:#fff"></i>price</span></div>` +
    `<canvas class="heat" id="heat" role="img" aria-label="Estimated liquidation levels over time and price"></canvas><div class="rel" style="margin-top:12px">${list(m.above, 'Largest clusters above')}${list(m.below, 'Largest clusters below')}</div>` + method(m.method);
  const cv = $('heat'), W = cv.parentElement.clientWidth, H = innerWidth < 700 ? 260 : 380, dpr = devicePixelRatio || 1, pw = W - PAD.r, ph = H - 18, nx = m.t.length;
  cv.width = W * dpr; cv.height = H * dpr; cv.style.height = `${H}px`;
  const g2 = cv.getContext('2d'); g2.scale(dpr, dpr);
  const cw = pw / nx, ch = ph / m.rows, step = Math.log(1 + m.bin), Y = p => ph - (Math.log(p / m.low) / step + .5) * ch, at = new Map();
  const dev = v => Math.round(v * dpr) / dpr;            // whole device pixels: no seams between cells
  m.cells.forEach(([x, r, usd, side]) => { at.set(x * 1000 + r, [usd, side]); const x0 = dev(x * cw), y0 = dev(ph - (r + 1) * ch); g2.fillStyle = shade((usd / m.max) ** .8); g2.fillRect(x0, y0, dev((x + 1) * cw) - x0, dev(ph - r * ch) - y0); });
  g2.save(); g2.beginPath(); g2.rect(0, 0, pw, ph); g2.clip();
  const line = (w, c) => { g2.beginPath(); m.close.forEach((p, i) => g2[i ? 'lineTo' : 'moveTo']((i + .5) * cw, Y(p))); g2.lineWidth = w; g2.strokeStyle = c; g2.lineJoin = 'round'; g2.stroke(); };
  line(5, '#0b0c0f'); line(2, '#ffffff'); g2.restore();
  g2.fillStyle = '#8b919e'; g2.font = '10px monospace';
  ticks(m.low, m.high, 6).forEach(v => { const y = Y(v); if (y > 8 && y < ph) g2.fillText(px(v), pw + 8, y + 3); });
  for (let k = 0, n = Math.max(2, Math.floor(pw / 130)); k < n; k++) { const i = Math.round((k + .5) * (nx - 1) / n); g2.textAlign = 'center'; g2.fillText(when(m.t[i]), (i + .5) * cw, H - 4); }
  cv.onpointermove = e => {
    const b = cv.getBoundingClientRect(), x = Math.floor((e.clientX - b.left) / cw), r = Math.floor((ph - (e.clientY - b.top)) / ch);
    if (x < 0 || x >= nx || r < 0 || r >= m.rows) return hideTip();
    const hit = at.get(x * 1000 + r);
    showTip(e, `${when(m.t[x])}<br>Level <b>${px(m.low * (1 + m.bin) ** r)}</b><br>${hit ? `${hit[1] ? 'Shorts' : 'Longs'} forced out <b>${big(hit[0])}</b>` : 'No estimate here'}<br>Price then <b>${px(m.close[x])}</b>`);
  };
  cv.onpointerleave = hideTip;
}

// ------------------------------------------------------------------ funding between exchanges
function drawFunding(d) {
  const pairs = d.pairs || [], good = pairs.filter(p => p.ok).length;
  $('fd-meta').textContent = `${d.contracts.toLocaleString()} contracts, ${d.coins.toLocaleString()} coins · ${when(d.generated_at)} IST`;
  const errs = Object.entries(d.errors || {});
  $('fd-body').innerHTML = `<p class="say">${good ? `<b>${good} of ${pairs.length}</b> candidates also paid over the last three days, after costs.` : 'No candidate paid reliably over the last three days, after costs.'} ` +
    `Costs are read from the live order books for ${big(d.notional)} per side.</p>` + (errs.length ? `<p class="warn">No answer from ${errs.map(([v]) => venue(v)).join(', ')}.</p>` : '') +
    `<div class="tbl-wrap"><table class="tbl"><tr><th>COIN</th><th>BUY / SELL ON</th><th class="num">PER YEAR NOW</th><th class="num">PER YEAR, LAST 3 DAYS</th><th class="num">COST</th><th class="num">PAID BACK IN</th><th></th></tr>` +
    pairs.map(p => { const h = p.history || {};
      return `<tr><td><b>${esc(p.base)}</b></td><td>${venue(p.long.venue)} / ${venue(p.short.venue)}</td><td class="num">${pct(p.apr, 0)}</td><td class="num ${cls(h.settled_apr)}">${pct(h.settled_apr, 0)}</td>` +
        `<td class="num">${pct(p.cost, 2, false)}</td><td class="num">${dur(p.breakeven_settled_h)}</td><td>${p.ok ? '<span class="tag ok">held up</span>' : `<span class="tag no">${esc(p.why || 'not worth it')}</span>`} ` +
        `<button class="btn" data-carry="${esc(p.base)}">PAPER TRADE</button></td></tr>` + ((p.warnings || []).length ? `<tr><td></td><td colspan="6" class="warn">${p.warnings.map(esc).join(' · ')}</td></tr>` : ''); }).join('') +
    `</table></div><p class="muted">At ${d.leverage}× leverage the sold side is liquidated after a rise of ${pct(d.liquidation.short, 0, false)} and the bought side after a fall of ${pct(Math.abs(d.liquidation.long), 0, false)}, even though the two sides offset each other.</p>` + method(d.method);
}
function drawCarry(d) {
  const rows = d.trades || [];
  $('cy-open').disabled = !!d.halted;
  $('cy-body').innerHTML = (d.halted ? '<p class="warn">Trading is halted, so no new paper trade can be opened.</p>' : '') + (rows.length ? `<div class="tbl-wrap"><table class="tbl"><tr><th>TRADE</th><th class="num">FUNDING</th><th class="num">PRICE</th><th class="num">FEES</th><th class="num">RESULT</th><th></th></tr>` +
    rows.map(t => { const risk = Math.max(t.used?.long || 0, t.used?.short || 0);
      return `<tr><td><b>${esc(t.base)}</b> ${venue(t.long_venue)} / ${venue(t.short_venue)}<br><span class="muted">${big(t.notional)} × ${t.leverage} · ${dur(t.hours)} · ${t.settlements} payments</span>` +
        `${t.status === 'OPEN' ? `<br><span class="${risk > .6 ? 'dn' : 'muted'}">${pct(risk, 0, false)} of the way to liquidation</span>` : `<br><span class="tag">${esc(t.status.toLowerCase())}</span>`}${t.note ? `<br><span class="warn">${esc(t.note)}</span>` : ''}</td>` +
        `<td class="num ${cls(t.funding)}">${big(t.funding)}</td><td class="num ${cls(t.price_pnl)}">${big(t.price_pnl)}</td><td class="num">${big(t.fees)}</td><td class="num ${cls(t.net)}"><b>${big(t.net)}</b></td>` +
        `<td><button class="btn" data-act="${t.status === 'OPEN' ? 'close' : 'delete'}" data-id="${esc(t.id)}">${t.status === 'OPEN' ? 'CLOSE' : 'DELETE'}</button></td></tr>`; }).join('') + '</table></div>'
    : '<p class="wait">No paper carry trades yet. Pick a coin from the list, or type one.</p>');
}

// ------------------------------------------------------------------ order blocks and market profile
const STATE = {CANDIDATE: 'new', ACTIVE: 'untouched', MITIGATED: 'tested, held', BREAKER: 'broken, now reversed', ARCHIVED: 'finished', REJECTED: 'rejected'};
function drawZones(d) {
  const z = d.zones, b = d.bars, el = $('zn-body'), sc = z.score || {};
  $('zn-meta').textContent = `${d.symbol} ${d.interval}`;
  el.innerHTML = `<p class="say">Price areas where a strong move began. <b>${esc((sc.verdict || '').replace(/^./, c => c.toUpperCase()))}.</b>${sc.zones ? ` ${pct(sc.held, 0, false)} of ${sc.zones} zones held, against ${pct(sc.placebo, 0, false)} of ordinary price levels.` : ''}</p>` +
    '<div class="cap"><span class="key"><i class="box" style="background:rgba(46,230,166,.45)"></i>buyers\' zone (B)</span><span class="key"><i class="box" style="background:rgba(255,93,125,.45)"></i>sellers\' zone (S)</span><span class="key">dashed = broken</span></div><div id="zn-chart"></div>' +
    `<div class="tbl-wrap"><table class="tbl"><tr><th>ZONE</th><th>FROM – TO</th><th class="num">AWAY</th><th>STATE</th><th class="num">TOUCHES</th><th>SINCE, IST</th></tr>${(z.live || []).slice(0, 10).map(r => `<tr><td>${r.side === 'bull' ? '<b class="up">B</b> buyers' : '<b class="dn">S</b> sellers'}</td><td>${px(r.low)} – ${px(r.high)}</td><td class="num">${pct(r.distance)}</td><td>${STATE[r.state] || esc(r.state)}</td><td class="num">${r.touches}</td><td>${when(r.made)}</td></tr>`).join('')}</table></div>` + method(z.method);
  const W = Math.max(280, $('zn-chart').clientWidth), H = 280, ph = H - 18, n = b.length, lo = Math.min(...b.map(x => x[2])), hi = Math.max(...b.map(x => x[1]));
  const t = b.map(x => x[0]), X = i => i / (n - 1) * (W - PAD.r), Y = v => 6 + (hi - v) / (hi - lo) * (ph - 12), xt = v => Math.max(0, Math.min(W - PAD.r, (v - t[0]) / (t[n - 1] - t[0]) * (W - PAD.r)));
  const rects = (z.archive || []).filter(r => r.state !== 'REJECTED' && r.low < hi && r.high > lo).map(r => {
    const end = r.state === 'ARCHIVED' && r.log?.length ? r.log[r.log.length - 1][0] : t[n - 1]; if (end < t[0]) return '';
    const c = r.side === 'bull' ? 'var(--green)' : 'var(--red)', x0 = xt(r.made), x1 = xt(end), y0 = Y(Math.min(hi, r.high)), y1 = Y(Math.max(lo, r.low)), o = {ACTIVE: .3, CANDIDATE: .3, MITIGATED: .2, BREAKER: .06}[r.state] || .07;
    return `<rect x="${x0}" y="${y0}" width="${Math.max(2, x1 - x0)}" height="${Math.max(2, y1 - y0)}" fill="${c}" fill-opacity="${o}" ${r.state === 'BREAKER' ? `stroke="${c}" stroke-opacity=".7" stroke-dasharray="4 3"` : ''} data-z="${esc(`${r.side === 'bull' ? "Buyers' zone" : "Sellers' zone"} ${px(r.low)} – ${px(r.high)}|${STATE[r.state]}, ${r.touches} touch${r.touches === 1 ? '' : 'es'}`)}"/>` +
      (r.state !== 'ARCHIVED' && x1 - x0 > 20 && y1 - y0 > 9 ? `<text x="${x1 - 10}" y="${(y0 + y1) / 2 + 3}">${r.side === 'bull' ? 'B' : 'S'}</text>` : ''); }).join('');
  $('zn-chart').innerHTML = `<svg class="c" viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Price with order blocks">${ticks(lo, hi, 4).map(v => `<line x1="0" x2="${W - PAD.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--grid)"/><text x="${W - PAD.r + 6}" y="${Y(v) + 3}">${px(v)}</text>`).join('')}${rects}` +
    `<path d="${path(b.map((_, i) => X(i)), b.map(x => Y(x[3])))}" fill="none" stroke="var(--ink)" stroke-width="2" pointer-events="none"/>${timeAxis(t, X, H - 4)}</svg>`;
  $('zn-chart').onpointermove = e => {
    const box = $('zn-chart').getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, Math.round((e.clientX - box.left) / box.width * W / (W - PAD.r) * (n - 1)))), hit = e.target.dataset?.z;
    showTip(e, `${when(t[i])}<br>Price <b>${px(b[i][3])}</b>${hit ? '<br>' + hit.split('|').map(esc).join('<br>') : ''}`);
  };
  $('zn-chart').onpointerleave = hideTip;
}
function drawProfile(p, sym) {
  const r = p.range, rows = [...r.levels].sort((a, b) => b[0] - a[0]), top = Math.max(...rows.map(x => x[1])), total = rows.reduce((a, x) => a + x[1], 0), el = $('pf-body');
  $('pf-meta').textContent = `${sym} · last ${p.days.length} days`;
  const place = {inside: 'inside the value area, where most trading took place', above: 'above the value area', below: 'below the value area'}[p.where] || esc(p.where);
  const W = Math.max(260, el.clientWidth), h = Math.max(4, Math.min(9, 330 / rows.length)), H = rows.length * h + 8, bw = W - 70;
  const near = rows.reduce((a, x) => Math.abs(x[0] - p.price) < Math.abs(a[0] - p.price) ? x : a, rows[0]);
  el.innerHTML = `<p class="say">The price, <b>${px(p.price)}</b>, is ${place}.</p><div class="cap"><span class="key"><i class="box" style="background:var(--s1)"></i>value area, 70% of volume</span><span class="key"><i class="box" style="background:#3a4456"></i>outside it</span></div>` +
    `<svg class="c" id="pf-svg" viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Volume traded at each price">${rows.map(([v, vol], i) => `<rect x="0" y="${4 + i * h}" width="${W}" height="${h}" fill="transparent" data-i="${i}"/><rect x="0" y="${4 + i * h}" width="${Math.max(1, vol / top * bw)}" height="${Math.max(2, h - 2)}" rx="1" fill="${v >= r.val && v <= r.vah ? 'var(--s1)' : '#3a4456'}" pointer-events="none"/>`).join('')}` +
    [['most traded', r.poc], ['now', near[0]]].filter(([n, v], i, a) => !(i && Math.abs(rows.findIndex(x => x[0] === v) - rows.findIndex(x => x[0] === a[0][1])) * h < 11)).map(([n, v]) => { const i = rows.findIndex(x => x[0] === v); return `<line x1="0" x2="${bw}" y1="${4 + (i + .4) * h}" y2="${4 + (i + .4) * h}" stroke="#fff" stroke-width="1" ${n === 'now' ? 'stroke-dasharray="3 3"' : ''}/><text x="${bw + 4}" y="${4 + (i + .4) * h + 3}">${n}</text>`; }).join('') + '</svg>' +
    `<table class="tbl" style="margin-top:8px"><tr><th>DAY, UTC</th><th class="num">VALUE AREA</th><th class="num">MOST TRADED</th></tr>${[...p.days].reverse().map(d => `<tr><td>${when(d.day, {day: 'numeric', month: 'short', hour: undefined, timeZone: 'UTC'})}${d.today ? ' (today)' : ''}</td><td class="num">${px(d.val)} – ${px(d.vah)}</td><td class="num">${px(d.poc)}</td></tr>`).join('')}</table>` +
    ((p.naked || []).length ? `<p class="muted">Most-traded prices not revisited since: ${p.naked.map(x => `${px(x.price)} (${pct(x.distance)})`).join(', ')}.</p>` : '') + method(p.method);
  $('pf-svg').onpointermove = e => { const i = e.target.dataset?.i; if (i == null) return hideTip(); const [v, vol, tpo] = rows[i]; showTip(e, `Price <b>${px(v)}</b><br>Volume <b>${pct(vol / total, 1, false)}</b> of the total<br>Time here <b>${tpo}</b> half-hours`); };
  $('pf-svg').onpointerleave = hideTip;
}

// ------------------------------------------------------------------ large orders
const FATE = {FILLED: 'traded', REFILLED: 'traded and refilled', PULLED: 'pulled away', MOVED: 'left before the price came', STANDING: 'still there'};
function drawWalls(d) {
  $('wl-meta').textContent = `${d.symbol} · ${d.seconds} s · ${when(d.generated_at)} IST`;
  const side = (n, s) => `<tr><td>${n}</td><td class="num">${s.ended}</td><td class="num">${s.moved}</td><td class="num">${s.tested}</td><td class="num">${s.pulled} (${big(s.pulled_usd)})</td><td class="num">${s.filled} (${big(s.filled_usd)})</td></tr>`;
  const rows = [...(d.standing || []).slice(0, 6), ...(d.ended || []).filter(w => w.result !== 'MOVED').slice(0, 8)];
  $('wl-body').innerHTML = `<p class="lead" style="font-size:16px">${esc(d.reading)}</p><div class="tbl-wrap"><table class="tbl"><tr><th>SIDE</th><th class="num">ORDERS GONE</th><th class="num">LEFT EARLY</th><th class="num">REACHED BY PRICE</th><th class="num">THEN PULLED</th><th class="num">THEN TRADED</th></tr>${side('Buy orders', d.sides.bid)}${side('Sell orders', d.sides.ask)}</table></div>` +
    `<details open><summary>The orders themselves</summary><div class="tbl-wrap"><table class="tbl"><tr><th>SIDE</th><th class="num">PRICE</th><th class="num">SIZE</th><th class="num">SEEN FOR</th><th class="num">TRADED</th><th>WHAT HAPPENED</th></tr>${rows.map(w => `<tr><td>${w.side === 'bid' ? 'buy' : 'sell'}</td><td class="num">${px(w.price)}</td><td class="num">${big(w.usd)}</td><td class="num">${w.seconds.toFixed(0)} s</td><td class="num">${pct(w.traded_share, 0, false)}</td><td>${FATE[w.result] || esc(w.result)}</td></tr>`).join('') || '<tr><td colspan="6" class="muted">none</td></tr>'}</table></div></details>` + method(d.method);
}

// ------------------------------------------------------------------ AI probabilities and losing trades
function drawReview(d) {
  const c = d.calibration, p = d.postmortem;
  if (!c || c.status !== 'OK') $('ai-body').innerHTML = `<p class="wait">Not enough finished trades with an AI answer yet.</p>${c?.method ? method(c.method) : ''}`;
  else {
    $('ai-meta').textContent = `${c.rows} separate cases, ${when(c.from, {day: 'numeric', month: 'short', hour: undefined, minute: undefined})} to ${when(c.to, {day: 'numeric', month: 'short', hour: undefined, minute: undefined})}`;
    const R = 170, q = v => 22 + v * (R - 30), y = v => R - 18 - v * (R - 26);
    $('ai-body').innerHTML = '<p class="say">Each dot groups answers: how likely the model said a win was, against how often it won. Dots on the diagonal mean the number can be believed.</p><div class="rel">' + c.models.map(m =>
      `<div><h4>${esc(m.model)}</h4><svg class="c" viewBox="0 0 ${R} ${R}" style="max-width:240px" role="img" aria-label="${esc(m.model)}: said against won"><path d="M${q(0)},${y(0)}L${q(1)},${y(1)}" stroke="var(--muted)" stroke-dasharray="3 3"/>${[0, .5, 1].map(v => `<line x1="${q(0)}" x2="${q(1)}" y1="${y(v)}" y2="${y(v)}" stroke="var(--grid)"/><text x="18" y="${y(v) + 3}" text-anchor="end" style="font-size:8px">${v * 100}</text><text x="${q(v)}" y="${R - 6}" text-anchor="middle" style="font-size:8px">${v * 100}%</text>`).join('')}` +
      m.bins.map(b => `<circle cx="${q(b.said)}" cy="${y(b.won)}" r="5" fill="var(--s1)" stroke="#141519" stroke-width="2" data-b="${esc(`Said ${pct(b.said, 0, false)}|Won ${pct(b.won, 0, false)}|${b.n} cases`)}"/>`).join('') + `</svg>` +
      `<p><span class="tag ${m.informative ? 'ok' : 'no'}">${m.informative ? 'useful' : 'not proven'}</span> ${esc(m.verdict.replace(/^./, c => c.toUpperCase()))}.</p><p>Ranking skill ${m.auc.toFixed(2)} ± ${m.auc_se.toFixed(2)} (0.50 = guessing) · ${m.n} cases</p></div>`).join('') + '</div>' + method(c.method);
    $('ai-body').onpointermove = e => { const b = e.target.dataset?.b; b ? showTip(e, b.split('|').map(esc).join('<br>')) : hideTip(); };
    $('ai-body').onpointerleave = hideTip;
  }
  if (!p || p.status !== 'OK' || !p.losses) { $('pm-body').innerHTML = '<p class="wait">No losing trades recorded yet.</p>'; return; }
  const u = p.unwatched || {};
  $('pm-meta').textContent = `${p.losses} of ${p.closed} closed trades, all accounts so far`;
  $('pm-body').innerHTML = `<p class="say"><b>${big(u.lost_usd)} of ${big(p.lost_usd)} was lost on ${u.losses} trades that were open while ZILLERS was off.</b> Nothing checks a paper stop then. ` +
    `Losing trades it watched the whole time cost ${Math.abs(u.watched_mean_r || 0).toFixed(1)}× the planned loss on average.</p>` +
    `<div class="tbl-wrap"><table class="tbl"><tr><th>COIN</th><th>CLOSED, IST</th><th class="num">RESULT</th><th class="num">× PLANNED LOSS</th><th class="num">ZILLERS OFF FOR</th><th>EXIT</th><th>STRATEGY</th><th class="num">SAME SITUATION WON</th></tr>${p.trades.map(t => `<tr><td><b>${esc(t.symbol)}</b></td><td>${when(t.closed_at)}</td><td class="num dn">${big(t.pnl_usd)}</td><td class="num ${t.overshoot ? 'warn' : ''}">${t.r == null ? '—' : Math.abs(t.r).toFixed(1)}</td><td class="num">${t.unwatched_h ? dur(t.unwatched_h) : '—'}</td><td>${esc(String(t.reason || '').replace(/_/g, ' ').toLowerCase())}</td><td>${esc(t.strategy)}</td><td class="num">${t.similar?.n ? `${pct(t.similar.won, 0, false)} of ${t.similar.n}` : '—'}</td></tr>`).join('')}</table></div>` + method(p.method);
}

// ------------------------------------------------------------------ loading
const draw = {regime: drawRegime, funding: drawFunding, carry: drawCarry, review: drawReview, walls: drawWalls, zones: d => { drawZones(d); drawProfile(d.profile, d.symbol); }};
function put(name, d) { if (!d) return; S.last[name] = d; draw[name](d); }
function clean(v) { v = v.trim().toUpperCase().replace(/[^A-Z0-9]/g, ''); return !v ? S.sym : v.endsWith('USDT') ? v : v + 'USDT'; }
async function panel(name, url, els, slow) {
  const turn = S.turn, el = $(els[0]), stale = () => name !== 'funding' && name !== 'review' && turn !== S.turn;
  els.forEach(i => { $(i).innerHTML = '<p class="wait">Loading</p>'; });
  try { const d = slow ? await job(url, el, stale) : await get(url); if (!stale()) put(name, d); }
  catch (err) { if (!stale()) els.forEach(i => fail($(i), err)); }
}
function loadCoin() {
  S.turn++; S.sym = clean($('sym').value); $('sym').value = S.sym.replace(/USDT$/, ''); keep('flow.symbol', S.sym); keep('flow.interval', S.iv);
  delete S.last.walls; $('wl-meta').textContent = ''; $('wl-start').disabled = false;
  $('wl-body').innerHTML = '<p class="wait">Watches the live order book and reports whether large orders were traded or pulled away when the price reached them.</p>';
  const q = `symbol=${S.sym}&interval=${S.iv}`;
  panel('regime', `/api/flow/regime?${q}`, ['rg-body', 'oi-body', 'hist-body', 'map-body'], true);
  panel('zones', `/api/flow/zones?${q}`, ['zn-body', 'pf-body'], false);
}
async function loadCarry() { try { put('carry', await get('/api/flow/carry')); } catch (err) { fail($('cy-body'), err); } }

$('load').addEventListener('click', loadCoin);
$('sym').addEventListener('keydown', e => { if (e.key === 'Enter') loadCoin(); });
const paintIv = () => document.querySelectorAll('#iv-seg button').forEach(b => b.classList.toggle('on', b.dataset.iv === S.iv));
document.querySelectorAll('#iv-seg button').forEach(b => b.addEventListener('click', () => { S.iv = b.dataset.iv; paintIv(); loadCoin(); }));
$('fd-refresh').addEventListener('click', () => panel('funding', '/api/flow/funding?refresh=1', ['fd-body'], true));
$('wl-start').addEventListener('click', async () => { $('wl-start').disabled = true; await panel('walls', `/api/flow/walls?symbol=${S.sym}&seconds=60&refresh=1`, ['wl-body'], true); $('wl-start').disabled = false; });
let resize; addEventListener('resize', () => { clearTimeout(resize); resize = setTimeout(() => ['regime', 'zones'].forEach(n => S.last[n] && draw[n](S.last[n])), 200); });

// ------------------------------------------------------------------ sign-in, header, paper trades
async function post(url, body) {
  const headers = {'Content-Type': 'application/json'};
  if (S.user?.csrf_token) headers['X-CSRF-Token'] = S.user.csrf_token;
  const res = await fetch(url, {method: 'POST', headers, body: JSON.stringify(body || {})}), out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
}
async function loadUser() { const r = await fetch('/api/auth/me'); S.user = r.ok ? await r.json() : null; $('signin').textContent = S.user ? 'SIGN OUT' : 'SIGN IN'; }
const needLogin = msg => { $('login-err').textContent = msg; $('login').showModal(); };
$('signin').addEventListener('click', async () => { if (S.user) { try { await post('/api/auth/logout'); } catch {} return loadUser(); } needLogin(''); });
$('login-cancel').addEventListener('click', () => $('login').close());
$('login-form').addEventListener('submit', async e => {
  e.preventDefault();
  try { await post('/api/auth/login', {email: $('email').value, password: $('password').value}); $('password').value = ''; $('login').close(); await loadUser(); }
  catch (err) { $('login-err').textContent = err.message; }
});
$('kill').addEventListener('click', async () => {
  if (!S.user) return needLogin('Sign in to use the kill switch.');
  if (!confirm('MASTER KILL SWITCH: halt trading, stop the autopilot, the fleet and every AI model?')) return;
  try { await post('/api/governor/kill_switch', {action: 'HALT'}); } catch (err) { alert(err.message); }
  header();
});
$('fd-body').addEventListener('click', e => { const c = e.target.dataset?.carry; if (c) { $('cy-coin').value = c; $('cy-err').textContent = ''; $('cy-coin').scrollIntoView({block: 'center'}); $('cy-open').focus(); } });
$('cy-open').addEventListener('click', async () => {
  if (!S.user) return needLogin('Sign in as admin to open a paper trade.');
  $('cy-err').textContent = 'reading both order books'; $('cy-open').disabled = true;
  try { await post('/api/flow/carry/open', {coin: $('cy-coin').value.trim(), size: +$('cy-size').value, leverage: +$('cy-lev').value}); $('cy-err').textContent = ''; }
  catch (err) { $('cy-err').textContent = err.message; }
  $('cy-open').disabled = false; loadCarry();
});
$('cy-body').addEventListener('click', async e => {
  const {act, id} = e.target.dataset || {}; if (!act) return;
  if (!S.user) return needLogin('Sign in as admin.');
  if (act === 'delete' && !confirm('Delete this finished paper trade from the list? This cannot be undone.')) return;
  try { await post(`/api/flow/carry/${encodeURIComponent(id)}/${act}`); $('cy-err').textContent = ''; } catch (err) { $('cy-err').textContent = err.message; }
  loadCarry();
});
async function header() {
  try {
    const f = await get('/api/fleet/status'), g = await get('/api/governor/status'), halted = g.kill_switch_engaged || g.emergency_halted;
    $('fleet-pill').textContent = f.running ? `AUTOTRADER ${f.mode}` : 'AUTOTRADER OFF'; $('fleet-pill').className = `fleet-pill ${f.running ? 'run' : ''}`;
    $('gov').className = `gov ${halted ? 'halt' : 'ok'}`; $('gov').textContent = halted ? 'HALTED · AI stopped' : `GOVERNOR OK · ${g.mode}`;
    $('kill').textContent = halted ? '■ KILLED' : '■ KILL SWITCH';
  } catch {}
}
const paintCcy = () => document.querySelectorAll('#ccy-seg button').forEach(b => { b.classList.toggle('on', b.dataset.ccy === (S.fx ? S.ccy : 'USD')); if (b.dataset.ccy === 'INR') b.disabled = !S.fx; });
document.querySelectorAll('#ccy-seg button').forEach(b => b.addEventListener('click', () => { S.ccy = b.dataset.ccy; keep('desk.ccy', S.ccy); paintCcy(); Object.entries(S.last).forEach(([n, d]) => draw[n](d)); }));

(async () => {
  try { const r = await get('/api/fx/rate'); S.fx = (r.status === 'available' || r.status === 'stale') && r.rate > 0 ? r : null; } catch {}
  $('sym').value = S.sym.replace(/USDT$/, ''); paintIv(); paintCcy(); header(); loadUser(); loadCarry(); loadCoin();
  panel('funding', '/api/flow/funding', ['fd-body'], true); panel('review', '/api/flow/review', ['ai-body', 'pm-body'], true);
  setInterval(header, 15000); setInterval(loadCarry, 30000);
})();
})();
