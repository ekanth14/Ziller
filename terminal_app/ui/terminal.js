/* ZILLERS Terminal: draws what the engine sends. Every text goes in as text, never as markup. */
(() => {
'use strict';
const $ = id => document.getElementById(id);
const cmd = $('cmd'), hints = $('hints'), wall = $('panels');
const FIRST = ['BTC GP', 'BTC BOOK', 'MOST', 'PORT'];
const past = [];
let codes = [], active = 0, back = 0, stopped = false;

/* ---------------------------------------------------------------- small helpers */
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === 'class') e.className = v; else if (k === 'on') Object.entries(v).forEach(([n, f]) => e.addEventListener(n, f));
    else if (k === 'width') e.style.width = v; else e[k] = v;
  }
  e.append(...kids.flat().filter(x => x !== null && x !== undefined).map(x => x instanceof Node ? x : String(x)));
  return e;
}
const MINUS = '\u2013';                                                  // the font has no true minus sign
const none = x => x === null || x === undefined;
const digits = x => { const a = Math.abs(x); return a >= 1000 ? 2 : a >= 10 ? 3 : a >= 1 ? 4 : a > 0 ? Math.min(10, 4 - Math.floor(Math.log10(a))) : 2; };
const num = (x, d) => (Math.abs(x) < .5 / 10 ** d ? 0 : x).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d}).replace('-', MINUS);
const price = x => none(x) ? '\u2013' : num(x, digits(x));
const pct = x => none(x) ? '\u2013' : (x > 0 ? '+' : '') + num(x * 100, 2) + '%';
const usd = (x, sign) => none(x) ? '\u2013' : (x < 0 ? MINUS : sign && x > 0 ? '+' : '') + '$' + num(Math.abs(x), 2);
const big = x => none(x) ? '\u2013' : x >= 1e9 ? num(x / 1e9, 2) + 'B' : x >= 1e6 ? num(x / 1e6, 1) + 'M' : x >= 1e3 ? num(x / 1e3, 1) + 'K' : num(x, 0);
const qty = x => none(x) ? '\u2013' : x.toLocaleString('en-US', {maximumSignificantDigits: 7});
const way = x => none(x) || x === 0 ? '' : x > 0 ? 'up' : 'down';
const name = s => s.replace(/USDT$/, '');
const clock = t => new Date(t).toLocaleTimeString('en-GB');
const day = t => new Date(t).toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: '2-digit'});
const moment = t => new Date(t).toLocaleString('en-GB', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const news = (text, cls) => { $('news').textContent = text; $('news').className = cls || ''; };
const ask = msg => window.pywebview.api.ask(msg).catch(() => ({error: 'the window lost its engine'}));

/* ---------------------------------------------------------------- panels */
const panels = FIRST.map((text, i) => {
  const title = h('h2', {}, ''), when = h('span', {}), body = h('div', {class: 'body', tabIndex: -1});
  const box = h('section', {class: 'panel'}, h('header', {on: {click: () => choose(i)}}, h('kbd', {}, 'F' + (i + 1)), title, when), body);
  box.addEventListener('mousedown', () => choose(i));
  wall.append(box);
  return {i, text, coin: 'BTCUSDT', view: null, asked: 0, timer: 0, tick: 0, box, title, when, body, mouse: null, watch: null, sending: false};
});
function choose(i) {
  active = i;
  panels.forEach(p => p.box.classList.toggle('on', p.i === i));
}
function show(p, ...kids) {
  if (p.watch) { p.watch.disconnect(); p.watch = null; }
  clearInterval(p.tick);
  const at = p.body.scrollTop;
  p.body.replaceChildren(...kids.filter(Boolean));
  p.body.scrollTop = at;
}
const wrong = text => say(cap(text) + (/[.?]$/.test(text) ? '' : '.'), true);
const say = (text, wrong) => h('p', {class: 'say' + (wrong ? ' wrong' : '')}, text);

async function run(p, text, again) {
  const n = ++p.asked;
  clearTimeout(p.timer);
  if (!again) { p.text = text; p.body.scrollTop = 0; p.when.textContent = 'loading'; p.when.className = ''; }
  const r = await ask({do: 'run', text, coin: p.coin});
  if (n !== p.asked) return;                                             // a newer line was typed in this panel
  if (r.error) {
    if (again && p.view) { p.when.textContent = 'no new data'; p.when.className = 'old'; }
    else { p.view = null; p.title.textContent = text.toUpperCase(); p.when.textContent = ''; show(p, wrong(r.error)); }
    if (again) p.timer = setTimeout(() => run(p, text, true), 8000);
    return;
  }
  const v = p.view = r.view;
  p.coin = v.coin;
  p.title.textContent = v.title;
  p.when.textContent = (v.old ? 'old, from ' : '') + clock(v.at);
  p.when.className = v.old ? 'old' : '';
  try { DRAW[v.code](p, v); } catch (e) { show(p, say('This panel could not be drawn: ' + e.message, true)); }
  if (v.every && !stopped) p.timer = setTimeout(() => run(p, v.again || text, true), v.every);
}
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const open = (coin, code) => { const p = panels[0]; choose(0); run(p, name(coin) + ' ' + code); };

function table(cols, rows, more) {
  return h('table', {}, more && more.caption ? h('caption', {}, more.caption) : null,
    h('thead', {}, h('tr', {}, cols.map(c => h('th', {class: c.left ? 'left' : ''}, c.name)))),
    h('tbody', {}, rows.map(r => h('tr', more && more.go ? {class: 'go', on: {click: () => more.go(r)}} : {},
      cols.map(c => { const x = c.show(r); return h('td', {class: (c.left ? 'left ' : '') + (c.way ? way(c.way(r)) : '')}, x); })))));
}
const COIN = {name: 'Coin', show: r => name(r.symbol)};
const LIST = [COIN, {name: 'Price', show: r => price(r.price)}, {name: 'Change', show: r => pct(r.change), way: r => r.change},
  {name: 'Volume', show: r => big(r.volume)}];
const WIDE = [...LIST.slice(0, 3), {name: 'High', show: r => price(r.high)}, {name: 'Low', show: r => price(r.low)}, LIST[3]];
const facts = list => h('dl', {class: 'facts'}, list.map(([k, v, cls]) => h('div', {}, h('dt', {}, k), h('dd', {class: cls || ''}, v))));
const chart = r => open(r.symbol, 'GP');

/* ---------------------------------------------------------------- charts */
function canvas(p, draw) {
  const c = h('canvas', {});
  const paint = () => {
    const w = c.clientWidth, t = c.clientHeight, s = devicePixelRatio || 1;
    if (!w || !t) return;
    c.width = w * s; c.height = t * s;
    const g = c.getContext('2d');
    g.scale(s, s);
    g.font = '12px Bahnschrift, sans-serif';
    draw(g, w, t, p.mouse);
  };
  c.addEventListener('mousemove', e => { p.mouse = {x: e.offsetX, y: e.offsetY}; paint(); });
  c.addEventListener('mouseleave', () => { p.mouse = null; paint(); });
  show(p, c);
  p.watch = new ResizeObserver(paint);
  p.watch.observe(c);
}
function steps(lo, hi, n) {
  const raw = (hi - lo) / n || Math.abs(hi) / 100 || 1, unit = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(x => x * unit).find(x => x >= raw), out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}
function candles(p, v) {
  canvas(p, (g, W, H, mouse) => {
    const right = 78, foot = 20, w = W - right, vol = (H - foot) * .16, bottom = H - foot - vol - 6;
    const rows = v.candles.slice(-Math.max(20, Math.floor(w / 7)));
    if (rows.length < 2) return;
    const lo0 = Math.min(...rows.map(r => r[3])), hi0 = Math.max(...rows.map(r => r[2])), pad = (hi0 - lo0) * .05 || hi0 * .01;
    const lo = lo0 - pad, hi = hi0 + pad, y = x => 26 + (hi - x) / (hi - lo) * (bottom - 26), step = w / rows.length;
    const most = Math.max(...rows.map(r => r[5])) || 1, up = css('--up'), down = css('--down'), quiet = css('--quiet'), edge = css('--edge');
    g.textBaseline = 'middle';
    for (const t of steps(lo, hi, Math.max(3, bottom / 45))) {
      g.fillStyle = edge; g.fillRect(0, Math.round(y(t)), w, 1);
      if (Math.abs(y(t) - y(rows[rows.length - 1][4])) > 17) { g.fillStyle = quiet; g.fillText(price(t), w + 8, y(t)); }      // the price tag goes there
    }
    const label = v.interval === '1D' || v.interval === '1W' ? day : moment, gap = Math.ceil(110 / step);
    g.fillStyle = quiet;
    for (let i = gap; i < rows.length - gap / 2; i += gap) { g.textAlign = 'center'; g.fillText(label(rows[i][0]), (i + .5) * step, H - foot / 2); }
    g.textAlign = 'left';
    rows.forEach((r, i) => {
      const x = (i + .5) * step, rise = r[4] >= r[1], wide = Math.max(1, Math.floor(step * .68));
      g.fillStyle = rise ? up : down;
      g.fillRect(Math.round(x), y(r[2]), 1, Math.max(1, y(r[3]) - y(r[2])));
      g.fillRect(Math.round(x - wide / 2), y(Math.max(r[1], r[4])), wide, Math.max(1, Math.abs(y(r[1]) - y(r[4]))));
      g.globalAlpha = .35;
      g.fillRect(Math.round(x - wide / 2), H - foot - r[5] / most * vol, wide, r[5] / most * vol);
      g.globalAlpha = 1;
    });
    const last = rows[rows.length - 1], rise = last[4] >= last[1];
    g.fillStyle = rise ? up : down;
    g.fillRect(w, y(last[4]) - 9, right, 18);
    g.fillStyle = css('--deep'); g.fillText(price(last[4]), w + 8, y(last[4]));
    let r = last;
    if (mouse && mouse.x < w) {
      const i = Math.min(rows.length - 1, Math.floor(mouse.x / step));
      r = rows[i];
      g.fillStyle = css('--text'); g.globalAlpha = .5;
      g.fillRect(Math.round((i + .5) * step), 22, 1, H - foot - 22); g.fillRect(0, mouse.y, w, 1);
      g.globalAlpha = 1;
      if (mouse.y > 26 && mouse.y < bottom) {
        const at = hi - (mouse.y - 26) / (bottom - 26) * (hi - lo);
        g.fillStyle = css('--text'); g.fillRect(w, mouse.y - 9, right, 18);
        g.fillStyle = css('--deep'); g.fillText(price(at), w + 8, mouse.y);
      }
    }
    g.fillStyle = css('--text');
    g.fillText(`${moment(r[0])}   Open ${price(r[1])}   High ${price(r[2])}   Low ${price(r[3])}   Close ${price(r[4])}   ${pct(r[4] / r[1] - 1)}`, 12, 13);
  });
}
function compare(p, v) {
  canvas(p, (g, W, H) => {
    const right = 118, foot = 20, w = W - right, all = v.lines.flat().map(x => x[1]), pad = (Math.max(...all) - Math.min(...all)) * .06 || .01;
    const lo = Math.min(...all) - pad, hi = Math.max(...all) + pad, y = x => 26 + (hi - x) / (hi - lo) * (H - foot - 32);
    g.textBaseline = 'middle';
    for (const t of steps(lo, hi, Math.max(3, H / 60))) { g.fillStyle = css('--edge'); g.fillRect(0, Math.round(y(t)), w, 1); g.fillStyle = css('--quiet'); g.fillText(pct(t), 6, y(t) - 8); }
    const ends = v.lines.map(l => y(l[l.length - 1][1]));
    if (Math.abs(ends[0] - ends[1]) < 16) { const top = ends[0] <= ends[1] ? 0 : 1, mid = (ends[0] + ends[1]) / 2; ends[top] = mid - 8; ends[1 - top] = mid + 8; }
    v.lines.forEach((l, k) => {
      g.strokeStyle = g.fillStyle = css(k ? '--other' : '--text'); g.lineWidth = 2; g.lineJoin = 'round';
      g.beginPath(); l.forEach((q, i) => g.lineTo(i / (l.length - 1) * w, y(q[1]))); g.stroke();
      g.fillText(`${name(v.names[k])} ${pct(l[l.length - 1][1])}`, w + 8, ends[k]);
    });
    const t = v.together;
    g.fillStyle = css('--text');
    g.fillText(none(t) ? 'Not enough days to say how closely they move together' : `They move together ${num(t * 100, 0)}% (100% is always, 0% is not at all)`, 12, 13);
    g.fillStyle = css('--quiet'); g.fillText(day(v.lines[0][0][0]), 6, H - foot / 2);
    g.textAlign = 'right'; g.fillText(day(v.lines[0][v.lines[0].length - 1][0]), w, H - foot / 2); g.textAlign = 'left';
  });
}

/* ---------------------------------------------------------------- one drawing per code */
const DRAW = {
  GP: candles,
  COMP: compare,
  DES(p, v) {
    const f = v.facts;
    show(p, facts([['Price', price(f.price)], ['24 hours', pct(f.change), way(f.change)], ['30 days', pct(f.month_change), way(f.month_change)],
      ['High today', price(f.high)], ['Low today', price(f.low)], ['30-day range', `${price(f.month_low)} to ${price(f.month_high)}`],
      ['Traded in 24 hours', '$' + big(f.volume)], ['Size on Binance', `${f.place} of ${f.of} by volume`],
      ['Gap between buy and sell', none(f.spread) ? '\u2013' : num(f.spread * 100, 4) + '%'],
      ['Yearly swing', none(f.swing) ? '\u2013' : num(f.swing * 100, 0) + '%']]));
  },
  BOOK(p, v) {
    const worth = rows => rows.reduce((s, [a, q]) => s + a * q, 0), most = Math.max(worth(v.bids), worth(v.asks)) || 1;     // one scale for both sides
    const side = (rows, cls) => {
      let sum = 0;
      const list = rows.map(([a, q]) => ({a, q, sum: sum += a * q}));
      const cols = [{name: 'Total so far', show: r => '$' + big(r.sum)}, {name: 'Coins', show: r => qty(r.q)},
        {name: cls === 'up' ? 'Buyers pay' : 'Sellers ask', show: r => price(r.a), way: () => cls === 'up' ? 1 : -1}];
      const t = table(cls === 'up' ? cols : cols.reverse(), list);        // the best prices meet in the middle
      t.className = cls === 'up' ? 'bids' : 'asks';
      t.querySelectorAll('tbody tr').forEach((tr, i) => tr.style.setProperty('--full', list[i].sum / most * 100 + '%'));
      return t;
    };
    const share = none(v.buyers) ? null : h('div', {class: 'share'}, h('div', {class: 'b', width: v.buyers * 100 + '%'}, v.buyers > .2 ? `Buyers ${num(v.buyers * 100, 0)}%` : ''),
      h('div', {class: 's'}, v.buyers < .8 ? `Sellers ${num(100 - v.buyers * 100, 0)}%` : ''));
    show(p, share, h('div', {class: 'book'}, side(v.bids, 'up'), side(v.asks, 'down')));
  },
  TAS(p, v) {
    show(p, table([{name: 'Time', show: r => clock(r.time)}, {name: 'Side', left: true, show: r => r.side === 'BUY' ? 'Buy' : 'Sell', way: r => r.side === 'BUY' ? 1 : -1},
      {name: 'Price', show: r => price(r.price)}, {name: 'Coins', show: r => qty(r.qty)}, {name: 'Worth', show: r => usd(r.price * r.qty)}], v.trades));
  },
  HP(p, v) {
    show(p, table([{name: 'Day', show: r => day(r.time)}, {name: 'Open', show: r => price(r.open)}, {name: 'High', show: r => price(r.high)}, {name: 'Low', show: r => price(r.low)},
      {name: 'Close', show: r => price(r.close)}, {name: 'Change', show: r => pct(r.change), way: r => r.change}, {name: 'Volume', show: r => big(r.volume)}], v.rows));
  },
  MOST(p, v) {
    show(p, v.down ? h('div', {class: 'two'}, table(LIST, v.rows, {go: chart, caption: 'Up most'}), table(LIST, v.down, {go: chart, caption: 'Down most'})) : table(WIDE, v.rows, {go: chart}));
  },
  EQS(p, v) { show(p, v.rows.length ? table(WIDE, v.rows, {go: chart}) : say('No coin fits these filters. Loosen one, for example EQS CHG>2 VOL>5.')); },
  W(p, v) { show(p, v.rows.length ? table(WIDE, v.rows, {go: chart}) : say('The watchlist is empty. Add a coin with W ADD SOL.')); },
  ECO(p, v) {
    show(p, v.missing.length ? say(`Could not load the dates for ${v.missing.join(' and ')}. Trying again in a few minutes.`, true) : null,
      v.unpublished.length ? say(`The dates for ${v.unpublished.join(' and ')} are not published yet.`) : null,
      v.events.length ? table([{name: 'When (your time)', show: r => moment(r.time * 1000)}, {name: 'Event', left: true, show: r => r.label},
        {name: 'In', show: r => { const d = (r.time * 1000 - Date.now()) / 864e5; return d < 1 ? num(d * 24, 0) + ' hours' : num(d, 0) + ' days'; }}], v.events)
        : say(v.loading ? 'Loading the dates from the Federal Reserve and FRED. This can take half a minute.' : 'No events to show.'));
  },
  BUY: ticket, SELL: ticket,
  RESET(p, v) {
    show(p, h('div', {class: 'ticket'}, h('h3', {}, `Start again with ${usd(v.confirm.reset)}`),
      say('Your positions close at nothing and waiting orders are cancelled. Old trades stay in the records.'), send(p, `Press Enter to start again`)));
  },
  BLTR(p, v) {
    const off = o => h('button', {on: {click: async () => { const r = await ask({do: 'cancel', order: o.id}); news(r.error ? cap(r.error) : `Order ${o.id} cancelled`, r.error ? 'down' : ''); fresh(); }}}, 'Cancel');
    const SIDE = {name: 'Side', left: true, show: r => r.side === 'BUY' ? 'Buy' : 'Sell', way: r => r.side === 'BUY' ? 1 : -1};
    const orders = v.orders.length ? table([COIN, SIDE, {name: 'Type', left: true, show: r => r.kind === 'STOP' ? 'Stop' : 'Limit'}, {name: 'Coins', show: r => qty(r.qty)}, {name: 'At', show: r => price(r.price)},
      {name: 'Placed', show: r => moment(r.placed)}, {name: '', show: off}], v.orders, {caption: 'Waiting'}) : null;
    const fills = v.fills.length ? table([COIN, SIDE, {name: 'Coins', show: r => qty(r.qty)}, {name: 'Price', show: r => price(r.price)}, {name: 'Fee', show: r => usd(r.fee)},
      {name: 'Profit', show: r => r.side === 'SELL' ? usd(r.realised, true) : '', way: r => r.side === 'SELL' ? r.realised : 0}, {name: 'Time', show: r => moment(r.time)}], v.fills, {caption: 'Done'}) : null;
    show(p, orders, fills, orders || fills ? null : say('No orders yet. BTC BUY 50 makes a ticket for 50 dollars of bitcoin.'));
  },
  PORT(p, v) {
    const all = none(v.equity) ? null : v.equity / v.start - 1;
    show(p, facts([['Worth now', usd(v.equity)], ['Since the start', pct(all), way(all)], ['Free cash', usd(v.free)], ['Profit taken', usd(v.realised, true), way(v.realised)]]),
      v.positions.length ? table([COIN, {name: 'Coins', show: r => qty(r.qty)}, {name: 'Paid', show: r => price(r.avg)}, {name: 'Price', show: r => price(r.price)}, {name: 'Worth', show: r => usd(r.value)},
        {name: 'Profit', show: r => usd(r.pnl, true), way: r => r.pnl}, {name: '', show: r => pct(r.pnl_pct), way: r => r.pnl}], v.positions, {go: chart})
        : say('No positions yet. BTC BUY 50 makes a ticket for 50 dollars of bitcoin.'));
  },
  HELP(p, v) {
    show(p, table([{name: 'Code', show: r => r.code}, {name: 'What it shows', left: true, show: r => r.what}, {name: 'Try', left: true, show: r => r.example}], v.codes,
      {go: r => { cmd.value = r.example; cmd.focus(); }}),
      say('F1 to F4 pick a panel. F5 makes it fill the screen. Up brings back your last line, Tab completes a code, Esc clears.'));
  },
};

/* ---------------------------------------------------------------- tickets: Enter once shows, Enter again sends */
function send(p, text) { return h('button', {on: {click: () => confirm(p)}}, text); }
function ticket(p, v) {
  const t = v.ticket, buy = t.side === 'BUY', now = t.status === 'FILLED', end = Date.now() + 58000;
  const verb = buy ? 'Buy' : 'Sell', button = send(p, `Press Enter to ${verb.toLowerCase()}`), left = h('p', {class: 'say'});
  show(p, h('div', {class: 'ticket'},
    h('h3', {class: buy ? 'up' : 'down'}, `${verb} ${qty(t.qty)} ${name(t.symbol)}`),
    facts([[now ? 'Price now' : t.kind === 'STOP' ? 'Sells if it falls to' : 'Waits for', price(t.price)], ['Fee', usd(t.fee)],
      [buy ? 'You pay' : 'You get', usd(t.total)], ['Free cash', usd(v.free)]]), button, left));
  const count = () => {
    const s = Math.max(0, Math.ceil((end - Date.now()) / 1000));
    left.textContent = s ? `Good for ${s} seconds, with practice money.` : 'This ticket is too old. Press Enter for a new one.';
    if (!s) { v.ticket = null; clearInterval(p.tick); button.textContent = 'Press Enter for a new ticket'; }
  };
  count();
  p.tick = setInterval(count, 1000);
}
async function confirm(p) {
  const v = p.view;
  if (!v || p.sending || !['BUY', 'SELL', 'RESET'].includes(v.code) || v.finished) return;
  if (v.code !== 'RESET' && !v.ticket) return run(p, p.text);
  p.sending = true;
  p.body.querySelectorAll('button').forEach(b => { b.disabled = true; });
  const r = await ask(v.code === 'RESET' ? {do: 'reset', amount: v.confirm.reset} : {do: 'order', ticket: v.ticket.id});
  p.sending = false;
  if (p.view !== v) { news(r.error ? cap(r.error) : 'Order done. BLTR shows it', r.error ? 'down' : ''); return fresh(); }
  if (r.error) {
    v.ticket = null;
    show(p, wrong(r.error), say('Press Enter for a new ticket.'));
    return;
  }
  v.finished = true;
  const d = r.done;
  const text = v.code === 'RESET' ? `Started again with ${usd(d.reset)}` : d.status === 'FILLED'
    ? `${d.side === 'BUY' ? 'Bought' : 'Sold'} ${qty(d.qty)} ${name(d.symbol)} at ${price(d.price)}` : `Order ${d.id} is waiting for ${price(d.price)}. BLTR shows it`;
  show(p, h('div', {class: 'ticket'}, h('h3', {}, text)));
  news(text);
  fresh();
}
function fresh() {
  worth();
  panels.filter(p => p.view && ['PORT', 'BLTR'].includes(p.view.code)).forEach(p => run(p, p.text, true));
}
async function worth() {
  const r = await ask({do: 'run', text: 'PORT'});
  if (r.error) return;
  const all = none(r.view.equity) ? null : r.view.equity / r.view.start - 1;
  $('money').replaceChildren(`Worth ${usd(r.view.equity)} `, h('span', {class: way(all)}, pct(all)), `   Free ${usd(r.view.free)}`);
}

/* ---------------------------------------------------------------- keys */
function fits() {
  const words = cmd.value.toUpperCase().trimStart().split(/\s+/), last = words[words.length - 1];
  if (!cmd.value.trim() || words.length > 2) return [];
  return codes.filter(c => c.code.startsWith(last) && (words.length === 2 || last)).slice(0, 9);
}
function suggest() {
  const list = fits();
  hints.hidden = !list.length;
  hints.replaceChildren(...list.map(c => h('li', {on: {mousedown: e => { e.preventDefault(); complete(c.code); }}}, h('b', {}, c.code), h('span', {}, c.what), h('span', {}, c.example))));
}
function complete(code) {
  const words = cmd.value.trimStart().split(/\s+/);
  words[words.length - 1] = code;
  cmd.value = words.join(' ') + ' ';
  suggest();
}
cmd.addEventListener('input', suggest);
cmd.addEventListener('blur', () => { hints.hidden = true; });
cmd.addEventListener('keydown', e => {
  if (e.key === 'Enter') {
    e.preventDefault();
    if (e.repeat) return;                                                // holding the key down never sends an order
    const text = cmd.value.trim(), p = panels[active];
    cmd.value = '';
    suggest();
    if (!text) return void confirm(p);
    past.push(text);
    back = past.length;
    run(p, text);
  } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
    e.preventDefault();
    back = Math.max(0, Math.min(past.length, back + (e.key === 'ArrowUp' ? -1 : 1)));
    cmd.value = past[back] || '';
    suggest();
  } else if (e.key === 'Tab' && !e.shiftKey && fits().length) {
    e.preventDefault();
    complete(fits()[0].code);
  } else if (e.key === 'PageDown' || e.key === 'PageUp') {
    e.preventDefault();
    const b = panels[active].body;
    b.scrollTop += (e.key === 'PageDown' ? .85 : -.85) * b.clientHeight;
  }
});
document.addEventListener('keydown', e => {
  const f = /^F([1-5])$/.exec(e.key);
  if (f) {
    e.preventDefault();
    if (f[1] === '5') wall.classList.toggle('one'); else choose(+f[1] - 1);
    cmd.focus();
  } else if (e.key === 'Escape') { cmd.value = ''; suggest(); cmd.focus(); }
  else if ((e.ctrlKey || e.metaKey) && 'rRpPsS'.includes(e.key)) e.preventDefault();      // a reload would empty the window
  else if (e.key.length === 1 && !e.ctrlKey && !e.altKey && document.activeElement !== cmd) cmd.focus();
});
document.addEventListener('click', e => { if (!e.target.closest('button') && !String(getSelection())) cmd.focus(); });
document.addEventListener('contextmenu', e => e.preventDefault());

/* ---------------------------------------------------------------- start */
window.zt = {event(m) {
  if (m.event === 'fills') {
    news(m.fills.map(f => `${f.side === 'BUY' ? 'Bought' : 'Sold'} ${qty(f.qty)} ${name(f.symbol)} at ${price(f.price)}, ${f.kind === 'STOP' ? 'stop' : 'limit'} reached`).join('. '));
    fresh();
  } else if (m.event === 'stopped') {
    stopped = true;
    news('The engine stopped and could not be started again. Close this window and open it once more; your records are kept.', 'down');
  }
}};
let started = false;
async function start() {
  if (started) return;
  started = true;
  choose(0);
  cmd.focus();
  panels.forEach(p => run(p, p.text));
  const r = await ask({do: 'run', text: 'HELP'});
  if (!r.error) { codes = r.view.codes; news('Ready. HELP lists every code'); }
  worth();
  setInterval(() => { if (!stopped) worth(); }, 15000);
}
setInterval(() => { $('clock').textContent = new Date().toLocaleTimeString('en-GB'); }, 500);
window.addEventListener('pywebviewready', start);
if (window.pywebview && window.pywebview.api && window.pywebview.api.ask) start();
})();
