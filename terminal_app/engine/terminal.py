"""The command line of ZILLERS Terminal: "BTC GP" in, one panel's data out. The window only draws what comes back.

An order takes two steps. A BUY or SELL line makes a ticket; the ticket can be used once, for a minute, and is filled at
the live price of that moment, or not at all when the price moved too far.
"""
from __future__ import annotations

import difflib
import itertools
import json
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Container, Dict, List, NamedTuple, Optional, Tuple

from .account import Account, Refused
from .market import Calendar, Market, Offline, fetch_json

MIN = 60_000
TICKET_MS = 60_000
START = 10_000.0
WATCH = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
INTERVALS = {"1M": ("1m", "1 minute"), "5M": ("5m", "5 minutes"), "15M": ("15m", "15 minutes"), "1H": ("1h", "1 hour"),
             "4H": ("4h", "4 hours"), "1D": ("1d", "1 day"), "1W": ("1w", "1 week")}


class Problem(ValueError):
    """Something the person typed or asked for cannot be done. The message is shown as it is."""


class Code(NamedTuple):
    what: str
    example: str
    coin: bool = False        # the code is about one coin
    every: Optional[int] = None                                            # how often the panel asks again, ms


CODES: Dict[str, Code] = {
    "GP": Code("Price chart", "BTC GP 4H", True, 10_000),
    "DES": Code("Coin details", "ETH DES", True, 15_000),
    "BOOK": Code("Live order book", "BTC BOOK", True, 2_000),
    "TAS": Code("Last trades", "BTC TAS", True, 2_000),
    "HP": Code("Price history by day", "SOL HP", True),
    "COMP": Code("Compare two coins", "ETH COMP BTC", True),
    "MOST": Code("Biggest movers", "MOST VOL", every=15_000),
    "EQS": Code("Search coins by price, change or volume", "EQS CHG>5 VOL>10", every=15_000),
    "W": Code("Watchlist", "W ADD SOL", every=15_000),
    "ECO": Code("US events that move crypto", "ECO", every=10_000),
    "BUY": Code("Buy ticket", "BTC BUY 50 @ 45000", True),
    "SELL": Code("Sell ticket", "BTC SELL ALL STOP 44000", True),
    "BLTR": Code("Waiting orders and past trades", "BLTR", every=10_000),
    "PORT": Code("Positions, cash and profit", "PORT", every=15_000),
    "RESET": Code("Start again with a new amount", "RESET 5000"),
    "HELP": Code("Every code", "HELP"),
}


# ------------------------------------------------------------------ reading the line
def symbol(word: str) -> Optional[str]:
    if not re.fullmatch(r"[A-Z0-9]{1,20}", word) or not re.search(r"[A-Z]", word):
        return None
    return word if word.endswith("USDT") and len(word) > 4 else word + "USDT"


def parse(text: str, coin: Optional[str], coins: Container[str]) -> Tuple[str, str, List[str]]:
    """(code, coin, the rest). Some names are both a code and a coin (W, COMP): "W GP" is the coin, "W" the code."""
    words = (text or "").upper().split()
    if not words or not re.fullmatch(r"[A-Z0-9]{1,20}", words[0]):
        raise Problem("type a coin and a code, for example BTC GP. HELP lists every code")

    def known(word):
        s = symbol(word)
        return s if s and (not coins or s in coins) else None
    first, second, here = words[0], words[1] if len(words) > 1 else "", coin or WATCH[0]
    if second in CODES and CODES[second].coin and known(first) and (coins or first not in CODES):
        return second, known(first), words[2:]
    if first in CODES:
        rest = words[1:]
        if coins and rest and CODES[first].coin and first != "COMP" and known(rest[0]):
            return first, known(rest[0]), rest[1:]
        return first, here, rest
    if known(first):
        if not second:
            return "GP", known(first), []
        if second in CODES:
            return second, known(first), words[2:]
        raise Problem(f"{second[:20]} is not a code. HELP lists every code")
    near = difflib.get_close_matches(first, [c[:-4] for c in coins], 3, 0.5)
    raise Problem(f"{first} is not a coin or a code" + (f". Did you mean {' or '.join(near)}?" if near else ". Try HELP"))


def number(word: str) -> Optional[float]:
    if not re.fullmatch(r"\$?(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?", word) or not re.search(r"\d", word):
        return None
    x = float(word.replace("$", "").replace(",", ""))
    return x if x > 0 and math.isfinite(x) else None


def order_args(args: List[str], coin: str) -> Dict[str, Any]:
    """'50' dollars, '0.5 BTC' coins, 'ALL' or '25%', then nothing, '@ 90' (limit) or 'STOP 90'. Never a guess."""
    words = " ".join(args).replace("@", " @ ").split()
    base = coin[:-4]
    help_ = Problem(f"say how much: 50 is 50 dollars, 0.5 {base} is half a coin, ALL is everything. "
                    f"Add @ 90 for a limit or STOP 90 for a stop")
    if not words:
        raise help_
    out: Dict[str, Any] = {}
    amount, rest = words[0], words[1:]
    if amount == "ALL":
        out["share"] = 1.0
    elif amount.endswith("%"):
        share = number(amount[:-1])
        if not share or share > 100:
            raise help_
        out["share"] = share / 100
    else:
        x = number(amount)
        if x is None:
            raise help_
        if rest and rest[0] == base:
            out["qty"], rest = x, rest[1:]
        else:
            out["usd"] = x
    if rest:
        price = number(rest[1]) if len(rest) == 2 else None
        if rest[0] not in ("@", "LIMIT", "STOP") or price is None:
            raise help_
        out.update(kind="STOP" if rest[0] == "STOP" else "LIMIT", price=price)
    return out


def _returns(rows: List[List[float]]) -> List[float]:
    return [math.log(b[4] / a[4]) for a, b in zip(rows, rows[1:]) if a[4] > 0 and b[4] > 0]


def _correlation(a: List[float], b: List[float]) -> Optional[float]:
    n = min(len(a), len(b))
    if n < 10:
        return None
    a, b = a[-n:], b[-n:]
    ma, mb = sum(a) / n, sum(b) / n
    va, vb = sum((x - ma) ** 2 for x in a), sum((x - mb) ** 2 for x in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb) if va > 1e-18 and vb > 1e-18 else None


# ------------------------------------------------------------------ the terminal
class Terminal:
    def __init__(self, folder: Path, get: Callable[[str], Any] = fetch_json,
                 now: Callable[[], int] = lambda: int(time.time() * 1000)):
        self.folder, self.now = Path(folder), now
        self.market = Market(get, now)
        self.calendar = Calendar(now=now)
        self.account = Account(self.folder / "practice.db", now=now, start=START)
        self._tickets: Dict[int, Dict[str, Any]] = {}
        self._ids, self._lock = itertools.count(1), threading.Lock()

    def close(self) -> None:
        self.account.close()

    def _known(self) -> Container[str]:
        try:
            return self.market.coins()
        except Exception:                                  # noqa: BLE001 - without the list, any name is tried as it is
            return ()

    def run(self, text: str, coin: Optional[str]) -> Dict[str, Any]:
        """One command line -> what its panel shows."""
        coins = self._known()
        code, coin, args = parse(text, coin, coins)
        try:
            view = getattr(self, "_" + code.lower())(coin, args)
        except (Offline, Refused) as exc:
            raise Problem(str(exc)) from exc
        return {"code": code, "coin": coin, "what": CODES[code].what, "every": CODES[code].every, "old": False,
                "at": self.now(), "title": CODES[code].what, **view}

    def act(self, do: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        """The steps that change the practice account. Each one follows something the person just saw."""
        try:
            if do == "order":
                return self._order(msg.get("ticket"))
            if do == "cancel":
                self.account.cancel(msg.get("order"))
                return {"done": {"cancelled": msg.get("order")}}
            if do == "reset":
                self.account.reset(msg.get("amount"))
                with self._lock:
                    self._tickets.clear()
                return {"done": {"reset": msg.get("amount")}}
        except Refused as exc:
            raise Problem(str(exc)) from exc
        raise Problem("the terminal does not know this action")

    # -------------------------------------------------------------- one coin
    def _gp(self, coin, args):
        pick = args[0] if args else "1H"
        if pick not in INTERVALS:
            raise Problem("choose a chart of " + ", ".join(INTERVALS))
        a = self.market.candles(coin, INTERVALS[pick][0], 300)
        return {"title": f"{coin[:-4]} price, {INTERVALS[pick][1]}", "candles": a.data, "interval": pick,
                "intervals": list(INTERVALS), "at": a.at, "old": a.old}

    def _des(self, coin, args):
        day, book, month = self.market.all_coins(), self.market.book(coin), self.market.candles(coin, "1d", 31)
        c, bids, asks, rows = day.data.get(coin), book.data["bids"], book.data["asks"], month.data
        if not c or not rows:
            raise Problem(f"{coin[:-4]} is not trading right now")
        r = _returns(rows)
        mean = sum(r) / len(r) if r else 0.0
        swing = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1) * 365) if len(r) > 1 else None
        spread = asks[0][0] / bids[0][0] - 1 if bids and asks else None
        return {"title": f"{coin[:-4]} details", "at": day.at, "old": day.old or book.old or month.old,
                "facts": {**c, "spread": spread, "month_high": max(x[2] for x in rows), "month_low": min(x[3] for x in rows),
                          "month_change": rows[-1][4] / rows[0][1] - 1 if rows[0][1] else None, "swing": swing,
                          "place": 1 + sum(x["volume"] > c["volume"] for x in day.data.values()), "of": len(day.data)}}

    def _book(self, coin, args):
        a = self.market.book(coin)
        bids, asks = a.data["bids"][:20], a.data["asks"][:20]
        near = sum(p * q for p, q in bids), sum(p * q for p, q in asks)
        return {"title": f"{coin[:-4]} order book", "bids": bids, "asks": asks, "at": a.at, "old": a.old,
                "buyers": near[0] / sum(near) if sum(near) else None}

    def _tas(self, coin, args):
        a = self.market.trades(coin)
        return {"title": f"{coin[:-4]} last trades", "trades": a.data, "at": a.at, "old": a.old}

    def _hp(self, coin, args):
        a = self.market.candles(coin, "1d", 61)
        rows = [{"time": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5] * r[4],
                 "change": r[4] / p[4] - 1 if p[4] else None} for p, r in zip(a.data, a.data[1:])]
        return {"title": f"{coin[:-4]} by day", "rows": rows[::-1], "at": a.at, "old": a.old}

    def _comp(self, coin, args):
        other = symbol(args[0]) if args else "ETHUSDT" if coin == "BTCUSDT" else "BTCUSDT"
        coins = self._known()
        if not other or (coins and other not in coins):
            raise Problem(f"{(args or [''])[0][:20]} is not a coin")
        a, b = self.market.candles(coin, "1d", 90), self.market.candles(other, "1d", 90)
        n = min(len(a.data), len(b.data))
        if n < 2:
            raise Problem("there is not enough history to compare")
        lines = [[[r[0], r[4] / rows[0][4] - 1] for r in rows] for rows in (a.data[-n:], b.data[-n:])]
        return {"title": f"{coin[:-4]} against {other[:-4]}, 90 days", "names": [coin, other], "lines": lines,
                "together": _correlation(_returns(a.data[-n:]), _returns(b.data[-n:])),
                "at": min(a.at, b.at), "old": a.old or b.old}

    # -------------------------------------------------------------- all coins
    def _rows(self, symbols, coins) -> List[Dict[str, Any]]:
        blank = {"price": None, "change": None, "high": None, "low": None, "volume": None}
        return [{"symbol": s, **coins.get(s, blank)} for s in symbols]

    def _most(self, coin, args):
        a = self.market.all_coins()
        big = [s for s, c in a.data.items() if c["volume"] >= 1_000_000]
        if args and args[0] == "VOL":
            top = sorted(big, key=lambda s: -a.data[s]["volume"])[:30]
            return {"title": "Most traded coins, 24 hours", "rows": self._rows(top, a.data), "at": a.at, "old": a.old}
        order = sorted(big, key=lambda s: -a.data[s]["change"])
        return {"title": "Biggest movers, 24 hours", "rows": self._rows(order[:15], a.data),
                "down": self._rows([s for s in order[::-1][:15] if s not in order[:15]], a.data), "at": a.at, "old": a.old}

    def _eqs(self, coin, args):
        a, tests = self.market.all_coins(), []
        read = {"PX": lambda c: c["price"], "CHG": lambda c: c["change"] * 100, "VOL": lambda c: c["volume"] / 1e6,
                "RNG": lambda c: (c["high"] / c["low"] - 1) * 100 if c["low"] else 0.0}
        for word in args or ["VOL>10"]:
            m = re.fullmatch(r"(PX|CHG|VOL|RNG)([<>])(-?\d+(?:\.\d+)?)", word)
            if not m:
                raise Problem("write filters like EQS PX<1 CHG>5 VOL>10 (volume in millions, change and RNG in percent)")
            tests.append((read[m[1]], m[2], float(m[3])))
        hits = [s for s, c in a.data.items() if all(f(c) > x if sign == ">" else f(c) < x for f, sign, x in tests)]
        hits.sort(key=lambda s: -a.data[s]["volume"])
        return {"title": f"{len(hits)} coins with {' '.join(args or ['VOL>10'])}", "rows": self._rows(hits[:60], a.data),
                "at": a.at, "old": a.old}

    def _w(self, coin, args):
        path, a = self.folder / "watch.json", self.market.all_coins()
        with self._lock:
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                saved = [s for s in saved if isinstance(s, str) and symbol(s) == s]
            except (OSError, ValueError, TypeError):
                saved = list(WATCH)
            if args:
                s = symbol(args[1]) if len(args) == 2 and args[0] in ("ADD", "DEL") else None
                if not s:
                    raise Problem("write W ADD SOL or W DEL SOL")
                if args[0] == "ADD" and s not in a.data:
                    raise Problem(f"{args[1][:20]} is not a coin")
                saved = [x for x in saved if x != s] + ([s] if args[0] == "ADD" else [])
                if len(saved) > 60:
                    raise Problem("the watchlist is full: 60 coins")
                part = path.with_suffix(".new")
                part.write_text(json.dumps(saved), encoding="utf-8")
                part.replace(path)
        return {"title": "Watchlist", "rows": self._rows(saved, a.data), "at": a.at, "old": a.old, "again": "W"}

    def _eco(self, coin, args):
        self.calendar.start()
        return {"title": "US events that move crypto", **self.calendar.doc()}

    # -------------------------------------------------------------- the practice account
    def _ticket(self, side, coin, args):
        want = order_args(args, coin)
        share = want.pop("share", None)
        if share:
            s = self.account.state({})
            if side == "BUY":
                want["usd"] = max(0.0, s["free"]) * share
            else:
                held = next((p["qty"] for p in s["positions"] if p["symbol"] == coin), 0.0)
                want["qty"] = (held - sum(o["qty"] for o in s["orders"] if o["symbol"] == coin and o["side"] == "SELL")) * share
            if not want.get("usd", 0) > 0 and not want.get("qty", 0) > 0:
                raise Problem("you have no free cash" if side == "BUY" else f"you have no {coin[:-4]} that is free to sell")
        a = self.market.book(coin, 500, fresh=True)
        t = self.account.ticket(side, coin, a.data, **want)
        with self._lock:
            t["id"] = next(self._ids)
            self._tickets[t["id"]] = {"side": side, "coin": coin, "want": want, "price": t["price"], "until": self.now() + TICKET_MS}
            for old in [i for i, x in self._tickets.items() if x["until"] < self.now()]:
                del self._tickets[old]
        return {"title": f"{side.title()} {coin[:-4]}", "ticket": t, "free": self.account.state({})["free"], "at": a.at}

    def _buy(self, coin, args):
        return self._ticket("BUY", coin, args)

    def _sell(self, coin, args):
        return self._ticket("SELL", coin, args)

    def _order(self, ticket_id) -> Dict[str, Any]:
        with self._lock:
            t = self._tickets.pop(ticket_id, None) if isinstance(ticket_id, int) else None      # used once, whatever happens
        if t is None or t["until"] < self.now():
            raise Problem("this ticket is used or older than a minute. Type the order again")
        try:
            book = self.market.book(t["coin"], 500, fresh=True).data
        except Offline as exc:
            raise Problem("there is no live price right now, so nothing was ordered") from exc
        return {"done": self.account.order(t["side"], t["coin"], book, seen=t["price"], **t["want"])}

    def _money(self) -> Dict[str, Any]:
        try:
            a = self.market.all_coins()
            prices, at, old = {s: c["price"] for s, c in a.data.items()}, a.at, a.old
        except Offline:
            prices, at, old = {}, self.now(), True
        return {**self.account.state(prices), "at": at, "old": old}

    def _port(self, coin, args):
        return {"title": "My practice account", **self._money()}

    def _bltr(self, coin, args):
        return {"title": "Orders and trades", "orders": self.account.state({})["orders"], "fills": self.account.history()}

    def _reset(self, coin, args):
        amount = number(args[0]) if args else START
        if amount is None or len(args) > 1 or not 10 <= amount <= 1e9:
            raise Problem("write RESET 5000 with an amount from 10 to 1,000,000,000 dollars")
        return {"title": "Start again", "confirm": {"reset": amount}}

    def _help(self, coin, args):
        return {"title": "Every code", "codes": [{"code": k, "what": c.what, "example": c.example} for k, c in CODES.items()]}

    # -------------------------------------------------------------- waiting orders
    def check_waiting(self) -> List[Dict[str, Any]]:
        """Fill waiting orders from finished minutes since the last look, also those that passed while the app was closed."""
        done: List[Dict[str, Any]] = []
        for coin, seen in self.account.waiting().items():
            start = (seen // MIN + 1) * MIN
            try:
                while start + MIN <= self.now() and coin in self.account.waiting():
                    rows = self.market.minutes(coin, start)
                    done += self.account.candles(coin, [r[:5] for r in rows if r[5] < self.now()])
                    if len(rows) < 1000:
                        break
                    start = rows[-1][0] + MIN
            except Offline:
                continue                                   # the next look starts where this one stopped
        return done
