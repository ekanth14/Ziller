"""Funding is quoted per settlement interval, and more than half of Binance's perpetuals settle every 4 hours."""
import pytest

from cryptoscope.desk.market_structure import MarketStructure
from cryptoscope.quant.market_filters import FundingFilter


def _structure(interval, rate="0.0003"):
    def get(url):
        if "premiumIndex" in url:
            return {"lastFundingRate": rate, "markPrice": "10", "indexPrice": "10", "nextFundingTime": 1_800_000_000_000}
        if "fundingInfo" in url:
            return [{"symbol": "STRKUSDT", "fundingIntervalHours": interval}]
        raise OSError("not needed")
    return MarketStructure(getter=get).snapshot("STRKUSDT")["funding"]


@pytest.mark.parametrize("hours,apr", [(8, 0.0003 * 3 * 365), (4, 0.0003 * 6 * 365), (1, 0.0003 * 24 * 365)])
def test_apr_uses_the_contracts_own_interval(hours, apr):
    f = _structure(hours)
    assert f["interval_hours"] == hours
    assert f["apr"] == pytest.approx(apr)
    assert f["rate_8h"] == pytest.approx(0.0003 * 8 / hours)


def test_filter_compares_the_same_eight_hours_for_every_coin():
    # 0.03% every 4 h is 0.06% per 8 h: crowded. The same 0.03% every 8 h is not.
    f = FundingFilter(fetch=lambda s: 0.0003, max_rate=0.0005, interval=lambda s: {"FASTUSDT": 4}.get(s, 8))
    assert "FUNDING_CROWDED" in f.veto("FASTUSDT")
    assert f.veto("SLOWUSDT") is None


def test_filter_without_an_interval_keeps_the_eight_hour_reading():
    def broken(_s):
        raise OSError("futures API down")
    f = FundingFilter(fetch=lambda s: 0.0006, max_rate=0.0005, interval=broken)
    assert "FUNDING_CROWDED" in f.veto("ANYUSDT")
    assert FundingFilter(fetch=lambda s: None, max_rate=0.0005, interval=broken).veto("ANYUSDT") is None


def test_intervals_are_cached_and_a_change_is_reported():
    from cryptoscope.market_data.funding_intervals import FundingIntervals
    clock, table, calls = [0.0], {"AUSDT": 8, "BUSDT": 4}, []

    def get(_url):
        calls.append(1)
        return [{"symbol": s, "fundingIntervalHours": h} for s, h in table.items()]
    fi = FundingIntervals(get=get, ttl=600, clock=lambda: clock[0])
    assert (fi.hours("AUSDT"), fi.hours("BUSDT"), fi.hours("UNLISTEDUSDT")) == (8, 4, 8)
    assert len(calls) == 1 and fi.changes() == []
    table["AUSDT"] = 4                       # exchanges move a contract from 8 h to 4 h during a squeeze
    clock[0] = 601
    assert fi.hours("AUSDT") == 4
    assert [(c["symbol"], c["from"], c["to"]) for c in fi.changes()] == [("AUSDT", 8, 4)]


def test_a_failed_refresh_keeps_the_last_known_intervals():
    from cryptoscope.market_data.funding_intervals import FundingIntervals
    clock, ok = [0.0], [True]

    def get(_url):
        if not ok[0]:
            raise OSError("down")
        return [{"symbol": "BUSDT", "fundingIntervalHours": 4}]
    fi = FundingIntervals(get=get, ttl=600, clock=lambda: clock[0])
    assert fi.hours("BUSDT") == 4
    ok[0], clock[0] = False, 5000
    assert fi.hours("BUSDT") == 4
