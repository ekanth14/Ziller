"""Public prices and the US calendar for ZILLERS Terminal. No account, no key, and only the hosts listed here."""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, NamedTuple, Optional
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://data-api.binance.vision/api/v3/"
# FRED leaves a request hanging when it has no Accept line or pretends to be a browser
HEADERS = {"User-Agent": "trading-terminal/1.0", "Accept": "*/*"}
HOSTS = {"data-api.binance.vision", "www.federalreserve.gov", "fred.stlouisfed.org"}
COINS_MS = 15_000             # the list of all coins is 1-2 MB, so every panel shares one copy for this long
QUIET_MS = 60_000             # Binance said "too many requests": ask nothing for a minute


class NotAllowed(ValueError):
    """An address outside the fixed list."""


class Offline(RuntimeError):
    """No answer from the internet, and nothing recent to show instead."""


def _check(url: str) -> None:
    u = urlsplit(url)
    if u.scheme != "https" or u.hostname not in HOSTS or u.port not in (None, 443) or u.username:
        raise NotAllowed("this address is not on the list")


class _SameHosts(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, timeout: float = 10.0) -> bytes:
    _check(url)
    with build_opener(_SameHosts).open(Request(url, headers=HEADERS), timeout=timeout) as r:
        return r.read(16_000_000)


def fetch_json(url: str) -> Any:
    return json.loads(fetch(url))


def fetch_text(url: str) -> str:
    return fetch(url, 20.0).decode("utf-8", "replace")


class Answer(NamedTuple):
    data: Any
    at: int                   # when it was fetched, ms
    old: bool                 # the newest try failed, so this is an earlier answer


class Market:
    def __init__(self, get: Callable[[str], Any] = fetch_json, now: Callable[[], int] = lambda: int(time.time() * 1000)):
        self._get, self.now = get, now
        self._kept: Dict[str, Answer] = {}
        self._locks: Dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self._quiet_until = 0

    def ask(self, path: str) -> Any:
        """One request, no memory."""
        if self.now() < self._quiet_until:
            raise Offline("Binance asked for a pause; prices come back within a minute")
        try:
            return self._get(API + path)
        except HTTPError as exc:
            if exc.code in (418, 429):
                self._quiet_until = self.now() + QUIET_MS
            raise Offline("no answer from the internet") from exc
        except (OSError, ValueError) as exc:
            raise Offline("no answer from the internet") from exc

    def read(self, path: str, keep_ms: int, shape: Callable[[Any], Any] = lambda x: x, fresh: bool = False) -> Answer:
        """The answer to `path`, shared by everyone who asks within `keep_ms`. `fresh` never accepts an old one."""
        with self._guard:
            lock = self._locks.setdefault(path, threading.Lock())
        with lock:
            kept = self._kept.get(path)
            if kept and not fresh and self.now() - kept.at < keep_ms:
                return kept._replace(old=False)
            try:
                answer = Answer(shape(self.ask(path)), self.now(), False)
            except Offline:
                if fresh or kept is None:
                    raise
                return kept._replace(old=True)
            with self._guard:
                self._kept[path] = answer
                if len(self._kept) > 200:
                    del self._kept[min(self._kept, key=lambda k: self._kept[k].at)]
            return answer

    # -------------------------------------------------------------- what the panels use
    def all_coins(self) -> Answer:
        def shape(rows):
            out = {}
            for r in rows:
                last, first = float(r["lastPrice"]), float(r["openPrice"])
                if r["symbol"].endswith("USDT") and int(r["count"]) > 0 and last > 0:        # the rest stopped trading
                    out[r["symbol"]] = {"price": last, "change": last / first - 1 if first else 0.0,
                                        "high": float(r["highPrice"]), "low": float(r["lowPrice"]),
                                        "volume": float(r["quoteVolume"])}
            return out
        return self.read("ticker/24hr?type=MINI", COINS_MS, shape)

    def coins(self) -> Dict[str, Dict[str, float]]:
        return self.all_coins().data

    def book(self, symbol: str, limit: int = 100, fresh: bool = False) -> Answer:
        def shape(d):
            return {side: [(float(p), float(q)) for p, q in d[side]] for side in ("bids", "asks")}
        return self.read(f"depth?symbol={symbol}&limit={limit}", 1_500, shape, fresh)

    def trades(self, symbol: str) -> Answer:
        def shape(rows):
            return [{"time": r["T"], "price": float(r["p"]), "qty": float(r["q"]), "side": "SELL" if r["m"] else "BUY"}
                    for r in reversed(rows)]
        return self.read(f"aggTrades?symbol={symbol}&limit=60", 1_500, shape)

    def candles(self, symbol: str, interval: str, limit: int) -> Answer:
        def shape(rows):
            return [[r[0], *(float(x) for x in r[1:6])] for r in rows]
        return self.read(f"klines?symbol={symbol}&interval={interval}&limit={limit}", 8_000, shape)

    def minutes(self, symbol: str, start: int) -> List[Any]:
        """Up to 1,000 one-minute candles from `start`: (open time, open, high, low, close, close time)."""
        rows = self.ask(f"klines?symbol={symbol}&interval=1m&startTime={start}&limit=1000")
        return [(r[0], *(float(x) for x in r[1:5]), r[6]) for r in rows]


# ------------------------------------------------------------------ the US calendar
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def us_time(year: int, month: int, day: int, hour: int, minute: int, zone: str) -> float:
    """Seconds UTC of a US wall-clock time. Written out here because Windows has no time zone files for Python."""
    def sunday(m, nth):
        first = datetime(year, m, 1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1), hours=2)
    local = datetime(year, month, day, hour, minute)
    summer = sunday(3, 2) <= local < sunday(11, 1)
    behind = {"ET": 5, "CT": 6}[zone] - summer
    return (local + timedelta(hours=behind)).replace(tzinfo=timezone.utc).timestamp()


def _releases(html: str, label: str) -> List[Dict[str, Any]]:
    """FRED's release calendar: 'Tuesday January 13, 2026 7:30 am', US Central time."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    out = []
    for mon, day, year, hh, mm, half in re.findall(
            r"day ([A-Z][a-z]+) (\d{1,2}), (\d{4})(?: Updated)? (\d{1,2}):(\d{2}) (am|pm)", text):
        if mon[:3].lower() in MONTHS:
            out.append({"label": label, "time": us_time(int(year), MONTHS[mon[:3].lower()], int(day),
                                                        int(hh) % 12 + 12 * (half == "pm"), int(mm), "CT")})
    return out


def _meetings(html: str, label: str) -> List[Dict[str, Any]]:
    """The Federal Reserve's page: the decision comes at 2 pm Eastern on the last day of a meeting."""
    parts, out = re.split(r"(\d{4}) FOMC Meetings", html), []
    for year, body in zip(parts[1::2], parts[2::2]):
        for months, days in re.findall(r"fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>.*?"
                                       r"fomc-meeting__date[^>]*>([^<]+)<", body, flags=re.S):
            names = [MONTHS.get(m.strip()[:3].lower()) for m in months.split("/")]
            numbers = re.findall(r"\d{1,2}", days)
            if numbers and None not in names and "notation" not in days.lower():
                out.append({"label": label, "time": us_time(int(year) + (names[-1] < names[0]), names[-1],
                                                            int(numbers[-1]), 14, 0, "ET")})
    return out


class Calendar:
    """US events that move crypto. The pages can take 20 s, so they load in the background."""
    FRED = "https://fred.stlouisfed.org/releases/calendar?rid={rid}&y={year}"
    FED = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

    def __init__(self, get: Callable[[str], str] = fetch_text, now: Callable[[], int] = lambda: int(time.time() * 1000)):
        self._get, self.now = get, now
        self._events: Dict[str, List[Dict[str, Any]]] = {}
        self._missing: List[str] = []
        self._next, self._busy = 0, threading.Lock()

    def start(self) -> None:
        if self.now() >= self._next and not self._busy.locked():
            threading.Thread(target=self._run, daemon=True, name="calendar").start()

    def _run(self) -> None:
        if self._busy.acquire(blocking=False):
            try:
                self.load()
            finally:
                self._busy.release()

    def load(self) -> None:
        today = datetime.fromtimestamp(self.now() / 1000, timezone.utc)
        years = [today.year] + [today.year + 1] * (today.month >= 11)

        def fred(rid, label):
            def go():
                found, failed = [], None
                for y in years:
                    try:
                        found += _releases(self._get(self.FRED.format(rid=rid, year=y)), label)
                    except (OSError, ValueError) as exc:
                        failed = exc
                if not found:
                    raise OSError("no dates found") from failed
                return found
            return go
        sources = {"inflation": fred(10, "US inflation (CPI)"), "jobs": fred(50, "US jobs report"),
                   "interest rates": lambda: _meetings(self._get(self.FED), "US interest rate decision")}

        def one(name):
            try:
                self._events[name] = sources[name]()                           # shown at once, without waiting for the others
            except (OSError, ValueError):
                pass                                                           # keep what an earlier try found
        with ThreadPoolExecutor(len(sources)) as pool:
            list(pool.map(one, sources))
        self._missing = missing = [n for n in sources if not self._events.get(n)]
        self._next = self.now() + (600_000 if missing else 12 * 3_600_000)

    def doc(self) -> Dict[str, Any]:
        now = self.now() / 1000
        rows = sorted((e for part in list(self._events.values()) for e in part if e["time"] > now), key=lambda e: e["time"])
        late = [n for n, part in list(self._events.items()) if part and all(e["time"] <= now for e in part)]
        return {"events": rows[:20], "missing": list(self._missing), "unpublished": late, "loading": self._next == 0 or self._busy.locked()}
