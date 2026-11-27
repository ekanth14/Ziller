/* ZILLERS Desk: next US macro event (CPI, jobs report, FOMC) as a header chip. Details on the Markets page. */
(() => {
'use strict';
const el = document.getElementById('macro-chip');
if (!el) return;
const css = document.createElement('style');
css.textContent = '.macro-chip{font:600 10.5px var(--mono,monospace);letter-spacing:.03em;padding:3px 9px;border-radius:999px;' +
  'border:1px solid var(--line);color:var(--muted);text-decoration:none;white-space:nowrap;align-self:center}' +
  '.macro-chip.soon{color:#ffc56b;border-color:rgba(255,197,107,.55)}.macro-chip.now{color:var(--red);border-color:rgba(255,93,125,.6)}' +
  '@media (max-width:900px){.macro-chip{display:none}}';
document.head.appendChild(css);

function until(s) {
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

async function load() {
  try {
    const d = await (await fetch('/api/macro/calendar')).json();
    const b = d.blackout || {}, now = Date.now() / 1000;
    const e = d.active || (d.upcoming || []).find(x => x.time > now);
    if (!e) { el.hidden = true; return; }
    const inWin = !!d.active, s = e.time - now;
    el.className = 'macro-chip' + (inWin ? ' now' : s < 86400 ? ' soon' : '');
    el.textContent = inWin ? `${e.kind} ${s > 0 ? 'in ' + until(s) : until(-s) + ' ago'}${b.enabled ? ' · ENTRIES PAUSED' : ''}` : `NEXT: ${e.kind} in ${until(s)}`;
    el.title = `${e.label} · ${new Date(e.time * 1000).toLocaleString()}\n` +
      (b.enabled ? `Entry blackout ON: no new entries ${b.before_min} min before to ${b.after_min} min after.` : 'Entry blackout OFF (ZILLERS_MACRO_BLACKOUT=1 turns it on).') +
      '\nClick for the full calendar and CME positioning.';
    el.hidden = false;
  } catch { el.hidden = true; }
}
load();
setInterval(load, 60 * 1000);
})();
