/* ZILLERS Lab: candlestick patterns with an edge test (TA-Lib idea), finBERT news sentiment (ProsusAI/finBERT)
   and the nightly forecast-model scoreboard (Chronos-Bolt / TimesFM / Kronos).
   Research and context only: nothing here places, sizes or approves a trade. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sym = () => ($('symbol').value || 'BTCUSDT').trim().toUpperCase();
const cls = v => v == null ? '' : v > 0 ? 'up' : v < 0 ? 'dn' : '';
const bp = v => v == null ? '—' : `${v >= 0 ? '+' : ''}${(+v).toFixed(1)}`;
const pc = v => v == null ? '—' : Math.round(v * 100) + '%';
const ago = t => { if (!t) return '—'; const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 60 ? `${m} min ago` : m < 1440 ? `${(m / 60).toFixed(1)} h ago` : `${(m / 1440).toFixed(1)} d ago`; };
const table = (id, head, rows, empty) => { $(id).innerHTML = rows.length
  ? `<tr>${head.map(h => `<th class="${h[1] || ''}">${h[0]}</th>`).join('')}</tr>` + rows.join('')
  : `<tr><td class="empty">${empty}</td></tr>`; };

// ------------------------------------------------------------------ candlestick patterns
async function patterns() {
  const btn = $('cp-run'); btn.disabled = true;
  $('cp-sum').textContent = `Testing 17 patterns on ${sym()} ${$('cp-iv').value}…`;
  try {
    const q = new URLSearchParams({symbol: sym(), interval: $('cp-iv').value, horizon: $('cp-hz').value});
    const d = await fetch('/api/desk/candle-patterns?' + q).then(r => r.json());
    if (d.status !== 'OK') throw new Error(d.error || d.status);
    const last = d.last_bar.length ? d.last_bar.join(', ') : 'no pattern';
    $('cp-sum').innerHTML = `<b>${esc(d.symbol)} ${esc(d.interval)}</b> · ${d.bars} closed bars · hold ${d.horizon} bars · ` +
      `last closed bar: <b>${esc(last)}</b> · ` + (d.edges.length
        ? `<span class="up">${d.edges.length} pattern(s) pass the bar (research leads)</span>`
        : 'no pattern beats taking the same trade on every bar after fees');
    const dir = v => v > 0 ? '<span class="up">bull</span>' : v < 0 ? '<span class="dn">bear</span>' : '<span class="muted">—</span>';
    table('cp-tbl', [['PATTERN'], ['DIR'], ['SEEN', 'num'], ['HIT', 'num'], ['AVG BP', 'num'], ['EXCESS BP', 'num'], ['P', 'num'], ['VERDICT']],
      d.rows.map(r => r.direction === 0
        ? `<tr><td>${esc(r.label)}</td><td>${dir(0)}</td><td class="num">${r.n}</td><td class="num muted" colspan="4">` +
          `avg move ${r.mean_abs_move == null ? '—' : (r.mean_abs_move * 1e4).toFixed(0)} bp vs ${(r.base_abs_move * 1e4).toFixed(0)} bp on every bar</td>` +
          `<td class="muted">${esc(r.verdict)}</td></tr>`
        : `<tr><td>${esc(r.label)}</td><td>${dir(r.direction)}</td><td class="num">${r.n}</td><td class="num">${pc(r.hit_rate)}</td>` +
          `<td class="num ${cls(r.mean_bps)}">${bp(r.mean_bps)}</td><td class="num ${cls(r.excess_bps)}">${bp(r.excess_bps)}</td>` +
          `<td class="num">${r.p_value == null ? '—' : r.p_value < 0.001 ? '<0.001' : r.p_value.toFixed(3)}</td>` +
          `<td class="${String(r.verdict).startsWith('EDGE') ? 'up' : 'muted'}">${esc(r.verdict)}</td></tr>`), 'No bars.');
  } catch (e) {
    $('cp-sum').textContent = 'Pattern test failed: ' + e.message;
  } finally { btn.disabled = false; }
}
$('cp-run').addEventListener('click', patterns);

// ------------------------------------------------------------------ finBERT news sentiment
let nsTimer = null;
async function news(refresh = false) {
  try {
    const q = new URLSearchParams({symbol: sym()}); if (refresh) q.set('refresh', '1');
    const r = await fetch('/api/news/sentiment?' + q);
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.status);
    const m = d.market, c = d.coin || {}, s = d.scorer || {};
    const tone = v => v == null ? '—' : `<b class="${cls(v)}">${v >= 0 ? '+' : ''}${v.toFixed(2)}</b>`;
    $('ns-when').textContent = s.running ? 'scoring…' : m.updated_at ? 'scored ' + ago(m.updated_at) : '';
    $('ns-sum').innerHTML = !s.available ? 'finBERT runs in the chronos engine: <code>python scripts/setup_engines.py chronos</code>' :
      !m.headlines ? (s.running ? 'Scoring headlines… (about 2 minutes the first time: the model is downloaded once)' :
        'No scored headlines yet. Press SCORE NEW HEADLINES.') :
      `Market (${m.headlines} headlines, 24 h): ${tone(m.mean_score)} ${esc(m.tone)} · ${m.positive} positive · ${m.negative} negative · ${m.neutral} neutral` +
      ` &nbsp;|&nbsp; <b>${esc(c.symbol || sym())}</b>: ` + (c.headlines ? `${tone(c.mean_score)} ${esc(c.tone)} over ${c.headlines} headline(s)` : 'no headline names it') +
      (s.last_error ? ` · <span class="dn">last run failed: ${esc(s.last_error)}</span>` : '');
    const mine = new Set((c.examples || []).map(x => x.title));
    table('ns-tbl', [['TIME'], ['SOURCE'], ['HEADLINE'], ['FINBERT'], ['SCORE', 'num']],
      (m.rows || []).map(x => `<tr${mine.has(x.title.slice(0, 140)) ? ' style="background:rgba(255,255,255,.04)"' : ''}>` +
        `<td class="muted">${ago(x.time)}</td><td class="muted">${esc((x.source || '').replace(/^www\./, ''))}</td>` +
        `<td>${esc(x.title)}</td><td class="${x.label === 'positive' ? 'up' : x.label === 'negative' ? 'dn' : 'muted'}">${esc(x.label || '—')}</td>` +
        `<td class="num ${cls(x.score)}">${x.score == null ? '—' : (x.score >= 0 ? '+' : '') + x.score.toFixed(2)}</td></tr>`),
      'No headlines in the last 24 hours.');
    clearTimeout(nsTimer);
    if (s.running || refresh) nsTimer = setTimeout(() => news(false), 5000);
  } catch (e) {
    $('ns-sum').textContent = 'News sentiment unavailable: ' + e.message;
  }
}
$('ns-run').addEventListener('click', () => news(true));
$('symbol').addEventListener('change', () => news(false));
news(false);
setInterval(() => news(false), 300000);

// ------------------------------------------------------------------ forecast scoreboard (Chronos / TimesFM / Kronos)
let fbTimer = null;
const sgn = (v, d = 2) => v == null ? '—' : `${v >= 0 ? '+' : ''}${(+v).toFixed(d)}`;
async function board(run = false) {
  try {
    const r = await fetch('/api/lab/forecast-board' + (run ? '?run=1' : ''));
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.status);
    const st = d.state || {}, L = d.latest;
    $('fb-run').disabled = !!st.running || !d.available;
    $('fb-when').textContent = st.running ? 'running · ' + (st.progress || '') : L ? 'last run ' + ago(L.at) + ' · ' + d.schedule : d.schedule;
    $('fb-method').textContent = d.method || '';
    if (!d.available) { $('fb-sum').innerHTML = 'Needs the forecast engines: <code>python scripts/setup_engines.py chronos</code> and <code>kronos</code>'; }
    else if (!L) { $('fb-sum').textContent = st.running ? 'First run in progress (about 40 minutes on CPU)…' : `No run yet. It runs ${d.schedule}, or press RUN NOW.`; }
    else {
      const best = d.board.find(b => b.hit_rate != null);
      const pass = d.board.filter(b => String(b.verdict).startsWith('beats'));
      $('fb-sum').innerHTML = `${L.coins.length} coins · ${esc(L.interval)} bars · ${L.horizon} bars ahead · ${L.max_origins} windows per coin, identical for every model · ` +
        (pass.length ? `<span class="up">${pass.map(b => esc(b.label)).join(', ')} beat the best constant call (research lead)</span>`
          : `<b>no model beats the best constant call</b>${best ? ` (best: ${esc(best.label)} ${pc(best.hit_rate)} vs ${pc(best.constant_hit)})` : ''}`) +
        (st.last_error ? ` · <span class="dn">last run failed: ${esc(st.last_error)}</span>` : '');
    }
    table('fb-tbl', [['MODEL'], ['COINS', 'num'], ['N EFF', 'num'], ['HIT', 'num'], ['CONSTANT', 'num'], ['P', 'num'], ['RANK IC', 'num'],
      ['MAE SKILL', 'num'], ['80% BAND', 'num'], ['RULE', 'num'], ['MIN', 'num'], ['VERDICT']],
      (d.board || []).map(b => b.hit_rate == null
        ? `<tr><td>${esc(b.label)}</td><td class="num">0</td><td class="muted" colspan="10">${b.failed ? b.failed + ' coin(s) failed' : 'not installed or no result'}</td></tr>`
        : `<tr><td><b>${esc(b.label)}</b></td><td class="num">${b.coins}${b.failed ? `<span class="dn">+${b.failed}✗</span>` : ''}</td><td class="num">${b.n_effective}</td>` +
          `<td class="num ${b.hit_rate > b.constant_hit ? 'up' : 'dn'}">${pc(b.hit_rate)}</td><td class="num muted">${pc(b.constant_hit)}</td>` +
          `<td class="num">${b.p_value == null ? '—' : b.p_value < 0.001 ? '<0.001' : b.p_value.toFixed(3)}</td>` +
          `<td class="num ${cls(b.rank_ic)}">${sgn(b.rank_ic)}</td><td class="num ${cls(b.mae_skill)}">${b.mae_skill == null ? '—' : sgn(b.mae_skill * 100, 0) + '%'}</td>` +
          `<td class="num">${pc(b.coverage_80)}</td><td class="num ${cls(b.rule_return)}">${b.rule_return == null ? '—' : sgn(b.rule_return * 100, 1) + '%'}</td>` +
          `<td class="num muted">${b.minutes}</td><td class="${String(b.verdict).startsWith('beats') ? 'up' : 'muted'}">${esc(b.verdict)}</td></tr>`),
      'No run yet.');
    const rows = (L && L.results || []).slice().sort((a, b) => a.symbol.localeCompare(b.symbol) || a.model.localeCompare(b.model));
    const lab = m => (d.board.find(b => b.model === m) || {}).label || m;
    table('fb-coins', [['COIN'], ['MODEL'], ['HIT', 'num'], ['UP SHARE', 'num'], ['RANK IC', 'num'], ['MAE SKILL', 'num'], ['80% BAND', 'num'], ['SECONDS', 'num']],
      rows.map(x => x.status !== 'OK'
        ? `<tr><td>${esc(x.symbol)}</td><td>${esc(lab(x.model))}</td><td class="dn" colspan="6">${esc(x.error || 'failed')}</td></tr>`
        : `<tr><td>${esc(x.symbol)}</td><td>${esc(lab(x.model))}</td><td class="num">${pc(x.hit_rate)}</td><td class="num muted">${pc(x.up_share)}</td>` +
          `<td class="num ${cls(x.rank_ic)}">${sgn(x.rank_ic)}</td><td class="num ${cls(x.mae_skill)}">${x.mae_skill == null ? '—' : sgn(x.mae_skill * 100, 0) + '%'}</td>` +
          `<td class="num">${pc(x.coverage_80)}</td><td class="num muted">${x.took_s ?? '—'}</td></tr>`), 'Per-coin results appear after the first run.');
    const nights = {};
    (d.history || []).forEach(h => { (nights[h.label] = nights[h.label] || []).push(`${pc(h.hit_rate)}<span class="muted">/${pc(h.constant_hit)}</span>`); });
    $('fb-hist').innerHTML = Object.keys(nights).length
      ? 'Night by night (hit / constant call): ' + Object.entries(nights).map(([k, v]) => `<b>${esc(k)}</b> ${v.slice(-10).join(' · ')}`).join(' &nbsp;|&nbsp; ')
      : '';
    clearTimeout(fbTimer);
    if (st.running || run) fbTimer = setTimeout(() => board(false), 10000);
  } catch (e) {
    $('fb-sum').textContent = 'Forecast scoreboard unavailable: ' + e.message;
  }
}
$('fb-run').addEventListener('click', () => board(true));
board(false);
})();
