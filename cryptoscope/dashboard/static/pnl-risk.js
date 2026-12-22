/* ZILLERS P&L: portfolio risk of the open book (Bloomberg PORT idea) and markouts of the fleet's entries (Jane Street
   adverse-selection idea). Display only: nothing here changes an order or a gate. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
if (!$('port') || !$('markouts')) return;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const usd = v => v == null ? '—' : '$' + (+v).toLocaleString(undefined, {maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 2});
const pct = (v, d = 1) => v == null ? '—' : (v * 100).toFixed(d) + '%';
const bp = v => v == null ? '—' : `${v > 0 ? '+' : ''}${(+v).toFixed(1)} bp`;
const cls = v => v == null ? '' : v >= 0 ? 'up' : 'dn';
const cell = (l, v, c = '') => `<div><span>${esc(l)}</span><b class="${c}">${v}</b></div>`;

async function job(url, onProgress, tries = 120) {
  for (let i = 0; i < tries; i++) {
    const r = await fetch(url);
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.status);
    if (d.job !== 'RUNNING') return d;
    onProgress && onProgress(d.progress || 'working');
    await new Promise(res => setTimeout(res, 2000));
    url = url.replace(/[?&]refresh=1/, '');
  }
  throw new Error('timed out');
}

function loadPort(refresh) {
  $('port-run').disabled = true;
  job('/api/pnl/port-risk' + (refresh ? '?refresh=1' : ''), p => { $('port-kpis').innerHTML = `<span class="muted">${esc(p)}</span>`; }).then(d => {
    if (d.status === 'NO_POSITIONS') { $('port-kpis').innerHTML = '<span class="muted">No open positions: nothing at risk.</span>'; $('port-tbl').innerHTML = ''; return; }
    if (d.status === 'TOO_SHORT') { $('port-kpis').innerHTML = `<span class="muted">Not enough shared history yet (${d.bars} bars).</span>`; return; }
    if (d.status !== 'OK') throw new Error(d.error || d.status);
    const mc = d.most_correlated;
    $('port-kpis').innerHTML = [
      cell('Positions', d.positions), cell('Invested', `${usd(d.invested)} (${pct(d.invested_share)} of NAV)`),
      cell('Volatility', `${pct(d.vol_daily, 2)} a day · ${pct(d.vol_annual)} a year`),
      cell('VaR 95% 1 day', d.var95_1d_usd == null ? 'needs 20 days' : usd(d.var95_1d_usd), 'dn'),
      cell('CVaR 95% 1 day', d.cvar95_1d_usd == null ? 'needs 20 days' : usd(d.cvar95_1d_usd), 'dn'),
      cell('If every stop hits', `${usd(d.all_stops_loss_usd)} (${pct(d.all_stops_loss_share, 2)})`, 'dn'),
      cell('Diversification', d.diversification_ratio == null ? '—' : `${d.diversification_ratio}× ${d.diversification_ratio < 1.2 ? '(little)' : ''}`),
      cell('Avg correlation', d.avg_correlation ?? '—', d.avg_correlation > 0.7 ? 'warn' : ''),
      cell('Most correlated', mc ? `${esc(mc.a.replace(/USDT$/, ''))} / ${esc(mc.b.replace(/USDT$/, ''))} ${mc.corr}` : '—')].join('');
    $('port-tbl').innerHTML = '<thead><tr><th>Coin</th><th class="num">Value</th><th class="num">Money share</th><th class="num">Risk share</th><th class="num">Vol / year</th><th></th></tr></thead><tbody>' +
      d.rows.map(r => {
        const heavy = r.risk_share > 1.5 * r.weight / (d.invested_share || 1);
        return `<tr><td>${esc(r.symbol)}</td><td class="num">${usd(r.usd)}</td><td class="num">${pct(r.weight / (d.invested_share || 1))}</td>` +
          `<td class="num ${heavy ? 'warn' : ''}">${pct(r.risk_share)}</td><td class="num">${pct(r.vol_annual, 0)}</td>` +
          `<td><span class="bar" style="display:inline-block;height:6px;width:${Math.max(1, Math.min(100, r.risk_share * 100)).toFixed(0)}px;background:${heavy ? '#e8c547' : '#58a6ff'}"></span></td></tr>`;
      }).join('') + '</tbody>';
    $('port-method').textContent = d.method || '';
  }).catch(e => { $('port-kpis').innerHTML = `<span class="dn">unavailable: ${esc(e.message)}</span>`; })
    .finally(() => { $('port-run').disabled = false; });
}

function loadMarkouts(refresh) {
  $('mo-run').disabled = true;
  $('mo-verdict').innerHTML = '<span class="muted">measuring…</span>';
  job('/api/pnl/markouts' + (refresh ? '?refresh=1' : ''), p => { $('mo-verdict').innerHTML = `<span class="muted">${esc(p)}</span>`; }).then(d => {
    if (d.status !== 'OK') throw new Error(d.error || d.status);
    $('mo-verdict').innerHTML = `<b>${d.entries}</b> entries with an hour of price after them · ${esc(d.verdict)}`;
    $('mo-sum').innerHTML = '<thead><tr><th>After</th><th class="num">Entries</th><th class="num">Mean</th><th class="num">Median</th><th class="num">t-stat</th><th class="num">Went our way</th></tr></thead><tbody>' +
      d.horizons_min.map(h => {
        const s = d.summary[h] || d.summary[String(h)] || {};
        return `<tr><td>${h} min</td><td class="num">${s.n ?? 0}</td><td class="num ${cls(s.mean_bp)}">${bp(s.mean_bp)}</td>` +
          `<td class="num ${cls(s.median_bp)}">${bp(s.median_bp)}</td><td class="num">${s.t ?? '—'}</td><td class="num">${s.share_positive == null ? '—' : pct(s.share_positive, 0)}</td></tr>`;
      }).join('') + '</tbody>';
    $('mo-coins').innerHTML = d.coins.length ? '<thead><tr><th>Coin</th><th class="num">Entries</th><th class="num">Mean 5m</th><th class="num">t-stat</th><th class="num">Went our way</th></tr></thead><tbody>' +
      d.coins.map(c => `<tr><td>${esc(c.symbol)}</td><td class="num">${c.n}</td><td class="num ${cls(c.mean_bp)}">${bp(c.mean_bp)}</td>` +
        `<td class="num">${c.t ?? '—'}</td><td class="num">${c.share_positive == null ? '—' : pct(c.share_positive, 0)}</td></tr>`).join('') + '</tbody>'
      : '<tr><td class="empty">No entries old enough yet.</td></tr>';
    $('mo-method').textContent = d.method || '';
  }).catch(e => { $('mo-verdict').innerHTML = `<span class="dn">unavailable: ${esc(e.message)}</span>`; })
    .finally(() => { $('mo-run').disabled = false; });
}

$('port-run').addEventListener('click', () => loadPort(true));
$('mo-run').addEventListener('click', () => loadMarkouts(true));
loadPort(false);
})();
