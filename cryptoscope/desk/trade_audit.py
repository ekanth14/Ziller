"""Client trade-list audit: judge a strategy from its trades alone, without its rules.

`verdict.py` needs a strategy coded in the Lab. A client usually has only a trade list, so this module reads a CSV
(one row per trade, a TradingView "List of trades" export, or freqtrade columns), checks it against Binance spot
candles and climbs its own ladder. The first check that fails is the verdict:

  PRICES_DONT_MATCH    fewer than 90 % of the fills lie inside the market's range at the stated time
  LOSES_AFTER_COSTS    no money left after `fee_bps` per side
  TOO_FEW_TRADES       fewer than 30 separate trades (overlapping trades count as one piece of evidence)
  INCONCLUSIVE         most trades are shorter than one candle, so their timing cannot be tested
  NO_BETTER_THAN_LUCK  more than 5 % of 2,000 random placements of the same trades (same sides, holding times and
                       overlaps, same market and span) did as well. Both the claimed fills and the same trades priced
                       at candle opens must beat luck, so perfect-looking fills cannot pass for timing
  FADES_LATER          the last 30 % of the trades lose money
  NOT_STRONG_ENOUGH    deflated Sharpe below 0.95 for the number of versions the client says they tried
  PASSES_AUDIT

Client trades are never written to disk or to the shared trial ledger. Research only: no orders, no advice.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from cryptoscope.desk.verdict import data_hash, fetch_range

# every candle size Binance serves that a chart is likely to use
STEPS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600,
         "8h": 28800, "12h": 43200, "1d": 86400}
MAX_ROWS = 20_000
FIRST_DAY = 1_483_228_800     # 1 January 2017; Binance opened later that year
MAX_BARS = 30_000
MIN_TRADES = 30
MIN_MATCH = 0.90
PRICE_TOL = 0.003            # other exchanges, and futures against spot, sit within about this of Binance spot
CLAIM_TOL = 0.005
MAX_P = 0.05
MIN_DSR = 0.95
LATER_SHARE = 0.30
VERSION_STEPS = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10_000, 100_000)

PLAIN = {
    "PRICES_DONT_MATCH": ("The prices do not match the market",
                          "Too many of the listed fills could not have happened at the stated times, so nothing further "
                          "can be concluded from this list."),
    "LOSES_AFTER_COSTS": ("Loses money after costs", "Once trading costs are charged, the listed trades do not make money."),
    "TOO_FEW_TRADES": ("Too few trades to judge",
                       "The trades make money, but there are not enough separate ones to tell skill from luck."),
    "INCONCLUSIVE": ("Timing could not be tested",
                     "The trades are too short for the candles used, so they cannot be compared with random ones."),
    "NO_BETTER_THAN_LUCK": ("No better than luck",
                            "The same trades placed at random times in the same market did as well too often to call this skill."),
    "FADES_LATER": ("Stops working in the later trades", "The first 70% of the trades make money and the last 30% lose it."),
    "NOT_STRONG_ENOUGH": ("Not strong enough to rule out luck",
                          "For its size and the number of versions tried, a record this good can still be chance."),
    "PASSES_AUDIT": ("Passes every check",
                     "The past trades did better than costs, luck and the number of versions tried can easily explain. In our "
                     "simulations about 3 in 100 purely random lists also pass, so this is evidence, not proof."),
}
NOT_TESTED = [
    "Whether the trades were really placed. The price check shows the fills were possible, not that they happened.",
    "The strategy's rules. Only the trade list was seen, so look-ahead errors in its code cannot be ruled out.",
    "Whether the rules were tuned on these same dates, or this list was picked from several. The later-trades check only "
    "helps if the rules were fixed before those trades.",
    "Order size, liquidity, funding and borrowing. A fixed cost per side is charged instead.",
    "The future. Markets change, and a strategy that passes can still lose money.",
]

Trade = Dict[str, Any]


# ---------------------------------------------------------------------------------------------------- import
_ALIASES = {
    "entry_time": {"entry_time", "entry_date", "entry_datetime", "entry_timestamp", "open_time", "open_date", "open_timestamp",
                   "opened_at", "opened", "date_opened", "time_open"},
    "exit_time": {"exit_time", "exit_date", "exit_datetime", "exit_timestamp", "close_time", "close_date", "close_timestamp",
                  "closed_at", "closed", "date_closed", "time_close"},
    "entry_price": {"entry_price", "open_price", "open_rate", "avg_entry_price", "average_entry_price", "entry"},
    "exit_price": {"exit_price", "close_price", "close_rate", "avg_exit_price", "average_exit_price", "exit"},
    "side": {"side", "direction", "position", "position_side", "trade_side", "type", "trade_type"},
    "is_short": {"is_short"},
    "symbol": {"symbol", "pair", "market", "ticker", "instrument", "coin"},
}
_NEEDED = ("entry_time", "exit_time", "side", "entry_price", "exit_price")
_TRADE_NO = {"trade", "trade_no", "trade_number", "trade_num", "trade_id"}


def _norm(header: str) -> str:
    return re.sub(r"[^a-z0-9%]+", "_", header.lower()).strip("_")


def normal_symbol(text: str) -> str:
    """BTC/USDT, BTC/USDT:USDT, BINANCE:BTCUSDT and BTCUSDT.P are all BTCUSDT."""
    s = text.strip().upper()
    s = s.split(":")[0] if "/" in s else s.split(":")[-1]
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"\.P$", "", s))


def _number(text: str, decimal_comma: bool) -> float:
    s = re.sub(r"[^0-9.,+\-eE]", "", text.replace("\u2212", "-"))
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        thousands = not decimal_comma and re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+", s)
        s = s.replace(",", "" if thousands else ".")
    try:
        x = float(s)
    except ValueError:
        raise ValueError(f"'{text.strip()[:30]}' is not a number") from None
    if not np.isfinite(x):
        raise ValueError(f"'{text.strip()[:30]}' is not a number")
    return x


def _when(text: str, tz_minutes: int) -> Tuple[float, str]:
    """(UTC seconds, kind): kind is "day" for a date without a time, "naive" without an offset, else "exact"."""
    s = text.strip()
    if re.fullmatch(r"\d{10}(\.\d+)?|\d{13}", s):
        return (float(s) / 1000 if len(s) == 13 else float(s)), "exact"
    s = re.sub(r"\s*(UTC|GMT)$", "+00:00", s, flags=re.I)
    s = re.sub(r"^(\d{4})[/.](\d{1,2})[/.](\d{1,2})", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", s)
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        raise ValueError(f"date '{text.strip()[:30]}' is not in the form YYYY-MM-DD HH:MM") from None
    if d.tzinfo:
        return d.timestamp(), "exact"
    if re.fullmatch(r"\d{4}-?\d{2}-?\d{2}", s):                    # a daily bar: the exchange's day, not the client's
        return d.replace(tzinfo=timezone.utc).timestamp(), "day"
    return d.replace(tzinfo=timezone.utc).timestamp() - tz_minutes * 60, "naive"


def _side(text: str) -> int:
    s = text.strip().lower()
    if re.match(r"(entry |exit )?(long|buy)|^1$", s):
        return 1
    if re.match(r"(entry |exit )?(short|sell)|^-1$", s):
        return -1
    raise ValueError(f"side '{text.strip()[:20]}' is not long or short")


def _claim_column(cols: Sequence[str]) -> Optional[Tuple[int, float]]:
    """(column, scale) of the client's own profit per trade, as a fraction."""
    for i, c in enumerate(cols):
        if c in {"profit_ratio", "close_profit"}:
            return i, 1.0
    for i, c in enumerate(cols):
        if "cum" not in c and re.search(r"%|pct|percent", c) and re.search(r"profit|pnl|p_l|return|roi", c):
            return i, 0.01
    return None


def parse_trades(text: str, symbol: str, tz_minutes: int = 0) -> Dict[str, Any]:
    """The trades of `symbol` in a CSV. Rows that cannot be used are listed in `skipped`, never dropped silently."""
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ValueError("The file is empty")
    first = text.lstrip().splitlines()[0]
    delim = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    try:
        rows = [(reader.line_num, r) for r in reader if any(x.strip() for x in r)]
    except csv.Error as err:
        raise ValueError(f"The file is not a readable CSV: {err}") from None
    if len(rows) > MAX_ROWS + 1:
        raise ValueError(f"The file has {len(rows) - 1:,} rows; the limit is {MAX_ROWS:,}")
    header, rows = rows[0][1], rows[1:]
    cols = [_norm(h) for h in header]
    rows = [(n, r + [""] * (len(cols) - len(r))) for n, r in rows]
    claim = _claim_column(cols)
    kinds: Counter = Counter()
    skipped: List[Dict[str, Any]] = []

    def num(s: str) -> float:
        return _number(s, delim == ";")

    def when(s: str) -> float:
        t, kind = _when(s, tz_minutes)
        kinds[kind] += 1
        return t

    def claimed(r: List[str]) -> Optional[float]:
        if not claim or not r[claim[0]].strip():
            return None
        try:
            return num(r[claim[0]]) * claim[1]
        except ValueError:
            return None

    type_col = cols.index("type") if "type" in cols else None
    no_col = next((i for i, c in enumerate(cols) if c in _TRADE_NO), None)
    paired = (type_col is not None and no_col is not None and rows
              and all(re.match(r"entry|exit", r[type_col].strip().lower()) for _, r in rows))
    others: Counter = Counter()
    found: List[Trade] = []
    if paired:
        time_col = next((i for i, c in enumerate(cols) if c in {"date_time", "date_and_time", "date", "time"}), None)
        price_col = next((i for i, c in enumerate(cols) if c.startswith("price")), None)
        if time_col is None or price_col is None:
            raise ValueError(f"Missing columns: date and time, price. Found: {', '.join(h.strip()[:30] for h in header[:20])}")
        sig = cols.index("signal") if "signal" in cols else None
        groups: Dict[str, Dict[str, Tuple[int, List[str]]]] = {}
        for n, r in rows:
            groups.setdefault(r[no_col].strip(), {})[r[type_col].strip().lower()[:5].strip()] = (n, r)
        for g in groups.values():
            n = min(x[0] for x in g.values())
            try:
                if "entry" not in g:
                    raise ValueError("no entry row for this trade")
                if "exit" not in g or not g["exit"][1][price_col].strip() or (
                        sig is not None and g["exit"][1][sig].strip().lower() == "open"):
                    raise ValueError("still open")
                a, b = g["entry"][1], g["exit"][1]
                found.append({"row": n, "side": _side(a[type_col]), "entry_time": when(a[time_col]), "exit_time": when(b[time_col]),
                              "entry": num(a[price_col]), "exit": num(b[price_col]), "claimed": claimed(b)})
            except ValueError as err:
                skipped.append({"row": n, "reason": str(err)})
    else:
        at = {k: next((i for i, c in enumerate(cols) if c in names), None) for k, names in _ALIASES.items()}
        missing = [k for k in _NEEDED if at[k] is None and not (k == "side" and at["is_short"] is not None)]
        if missing:
            raise ValueError(f"Missing columns: {', '.join(missing)}. Found: {', '.join(h.strip()[:30] for h in header[:20])}")
        for n, r in rows:
            if at["symbol"] is not None and r[at["symbol"]].strip():
                s = normal_symbol(r[at["symbol"]])
                if s != symbol:
                    others[s[:20]] += 1
                    continue
            try:
                if not r[at["exit_time"]].strip() or not r[at["exit_price"]].strip():
                    raise ValueError("still open")
                side = (_side(r[at["side"]]) if at["is_short"] is None else
                        -1 if r[at["is_short"]].strip().lower() in {"true", "1", "yes"} else 1)
                found.append({"row": n, "side": side, "entry_time": when(r[at["entry_time"]]), "exit_time": when(r[at["exit_time"]]),
                              "entry": num(r[at["entry_price"]]), "exit": num(r[at["exit_price"]]), "claimed": claimed(r)})
            except ValueError as err:
                skipped.append({"row": n, "reason": str(err)})
    trades, seen = [], {}
    for t in found:
        key = (t["side"], t["entry_time"], t["exit_time"], t["entry"], t["exit"])
        if t["exit_time"] < t["entry_time"]:
            skipped.append({"row": t["row"], "reason": "closes before it opens"})
        elif t["entry_time"] < FIRST_DAY:
            skipped.append({"row": t["row"], "reason": "date is before Binance opened in 2017"})
        elif t["entry"] <= 0 or t["exit"] <= 0:
            skipped.append({"row": t["row"], "reason": "price is not above zero"})
        elif key in seen:
            skipped.append({"row": t["row"], "reason": f"same trade as row {seen[key]}"})
        else:
            seen[key] = t["row"]
            trades.append(t)
    if not trades:
        if others and not skipped:
            raise ValueError(f"The file has no {symbol} trades. It has: "
                             + ", ".join(f"{s} ({n})" for s, n in others.most_common(8)))
        raise ValueError("No usable trades" + (f". Row {skipped[0]['row']}: {skipped[0]['reason']}" if skipped else " in the file"))
    trades.sort(key=lambda t: (t["entry_time"], t["exit_time"], t["row"]))
    skipped.sort(key=lambda s: s["row"])
    return {"trades": trades, "skipped": skipped, "other_symbols": dict(others), "format": "tradingview" if paired else "rows",
            "daily": kinds["day"] > 0, "naive": set(kinds) == {"naive"}, "tz_minutes": tz_minutes}


# ---------------------------------------------------------------------------------------------------- returns
def net_return(side, ratio, fee: float):
    """Return on the money put in, for exit/entry price `ratio`, paying `fee` (a fraction) on each side."""
    return np.where(np.asarray(side) > 0, np.asarray(ratio) * (1 - fee) ** 2 - 1, (1 - fee) - np.asarray(ratio) * (1 + fee))


def max_open_at_once(trades: Sequence[Trade]) -> int:
    events = sorted([(t["entry_time"], 1) for t in trades if t["exit_time"] > t["entry_time"]]
                    + [(t["exit_time"], -1) for t in trades if t["exit_time"] > t["entry_time"]])
    now = most = 0
    for _, d in events:                                            # a close sorts before an open at the same moment
        now += d
        most = max(most, now)
    return max(1, most)


def _blocks(trades: Sequence[Trade]) -> np.ndarray:
    """Group number per trade: trades that overlap in time are one group."""
    out, group, until = [], -1, -np.inf
    for t in trades:
        if t["entry_time"] >= until:
            group += 1
        until = max(until, t["exit_time"])
        out.append(group)
    return np.array(out)


def _equity(returns: np.ndarray, slots: int) -> np.ndarray:
    return np.cumprod(np.maximum(0.0, 1 + returns / slots))


# ---------------------------------------------------------------------------------------------------- candles
def pick_interval(start: float, end: float, daily: bool = False) -> str:
    """The finest candles that cover the span within MAX_BARS; dates without times can only use daily candles."""
    if daily:
        return "1d"
    return next((iv for iv, s in STEPS.items() if (end - start) / s <= MAX_BARS), "1d")


def chart_interval(trades: Sequence[Trade]) -> str:
    """The largest candle size every timestamp is a start of. Chart platforms stamp a fill inside a candle with that
    candle's start, so its price has to be looked up in a candle of the same size."""
    stamps = [t[k] for t in trades for k in ("entry_time", "exit_time")]
    return next((iv for iv, s in reversed(STEPS.items()) if all(x % s == 0 for x in stamps)), "1m")


def _fetch(symbol: str, interval: str, start: float, end: float, max_bars: int) -> List[Dict[str, float]]:
    """Pages of 1,000 candles, four at a time: a year of 15m candles is 35 requests."""
    page = 1000 * STEPS[interval]
    with ThreadPoolExecutor(4) as pool:
        parts = pool.map(lambda s: fetch_range(symbol, interval, s, min(end, s + page - 1), max_bars=1000),
                         range(int(start), int(end) + 1, page))
        return [b for part in parts for b in part][:max_bars]


# ---------------------------------------------------------------------------------------------------- checks
def _match(times: np.ndarray, prices: np.ndarray, bars: Dict[str, np.ndarray], step: int) -> Tuple[np.ndarray, np.ndarray]:
    """(candle index or -1, price was inside that candle's range)."""
    i = np.searchsorted(bars["t"], times, side="right") - 1
    known = (i >= 0) & (times < bars["t"][np.maximum(i, 0)] + step)
    j = np.maximum(i, 0)
    inside = known & (prices >= bars["low"][j] * (1 - PRICE_TOL)) & (prices <= bars["high"][j] * (1 + PRICE_TOL))
    return np.where(known, i, -1), inside


def _better_tz(times, prices, bars, step, tz_minutes: int) -> Optional[int]:
    best = None
    for shift in range(-840, 841, 15):
        if shift == 0 or abs(tz_minutes + shift) > 840:
            continue
        t = times - shift * 60
        rank = (float(_match(t, prices, bars, step)[1].mean()), float((t % step == 0).mean()), -abs(shift))
        if best is None or rank > best[0]:
            best = (rank, tz_minutes + shift)
    return best[1] if best and best[0][0] >= MIN_MATCH else None


def _timing(side: np.ndarray, first: np.ndarray, last: np.ndarray, block: np.ndarray, fills: np.ndarray, opens: np.ndarray,
            fee: float, n_random: int, seed: int) -> Optional[Dict[str, Any]]:
    """Average trade against the same trades dropped at random: groups of overlapping trades keep their inner shape,
    are put in random order, and the idle candles between them are spread at random."""
    hold = np.maximum(1, last - first)
    k = int(block.max()) + 1
    start = np.full(k, np.iinfo(np.int64).max)
    stop = np.zeros(k, dtype=np.int64)
    np.minimum.at(start, block, first)
    np.maximum.at(stop, block, first + hold)
    size, offset = stop - start, first - start[block]
    begin, end = int(start.min()), int(stop.max())
    spare = end - begin - int(size.sum())
    if end >= len(opens) or spare < 0 or spare + k < 20:
        return None
    rng = np.random.default_rng(seed)
    draws = np.empty(n_random)
    for d in range(n_random):
        order = rng.permutation(k)
        cuts = np.sort(rng.choice(spare + k, k, replace=False, shuffle=False))
        at = np.empty(k, dtype=np.int64)
        at[order] = begin + cuts - np.arange(k) + np.concatenate(([0], np.cumsum(size[order])[:-1]))
        i = at[block] + offset
        draws[d] = net_return(side, opens[i + hold] / opens[i], fee).mean()
    at_opens = float(net_return(side, opens[first + hold] / opens[first], fee).mean())

    def p(x: float) -> float:
        return float((1 + (draws >= x).sum()) / (1 + n_random))
    p_fills, p_opens = p(float(fills.mean())), p(at_opens)
    return {"p": max(p_fills, p_opens), "p_fills": p_fills, "p_opens": p_opens, "average": float(fills.mean()),
            "average_at_opens": at_opens, "random_average": float(np.median(draws)), "random_draws": n_random}


def evaluate(parsed: Dict[str, Any], candles: Sequence[Dict[str, float]], interval: str, symbol: str, fee_bps: float = 10.0,
             variants: Optional[int] = None, n_random: int = 2000, seed: int = 11) -> Dict[str, Any]:
    """Run every check on the trades with these candles. Same input, same result."""
    from core.quant.validation import deflated_sharpe
    trades, step, fee = parsed["trades"], STEPS[interval], fee_bps / 10_000
    if not candles:
        raise ValueError("No candles for these dates")
    bars = {k: np.array([b[k] for b in candles], float) for k in ("open", "high", "low")}
    bars["t"] = np.array([b["open_time"] for b in candles], float)
    side = np.array([t["side"] for t in trades])
    t_in, t_out, p_in, p_out = (np.array([t[k] for t in trades], float) for k in ("entry_time", "exit_time", "entry", "exit"))
    notes: List[str] = []

    # 1. prices
    first, ok_in = _match(t_in, p_in, bars, step)
    last, ok_out = _match(t_out, p_out, bars, step)
    rate = float((ok_in.sum() + ok_out.sum()) / (2 * len(trades)))
    examples = []
    for idx, ok, when, px, what in ((first, ok_in, t_in, p_in, "entry"), (last, ok_out, t_out, p_out, "exit")):
        for i in np.flatnonzero(~ok & (idx >= 0))[:5]:
            examples.append({"row": trades[i]["row"], "what": what, "time": float(when[i]), "claimed": float(px[i]),
                             "market_low": float(bars["low"][idx[i]]), "market_high": float(bars["high"][idx[i]])})
    examples.sort(key=lambda e: e["row"])
    prices = {"pass": rate >= MIN_MATCH, "match_rate": rate, "fills": 2 * len(trades),
              "no_candle": int((first < 0).sum() + (last < 0).sum()), "examples": examples[:6], "try_tz_minutes": None}
    if not prices["pass"] and parsed["naive"]:
        prices["try_tz_minutes"] = _better_tz(np.concatenate([t_in, t_out]), np.concatenate([p_in, p_out]), bars, step,
                                              parsed["tz_minutes"])
    if prices["pass"] and rate < 1:
        notes.append(f"{round((1 - rate) * 2 * len(trades))} of {2 * len(trades)} fills are outside the market's range at the "
                     f"stated time; they were kept")

    # 2. costs
    ratio = p_out / p_in
    slots = max_open_at_once(trades)
    by_exit = np.argsort(t_out, kind="stable")

    def total(f: float) -> float:
        return float(_equity(net_return(side, ratio, f)[by_exit], slots)[-1] - 1)
    net = net_return(side, ratio, fee)
    curve = np.concatenate(([1.0], _equity(net[by_exit], slots)))
    lo, hi = 0.0, 0.2
    if total(0.0) > 0:
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if total(mid) > 0 else (lo, mid)
    wins, losses = net[net > 0], net[net <= 0]
    costs = {"pass": total(fee) > 0, "net_return": total(fee), "gross_return": total(0.0), "average_trade": float(net.mean())}

    # 3. enough separate trades
    block = _blocks(trades)
    separate = int(block[-1]) + 1
    sample = {"pass": separate >= MIN_TRADES, "independent": separate, "need": MIN_TRADES}

    # 4. timing
    inside_one = float((last == first).mean())
    usable = (first >= 0) & (last >= 0)
    timing: Dict[str, Any] = {"pass": None, "reason": None}
    if inside_one > 0.25:
        timing["reason"] = f"{inside_one:.0%} of the trades open and close inside one {interval} candle"
    elif prices["pass"]:
        _, group = np.unique(block[usable], return_inverse=True)
        res = _timing(side[usable], first[usable], last[usable], group, net[usable], bars["open"], fee, n_random, seed)
        if res:
            timing.update(res, **{"pass": res["p"] <= MAX_P})
            if res["p_fills"] <= MAX_P < res["p_opens"]:
                notes.append("The result comes from the claimed fill prices, not the timing: priced at candle opens, the same "
                             "trades do no better than random ones")
        else:
            timing["reason"] = "the trades fill almost the whole period, so there is no room to place them at random"
    else:
        timing["reason"] = "the prices do not match"

    # 5. later trades
    cut = max(1, int(round(len(trades) * (1 - LATER_SHARE))))
    early, later = (float(_equity(x, slots)[-1] - 1) if len(x) else 0.0 for x in (net[:cut], net[cut:]))
    fades = {"pass": later > 0, "first_return": early, "last_return": later, "split_at": float(t_in[min(cut, len(trades) - 1)])}

    # 6. versions tried
    per_block = np.bincount(block, weights=net / slots)

    def dsr(n: int) -> float:
        return float(deflated_sharpe(per_block, n)["dsr"])
    score = dsr(variants or 1)
    overfit = {"pass": score >= MIN_DSR, "dsr": score, "variants": variants,
               "holds_up_to": max((n for n in VERSION_STEPS if dsr(n) >= MIN_DSR), default=0)}

    ladder = [(prices["pass"], "PRICES_DONT_MATCH"), (costs["pass"], "LOSES_AFTER_COSTS"), (sample["pass"], "TOO_FEW_TRADES"),
              (timing["pass"] is not None, "INCONCLUSIVE"), (timing["pass"], "NO_BETTER_THAN_LUCK"), (fades["pass"], "FADES_LATER"),
              (overfit["pass"], "NOT_STRONG_ENOUGH")]
    verdict = next((name for ok, name in ladder if not ok), "PASSES_AUDIT")

    # the client's own profit column
    claims = {"rows": 0, "mismatched": 0}
    gross = net_return(side, ratio, 0.0)
    for i, t in enumerate(trades):
        if t["claimed"] is not None:
            claims["rows"] += 1
            claims["mismatched"] += not (min(net[i], gross[i]) - CLAIM_TOL <= t["claimed"] <= gross[i] + CLAIM_TOL)
    if claims["mismatched"]:
        notes.append(f"{claims['mismatched']} of {claims['rows']} claimed profits differ from what the listed prices give "
                     f"(leverage or partial exits can cause this); the audit uses the prices")
    if variants is None:
        notes.append("The client did not say how many versions of the strategy were tried. " +
                     (f"The record holds for up to about {overfit['holds_up_to']:,} versions" if overfit["holds_up_to"] else
                      "The record is too weak even if this was the only one"))
    if parsed["skipped"]:
        why = Counter(re.sub(r"'.*?'", "…", re.sub(r"row \d+", "an earlier row", s["reason"])) for s in parsed["skipped"])
        notes.append(f"{len(parsed['skipped'])} rows were not used: " + ", ".join(f"{r} ({n})" for r, n in why.most_common(4)))
    if parsed["other_symbols"]:
        notes.append("Trades on other coins were left out: " +
                     ", ".join(f"{s} ({n})" for s, n in sorted(parsed["other_symbols"].items(), key=lambda x: -x[1])[:6]))
    if slots > 1:
        notes.append(f"Up to {slots} trades were open at once, so each one gets 1/{slots} of the account and overlapping "
                     f"trades count as one piece of evidence")
    if (side < 0).any():
        notes.append("Short trades are checked on spot candles; funding and borrowing costs are not included")

    span = [i for i in (first.min(), last.max()) if i >= 0]
    market = float(bars["open"][last.max()] / bars["open"][max(0, first.min())] - 1) if span and last.max() >= 0 else None
    blob = "".join(f"{t['side']}|{t['entry_time']:.0f}|{t['exit_time']:.0f}|{t['entry']:.10g}|{t['exit']:.10g};" for t in trades)
    out = {"status": "OK", "symbol": symbol, "interval": interval, "fee_bps": fee_bps, "tz_minutes": parsed["tz_minutes"],
           "format": parsed["format"], "trades": len(trades), "longs": int((side > 0).sum()), "shorts": int((side < 0).sum()),
           "from": float(t_in.min()), "to": float(t_out.max()), "verdict": verdict, "headline": PLAIN[verdict][0],
           "plain": PLAIN[verdict][1],
           "checks": {"prices": prices, "costs": costs, "sample": sample, "timing": timing, "later": fades, "overfit": overfit},
           "break_even_bps": lo * 10_000, "buy_hold": market, "max_open": slots,
           "win_rate": float(len(wins) / len(net)), "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
           "max_drawdown": float((curve / np.maximum.accumulate(curve) - 1).min()), "median_hold_s": float(np.median(t_out - t_in)),
           "claims": claims, "notes": notes, "skipped": parsed["skipped"][:50], "not_tested": NOT_TESTED,
           "trades_hash": hashlib.sha256(blob.encode()).hexdigest()[:16], "data_hash": data_hash(candles)}
    return {**out, "rows": check_rows(out)}


def run(text: str, symbol: str, fee_bps: float = 10.0, tz_minutes: int = 0, variants: Optional[int] = None,
        interval: Optional[str] = None, fetch: Optional[Callable] = None, now: Optional[float] = None,
        progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    """Read the file, fetch the candles its trades need and evaluate."""
    parsed = parse_trades(text, symbol, tz_minutes)
    start, end = min(t["entry_time"] for t in parsed["trades"]), max(t["exit_time"] for t in parsed["trades"])
    if interval is None:
        interval = max(pick_interval(start, end, parsed["daily"]), chart_interval(parsed["trades"]), key=STEPS.get)
    step, now = STEPS[interval], now or time.time()
    progress(f"{interval} candles for {len(parsed['trades'])} trades")
    pad = 86400                                                    # room for a wrong time zone to be recognised
    try:
        c = (fetch or _fetch)(symbol, interval, start - pad, min(now, end + pad), max_bars=MAX_BARS + 2 * pad // step + 2)
    except RuntimeError:
        c = []
    c = [b for b in c if b["open_time"] + step <= now]             # closed candles only
    if not c:
        raise ValueError(f"Binance returned no candles for {symbol} on these dates. Check the coin name and the dates; "
                         f"if both are right, the connection may be down")
    progress("checking prices, costs, luck and versions tried")
    return evaluate(parsed, c, interval, symbol, fee_bps, variants)


# ---------------------------------------------------------------------------------------------------- report
def _pct(x: Optional[float], digits: int = 1) -> str:
    return "n/a" if x is None else f"{x * 100:+.{digits}f}%"


def _p(x: float) -> str:
    return f"{x * 100:.1f}%"


def _day(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d %b %Y")


def _span(seconds: float) -> str:
    for unit, size in (("days", 86400), ("hours", 3600), ("minutes", 60)):
        if seconds >= 2 * size:
            return f"{seconds / size:.0f} {unit}"
    return f"{seconds:.0f} seconds"


def check_rows(r: Dict[str, Any]) -> List[Tuple[str, Optional[bool], str]]:
    """(question, passed, finding) for each check, in plain words."""
    k = r["checks"]
    t, v = k["timing"], k["overfit"]
    if t["pass"] is None:
        timing = f"Not tested: {t['reason']}."
    else:
        timing = (f"Average trade {_pct(t['average'], 2)}, against {_pct(t['random_average'], 2)} for the same trades placed at "
                  f"random. {_p(t['p'])} of {t['random_draws']:,} random placements did as well; the limit is {MAX_P:.0%}.")
    versions = f"{v['variants']:,} version{'s' if v['variants'] != 1 else ''} tried" if v["variants"] else "Versions tried not stated"
    rows = [
        ("Do the prices match the market?", k["prices"]["pass"],
         f"{k['prices']['match_rate']:.0%} of {k['prices']['fills']:,} fills lie inside the {r['interval']} market range at the "
         f"stated time; at least {MIN_MATCH:.0%} must."),
        ("Does it make money after costs?", k["costs"]["pass"],
         f"{_pct(k['costs']['net_return'])} after {r['fee_bps']:g} bps per side ({_pct(k['costs']['gross_return'])} before). "
         f"It breaks even at {r['break_even_bps']:.0f} bps per side."),
        ("Are there enough trades?", k["sample"]["pass"],
         f"{k['sample']['independent']} separate trades; at least {k['sample']['need']} are needed."),
        ("Is it better than luck?", t["pass"], timing),
        ("Does it hold up later?", k["later"]["pass"],
         f"First 70% of the trades {_pct(k['later']['first_return'])}, last 30% {_pct(k['later']['last_return'])}."),
        ("Does it survive the number of versions tried?", v["pass"],
         f"{versions}. Confidence that the edge is real (deflated Sharpe): {v['dsr']:.0%}; at least {MIN_DSR:.0%} is needed."),
    ]
    if not k["prices"]["pass"]:                                    # the rest would only be judging made-up numbers
        rows[1:] = [(q, None, "Not judged, because the prices do not match.") for q, _, _ in rows[1:]]
    return rows


_CSS = """
@page{size:A4;margin:18mm}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:#14171a;font:15px/1.55 Charter,"Bitstream Charter","Iowan Old Style",Cambria,Georgia,serif}
main{max-width:720px;margin:0 auto;padding:48px 28px 64px}
header{display:flex;justify-content:space-between;gap:24px;border-bottom:2px solid #14171a;padding-bottom:10px;font-size:13px}
h1{font-size:34px;line-height:1.15;font-weight:600;letter-spacing:-.01em;margin:40px 0 10px;text-wrap:balance}
h2{font-size:17px;font-weight:600;margin:36px 0 8px}
.lead{font-size:18px;margin:0 0 6px;max-width:34em}
.meta{color:#55606b;margin:0}
table{width:100%;border-collapse:collapse;font-size:14px}
td{padding:9px 0;border-top:1px solid #cfd5da;vertical-align:top}
tr:last-child td{border-bottom:1px solid #cfd5da}
.checks td:first-child{width:34%;font-weight:600;padding-right:16px}
.checks td:nth-child(2){width:82px}
.facts td:first-child{color:#55606b;width:50%}
.facts td:last-child,.mono{font-family:"Cascadia Mono",Consolas,"SF Mono",Menlo,monospace;font-variant-numeric:tabular-nums}
.facts td:last-child{text-align:right;font-size:13px}
.pass{color:#0b6b3a}.fail{color:#a81e1e}.none{color:#6b5200}
.pass,.fail,.none{font-weight:600}
ul{margin:0;padding-left:18px}li{margin:4px 0}
footer{margin-top:40px;border-top:1px solid #cfd5da;padding-top:12px;font-size:12.5px;color:#55606b}
.mono{font-size:12px;overflow-wrap:anywhere}
tr,li{break-inside:avoid}h2{break-after:avoid}
@media(max-width:560px){.checks td{display:block;width:auto!important;border-top:0;padding:2px 0}
.checks td:first-child{border-top:1px solid #cfd5da;padding-top:10px}.checks td:last-child{padding-bottom:10px}}
@media print{main{padding:0;max-width:none}}
"""


def report_html(r: Dict[str, Any], label: str = "", made_at: Optional[float] = None) -> str:
    """One self-contained page for the client: no scripts, nothing loaded from outside, prints on A4."""
    e = html.escape
    states = {True: ("pass", "Pass"), False: ("fail", "Fail"), None: ("none", "Not tested")}
    checks = "".join(f'<tr><td>{e(q)}</td><td class="{states[ok][0]}">{states[ok][1]}</td><td>{e(text)}</td></tr>'
                     for q, ok, text in r["rows"])
    facts = [("Coin and candles", f"{r['symbol']} spot, {r['interval']}"), ("Trades (long / short)", f"{r['trades']:,} ({r['longs']:,} / {r['shorts']:,})"),
             ("Typical holding time", _span(r["median_hold_s"])), ("Winning trades", _p(r["win_rate"])),
             ("Profit factor", "n/a" if r["profit_factor"] is None else f"{r['profit_factor']:.2f}"),
             ("Largest fall, on closed trades", _pct(r["max_drawdown"])), ("Holding the coin from first to last trade", _pct(r["buy_hold"]))]
    fact_rows = "".join(f"<tr><td>{e(a)}</td><td>{e(b)}</td></tr>" for a, b in facts)
    bad = r["checks"]["prices"]["examples"] if not r["checks"]["prices"]["pass"] else []
    examples = ("<h2>Fills that do not match</h2><ul>" + "".join(
        f"<li>Row {x['row']}, {e(x['what'])} at {x['claimed']:g}: the market traded between {x['market_low']:g} and "
        f"{x['market_high']:g}.</li>" for x in bad) + "</ul>") if bad else ""
    notes = f"<h2>Notes</h2><ul>{''.join(f'<li>{e(n)}.</li>' for n in r['notes'])}</ul>" if r["notes"] else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Trade audit: {e(label or r['symbol'])}</title><style>{_CSS}</style></head><body><main>"
            f"<header><span>ZILLERS trade audit</span><span>{_day(made_at or time.time())}</span></header>"
            f"<h1>{e(r['headline'])}</h1><p class=\"lead\">{e(r['plain'])}</p>"
            f"<p class=\"meta\">{e(label) + ', ' if label else ''}{e(r['symbol'])}, {_day(r['from'])} to {_day(r['to'])}</p>"
            f'<h2>What was checked</h2><table class="checks">{checks}</table>{examples}'
            f'<h2>The trades</h2><table class="facts">{fact_rows}</table>{notes}'
            f"<h2>Not tested</h2><ul>{''.join(f'<li>{e(n)}</li>' for n in r['not_tested'])}</ul>"
            f"<footer><p>This is an independent statistical check of past trades. It is not investment advice or a recommendation to "
            f"trade, and past results do not predict future ones. Crypto products are unregulated and can be highly risky.</p>"
            f"<p class=\"mono\">trades {e(r['trades_hash'])} · candles {e(r['data_hash'])}</p></footer></main></body></html>")
