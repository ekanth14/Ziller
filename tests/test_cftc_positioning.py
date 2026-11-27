"""CFTC positioning summary: net, % of open interest, weekly change, 52-week percentile, caching."""
from cryptoscope.desk.cftc_positioning import CftcPositioning, summarize


def _row(date, lev_long, lev_short, oi=1000, am_long=300, am_short=100):
    return {"report_date_as_yyyy_mm_dd": f"{date}T00:00:00.000", "open_interest_all": str(oi),
            "lev_money_positions_long": str(lev_long), "lev_money_positions_short": str(lev_short),
            "asset_mgr_positions_long": str(am_long), "asset_mgr_positions_short": str(am_short),
            "change_in_open_interest_all": "-8"}


def test_summary_net_pct_change_and_percentile():
    rows = [_row("2026-11-17", 200, 500), _row("2026-11-10", 200, 400), _row("2026-11-03", 300, 300)]
    s = summarize(rows, units=5)
    lev = {g["key"]: g for g in s["groups"]}["leveraged_funds"]
    assert s["report_date"] == "2026-11-17" and s["open_interest_coins"] == 5000
    assert lev["net"] == -300 and lev["net_coins"] == -1500 and lev["net_pct_oi"] == -0.3
    assert lev["chg_1w"] == -100 and lev["pct_52w"] == 0.0          # most short of the three weeks
    assert lev["history"] == [0, -200, -300]                          # oldest first for charts
    am = {g["key"]: g for g in s["groups"]}["asset_managers"]
    assert am["net"] == 200 and am["pct_52w"] == 0.5                  # unchanged: ties sit in the middle


def test_snapshot_caches_and_survives_an_outage():
    calls = {"n": 0, "fail": False}

    def fetch(code):
        calls["n"] += 1
        if calls["fail"]:
            raise TimeoutError
        return [_row("2026-11-17", 200, 500), _row("2026-11-10", 200, 400)]
    p = CftcPositioning(fetch=fetch, ttl=3600)
    a = p.snapshot()
    assert a["status"] == "OK" and set(a["contracts"]) == {"BTC", "ETH"}
    p.snapshot()
    assert calls["n"] == 2                                            # second call served from cache
    p._cache = (0.0, p._cache[1])                                     # expire it
    calls["fail"] = True
    b = p.snapshot()
    assert b["status"] == "STALE" and b["contracts"]["BTC"]["report_date"] == "2026-11-17"


def test_snapshot_reports_unavailable_without_cache():
    def fetch(code):
        raise OSError
    s = CftcPositioning(fetch=fetch).snapshot()
    assert s["status"] == "UNAVAILABLE" and s["contracts"]["ETH"]["status"] == "UNAVAILABLE"
