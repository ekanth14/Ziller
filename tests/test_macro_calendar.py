"""Macro calendar parsing (FRED, Federal Reserve), the entry-blackout window and the veto-only filter."""
from datetime import datetime, timezone

from cryptoscope.desk import macro_calendar as mc
from cryptoscope.quant import market_filters as mf

FRED_HTML = """
<tr class="odd"><td colspan="2"><span style="font-weight: bold;">Tuesday November 10, 2026</span>
<span style="float: right; font-weight: bold;">Updated</span></td></tr>
<tr><td nowrap>  7:30 am  </td><td><a href="/release?rid=10">Consumer Price Index</a></td></tr>
<tr class="odd"><td colspan="2"><span style="font-weight: bold;">Thursday December 10, 2026</span></td></tr>
<tr><td nowrap>  7:30 am  </td><td><a href="/release?rid=10">Consumer Price Index</a></td></tr>
"""

FOMC_HTML = """
<h4><a id="1">2026 FOMC Meetings</a></h4>
<div class="fomc-meeting__month col"><strong>January</strong></div><div class="fomc-meeting__date col">27-28</div>
<div class="fomc-meeting__month col"><strong>June</strong></div><div class="fomc-meeting__date col">16-17*</div>
<div class="fomc-meeting__month col"><strong>August</strong></div><div class="fomc-meeting__date col">6 (notation vote)</div>
<h4><a id="2">2023 FOMC Meetings</a></h4>
<div class="fomc-meeting__month col"><strong>Jan/Feb</strong></div><div class="fomc-meeting__date col">31-1</div>
"""


def _utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def test_fred_times_are_us_central_converted_to_utc():
    ev = mc.parse_fred_calendar(FRED_HTML, "CPI", "US CPI")
    assert [_utc(e["time"]).isoformat() for e in ev] == ["2026-11-10T13:30:00+00:00", "2026-12-10T13:30:00+00:00"]
    assert all(e["kind"] == "CPI" for e in ev)


def test_fomc_decision_is_2pm_eastern_on_the_last_day_with_dst():
    ev = mc.parse_fomc_calendar(FOMC_HTML)
    got = {_utc(e["time"]).isoformat(): e["label"] for e in ev}
    assert got == {"2026-01-28T19:00:00+00:00": "FOMC rate decision",                 # EST: 14:00 = 19:00 UTC
                   "2026-06-17T18:00:00+00:00": "FOMC rate decision + projections",   # EDT: 14:00 = 18:00 UTC
                   "2023-02-01T19:00:00+00:00": "FOMC rate decision"}                 # Jan/Feb meeting, notation vote skipped


def test_fetch_events_merges_sources_and_survives_one_failing():
    def get(url):
        if "rid=50" in url:
            raise TimeoutError
        return FOMC_HTML if "federalreserve" in url else FRED_HTML
    ev = mc.fetch_events(now=datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp(), get=get)
    kinds = [e["kind"] for e in ev]
    assert kinds.count("CPI") == 2 and kinds.count("FOMC") == 3 and "JOBS" not in kinds   # duplicates from y+1 removed
    assert ev == sorted(ev, key=lambda e: e["time"])


def _calendar(tmp_path, events, monkeypatch, before=60, after=120):
    monkeypatch.setenv("ZILLERS_MACRO_BEFORE_MIN", str(before))
    monkeypatch.setenv("ZILLERS_MACRO_AFTER_MIN", str(after))
    cal = mc.MacroCalendar(path=tmp_path / "macro.json", fetch=lambda: events)
    cal.refresh()
    return cal


def test_blackout_window_and_filter_veto(tmp_path, monkeypatch):
    t = 1_800_000_000.0
    cal = _calendar(tmp_path, [{"kind": "CPI", "label": "US CPI (inflation)", "time": t, "source": "FRED"}], monkeypatch)
    assert cal.active_event(t - 61 * 60) is None
    assert cal.active_event(t - 59 * 60)["kind"] == "CPI"
    assert cal.active_event(t + 119 * 60) is not None and cal.active_event(t + 121 * 60) is None
    f = mf.MacroEventFilter(calendar=cal, clock=lambda: t - 30 * 60)
    why = f.veto("SOLUSDT")
    assert why.startswith("MACRO_EVENT: US CPI (inflation)") and "in 30 min" in why
    assert mf.MacroEventFilter(calendar=cal, clock=lambda: t + 3 * 3600).veto("SOLUSDT") is None


def test_failed_refresh_keeps_last_good_calendar_and_file(tmp_path, monkeypatch):
    t = 1_800_000_000.0
    cal = _calendar(tmp_path, [{"kind": "FOMC", "label": "FOMC", "time": t, "source": "Fed"}], monkeypatch)
    cal.fetch = lambda: (_ for _ in ()).throw(TimeoutError("down"))
    doc = cal.refresh()
    assert doc["events"][0]["kind"] == "FOMC" and doc["error"].startswith("TimeoutError")
    fresh = mc.MacroCalendar(path=tmp_path / "macro.json", fetch=lambda: [])   # a restart reads the cached file
    assert fresh.active_event(t)["kind"] == "FOMC"


def test_no_calendar_means_no_opinion(tmp_path):
    cal = mc.MacroCalendar(path=tmp_path / "none.json", fetch=lambda: (_ for _ in ()).throw(OSError()))
    cal.refresh()
    assert mf.MacroEventFilter(calendar=cal).veto("BTCUSDT") is None


def test_filter_is_off_by_default_and_opt_in(monkeypatch):
    monkeypatch.delenv("ZILLERS_MACRO_BLACKOUT", raising=False)
    monkeypatch.setenv("ZILLERS_FUNDING_FILTER", "0")
    assert "macro" not in mf.default_filters()
    monkeypatch.setenv("ZILLERS_MACRO_BLACKOUT", "1")
    monkeypatch.setattr(mc, "_shared", mc.MacroCalendar(fetch=lambda: []))
    assert isinstance(mf.default_filters()["macro"], mf.MacroEventFilter)


def test_status_lists_upcoming_and_blackout_settings(tmp_path, monkeypatch):
    t = 1_800_000_000.0
    events = [{"kind": k, "label": k, "time": t + i * 86400, "source": "x"} for i, k in enumerate(["CPI", "JOBS", "FOMC"])]
    cal = _calendar(tmp_path, events, monkeypatch)
    monkeypatch.setenv("ZILLERS_MACRO_BLACKOUT", "1")
    s = cal.status(now=t + 3 * 3600)
    assert [e["kind"] for e in s["upcoming"]] == ["JOBS", "FOMC"] and s["active"] is None
    assert s["blackout"] == {"enabled": True, "before_min": 60, "after_min": 120, "blocking_now": False}
