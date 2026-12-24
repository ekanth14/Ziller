"""The account as the phone shows it: the open trades and the results, read from the files ZILLERS writes. The dashboard sends
them while it runs; while it is closed, the phone link (phone_link/link.py) reads them itself."""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from cryptoscope.desk.live_view import PriceCache, open_trades
from cryptoscope.desk.pnl import build_short
from cryptoscope.execution import paper_capital
from cryptoscope.fx.rate_service import FxRateService

EVERY_S = 4.0               # the link program asks every second while the app is open
WAIT_S = 2.0                # and waits four seconds for an answer
KEPT_S = 90.0               # how long books that were read before may still go out


class PhoneBooks:
    def __init__(self, trades: Callable[[], List[Tuple[str, str, Optional[float]]]], pnl: Callable[[], Dict[str, Any]],
                 every: float = EVERY_S, clock: Callable[[], float] = time.monotonic):
        self.trades, self.pnl, self.every, self.clock = trades, pnl, every, clock
        self._known: Tuple[Optional[List[list]], Optional[Dict[str, Any]]] = (None, None)
        self._at, self._reader, self._lock = -math.inf, None, threading.Lock()

    @classmethod
    def of_account(cls, runtime: Path, prices: PriceCache, fx: FxRateService, every: float = EVERY_S) -> "PhoneBooks":
        """The account in the folder `runtime`, with the numbers of the LIVE and the P&L page."""
        capital = Path(runtime) / paper_capital.FILE.name

        def pnl() -> Dict[str, Any]:
            rate = fx.get_rate("INR")["rate"] or (paper_capital.load(capital) or {}).get("usd_inr")
            return build_short(runtime, prices.prices, paper_capital.capital_usdt(capital), since=paper_capital.account_start(capital),
                               rate=rate)
        return cls(lambda: open_trades(runtime, prices, since=paper_capital.account_start(capital)), pnl, every)

    def state(self) -> Dict[str, Any]:
        """The part of the phone's status that is about the account, None for what is not known. Prices and the exchange rate
        come over the network: when they are slow, the books read just before go out, because a status that comes late looks
        like a closed ZILLERS on the phone."""
        with self._lock:
            if self._reader is None and self.clock() - self._at >= self.every:
                self._reader = threading.Thread(target=self._read, daemon=True, name="phone-books")
                self._reader.start()
            reader = self._reader
        if reader:
            reader.join(WAIT_S)
        with self._lock:
            trades, pnl = self._known if self.clock() - self._at < KEPT_S else (None, None)
        return {"open": trades, "open_n": None if trades is None else len(trades), "pnl": pnl}

    def _read(self) -> None:
        def known(read):
            try:
                return read()
            except Exception:
                return None
        books = known(self._worst_first), known(lambda: self.pnl())
        with self._lock:
            self._known, self._at, self._reader = books, self.clock(), None

    def _worst_first(self) -> List[list]:
        """[coin, mode, result in %] of every open trade."""
        trades = sorted(self.trades(), key=lambda t: (t[2] is None, t[2] or 0.0))
        return [[s.removesuffix("USDT"), m, None if r is None else round(r * 100, 2)] for s, m, r in trades]
