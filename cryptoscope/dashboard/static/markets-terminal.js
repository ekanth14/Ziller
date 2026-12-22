/* ZILLERS Markets terminal panels (Bloomberg YCRV / FXIP / RRG, Jane Street lead-lag). Analytics only:
   nothing on this page places, sizes or vetoes a trade. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
if (!$('rates') || !$('rrg') || !$('leadlag')) return;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const cls = v => v == null ? '' : v >= 0 ? 'up' : 'dn';
const bp = v => v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(0)} bp`;
const pct = (v, d = 2) => v == null ? '—' : `${v > 0 ? '+' : ''}${(v * 100).toFixed(d)}%`;

// Background jobs answer {job: RUNNING, progress} until the result is ready; poll until DONE.
async function job(url, onProgress, tries = 90) {
  for (let i = 0; i < tries; i++) {
    const r = await fetch(url);
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.status);
    if (d.job !== 'RUNNING') return d;
    onProgress && onProgress(d.progress || 'working');
    await new Promise(res => setTimeout(res, 2000));
  }
  throw new Error('timed out');
}

function canvas(id) {
  const c = $(id), dpr = window.devicePixelRatio || 1;
  const w = c.clientWidth || 400, h = c.clientHeight || 200;
  c.width = w * dpr; c.height = h * dpr;
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  g.font = '11px ui-monospace,monospace';
  return {g, w, h};
}

// ---------- YCRV: yield curve, today vs a month ago ----------
function drawCurve(c) {
  const {g, w, h} = canvas('yc-canvas');
  const ten = c.tenors || [];
  const now = ten.map(t => c.yields[t]), ago = ten.map(t => (c.month_ago || {})[t]);
  const all = [...now, ...ago].filter(v => v != null);
  if (!all.length) return;
  const lo = Math.floor(Math.min(...all) * 4) / 4 - 0.1, hi = Math.ceil(Math.max(...all) * 4) / 4 + 0.1;
  const L = 38, R = 10, T = 10, B = 22;
  const x = i => L + i / Math.max(1, ten.length - 1) * (w - L - R);
  const y = v => T + (1 - (v - lo) / (hi - lo)) * (h - T - B);
  g.strokeStyle = 'rgba(220,225,235,.08)'; g.fillStyle = '#8b949e';
  for (let k = 0; k <= 4; k++) {
    const v = lo + (hi - lo) * k / 4;
    g.beginPath(); g.moveTo(L, y(v)); g.lineTo(w - R, y(v)); g.stroke();
    g.fillText(v.toFixed(2), 2, y(v) + 4);
  }
  ten.forEach((t, i) => { if (i % Math.ceil(ten.length / 8) === 0 || i === ten.length - 1) g.fillText(t.replace(' Mo', 'm').replace(' Yr', 'y'), x(i) - 8, h - 6); });
  const line = (vals, color, dash) => {
    g.strokeStyle = color; g.lineWidth = 1.6; g.setLineDash(dash); g.beginPath();
    let started = false;
    vals.forEach((v, i) => { if (v == null) return; started ? g.lineTo(x(i), y(v)) : g.moveTo(x(i), y(v)); started = true; });
    g.stroke(); g.setLineDash([]);
  };
  line(ago, 'rgba(139,148,158,.8)', [4, 3]);
  line(now, '#e8c547', []);
  g.fillStyle = '#e8c547'; g.fillText(`${c.date}`, w - R - 150, T + 10);
  g.fillStyle = '#8b949e'; g.fillText(`- - ${c.month_ago_date}`, w - R - 150, T + 24);
}

function renderRates(d) {
  const c = d.curve || {}, fx = d.fx || {};
  if (c.error) { $('yc-kpis').innerHTML = `<span class="dn">yield curve unavailable: ${esc(c.error)}</span>`; }
  else if (c.tenors) {
    drawCurve(c);
    const y10 = c.yields['10 Yr'], ch10 = (c.change_1d_bp || {})['10 Yr'];
    $('yc-kpis').innerHTML = `10y <b>${y10 != null ? y10.toFixed(2) + '%' : '—'}</b> <span class="${cls(ch10)}">${bp(ch10)} 1d</span> · ` +
      `2s10s <b class="${cls(c.spread_2s10s_bp)}">${bp(c.spread_2s10s_bp)}</b> (a month ago ${bp(c.spread_2s10s_month_ago_bp)}) · ` +
      `3m10y <b class="${cls(c.spread_3m10y_bp)}">${bp(c.spread_3m10y_bp)}</b> · ` +
      (c.inverted ? '<b class="dn">INVERTED</b> (short rates above long: historically a late-cycle signal)' : '<span class="up">normal slope</span>');
  }
  if (fx.error) { $('fx-tbl').innerHTML = `<tr><td class="dn">${esc(fx.error)}</td></tr>`; return; }
  const rows = fx.rates || [];
  $('fx-meta').textContent = `FXIP · ECB reference rates ${fx.date || ''} vs ${fx.month_ago_date || ''} · dollar broad 1m ${pct(fx.usd_broad_1m)}`;
  $('fx-tbl').innerHTML = '<tr><th>CCY</th><th class="num">PER USD</th><th class="num">MONTH AGO</th><th class="num">USD 1M</th></tr>' +
    rows.map(r => `<tr><td>USD/${esc(r.ccy)}</td><td class="num">${r.per_usd != null ? (+r.per_usd).toFixed(4) : '—'}</td>` +
      `<td class="num">${r.month_ago != null ? (+r.month_ago).toFixed(4) : '—'}</td><td class="num ${cls(r.usd_change_1m)}">${pct(r.usd_change_1m)}</td></tr>`).join('');
}

function loadRates() {
  job('/api/macro/rates', p => { $('yc-kpis').textContent = `loading… ${p}`; })
    .then(renderRates).catch(e => { $('yc-kpis').innerHTML = `<span class="dn">unavailable: ${esc(e.message)}</span>`; });
}

// ---------- RRG: relative rotation vs BTC ----------
const QCOL = {LEADING: '#3fb950', WEAKENING: '#e8c547', LAGGING: '#ff5c6c', IMPROVING: '#58a6ff'};
function drawRrg(d) {
  const {g, w, h} = canvas('rrg-canvas');
  const coins = (d.coins || []).filter(c => !c.error);
  const pts = coins.flatMap(c => c.tail || []);
  if (!pts.length) { g.fillStyle = '#8b949e'; g.fillText('no data', 10, 20); return; }
  const span = (vals, centre) => Math.max(1.5, ...vals.map(v => Math.abs(v - centre))) * 1.15;
  const sx = span(pts.map(p => p.ratio), 100), sy = span(pts.map(p => p.momentum), 100);
  const x = v => w / 2 + (v - 100) / sx * (w / 2 - 14);
  const y = v => h / 2 - (v - 100) / sy * (h / 2 - 14);
  const quad = [['IMPROVING', 0, 0], ['LEADING', w / 2, 0], ['LAGGING', 0, h / 2], ['WEAKENING', w / 2, h / 2]];
  quad.forEach(([q, qx, qy]) => {
    g.fillStyle = QCOL[q] + '14'; g.fillRect(qx, qy, w / 2, h / 2);
    g.fillStyle = QCOL[q]; g.fillText(q, qx + 6, qy + (qy ? h / 2 - 6 : 14));
  });
  g.strokeStyle = 'rgba(220,225,235,.25)';
  g.beginPath(); g.moveTo(w / 2, 0); g.lineTo(w / 2, h); g.moveTo(0, h / 2); g.lineTo(w, h / 2); g.stroke();
  coins.forEach(c => {
    const t = c.tail || [], col = QCOL[c.quadrant] || '#c9d1d9';
    g.strokeStyle = col + '99'; g.lineWidth = 1.2; g.beginPath();
    t.forEach((p, i) => i ? g.lineTo(x(p.ratio), y(p.momentum)) : g.moveTo(x(p.ratio), y(p.momentum)));
    g.stroke();
    t.forEach((p, i) => { g.fillStyle = col + (i === t.length - 1 ? '' : '66'); g.beginPath(); g.arc(x(p.ratio), y(p.momentum), i === t.length - 1 ? 4 : 2, 0, 7); g.fill(); });
    const last = t[t.length - 1];
    if (last) { g.fillStyle = '#e6edf3'; g.fillText(c.symbol.replace(/USDT$/, ''), x(last.ratio) + 6, y(last.momentum) - 5); }
  });
  g.fillStyle = '#8b949e'; g.fillText('RS-RATIO →', w - 80, h / 2 - 4); g.fillText('↑ RS-MOMENTUM', w / 2 + 4, 12);
}
function loadRrg() {
  const iv = $('rrg-iv').value;
  $('rrg-sum').textContent = 'loading…';
  job(`/api/markets/rrg?interval=${encodeURIComponent(iv)}`, p => { $('rrg-sum').textContent = `loading… ${p}`; }).then(d => {
    if (d.status !== 'OK') throw new Error(d.error || d.status);
    drawRrg(d);
    const q = d.quadrants || {}, bad = (d.coins || []).filter(c => c.error);
    $('rrg-meta').textContent = `RRG · ${d.coins.length} fleet coins vs ${d.benchmark} · ${d.interval} bars · tails = last ${((d.coins.find(c => c.tail) || {}).tail || []).length} bars`;
    $('rrg-sum').innerHTML = Object.keys(QCOL).map(k => `<span style="color:${QCOL[k]}">${k} ${q[k] || 0}</span>`).join(' · ') +
      ' — leading = stronger than BTC and still gaining; rotation normally runs improving → leading → weakening → lagging.' +
      (bad.length ? ` <span class="dn">skipped: ${bad.map(c => esc(c.symbol)).join(', ')}</span>` : '');
  }).catch(e => { $('rrg-sum').innerHTML = `<span class="dn">unavailable: ${esc(e.message)}</span>`; });
}

// ---------- Lead-lag ----------
function loadLeadLag() {
  const iv = $('ll-iv').value;
  $('ll-run').disabled = true;
  $('ll-sum').textContent = 'measuring…';
  job(`/api/lab/lead-lag?interval=${encodeURIComponent(iv)}`, p => { $('ll-sum').textContent = `measuring… ${p}`; }).then(d => {
    if (d.status !== 'OK') throw new Error(d.error || d.status);
    const lags = []; for (let k = -d.max_lag; k <= d.max_lag; k++) lags.push(k);
    const ok = (d.coins || []).filter(c => !c.error);
    const first = ok[0] || {};
    $('ll-sum').innerHTML = `${d.interval} bars · BTC leads on <b>${d.btc_leads}</b> coin(s), the coin leads on <b>${d.coin_leads}</b> · ` +
      `significance bar ±${first.bar_5pct ?? '—'} for one lag, ±${first.bar_bonferroni ?? '—'} after testing ${lags.length} lags (bold cells clear it)`;
    $('ll-tbl').innerHTML = `<tr><th>COIN</th><th class="num">BARS</th>${lags.map(k => `<th class="num">${k > 0 ? 'BTC+' + k : k < 0 ? 'COIN+' + (-k) : 'SAME'}</th>`).join('')}<th>VERDICT</th></tr>` +
      (d.coins || []).map(c => c.error ? `<tr><td>${esc(c.symbol)}</td><td colspan="${lags.length + 2}" class="dn">${esc(c.error)}</td></tr>` :
        `<tr><td>${esc(c.symbol.replace(/USDT$/, ''))}</td><td class="num">${c.bars}</td>` +
        lags.map(k => {
          const v = c.corr[k];
          const sig = v != null && k !== 0 && c.bar_bonferroni && Math.abs(v) > c.bar_bonferroni;
          return `<td class="num ${k === 0 ? 'muted' : cls(v)}">${v == null ? '—' : sig ? `<b>${v.toFixed(3)}</b>` : v.toFixed(3)}</td>`;
        }).join('') +
        `<td>${c.btc_leads ? `<b class="up">BTC leads by ${c.best_lag}</b>` : c.coin_leads ? `<b class="up">coin leads by ${-c.best_lag}</b>` : c.symmetric ? `<span class="muted" title="c(${c.best_lag}) and c(${-c.best_lag}) match: a shared reversal, not a lead">shared reversal, no lead</span>` : '<span class="muted">priced together</span>'}</td></tr>`).join('');
    $('ll-method').textContent = d.method || '';
  }).catch(e => { $('ll-sum').innerHTML = `<span class="dn">unavailable: ${esc(e.message)}</span>`; })
    .finally(() => { $('ll-run').disabled = false; });
}

$('rrg-iv').addEventListener('change', loadRrg);
$('ll-run').addEventListener('click', loadLeadLag);
let resizeT;
window.addEventListener('resize', () => { clearTimeout(resizeT); resizeT = setTimeout(() => { loadRates(); loadRrg(); }, 400); });
loadRates();
loadRrg();
})();
