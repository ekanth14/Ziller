"""The practice account of ZILLERS Terminal: real prices, practice money, spot and long only.

The fills are the only record of what happened; cash, positions and profit are worked out from them, so they can never
disagree. Market orders walk the live order book. Waiting orders fill from finished 1-minute candles that began after
the order, so nothing is missed while the app is closed.
"""
from __future__ import annotations

import math
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

FEE = 0.001                   # Binance spot, per side, without discounts
STOP_SLIPPAGE = 0.0005        # a stop sells at the market, a little below its price
MIN_ORDER = 5.0               # USDT, the smallest order Binance takes on most pairs
MOVED = 0.005                 # a price this much worse than the ticket is shown again instead of filled
DUST = 1e-9

SCHEMA = """
create table if not exists accounts(id integer primary key, start real not null, opened integer not null);
create table if not exists orders(id integer primary key, account integer not null, symbol text not null, side text not null,
    kind text not null, qty real not null, price real not null, status text not null, placed integer not null,
    seen integer not null);
create table if not exists fills(id integer primary key, account integer not null, order_id integer not null,
    symbol text not null, side text not null, qty real not null, price real not null, fee real not null,
    realised real not null, time integer not null);
"""


class Refused(ValueError):
    """An order that cannot be done. The message is written for the person at the screen."""


def _positive(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def _walk(levels: Sequence[Tuple[float, float]], within: Callable[[float], bool], qty: Optional[float],
          value: Optional[float]) -> Optional[Tuple[float, float]]:
    """(quantity, value) after taking `qty` coins, or coins worth `value`, from the order book; None when it is too thin."""
    got = worth = 0.0
    left = qty if qty is not None else value
    for price, size in levels:
        if not within(price):
            break
        enough = left if qty is not None else left / price
        take = min(size, enough)
        got, worth = got + take, worth + take * price
        if size >= enough:
            return got, worth
        left -= take if qty is not None else take * price
    return None


class Account:
    def __init__(self, path: Path, now: Callable[[], int] = lambda: int(time.time() * 1000), start: float = 10_000.0):
        self.now, self._lock = now, threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        if self._db.execute("select 1 from accounts").fetchone() is None:
            self._open(start)
        self._load()

    # -------------------------------------------------------------- records
    def _open(self, start: float) -> None:
        with self._db:
            self._db.execute("insert into accounts(start, opened) values(?, ?)", (float(start), self.now()))

    def _load(self) -> None:
        row = self._db.execute("select * from accounts order by id desc limit 1").fetchone()
        self.id, self.start = row["id"], row["start"]
        self._cash, self._realised = self.start, 0.0
        self._held: Dict[str, List[float]] = {}                            # symbol -> [quantity, what it cost with fees]
        for f in self._db.execute("select * from fills where account = ? order by id", (self.id,)):
            self._apply(f["side"], f["symbol"], f["qty"], f["price"], f["fee"])
        self._waiting = {o["id"]: dict(o) for o in self._db.execute(
            "select * from orders where account = ? and status = 'WAITING' order by id", (self.id,))}

    def _apply(self, side: str, symbol: str, qty: float, price: float, fee: float) -> float:
        """Book one fill in memory; returns the profit it realised."""
        held = self._held.setdefault(symbol, [0.0, 0.0])
        if side == "BUY":
            cost = qty * price + fee
            self._cash -= cost
            held[0], held[1] = held[0] + qty, held[1] + cost
            return 0.0
        cost = held[1] * min(1.0, qty / held[0])
        net = qty * price - fee
        self._cash += net
        self._realised += net - cost
        held[0], held[1] = held[0] - qty, held[1] - cost
        if held[0] <= DUST:
            del self._held[symbol]
        return net - cost

    def _fill(self, order: Dict[str, Any], price: float) -> Dict[str, Any]:
        """Record one fill of a whole order (inside a transaction)."""
        fee = order["qty"] * price * FEE
        realised = self._apply(order["side"], order["symbol"], order["qty"], price, fee)
        self._db.execute("insert into fills(account, order_id, symbol, side, qty, price, fee, realised, time) "
                         "values(?,?,?,?,?,?,?,?,?)", (self.id, order["id"], order["symbol"], order["side"], order["qty"],
                                                       price, fee, realised, self.now()))
        self._db.execute("update orders set status = 'FILLED' where id = ?", (order["id"],))
        return {"id": order["id"], "symbol": order["symbol"], "side": order["side"], "kind": order["kind"],
                "qty": order["qty"], "price": price, "fee": fee, "realised": realised}

    def close(self) -> None:
        self._db.close()

    # -------------------------------------------------------------- what is free
    def _free_cash(self) -> float:
        return self._cash - sum(o["qty"] * o["price"] * (1 + FEE) for o in self._waiting.values() if o["side"] == "BUY")

    def _free_coins(self, symbol: str) -> float:
        held = self._held.get(symbol, (0.0,))[0]
        return held - sum(o["qty"] for o in self._waiting.values() if o["side"] == "SELL" and o["symbol"] == symbol)

    # -------------------------------------------------------------- orders
    def ticket(self, side: str, symbol: str, book: Dict[str, Any], qty: Optional[float] = None, usd: Optional[float] = None,
               kind: str = "MARKET", price: Optional[float] = None) -> Dict[str, Any]:
        """What an order would cost right now. Raises Refused when it cannot be done; changes nothing."""
        with self._lock:
            return self._ticket(side, symbol, book, qty, usd, kind, price)

    def _ticket(self, side, symbol, book, qty, usd, kind, price) -> Dict[str, Any]:
        buy = side == "BUY"
        if side not in ("BUY", "SELL"):
            raise Refused("the side must be BUY or SELL")
        if not re.fullmatch(r"[A-Z0-9]{2,20}", symbol or ""):
            raise Refused("this is not a coin")
        if kind not in ("MARKET", "LIMIT", "STOP"):
            raise Refused("the order must be MARKET, LIMIT or STOP")
        if (qty is None) == (usd is None) or not _positive(qty if usd is None else usd):
            raise Refused("give one amount above zero, in coins or in dollars")
        if kind == "STOP" and buy:
            raise Refused("a stop order can only sell")
        if kind != "MARKET":
            if not _positive(price):
                raise Refused("give a price above zero for this order")
            if qty is None:
                qty, usd = usd / price / ((1 + FEE) if buy else 1), None
        free = self._free_coins(symbol)
        if not buy and qty is not None:
            qty = self._sellable(symbol, qty, free)

        levels = book.get("asks" if buy else "bids") or []
        if kind == "STOP":
            if not levels:
                raise Refused("there is no price for this coin right now")
            if price >= levels[0][0]:
                raise Refused(f"the stop must be below the current price of {levels[0][0]:g}")
            taken = None
        else:
            value = None if usd is None else usd / (1 + FEE) if buy else usd
            within = (lambda p: True) if kind == "MARKET" else (lambda p: p <= price) if buy else (lambda p: p >= price)
            taken = _walk(levels, within, qty, value)
            if taken is None and kind == "MARKET":
                raise Refused("the order book is too thin for this size")
        if taken:
            qty, value = taken
            if not buy:
                self._sellable(symbol, qty, free)
            fills_at = value / qty
        else:
            value, fills_at = qty * price, price

        whole = not buy and qty >= self._held[symbol][0] - DUST
        if value < MIN_ORDER and not whole:
            raise Refused(f"${value:.2f} is below the minimum order of ${MIN_ORDER:.0f}")
        fee = value * FEE
        total = value + fee if buy else value - fee
        if buy and total > self._free_cash() + DUST:
            raise Refused(f"not enough free cash: this needs ${total:,.2f} and you have ${max(0.0, self._free_cash()):,.2f}")
        return {"side": side, "symbol": symbol, "kind": kind, "qty": qty, "price": fills_at, "value": value, "fee": fee,
                "total": total, "status": "FILLED" if taken else "WAITING"}

    def _sellable(self, symbol: str, qty: float, free: float) -> float:
        if qty > free + DUST * max(1.0, free):
            raise Refused(f"you hold {max(0.0, free):g} {symbol} that is free to sell")
        return free if abs(qty - free) <= DUST * max(1.0, free) else qty

    def order(self, side: str, symbol: str, book: Dict[str, Any], qty: Optional[float] = None, usd: Optional[float] = None,
              kind: str = "MARKET", price: Optional[float] = None, seen: Optional[float] = None) -> Dict[str, Any]:
        """Place an order. `seen` is the price on the ticket the person agreed to."""
        with self._lock:
            t = self._ticket(side, symbol, book, qty, usd, kind, price)
            if seen and t["status"] == "FILLED":
                worse = t["price"] / seen - 1 if side == "BUY" else 1 - t["price"] / seen
                if worse > MOVED:
                    raise Refused(f"the price moved from {seen:g} to {t['price']:g}: check the new ticket")
            placed = self.now()
            with self._db:
                t["id"] = self._db.execute(
                    "insert into orders(account, symbol, side, kind, qty, price, status, placed, seen) values(?,?,?,?,?,?,?,?,?)",
                    (self.id, symbol, side, kind, t["qty"], t["price"], t["status"], placed, placed)).lastrowid
                if t["status"] == "FILLED":
                    self._fill(t, t["price"])
            if t["status"] == "WAITING":
                self._waiting[t["id"]] = {"id": t["id"], "account": self.id, "symbol": symbol, "side": side, "kind": kind,
                                          "qty": t["qty"], "price": t["price"], "status": "WAITING", "placed": placed,
                                          "seen": placed}
            return t

    def cancel(self, order_id: int) -> None:
        with self._lock:
            if order_id not in self._waiting:
                raise Refused(f"order {order_id} is not waiting")
            with self._db:
                self._db.execute("update orders set status = 'CANCELLED' where id = ?", (order_id,))
            del self._waiting[order_id]

    def candles(self, symbol: str, rows: Iterable[Tuple[int, float, float, float, float]]) -> List[Dict[str, Any]]:
        """Check the waiting orders against FINISHED 1-minute candles (open time in ms, open, high, low, close)."""
        done: List[Dict[str, Any]] = []
        with self._lock, self._db:
            mine = [o for o in self._waiting.values() if o["symbol"] == symbol]
            for start, open_, high, low, _close in sorted(rows):
                for o in mine:
                    if o["id"] not in self._waiting or start <= o["seen"]:
                        continue
                    o["seen"] = start
                    price = None
                    if o["kind"] == "STOP":
                        if low <= o["price"]:
                            price = min(open_, o["price"]) * (1 - STOP_SLIPPAGE)
                    elif o["side"] == "BUY" and low <= o["price"]:
                        price = min(open_, o["price"])
                    elif o["side"] == "SELL" and high >= o["price"]:
                        price = max(open_, o["price"])
                    if price is not None:
                        del self._waiting[o["id"]]
                        done.append(self._fill(o, price))
            self._db.executemany("update orders set seen = ? where id = ?",
                                 [(o["seen"], o["id"]) for o in mine if o["id"] in self._waiting])
        return done

    # -------------------------------------------------------------- what the screen shows
    def waiting(self) -> Dict[str, int]:
        """Coins with waiting orders -> the time up to which their candles were checked."""
        with self._lock:
            out: Dict[str, int] = {}
            for o in self._waiting.values():
                out[o["symbol"]] = min(o["seen"], out.get(o["symbol"], o["seen"]))
            return out

    def state(self, prices: Dict[str, float]) -> Dict[str, Any]:
        with self._lock:
            positions, equity = [], self._cash
            for symbol, (qty, cost) in sorted(self._held.items()):
                price = prices.get(symbol)
                value = qty * price if price else None
                equity = None if equity is None or value is None else equity + value
                positions.append({"symbol": symbol, "qty": qty, "avg": cost / qty, "price": price, "value": value,
                                  "pnl": None if value is None else value - cost,
                                  "pnl_pct": None if value is None else value / cost - 1})
            return {"start": self.start, "cash": self._cash, "free": self._free_cash(), "realised": self._realised,
                    "equity": equity, "positions": positions, "orders": [dict(o) for o in self._waiting.values()]}

    def history(self, all_accounts: bool = False, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "select * from fills where account = ? or ? order by id desc limit ?", (self.id, all_accounts, limit))]

    def reset(self, start: float) -> None:
        """Begin a new account. Waiting orders are cancelled; the old trades stay in the file."""
        if not _positive(start):
            raise Refused("give a starting amount above zero")
        with self._lock:
            with self._db:
                self._db.execute("update orders set status = 'CANCELLED' where account = ? and status = 'WAITING'", (self.id,))
            self._open(start)
            self._load()
