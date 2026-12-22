/* Client trade audit: send a trade list (CSV) to desk/trade_audit.py and show its checks. Admin only.
   The file goes to this dashboard and is kept in memory; Binance is asked only for the coin's candles. */
(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const MAX_FILE = 1.8 * 1024 * 1024;
  const zone = m => m === 0 ? 'UTC' : `UTC${m < 0 ? '−' : '+'}${String(Math.floor(Math.abs(m) / 60)).padStart(2, '0')}:${String(Math.abs(m) % 60).padStart(2, '0')}`;
  const NAMES = {'-300': 'New York (winter)', '-240': 'New York (summer)', 60: 'Berlin (winter)', 120: 'Berlin (summer)',
                 240: 'Dubai', 330: 'India', 480: 'Singapore', 540: 'Tokyo'};
  const ZONES = [0, 330, -480, -420, -360, -300, -240, -180, 60, 120, 180, 240, 300, 345, 360, 420, 480, 540, 600, 660];
  let busy = false;

  function pickZone(m) {
    if (![...$('au-tz').options].some(o => Number(o.value) === m)) $('au-tz').add(new Option(zone(m), m));
    $('au-tz').value = String(m);
  }
  ZONES.forEach(m => $('au-tz').add(new Option(zone(m) + (NAMES[m] ? ` ${NAMES[m]}` : ''), m)));

  function say(text, bad) {
    $('au-sum').className = bad ? 'dn' : 'muted';
    $('au-sum').textContent = text;
  }

  async function ask(path, options) {
    const r = await fetch(path, options);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `The dashboard answered with error ${r.status}`);
    return d;
  }

  function show(id, d) {
    const good = d.verdict === 'PASSES_AUDIT';
    const tz = d.checks.prices.try_tz_minutes;
    $('au-sum').className = '';
    $('au-sum').innerHTML = `<b class="au-head ${good ? 'up' : 'dn'}">${esc(d.headline)}</b><p>${esc(d.plain)}</p>` +
      (tz == null ? '' : `<p>The prices fit if the file's times are in ${esc(zone(tz))}. <button type="button" class="btn sm" id="au-retry">AUDIT AS ${esc(zone(tz))}</button></p>`) +
      `<p><a href="/api/lab/audit/report?id=${id}" target="_blank" rel="noopener">Open the client report</a> · ` +
      `<a href="/api/lab/audit/report?id=${id}&download=1">Download it</a></p>`;
    if (tz != null) $('au-retry').addEventListener('click', () => { pickZone(tz); audit(); });
    const state = ok => ok === true ? '<td class="up">pass</td>' : ok === false ? '<td class="dn">fail</td>' : '<td class="muted">not tested</td>';
    $('au-tbl').innerHTML = '<thead><tr><th>Check</th><th>Result</th><th>Finding</th></tr></thead><tbody>' +
      d.rows.map(([q, ok, text]) => `<tr><td>${esc(q)}</td>${state(ok)}<td>${esc(text)}</td></tr>`).join('') + '</tbody>';
    $('au-notes').innerHTML = d.notes.map(n => `<li>${esc(n)}.</li>`).join('');
  }

  async function audit() {
    if (busy) return;
    const file = $('au-file').files[0];
    if (!file) return say('Choose the client\'s CSV file first.', true);
    if (file.size > MAX_FILE) return say('This file is over 1.8 MB. Split it by date and audit each part.', true);
    busy = true;
    $('au-run').disabled = true;
    $('au-tbl').innerHTML = $('au-notes').innerHTML = '';
    say('Reading the file …');
    try {
      const me = await fetch('/api/auth/me').then(r => r.ok ? r.json() : null).catch(() => null);
      if (!me || me.role !== 'admin') throw new Error('Sign in as admin to audit a client file.');
      const {id} = await ask('/api/lab/audit', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': me.csrf_token},
        body: JSON.stringify({csv: await file.text(), symbol: $('au-sym').value.trim().toUpperCase(), fee_bps: Number($('au-fee').value),
                              tz_minutes: Number($('au-tz').value), variants: $('au-var').value || null, label: $('au-label').value})});
      for (;;) {
        const d = await ask('/api/lab/audit?id=' + id);
        if (d.job === 'DONE') {
          if (d.status !== 'OK') throw new Error(d.error || 'The audit failed.');
          show(id, d);
          break;
        }
        say(`${d.progress || 'working'} …`);
        await new Promise(res => setTimeout(res, 1000));
      }
    } catch (e) {
      say(e.message, true);
    } finally {
      busy = false;
      $('au-run').disabled = false;
    }
  }

  $('au-form').addEventListener('submit', e => { e.preventDefault(); audit(); });
})();
