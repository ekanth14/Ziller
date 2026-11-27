/* ZILLERS Markets: CME crypto futures positioning (CFTC) and the US macro calendar. Analytics only. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
if (!$('cot') || !$('macro')) return;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const num = v => v == null ? '—' : Math.round(v).toLocaleString('en-US');
const signed = v => v == null ? '—' : `${v > 0 ? '+' : ''}${Math.round(v).toLocaleString('en-US')}`;
const cls = v => v == null ? '' : v >= 0 ? 'up' : 'dn';

function spark(hist) {
  if (!hist || hist.length < 2) return '';
  const lo = Math.min(...hist, 0), hi = Math.max(...hist, 0), w = 90, h = 18, k = (hi - lo) || 1;
  const pts = hist.map((v, i) => `${(i / (hist.length - 1) * w).toFixed(1)},${(h - (v - lo) / k * h).toFixed(1)}`).join(' ');
  const zero = (h - (0 - lo) / k * h).toFixed(1);
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" style="vertical-align:middle"><line x1="0" x2="${w}" y1="${zero}" y2="${zero}" stroke="rgba(220,225,235,.2)"/>` +
    `<polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>`;
}

function renderCot(d) {
  const cs = d.contracts || {};
  $('cot-meta').textContent = `CFTC Traders in Financial Futures · ${d.status === 'STALE' ? 'last good report (refresh failed)' : 'weekly'}`;
  $('cot').innerHTML = Object.entries(cs).map(([asset, c]) => {
    if (c.status !== 'OK') return `<div class="cot-h"><b>${esc(c.name)}</b><span class="dn">${esc(c.error || c.status)}</span></div>`;
    return `<div class="cot-h"><b>${esc(c.name)}</b><span class="muted">as of ${esc(c.report_date)} · open interest ${num(c.open_interest)} contracts ` +
      `(${num(c.open_interest_coins)} ${esc(asset)}) · ${signed(c.oi_chg_1w)} w/w</span></div>` +
      '<table class="tbl"><tr><th>GROUP</th><th class="num">LONG</th><th class="num">SHORT</th><th class="num">NET</th><th class="num">% OI</th>' +
      '<th class="num">1W CHG</th><th>52W RANGE</th><th>52W NET</th></tr>' +
      c.groups.map(g => `<tr><td>${esc(g.label)}</td><td class="num">${num(g.long)}</td><td class="num">${num(g.short)}</td>` +
        `<td class="num ${cls(g.net)}" title="${signed(g.net_coins)} ${esc(asset)}">${signed(g.net)}</td>` +
        `<td class="num">${g.net_pct_oi == null ? '—' : (g.net_pct_oi * 100).toFixed(1) + '%'}</td><td class="num ${cls(g.chg_1w)}">${signed(g.chg_1w)}</td>` +
        `<td>${g.pct_52w == null ? '—' : `<span class="bar52"><i style="left:calc(${(g.pct_52w * 100).toFixed(0)}% - 1px)"></i></span>${Math.round(g.pct_52w * 100)}%`}</td>` +
        `<td class="${cls(g.net)}">${spark(g.history)}</td></tr>`).join('') + '</table>';
  }).join('');
}

function until(t, now) {
  let s = Math.round(t - now), past = s < 0;
  s = Math.abs(s);
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  const txt = d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
  return past ? `${txt} ago` : `in ${txt}`;
}

function renderMacro(d) {
  const b = d.blackout || {}, now = Date.now() / 1000;
  $('macro-meta').textContent = `CPI · jobs report · FOMC · ${d.status === 'OK' ? 'FRED + Federal Reserve' : 'unavailable'}`;
  $('macro').innerHTML = (d.upcoming || []).length ? '<table class="tbl ev"><tr><th>EVENT</th><th>WHEN (YOUR TIME)</th><th class="num">COUNTDOWN</th></tr>' +
    d.upcoming.map(e => {
      const inWin = now >= e.time - b.before_min * 60 && now <= e.time + b.after_min * 60, soon = e.time - now < 86400 && e.time > now;
      return `<tr class="${inWin ? 'now' : soon ? 'soon' : ''}"><td><span class="kind">${esc(e.kind)}</span> ${esc(e.label)}</td>` +
        `<td>${new Date(e.time * 1000).toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'})}</td>` +
        `<td class="num">${until(e.time, now)}</td></tr>`;
    }).join('') + '</table>' : `<p class="dn">${esc(d.error || 'calendar unavailable')}</p>`;
  $('macro-note').innerHTML = `Entry blackout: <b class="${b.enabled ? 'up' : ''}">${b.enabled ? 'ON' : 'OFF'}</b> — ` +
    (b.enabled ? `no new entries from ${b.before_min} min before to ${b.after_min} min after each event${b.blocking_now ? ' <b class="dn">(blocking now)</b>' : ''}.`
      : `set ZILLERS_MACRO_BLACKOUT=1 and restart to pause new entries ${b.before_min} min before to ${b.after_min} min after each event.`) +
    ` It only blocks entries; open positions keep their stops and targets.${d.error ? ' Last refresh failed: ' + esc(d.error) : ''}`;
}

async function load() {
  fetch('/api/positioning/cftc').then(r => r.json()).then(renderCot).catch(e => { $('cot').textContent = `unavailable: ${e.message}`; });
  fetch('/api/macro/calendar').then(r => r.json()).then(renderMacro).catch(e => { $('macro').textContent = `unavailable: ${e.message}`; });
}
load();
setInterval(load, 5 * 60 * 1000);
})();
