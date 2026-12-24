/* ZILLERS System page: device hardware, network latency, market-data delay, AI systems, autotrader fleet. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const dur = s => s == null ? '—' : s >= 86400 ? `${Math.floor(s / 86400)}d ${Math.floor(s % 86400 / 3600)}h` : s >= 3600 ? `${Math.floor(s / 3600)}h ${Math.floor(s % 3600 / 60)}m` : `${Math.floor(s / 60)}m ${s % 60}s`;
const lvl = p => p >= 90 ? 'hot' : p >= 70 ? 'warn' : '';
const kv = rows => rows.map(([k, v]) => `<span>${esc(k)}</span><span>${v}</span>`).join('');
// inverse: a full bar is good (battery charge), so colour by how empty it is
const gauge = (label, p, right, inverse) => `<div class="gauge"><div class="lab"><span>${label}</span><span>${right ?? (p == null ? '—' : p.toFixed(1) + '%')}</span></div>` +
  `<div class="track"><div class="fill ${lvl(inverse ? 100 - (p || 0) : (p || 0))}" style="width:${Math.min(100, p || 0)}%"></div></div></div>`;
const msCls = ms => ms == null ? 'bad' : ms > 800 ? 'warn' : 'ok';
const state = {user: null};

function spark(values) {
  const v = values.filter(x => x != null);
  if (v.length < 2) return '';
  const max = Math.max(...v), min = Math.min(...v), w = 110, h = 22;
  const pts = values.map((x, i) => x == null ? null : `${(i / (values.length - 1) * w).toFixed(1)},${(h - 2 - ((x - min) / ((max - min) || 1)) * (h - 4)).toFixed(1)}`).filter(Boolean);
  return `<svg class="spark" viewBox="0 0 ${w} ${h}"><polyline fill="none" stroke="#4aa8ff" stroke-width="1.5" points="${pts.join(' ')}"/></svg>`;
}

function render(m) {
  const h = m.hardware;
  $('host').textContent = h.host;
  $('device').innerHTML = kv([['OS', esc(h.os)], ['Machine', esc(h.machine)], ['CPU', esc(h.cpu_model || '—')],
    ['Python', esc(h.python)], ['Uptime', dur(h.uptime_s)], ['Boot', new Date(h.boot_time * 1000).toLocaleString()]]);
  $('cpu-meta').textContent = `${h.cpu.cores_physical}C / ${h.cpu.cores_logical}T · ${h.cpu.freq_mhz ?? '—'} MHz`;
  $('cpu').innerHTML = gauge('Total load', h.cpu.percent);
  $('cores').innerHTML = h.cpu.per_core.map((p, i) => `<i title="core ${i}: ${p}%"><b style="height:${p}%"></b></i>`).join('');
  const b = h.battery;
  $('mem').innerHTML = gauge(`RAM ${h.memory.used_gb} / ${h.memory.total_gb} GB`, h.memory.percent) + gauge('Swap', h.memory.swap_percent) +
    h.disks.map(d => gauge(`Disk ${esc(d.mount)} ${d.used_gb} / ${d.total_gb} GB`, d.percent)).join('') +
    (b ? gauge(`Battery ${b.plugged ? '· charging' : '· on battery'}${b.secs_left ? ' · ' + dur(b.secs_left) + ' left' : ''}`, b.percent, undefined, true) : '');
  const p = h.process, n = h.network;
  $('net').innerHTML = kv([['Upload', `${n.sent_kbps ?? '—'} KB/s`], ['Download', `${n.recv_kbps ?? '—'} KB/s`],
    ['Sent / recv', `${n.sent_mb} / ${n.recv_mb} MB`], ['Errors / drops', `${n.errors} / ${n.drops}`],
    ['Server PID', p.pid], ['Server CPU', `${p.cpu_percent.toFixed(1)}%`], ['Server RAM', `${p.rss_mb} MB`],
    ['Threads', p.threads], ['Sockets', p.connections ?? '—'], ['Server up', dur(p.uptime_s)]]);
  const L = m.latency;
  const off = L.clock_offset_ms;
  $('clock').innerHTML = `clock vs Binance <span class="${off == null ? 'bad' : Math.abs(off) > 1000 ? 'warn' : 'ok'}">${off == null ? 'unknown' : (off > 0 ? '+' : '') + off + ' ms'}</span>`;
  $('ping').innerHTML = '<tr><th>TARGET</th><th class="num">RTT</th><th>STATUS</th><th>HISTORY</th></tr>' +
    L.targets.map(t => `<tr><td>${esc(t.name)}</td><td class="num ${msCls(t.ms)}">${t.ms == null ? '—' : t.ms + ' ms'}</td>` +
      `<td class="${t.ok ? 'ok' : 'bad'}">${t.ok ? 'UP' : 'DOWN ' + esc(t.error || t.status || '')}</td><td>${spark(m.latency_history[t.name] || [])}</td></tr>`).join('');
  const ex = (m.feeds && m.feeds.exchanges) || {};
  $('feeds').innerHTML = '<tr><th>FEED</th><th>STATE</th><th>TYPE</th><th class="num">LAST MSG AGE</th><th class="num">LATENCY</th><th class="num">ERRORS</th></tr>' +
    Object.entries(ex).map(([k, f]) => `<tr><td>${esc(k)}</td><td class="${f.state === 'connected' ? 'ok' : 'bad'}">${esc(f.state)}</td><td>${esc(f.feed || '—')}</td>` +
      `<td class="num ${f.heartbeat_age_s == null ? 'bad' : f.heartbeat_age_s > 5 ? 'warn' : 'ok'}">${f.heartbeat_age_s == null ? '—' : f.heartbeat_age_s.toFixed(1) + ' s'}</td>` +
      `<td class="num">${f.latency_ms == null ? '—' : f.latency_ms + ' ms'}</td><td class="num">${f.errors ?? 0}</td></tr>`).join('');
  const tk = (m.feeds && m.feeds.tickers) || {};
  $('ticks').innerHTML = '<tr><th>TICKER</th><th>STATUS</th><th class="num">DATA AGE</th><th class="num">SOURCES</th><th>PER-SOURCE LATENCY</th></tr>' +
    Object.entries(tk).map(([k, t]) => `<tr><td>${esc(k)}</td><td class="${t.status === 'verified' ? 'ok' : 'warn'}">${esc(t.status)}</td>` +
      `<td class="num">${t.age_s == null ? '—' : (+t.age_s).toFixed(2) + ' s'}</td><td class="num">${t.sources ?? '—'}</td>` +
      `<td class="muted">${t.source_latencies ? Object.entries(t.source_latencies).map(([s, v]) => `${esc(s)} ${v == null ? '—' : Math.round(v) + 'ms'}`).join(' · ') : '—'}</td></tr>`).join('');
  const a = m.ai || {};
  $('ai').innerHTML = kv([['Ollama', `<span class="${a.status === 'available' ? 'ok' : 'bad'}">${esc(a.status)}</span> ${esc(a.model || '')}`],
    ...(a.why ? [['Why Ollama is down', `<span class="warn">${esc(a.why)}</span>`]] : []),
    ['Ollama role', esc(a.role || '')], ['Tier-2 classifier (local)', `${esc(a.laya?.status)} · checkpoint ${a.laya?.checkpoint_loaded ? 'loaded' : 'missing'}`],
    ['Tier-2 evaluations', a.laya?.evaluations ?? 0], ['SMC Tier 1', '<span class="ok">in-process</span>'],
    ['Committee + formula ensemble', '<span class="ok">in-process</span>'], ['THX-02 + Laya (real models)', 'sidecar · see START ALL'], ['C++ kernels', 'Python fallback if blocked']]);
  renderRouter(m.llm_router);
  renderFleet(m.fleet);
  $('live-dot').className = 'dot'; $('live-label').textContent = 'LIVE';
}

function renderRouter(r) {
  if (!r || !$('llm-providers')) return;
  const cap = (used, lim) => lim ? `${used} / ${lim}` : `${used}`;
  $('llm-routes').innerHTML = Object.entries(r.routes || {}).map(([role, steps]) => `${esc(role)}: ${esc(steps.join(' → ') || 'none')}`).join(' · ')
    + (r.day ? ` · ${esc(r.day)} UTC` : '');
  $('llm-providers').innerHTML = '<tr><th>PROVIDER</th><th>KEY</th><th>MODEL</th><th class="num">REQ TODAY</th><th class="num">REQ / MIN</th>'
    + '<th class="num">TOKENS TODAY</th><th class="num">ERRORS</th><th class="num">LATENCY</th><th>STATE</th></tr>'
    + (r.providers || []).map(p => {
      const t = p.today || {}, l = p.limits || {}, tok = (t.tokens_in || 0) + (t.tokens_out || 0);
      const st = !p.configured ? '<span class="muted">off · no key</span>'
        : p.cooldown_s > 0 ? `<span class="warn">cooling ${p.cooldown_s}s</span>`
        : (l.rpd && t.requests >= l.rpd) || (l.tpd && tok >= l.tpd) ? '<span class="bad">daily budget used</span>'
        : p.in_order ? '<span class="ok">ready</span>' : '<span class="muted">not in order</span>';
      return `<tr title="${esc(p.note)}"><td>${esc(p.label)}</td><td>${p.configured ? '<span class="ok">set</span>' : `<span class="muted">${esc(p.key_env)}</span>`}</td>`
        + `<td class="muted">${esc(p.model)}</td><td class="num">${cap(t.requests || 0, l.rpd)}</td><td class="num">${cap(p.last_minute || 0, l.rpm)}</td>`
        + `<td class="num">${cap(tok.toLocaleString(), l.tpd ? l.tpd.toLocaleString() : 0)}</td><td class="num">${t.errors || 0}${p.last_error ? ` <span class="muted">${esc(p.last_error)}</span>` : ''}</td>`
        + `<td class="num">${p.last_latency_ms == null ? '—' : Math.round(p.last_latency_ms) + 'ms'}</td><td>${st}</td></tr>`;
    }).join('');
}

function renderFleet(f) {
  if (!f) return;
  $('fleet-pill').textContent = f.running ? `AUTOTRADER ${f.mode}` : 'AUTOTRADER OFF';
  $('fleet-pill').className = `fleet-pill ${f.running ? 'run' : ''}`;
  const sold = f.sold ? ` · <span class="${f.sold.ok ? 'ok' : 'bad'}">${esc(f.sold.message)}</span>` : '';
  $('fleet-state').innerHTML = f.selling
    ? `<span class="warn">SELLING</span> everything it holds, then it stops`
    : f.running
    ? `<span class="ok">RUNNING</span> ${esc(f.mode)} · ${esc(f.symbols.join(' '))} · pid ${f.pid} · up ${dur(f.uptime_s)}`
    : (f.exit_code != null ? `<span class="warn">STOPPED</span> exit ${f.exit_code}${sold}` : 'not running');
  $('fleet-start').disabled = f.running; $('fleet-stop').disabled = !f.running || !!f.selling;
  const box = $('fleet-log'), atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 10;
  box.textContent = (f.log_tail || []).join('\n') || 'No fleet output yet.';
  if (atEnd) box.scrollTop = box.scrollHeight;
}

async function tick() {
  try {
    const r = await fetch('/api/system/metrics');
    render(await r.json());
  } catch (e) { $('live-dot').className = 'dot off'; $('live-label').textContent = 'OFFLINE'; }
  try {
    const g = await (await fetch('/api/governor/status')).json();
    const halted = g.kill_switch_engaged || g.emergency_halted;
    $('gov').className = `gov ${halted ? 'halt' : 'ok'}`;
    $('gov').textContent = halted ? `HALTED · ${g.action || 'HALT'} · AI stopped` : `GOVERNOR OK · ${g.mode}`;
    $('kill').classList.toggle('engaged', !!halted);
    $('resume').hidden = !halted;
    $('kill').textContent = halted ? '■ KILLED' : '■ KILL SWITCH';
  } catch {}
}

async function loadUser() {
  const res = await fetch('/api/auth/me');
  state.user = res.ok ? await res.json() : null;
  $('signin').textContent = state.user ? 'SIGN OUT' : 'SIGN IN';
}
async function post(path, body) {
  const headers = {'Content-Type': 'application/json'};
  if (state.user?.csrf_token) headers['X-CSRF-Token'] = state.user.csrf_token;
  const res = await fetch(path, {method: 'POST', headers, body: JSON.stringify(body || {})});
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.error || `Request failed (${res.status})`);
  return out;
}

$('signin').addEventListener('click', async () => {
  if (state.user) { try { await post('/api/auth/logout'); } catch {} return loadUser(); }
  $('login-err').textContent = ''; $('login').showModal();
});
$('login-cancel').addEventListener('click', () => $('login').close());
$('login-form').addEventListener('submit', async e => {
  e.preventDefault();
  try { await post('/api/auth/login', {email: $('email').value, password: $('password').value}); $('password').value = ''; $('login').close(); await loadUser(); }
  catch (err) { $('login-err').textContent = err.message; }
});
$('fleet-start').addEventListener('click', async () => {
  $('fleet-err').textContent = '';
  const mode = $('fleet-mode').value, symbols = $('fleet-symbols').value.trim().toUpperCase().split(/[\s,]+/).filter(Boolean);
  if (!confirm(`Start the autotrader fleet in ${mode} mode for ${symbols.length ? symbols.join(', ') : 'the scanner top picks'}?`)) return;
  try { renderFleet(await post('/api/fleet/start', {mode, symbols})); } catch (err) { $('fleet-err').textContent = err.message; }
});
const loadGovernor = tick;
$('resume').addEventListener('click', () => {
  if (!state.user) { $('login-err').textContent = 'Sign in as admin to resume.'; $('login').showModal(); return; }
  $('resume-err').textContent = ''; $('resume-dlg').showModal();
});
$('resume-cancel').addEventListener('click', () => $('resume-dlg').close());
$('resume-form').addEventListener('submit', async e => {
  e.preventDefault();
  try {
    await post('/api/governor/resume', {password: $('resume-password').value});
    $('resume-password').value = ''; $('resume-dlg').close(); tick();
  } catch (err) { $('resume-err').textContent = err.message; }
});

// ---- master kill switch (shared by desk and system pages) --------------------------
async function masterKill() {
  if (!state.user) { $('login-err').textContent = 'Sign in to use the kill switch.'; $('login').showModal(); return; }
  const flatten = confirm('MASTER KILL SWITCH\n\nThis immediately:\n' +
    ' • latches the emergency halt (no new entries anywhere)\n • stops the autotrader fleet\n' +
    ' • stops every AI system (SMC, committee, formula ensemble, THX-02 + Laya sidecar, strategies, all Ollama models) and unloads models from memory\n\n' +
    'OK = HALT + FLATTEN open positions (market close)\nCancel = choose plain HALT instead');
  const action = flatten ? 'HALT_FLATTEN' : (confirm('Engage plain HALT (keep open positions and their exchange stops)?') ? 'HALT' : null);
  if (!action) return;
  try {
    const r = await post('/api/governor/kill_switch', {action});
    const b = r.background || {};
    alert(`Kill switch engaged (${action}).\nFleet running: ${b.fleet?.running ? 'YES — check logs' : 'no'}\n` +
      `LLM jobs dropped: ${b.llm?.queued_jobs_dropped ?? 0}; models unloaded: ${(b.llm?.models_unloaded || []).join(', ') || 'none loaded'}\n` +
      'Resuming needs an admin with password re-entry.');
  } catch (err) { alert(err.message); }
  loadGovernor(); if (typeof load === 'function') load();
}
$('kill').addEventListener('click', masterKill);

$('fleet-stop').addEventListener('click', async () => {
  $('fleet-err').textContent = '';
  if (!confirm('Stop the fleet?\n\nIt first sells everything it holds for USDT at the current price, also at a loss. That can take a minute.\n\n' +
    'A PAPER fleet cannot sell TESTNET trades: those keep their stop-loss at the exchange. The autopilot is turned off too.')) return;
  try { renderFleet(await post('/api/fleet/stop')); } catch (err) { $('fleet-err').textContent = err.message; }
});

async function loadTelegram() {
  try {
    const t = await (await fetch('/api/telegram/status')).json();
    $('tg-state').innerHTML = t.configured ? '<span class="ok">CONFIGURED</span>'
      : `<span class="bad">NOT CONFIGURED</span> ${t.token_set ? '' : '· bot token missing '}${t.owner_chat_set ? '' : '· owner chat id missing'}`;
    $('tg-test').disabled = !t.configured;
  } catch { $('tg-state').textContent = 'unknown'; }
}
$('tg-test').addEventListener('click', async () => {
  if (!state.user) { $('login-err').textContent = 'Sign in as admin to send a test message.'; $('login').showModal(); return; }
  $('tg-result').textContent = 'sending…';
  try { const r = await post('/api/telegram/test'); $('tg-result').innerHTML = `<span class="ok">Delivered</span> (message ${r.message_id}) — check your Telegram.`; }
  catch (err) { $('tg-result').innerHTML = `<span class="bad">${esc(err.message)}</span>`; }
});
async function loadProtections() {
  try {
    const p = await (await fetch('/api/protections')).json();
    $('prot-state').innerHTML = p.locks.length ? `<span class="warn">${p.locks.length} active lock${p.locks.length > 1 ? 's' : ''}</span>` : '<span class="ok">no active locks</span>';
    $('prot').innerHTML = p.locks.length ? '<tr><th>PAIR</th><th>GUARD</th><th>REASON</th><th class="num">REMAINING</th></tr>' + p.locks.map(l =>
      `<tr><td>${l.pair === '*' ? '<b>ALL PAIRS</b>' : esc(l.pair)}</td><td>${esc(l.guard)}</td><td>${esc(l.reason)}</td><td class="num">${Math.ceil(l.remaining_s / 60)} min</td></tr>`).join('') : '';
    const c = p.config || {};
    $('prot-cfg').textContent = `Cooldown ${c.cooldown_minutes} min after any exit · ${c.stoploss_limit} stop-losses in ${c.stoploss_lookback_minutes / 60} h → pause ${c.stoploss_lock_minutes} min · ` +
      `last ${c.lowprofit_trades} trades ≤ ${(c.lowprofit_required * 100).toFixed(1)}% → lock pair ${c.lowprofit_lock_hours} h · closed-trade drawdown ≥ ${(c.max_drawdown * 100).toFixed(0)}% in ${c.drawdown_lookback_hours} h → pause all ${c.drawdown_lock_hours} h.`;
  } catch {}
}
loadProtections(); setInterval(loadProtections, 15000);

async function loadSpeed() {
  try {
    const s = await (await fetch('/api/system/speed')).json();
    const secs = v => v == null ? '—' : v < 1 ? v.toFixed(2) + ' s' : v.toFixed(1) + ' s';
    const p = s.prices, x = s.exits, off = '<span class="muted">fleet off</span>';
    const row = (step, typical, slow, basis, cls) => `<tr><td>${step}</td><td class="num ${cls || ''}">${typical}</td><td class="num">${slow}</td><td class="muted">${basis}</td></tr>`;
    $('speed-rows').innerHTML = '<tr><th>STEP</th><th class="num">TYPICAL</th><th class="num">9 OF 10 WITHIN</th><th>MEASURED</th></tr>' +
      row('Oldest price of any coin', p ? secs(p.oldest_s) : off, '', p ? `now, ${p.coins} coins${p.without ? `, ${p.without} without a current price` : ''}` : '',
        p && (p.oldest_s == null || p.oldest_s > 30 || p.without) ? 'warn' : '') +
      row('Open trades checked against stop, target and time limit', x ? `every ${x.every_s} s` : off, '',
        x ? (x.open ? `${x.open} open, last check ${x.last_s == null ? 'not yet' : secs(x.last_s) + ' ago'}` : 'no open trades') : '',
        x && x.open && (x.last_s == null || x.last_s > 15) ? 'warn' : '') +
      row('Trade idea to AI answer', secs(s.ai.typical_s), secs(s.ai.slow_s), `${s.ai.n} ideas, last ${s.hours} h`) +
      row('AI answer to order', secs(s.order.typical_s), secs(s.order.slow_s), `${s.order.n} buys, last ${s.hours} h`);
    $('speed-state').textContent = s.price_moved_skips ? `${s.price_moved_skips} buys skipped, price moved away` : '';
    $('speed-note').textContent = 'Right before a buy the price is checked once more. The buy is skipped if the price has moved more than 30% of the stop distance since the idea. On PAPER an order may wait up to 60 s for a better price.';
  } catch {}
}
loadSpeed(); setInterval(loadSpeed, 5000);
loadTelegram();

// ---- START ALL: self-test every model, then launch the bots ---------------------------
const SA_ICON = {ok: '✓', warn: '!', fail: '✕', skipped: '–', pending: '·', running: '◌'};
let saTimer = null, saRunning = false;
function renderStartup(s) {
  const steps = s.steps || [];
  const groups = [...new Set(steps.map(x => x.group))];
  $('sa-checks').innerHTML = groups.map(g => `<div><h4>${esc(g.toUpperCase())}</h4>` + steps.filter(x => x.group === g).map(x =>
    `<div class="ck ${x.status}"><span class="i">${SA_ICON[x.status] || '?'}</span><span>${esc(x.label)}${x.critical ? '<span class="crit">critical</span>' : ''}</span>` +
    `<span class="t">${x.latency_ms == null ? '' : x.latency_ms >= 1000 ? (x.latency_ms / 1000).toFixed(1) + ' s' : Math.round(x.latency_ms) + ' ms'}</span>` +
    `${x.detail ? `<span class="d">${esc(x.detail)}</span>` : ''}</div>`).join('') + '</div>').join('');
  const v = $('sa-verdict');
  if (s.running) {
    const done = steps.filter(x => !['pending', 'running'].includes(x.status)).length, cur = steps.find(x => x.status === 'running');
    v.className = 'verdict'; v.textContent = `Testing ${done}/${steps.length}… ${cur ? 'now: ' + cur.label : ''}`;
  } else if (s.on_board === true) { v.className = 'verdict yes'; v.textContent = '✓ ' + s.summary; }
  else if (s.on_board === false) { v.className = 'verdict ' + ((s.critical_failed || []).length ? 'no' : 'part'); v.textContent = s.summary; }
  $('sa-start').disabled = !!s.running;
  if (s.started_at) $('sa-time').textContent = `${s.mode || ''} · started ${new Date(s.started_at * 1000).toLocaleTimeString()}` +
    (s.finished_at ? ` · took ${Math.round(s.finished_at - s.started_at)} s` : '');
}
async function pollStartup() {
  try {
    const s = await (await fetch('/api/system/startup')).json();
    renderStartup(s);
    clearTimeout(saTimer);
    if (saRunning && !s.running) tick();
    saRunning = !!s.running;
    saTimer = setTimeout(pollStartup, s.running ? 2000 : 6000);     // the phone can start it too
  } catch { saTimer = setTimeout(pollStartup, 5000); }
}
$('sa-start').addEventListener('click', async () => {
  $('sa-err').textContent = '';
  if (!state.user) { $('login-err').textContent = 'Sign in as admin to start the system.'; $('login').showModal(); return; }
  const mode = $('sa-mode').value;
  if (!confirm(`START ALL in ${mode}?\n\nThis tests every LLM and decision model (several minutes), then starts the paper bots and the autopilot, which launches the autotrader fleet on eligible coins.`)) return;
  try { renderStartup(await post('/api/system/startup', {mode})); pollStartup(); } catch (err) { $('sa-err').textContent = err.message; }
});
pollStartup();
loadUser(); tick();
setInterval(tick, 3000);
})();
