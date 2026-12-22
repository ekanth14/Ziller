/* ZILLERS command bar (Bloomberg Terminal idea): type a coin and a function, press Enter.
   Open it with "/" or the ` key anywhere (not while typing in a field). Examples:  BTC GP · ETH FP · PORT · YCRV · RRG
   Navigation only: it opens a page or panel and never places, sizes or changes anything. */
(() => {
'use strict';
const FUNCS = {
  GP:   {what: 'price chart (Desk)', url: s => `/?symbol=${s}`},
  DES:  {what: 'coin listing and pairs (Markets)', url: s => `/markets?q=${s.replace(/USDT$/, '')}`},
  FP:   {what: 'order-flow footprint (Lab)', url: s => `/lab?symbol=${s}#footprint`},
  BT:   {what: 'backtest all strategies (Lab)', url: s => `/lab?symbol=${s}`},
  PLAN: {what: 'day plan and chart digest (Desk)', url: s => `/?symbol=${s}#dp-tbl`},
  ALRT: {what: 'price alerts (Desk)', url: s => `/?symbol=${s}#al-form`},
  LIVE: {what: 'live fleet', url: () => '/live', bare: true},
  PNL:  {what: 'profit and loss', url: () => '/pnl', bare: true},
  PORT: {what: 'portfolio risk of open positions', url: () => '/pnl#port', bare: true},
  FUND: {what: 'fund-size profile', url: () => '/pnl#fund', bare: true},
  MRK:  {what: 'markouts: adverse selection of entries', url: () => '/pnl#markouts', bare: true},
  ECO:  {what: 'US macro calendar', url: () => '/markets#macro', bare: true},
  YCRV: {what: 'US Treasury yield curve', url: () => '/markets#rates', bare: true},
  FXIP: {what: 'dollar exchange rates', url: () => '/markets#rates', bare: true},
  RRG:  {what: 'relative rotation vs BTC', url: () => '/markets#rrg', bare: true},
  LL:   {what: 'lead-lag: does BTC move first?', url: () => '/markets#leadlag', bare: true},
  COT:  {what: 'CME futures positioning', url: () => '/markets#cot', bare: true},
  FLOW: {what: 'who moves the price: flow, liquidations, funding', url: s => s ? `/flow?symbol=${s}` : '/flow', bare: true},
  EQS:  {what: 'market scanner', url: () => '/scanner', bare: true},
  ARB:  {what: 'arbitrage scanner', url: () => '/lab#arb', bare: true},
  FA:   {what: 'factor agent', url: () => '/lab#factor-agent', bare: true},
  BOTS: {what: 'bots and strategy controllers', url: () => '/bots', bare: true},
  SYS:  {what: 'system and START ALL', url: () => '/system', bare: true},
};

function parse(text) {
  const parts = text.trim().toUpperCase().split(/\s+/).filter(Boolean);
  if (!parts.length) return null;
  let fn = parts[parts.length - 1], coin = parts.length > 1 ? parts[0] : null;
  if (!FUNCS[fn] && parts.length === 1) { coin = fn; fn = 'GP'; }     // a bare coin opens its chart
  if (!FUNCS[fn]) return {error: `unknown function ${fn}`};
  if (coin && !/^[A-Z0-9]{2,15}$/.test(coin)) return {error: 'coin: letters and digits only'};
  if (!coin && !FUNCS[fn].bare) coin = 'BTC';
  const sym = coin ? (coin.endsWith('USDT') ? coin : coin + 'USDT') : '';
  return {fn, sym, url: FUNCS[fn].url(encodeURIComponent(sym))};
}

const css = document.createElement('style');
css.textContent = `#zcmd{position:fixed;inset:0;background:rgba(0,0,0,.55);display:none;z-index:9999;align-items:flex-start;justify-content:center;padding-top:12vh}
#zcmd.on{display:flex}#zcmd .box{width:min(640px,92vw);background:#0b1016;border:1px solid #e8c547;border-radius:6px;box-shadow:0 10px 40px #000;font:13px ui-monospace,monospace}
#zcmd input{width:100%;box-sizing:border-box;background:#06090d;color:#e8c547;border:0;border-bottom:1px solid #263040;padding:12px 14px;font:600 16px ui-monospace,monospace;text-transform:uppercase;outline:none}
#zcmd .hint{padding:6px 14px;color:#8b949e;font-size:11.5px}#zcmd ul{list-style:none;margin:0;padding:4px 0;max-height:46vh;overflow:auto}
#zcmd li{padding:4px 14px;color:#c9d1d9;cursor:pointer;display:flex;gap:12px}#zcmd li b{color:#e8c547;min-width:52px}#zcmd li.sel,#zcmd li:hover{background:#13202c}
#zcmd .err{color:#ff5c6c}`;
document.head.appendChild(css);
const box = document.createElement('div');
box.id = 'zcmd';
box.innerHTML = '<div class="box" role="dialog" aria-label="Command bar"><input id="zcmd-in" spellcheck="false" autocomplete="off" placeholder="BTC GP · ETH FP · PORT · YCRV · RRG · HELP">' +
  '<div class="hint" id="zcmd-hint">coin + function, Enter to open · Esc to close</div><ul id="zcmd-list"></ul></div>';
document.body.appendChild(box);
const input = box.querySelector('#zcmd-in'), list = box.querySelector('#zcmd-list'), hint = box.querySelector('#zcmd-hint');
let sel = 0;

function render() {
  const t = input.value.trim().toUpperCase();
  const last = t.split(/\s+/).pop() || '';
  const rows = Object.entries(FUNCS).filter(([k, f]) => !last || k.startsWith(last) || f.what.toUpperCase().includes(last) || t.split(/\s+/).length > 1);
  sel = Math.min(sel, Math.max(0, rows.length - 1));
  list.innerHTML = rows.map(([k, f], i) => `<li data-k="${k}" class="${i === sel ? 'sel' : ''}"><b>${k}</b><span>${f.what}${f.bare ? '' : ' · needs a coin'}</span></li>`).join('');
  const p = parse(t);
  hint.innerHTML = p && p.error ? `<span class="err">${p.error}</span>` : p ? `Enter → ${p.url}` : 'coin + function, Enter to open · Esc to close';
}
function open() { box.classList.add('on'); input.value = ''; sel = 0; render(); setTimeout(() => input.focus(), 0); }
function close() { box.classList.remove('on'); }
function go(text) {
  const p = parse(text);
  if (!p || p.error) { render(); return; }
  close();
  location.href = p.url;
  if (p.url.startsWith(location.pathname + '#') || p.url.startsWith('/#')) location.reload();
}
document.addEventListener('keydown', e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test((e.target.tagName || '')) || e.target.isContentEditable;
  if (!box.classList.contains('on') && !typing && (e.key === '/' || e.key === '`')) { e.preventDefault(); open(); }
});
input.addEventListener('keydown', e => {
  const items = [...list.children];
  if (e.key === 'Escape') close();
  else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault(); sel = (sel + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % Math.max(1, items.length); render();
  } else if (e.key === 'Tab' && items[sel]) {
    e.preventDefault(); const parts = input.value.trim().split(/\s+/); parts[parts.length - 1] = items[sel].dataset.k; input.value = parts.join(' ') + ' '; render();
  } else if (e.key === 'Enter') {
    const t = input.value.trim();
    if (t.toUpperCase() === 'HELP' || !t) { input.value = ''; render(); return; }
    go(parse(t) && !parse(t).error ? t : (items[sel] ? (t.split(/\s+/).length > 1 ? t.split(/\s+/)[0] + ' ' : '') + items[sel].dataset.k : t));
  }
});
input.addEventListener('input', () => { sel = 0; render(); });
list.addEventListener('click', e => { const li = e.target.closest('li'); if (li) { const parts = input.value.trim().split(/\s+/).filter(Boolean); go((parts.length > 1 || (parts[0] && !FUNCS[parts[0].toUpperCase()]) ? parts[0] + ' ' : '') + li.dataset.k); } });
box.addEventListener('click', e => { if (e.target === box) close(); });
window.ZILLERS_CMD = {parse, FUNCS, open};
})();
