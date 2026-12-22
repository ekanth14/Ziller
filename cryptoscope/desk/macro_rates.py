"""US Treasury yield curve (Bloomberg YCRV) and dollar exchange rates (Bloomberg FXIP), from free official sources.

  yield curve   U.S. Treasury daily par yield curve CSV (home.treasury.gov, no key): 1 month to 30 years, today
                vs ~1 month ago, the 2s10s and 3m10y spreads (negative = inverted), and the day's change
  currencies    Frankfurter (api.frankfurter.dev, European Central Bank reference rates, no key): USD against EUR, JPY,
                GBP, CNY, CHF and INR, with the change over ~1 month

Why a crypto desk shows them: real yields and the dollar are the two macro prices crypto most often trades against
(higher yields / stronger dollar = tighter liquidity). Context only: nothing here feeds a trade.
"""
from __future__ import annotations

import csv
import io
import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.request import Request, urlopen

TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
            "{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv")
FRANKFURTER = "https://api.frankfurter.dev/v1"
TENORS = ("1 Mo", "3 Mo", "6 Mo", "1 Yr", "2 Yr", "3 Yr", "5 Yr", "7 Yr", "10 Yr", "20 Yr", "30 Yr")
FX = ("EUR", "JPY", "GBP", "CNY", "CHF", "INR")
_CACHE: Dict[str, Any] = {}


def _get(url: str, timeout: float = 15.0) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "ZILLERS-Macro/1.0"}), timeout=timeout) as r:  # noqa: S310
        return r.read()


def parse_curve_csv(text: str) -> List[Dict[str, Any]]:
    """Rows newest first: {'date': 'YYYY-MM-DD', 'yields': {tenor: percent}} (missing tenors left out)."""
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        try:
            d = datetime.strptime(r["Date"], "%m/%d/%Y").date().isoformat()
        except (KeyError, ValueError):
            continue
        ys = {}
        for t in TENORS:
            try:
                ys[t] = float(r[t])
            except (KeyError, TypeError, ValueError):
                continue
        if ys:
            rows.append({"date": d, "yields": ys})
    rows.sort(key=lambda x: x["date"], reverse=True)
    return rows


def curve(get: Callable[[str], bytes] = _get, today: Optional[date] = None) -> Dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    rows = parse_curve_csv(get(TREASURY.format(year=today.year)).decode("utf-8", "replace"))
    if len(rows) < 22 or today.month == 1:          # early January: last year's rows give the month-ago curve
        try:
            rows += parse_curve_csv(get(TREASURY.format(year=today.year - 1)).decode("utf-8", "replace"))
        except Exception:
            pass
    if not rows:
        raise ValueError("no Treasury yield curve rows")
    now, prev = rows[0], rows[1] if len(rows) > 1 else rows[0]
    month = next((r for r in rows if r["date"] <= (date.fromisoformat(now["date"]) - timedelta(days=30)).isoformat()), rows[-1])
    y = now["yields"]

    def spread(a, b, ys=y):
        return round((ys[b] - ys[a]) * 100, 1) if a in ys and b in ys else None
    s2s10, s3m10 = spread("2 Yr", "10 Yr"), spread("3 Mo", "10 Yr")
    return {"date": now["date"], "month_ago_date": month["date"], "tenors": [t for t in TENORS if t in y],
            "yields": y, "month_ago": month["yields"],
            "change_1d_bp": {t: round((y[t] - prev["yields"][t]) * 100, 1) for t in y if t in prev["yields"]},
            "spread_2s10s_bp": s2s10, "spread_3m10y_bp": s3m10,
            "spread_2s10s_month_ago_bp": spread("2 Yr", "10 Yr", month["yields"]),
            "inverted": bool((s2s10 is not None and s2s10 < 0) or (s3m10 is not None and s3m10 < 0))}


def currencies(get: Callable[[str], bytes] = _get, today: Optional[date] = None) -> Dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    sym = ",".join(FX)
    now = json.loads(get(f"{FRANKFURTER}/latest?base=USD&symbols={sym}"))
    then_day = (today - timedelta(days=30)).isoformat()
    then = json.loads(get(f"{FRANKFURTER}/{then_day}?base=USD&symbols={sym}"))
    rows = []
    for c in FX:
        a, b = (now.get("rates") or {}).get(c), (then.get("rates") or {}).get(c)
        if a:
            # USD per unit up = dollar stronger against that currency
            rows.append({"ccy": c, "per_usd": a, "month_ago": b, "usd_change_1m": round(a / b - 1, 5) if b else None})
    moves = [r["usd_change_1m"] for r in rows if r["usd_change_1m"] is not None]
    return {"date": now.get("date"), "month_ago_date": then.get("date"), "rates": rows,
            "usd_broad_1m": round(sum(moves) / len(moves), 5) if moves else None}


def snapshot(get: Callable[[str], bytes] = _get, ttl: float = 3600.0) -> Dict[str, Any]:
    hit = _CACHE.get("snap")
    if hit and time.time() - hit[0] < ttl and get is _get:
        return hit[1]
    out: Dict[str, Any] = {"status": "OK", "at": time.time(), "method": __doc__}
    for name, fn in (("curve", curve), ("fx", currencies)):
        try:
            out[name] = fn(get)
        except Exception as err:
            out[name] = {"error": type(err).__name__ + ": " + str(err)[:100]}
    if get is _get:
        _CACHE["snap"] = (time.time(), out)
    return out
