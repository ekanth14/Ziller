"""CME Bitcoin and Ether futures positioning from the CFTC Commitments of Traders report.

Source: CFTC Traders in Financial Futures, futures only (publicreporting.cftc.gov dataset gpe5-46if),
a free public API with no key. Positions are as of Tuesday and published the following Friday.

Per contract and per trader group (dealers, asset managers, leveraged funds, other reportables,
non-reportables):
  net         = long - short contracts (spreads excluded)
  net_pct_oi  = net / open interest
  chg_1w      = this week's net - last week's net
  pct_52w     = percentile of this week's net within the last 52 weeks (0 = most short, 1 = most long)
Leveraged funds (hedge funds, CTAs) are the usual "speculator" read; asset managers are the slower,
mostly long institutional money. Cash-and-carry basis trades make leveraged funds structurally net
short CME crypto futures, so the percentile against their own history says more than the sign.

Analytics only: nothing here feeds sizing, entries or exits.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DATASET = "https://publicreporting.cftc.gov/resource/gpe5-46if.json"
CONTRACTS = {
    "BTC": {"code": "133741", "name": "Bitcoin (CME)", "units": 5.0},
    "ETH": {"code": "146021", "name": "Ether (CME)", "units": 50.0},
}
GROUPS = (
    ("dealers", "Dealers", "dealer_positions_long_all", "dealer_positions_short_all"),
    ("asset_managers", "Asset managers", "asset_mgr_positions_long", "asset_mgr_positions_short"),
    ("leveraged_funds", "Leveraged funds", "lev_money_positions_long", "lev_money_positions_short"),
    ("other_reportables", "Other reportables", "other_rept_positions_long", "other_rept_positions_short"),
    ("non_reportables", "Non-reportables", "nonrept_positions_long_all", "nonrept_positions_short_all"),
)


def fetch_reports(code: str, weeks: int = 53, timeout: float = 20.0) -> List[Dict[str, Any]]:
    """Newest-first weekly rows for one CFTC contract code."""
    q = urlencode({"cftc_contract_market_code": code, "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": weeks})
    req = Request(f"{DATASET}?{q}", headers={"User-Agent": "ZILLERS-Terminal/1.0"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed public government host
        return json.loads(resp.read().decode("utf-8"))


def _num(row: Dict[str, Any], key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _percentile(value: float, history: List[float]) -> Optional[float]:
    if len(history) < 2:
        return None
    below = sum(h < value for h in history)
    equal = sum(h == value for h in history)
    return round((below + 0.5 * (equal - 1)) / (len(history) - 1), 4)


def summarize(rows: List[Dict[str, Any]], units: float = 1.0) -> Dict[str, Any]:
    """Positioning summary from newest-first weekly rows (see module docstring)."""
    if not rows:
        return {"status": "EMPTY"}
    rows = sorted(rows, key=lambda r: r.get("report_date_as_yyyy_mm_dd", ""), reverse=True)
    latest, prev = rows[0], rows[1] if len(rows) > 1 else None
    oi = _num(latest, "open_interest_all")
    groups = []
    for key, label, lk, sk in GROUPS:
        nets = [_num(r, lk) - _num(r, sk) for r in rows[:52]]
        net = nets[0]
        groups.append({
            "key": key, "label": label, "long": _num(latest, lk), "short": _num(latest, sk), "net": net,
            "net_coins": net * units, "net_pct_oi": round(net / oi, 4) if oi else None,
            "chg_1w": (net - (_num(prev, lk) - _num(prev, sk))) if prev else None,
            "pct_52w": _percentile(net, nets), "history": list(reversed(nets)),
        })
    return {"status": "OK", "report_date": latest.get("report_date_as_yyyy_mm_dd", "")[:10],
            "open_interest": oi, "open_interest_coins": oi * units,
            "oi_chg_1w": _num(latest, "change_in_open_interest_all"), "weeks": min(len(rows), 52),
            "dates": [r.get("report_date_as_yyyy_mm_dd", "")[:10] for r in reversed(rows[:52])], "groups": groups}


class CftcPositioning:
    """Cached CFTC positioning for the CONTRACTS above (default refresh every 6 h)."""

    def __init__(self, fetch: Callable[[str], List[Dict[str, Any]]] = fetch_reports, ttl: float = 6 * 3600.0):
        self.fetch, self.ttl = fetch, ttl
        self._lock = threading.Lock()
        self._cache: Optional[tuple] = None

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            if self._cache and time.time() - self._cache[0] < self.ttl:
                return self._cache[1]
        out: Dict[str, Any] = {}
        errors = 0
        for asset, c in CONTRACTS.items():
            try:
                out[asset] = {"name": c["name"], "units": c["units"], **summarize(self.fetch(c["code"]), c["units"])}
            except Exception as exc:  # one contract failing never hides the other
                errors += 1
                out[asset] = {"name": c["name"], "status": "UNAVAILABLE", "error": type(exc).__name__}
        result = {"status": "OK" if errors < len(CONTRACTS) else "UNAVAILABLE", "contracts": out,
                  "source": "CFTC Traders in Financial Futures (futures only)", "generated_at": time.time(),
                  "method": __doc__.split("Per contract", 1)[1].split("Analytics only", 1)[0].strip()}
        with self._lock:
            if result["status"] == "OK":
                self._cache = (time.time(), result)
            elif self._cache:                       # outage: keep serving the last good report, retry in 5 min
                self._cache = (time.time() - self.ttl + 300.0, self._cache[1])
                return {**self._cache[1], "status": "STALE"}
        return result
