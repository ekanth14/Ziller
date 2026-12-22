"""Official delisting notices block new entries in that coin; a margin or futures notice does not."""
from cryptoscope.market_data.delistings import Delistings, classify
from cryptoscope.quant.market_filters import DelistingFilter


def test_classify_reads_the_announcement_titles():
    spot = classify("Binance Will Delist ACA, CHESS, DATA on 2026-12-30")
    assert spot["scope"] == "spot" and spot["coins"] == ["ACA", "CHESS", "DATA"] and spot["date"] == "2026-12-30"
    assert classify("Binance Margin Will Delist INIT on 2026-12-22")["scope"] == "margin"
    assert classify("Binance Futures Will Delist USDⓈ-M OMGUSDT Perpetual Contracts")["scope"] == "futures"
    pairs = classify("Notice of Removal of Spot Trading Pairs - 2026-12-25")
    assert pairs["scope"] == "pairs" and pairs["coins"] == []
    assert classify("Binance Adds New Trading Pairs") is None


def _source(titles, fail=False):
    def get(_url):
        if fail:
            raise OSError("down")
        return {"data": {"catalogs": [{"articles": [{"title": t, "releaseDate": 1_797_925_203_229, "code": "x"}
                                                    for t in titles]}]}}
    return Delistings(get=get, clock=lambda: 1_797_968_000.0)


def test_only_a_spot_delisting_blocks_new_entries():
    d = _source(["Binance Will Delist ACA, DATA on 2026-12-30", "Binance Margin Will Delist INIT on 2026-12-22"])
    f = DelistingFilter(d)
    assert "DELISTING" in f.veto("ACAUSDT") and "2026-12-30" in f.veto("ACAUSDT")
    assert f.veto("INITUSDT") is None and f.veto("BTCUSDT") is None
    assert [n["scope"] for n in d.notices("INITUSDT")] == ["margin"]


def test_no_opinion_when_the_page_is_unreachable():
    assert DelistingFilter(_source([], fail=True)).veto("ACAUSDT") is None


def test_an_old_notice_is_ignored():
    d = Delistings(get=_source(["Binance Will Delist ACA on 2025-01-30"]).get, clock=lambda: 1_797_968_000.0 + 200 * 86400)
    assert DelistingFilter(d).veto("ACAUSDT") is None
