"""US macro events that move crypto: CPI, the jobs report and FOMC rate decisions.

Sources (public, no key):
  CPI (release 10) and Employment Situation (release 50): FRED's release calendar
      fred.stlouisfed.org/releases/calendar?rid=N&y=YEAR, times in US Central time.
      (BLS refuses automated clients that do not send personal contact details, so it is not used.)
  FOMC: the Federal Reserve's meeting calendar, federalreserve.gov/monetarypolicy/fomccalendars.htm;
      the decision is published at 2:00 pm Eastern on the last day of each meeting.

The calendar is cached in work/runtime/macro_calendar.json and refreshed every 12 hours in a
background thread, so reading it never waits on the network. A refresh that fails keeps the last
good file.

Entry blackout (MacroEventFilter, off unless ZILLERS_MACRO_BLACKOUT=1): no NEW long from
ZILLERS_MACRO_BEFORE_MIN (default 60) minutes before to ZILLERS_MACRO_AFTER_MIN (default 120)
minutes after an event. It can only block entries; open positions keep their stops and targets.
If the calendar cannot be loaded, the filter has no opinion (like the other market filters).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

CENTRAL, EASTERN = ZoneInfo("America/Chicago"), ZoneInfo("America/New_York")
FRED_CAL = "https://fred.stlouisfed.org/releases/calendar?rid={rid}&y={year}"
FOMC_CAL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
RELEASES = {10: ("CPI", "US CPI (inflation)"), 50: ("JOBS", "US jobs report (Employment Situation)")}
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"], 1)}
MONTH3 = {m[:3]: i for m, i in MONTHS.items()}
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "work" / "runtime" / "macro_calendar.json"
REFRESH_S = 12 * 3600.0


def _get(url: str, timeout: float = 20.0) -> str:
    req = Request(url, headers={"User-Agent": "ZILLERS-Terminal/1.0"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed public hosts
        return resp.read().decode("utf-8", "replace")


def parse_fred_calendar(html: str, kind: str, label: str) -> List[Dict[str, Any]]:
    """Release rows: a bold 'Weekday Month DD, YYYY' header followed by an 'h:mm am/pm' time (US Central)."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    out = []
    pat = (r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday) ([A-Z][a-z]+) (\d{1,2}), (\d{4})"
           r"(?: Updated)? (\d{1,2}):(\d{2}) (am|pm)")
    for mon, day, year, hh, mm, ap in re.findall(pat, text):
        if mon not in MONTHS:
            continue
        h = int(hh) % 12 + (12 if ap == "pm" else 0)
        local = datetime(int(year), MONTHS[mon], int(day), h, int(mm), tzinfo=CENTRAL)
        out.append({"kind": kind, "label": label, "time": local.astimezone(timezone.utc).timestamp(), "source": "FRED"})
    return out


def parse_fomc_calendar(html: str) -> List[Dict[str, Any]]:
    """Scheduled meetings per '<YEAR> FOMC Meetings' panel; decision at 14:00 Eastern on the last day."""
    out = []
    panels = re.split(r"(\d{4}) FOMC Meetings", html)
    for i in range(1, len(panels) - 1, 2):
        year, body = int(panels[i]), panels[i + 1]
        pairs = re.findall(r"fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<",
                           body, flags=re.S)
        for month_txt, date_txt in pairs:
            months = [m.strip() for m in month_txt.split("/")]
            days = re.findall(r"\d{1,2}", date_txt)
            nums = [MONTH3.get(m[:3].title()) for m in months]          # "January" or "Jan/Feb"
            if not days or None in nums or "notation" in date_txt.lower():
                continue
            last_month = nums[-1]
            last_year = year + 1 if last_month < nums[0] else year      # "Dec/Jan" ends next year
            local = datetime(last_year, last_month, int(days[-1]), 14, 0, tzinfo=EASTERN)
            out.append({"kind": "FOMC", "label": "FOMC rate decision" + (" + projections" if "*" in date_txt else ""),
                        "time": local.astimezone(timezone.utc).timestamp(), "source": "Federal Reserve"})
    return out


def fetch_events(now: Optional[float] = None, get: Callable[[str], str] = _get) -> List[Dict[str, Any]]:
    """Every CPI, jobs and FOMC event for this year and next. Raises if no source could be read."""
    year = datetime.fromtimestamp(now or time.time(), timezone.utc).year
    events, errors = [], []
    for rid, (kind, label) in RELEASES.items():
        for y in (year, year + 1):
            try:
                events += parse_fred_calendar(get(FRED_CAL.format(rid=rid, year=y)), kind, label)
            except Exception as exc:  # noqa: BLE001 - one source failing keeps the others
                errors.append(f"{kind} {y}: {type(exc).__name__}")
    try:
        events += parse_fomc_calendar(get(FOMC_CAL))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"FOMC: {type(exc).__name__}")
    if not events:
        raise RuntimeError("; ".join(errors) or "no events parsed")
    seen, unique = set(), []
    for e in sorted(events, key=lambda e: e["time"]):
        key = (e["kind"], int(e["time"]))
        if key not in seen:
            seen.add(key)
            unique.append(e)
    return unique


def _minutes(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


class MacroCalendar:
    def __init__(self, path: Optional[Path] = None, fetch: Callable[[], List[Dict[str, Any]]] = fetch_events,
                 refresh_s: float = REFRESH_S):
        self.path, self.fetch, self.refresh_s = Path(path or DEFAULT_PATH), fetch, refresh_s
        self._lock = threading.Lock()
        self._doc: Optional[Dict[str, Any]] = None
        self._worker: Optional[threading.Thread] = None

    def _load(self) -> Optional[Dict[str, Any]]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            return doc if isinstance(doc.get("events"), list) else None
        except (OSError, ValueError, AttributeError):
            return None

    def refresh(self) -> Dict[str, Any]:
        """Fetch now (blocking). On failure keep the previous calendar and record the error."""
        try:
            doc = {"fetched_at": time.time(), "events": self.fetch(), "error": None}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(doc), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass
        except Exception as exc:  # noqa: BLE001
            old = self._doc or self._load() or {"fetched_at": 0.0, "events": []}
            doc = {**old, "error": f"{type(exc).__name__}: {exc}"[:200], "attempted_at": time.time()}
        with self._lock:
            self._doc = doc
        return doc

    def doc(self, block: bool = False) -> Dict[str, Any]:
        """Current calendar; starts a background refresh when it is older than refresh_s."""
        with self._lock:
            if self._doc is None:
                self._doc = self._load()
            doc = self._doc
            last = max((doc or {}).get("fetched_at", 0.0), (doc or {}).get("attempted_at", 0.0))
            stale = doc is None or time.time() - last > self.refresh_s
            busy = self._worker is not None and self._worker.is_alive()
            if stale and not busy and not (block and doc is None):
                self._worker = threading.Thread(target=self.refresh, daemon=True, name="macro-calendar")
                self._worker.start()
        if doc is None and block:
            return self.refresh()
        return doc or {"fetched_at": 0.0, "events": [], "error": "loading"}

    def window(self) -> tuple:
        return _minutes("ZILLERS_MACRO_BEFORE_MIN", 60), _minutes("ZILLERS_MACRO_AFTER_MIN", 120)

    def active_event(self, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """The event whose blackout window contains `now`, if any."""
        now = time.time() if now is None else now
        before, after = self.window()
        for e in self.doc().get("events", []):
            if e["time"] - before * 60 <= now <= e["time"] + after * 60:
                return e
        return None

    def status(self, now: Optional[float] = None, upcoming: int = 8, block: bool = True) -> Dict[str, Any]:
        now = time.time() if now is None else now
        doc = self.doc(block=block)
        before, after = self.window()
        nxt = [e for e in doc.get("events", []) if e["time"] + after * 60 >= now][:upcoming]
        active = self.active_event(now)
        return {"status": "OK" if doc.get("events") else "UNAVAILABLE", "now": now, "fetched_at": doc.get("fetched_at"),
                "error": doc.get("error"), "upcoming": nxt, "active": active,
                "blackout": {"enabled": os.environ.get("ZILLERS_MACRO_BLACKOUT", "0") == "1",
                             "before_min": before, "after_min": after, "blocking_now": active is not None},
                "method": __doc__.split("Sources", 1)[1].strip()}


_shared: Optional[MacroCalendar] = None
_shared_lock = threading.Lock()


def shared_calendar() -> MacroCalendar:
    """One calendar per process (the dashboard and the risk filter share the cached file)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = MacroCalendar()
        return _shared


def describe(event: Dict[str, Any], now: float) -> str:
    at = datetime.fromtimestamp(event["time"], timezone.utc)
    mins = int(round((event["time"] - now) / 60))
    when = f"in {mins} min" if mins > 0 else f"{-mins} min ago" if mins < 0 else "now"
    return f"{event['label']} at {at:%Y-%m-%d %H:%M} UTC ({when})"
