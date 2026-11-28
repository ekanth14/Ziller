"""Coin market data from free keyless APIs (CoinPaprika, CoinLore fallback): per-host 429 back-off, one shared
snapshot normalised to one schema, and the Markets listing built from it."""
import io
import json
import urllib.error

import pytest

from cryptoscope.market_data import coin_markets as cm
from cryptoscope.market_data.coin_listings import CoinListingsService


@pytest.fixture(autouse=True)
def _fresh_gate(monkeypatch):
    monkeypatch.setenv("ZILLERS_COIN_MARKETS_MIN_GAP_S", "0")
    monkeypatch.setattr(cm, "_state", {})


def _paprika(n, big=1e9):
    return [{"id": f"c{i}-coin{i}", "name": f"Coin {i}", "symbol": f"c{i}", "rank": i + 1,
             "total_supply": 2_000_000, "max_supply": 4_000_000 if i == 0 else None,
             "quotes": {"USD": {"price": 10.0, "market_cap": big - i, "volume_24h": 1e8, "percent_change_1h": 0.1,
                                "percent_change_24h": -2.0, "percent_change_7d": 5.0, "percent_change_30d": 9.0}}}
            for i in range(n)]


def _lore(start, n):
    return {"data": [{"id": str(i), "nameid": f"l{i}", "symbol": f"L{i}", "name": f"Lore {i}", "rank": i + 1,
                      "price_usd": "2.5", "market_cap_usd": str(1e8 - i), "volume24": 1e6, "csupply": "4e7",
                      "tsupply": "5e7", "msupply": "", "percent_change_24h": "1.5"} for i in range(start, start + n)]}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_429_backs_off_that_host_only(monkeypatch):
    calls = []

    def opener(req, timeout=0):
        calls.append(req.full_url)
        if "coinpaprika" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "40"}, None)
        return _Resp(b"{}")
    with pytest.raises(urllib.error.HTTPError):
        cm.market_get(cm.PAPRIKA_TICKERS, opener=opener)
    assert 35 < cm.backoff_remaining("api.coinpaprika.com") <= 40
    with pytest.raises(RuntimeError, match="rate limited"):
        cm.market_get(cm.PING_URL, opener=opener)
    assert cm.market_get(cm.COINLORE_TICKERS.format(start=0), opener=opener) == b"{}"   # other host unaffected
    assert len(calls) == 2


def test_paprika_rows_are_normalised():
    r = cm.normalise_paprika(_paprika(1))[0]
    assert r["symbol"] == "C0" and r["market_cap_rank"] == 1 and r["market_cap"] == 1e9 and r["current_price"] == 10.0
    assert r["fully_diluted_valuation"] == 10.0 * 4_000_000          # max supply when there is one
    assert r["circulating_supply"] == 1e9 / 10.0 and r["price_change_percentage_30d"] == 9.0
    assert r["image"].endswith("/c0-coin0/logo.png") and r["source"] == "coinpaprika"
    assert cm.normalise_paprika(_paprika(2))[1]["fully_diluted_valuation"] == 10.0 * 2_000_000   # else total supply


def test_snapshot_caches_persists_and_keeps_last_good(tmp_path):
    calls = []

    def get(url):
        calls.append(url)
        return json.dumps(_paprika(300)).encode()
    snap = cm.MarketSnapshot(get=get, path=tmp_path / "m.json")
    assert len(snap.rows()) == 300 and len(calls) == 1 and snap.source == "coinpaprika"
    snap.rows()
    assert len(calls) == 1                                          # cached
    restarted = cm.MarketSnapshot(get=lambda url: (_ for _ in ()).throw(AssertionError("no call")), path=tmp_path / "m.json")
    assert len(restarted.rows()) == 300 and restarted.source == "coinpaprika"   # a restart reads the file
    failing = cm.MarketSnapshot(get=lambda url: (_ for _ in ()).throw(TimeoutError()), path=tmp_path / "m.json", ttl=0)
    assert len(failing.rows()) == 300 and failing.last_error            # an outage keeps the last good snapshot


def test_coinlore_is_the_fallback_when_coinpaprika_fails(tmp_path):
    def get(url):
        if "coinpaprika" in url:
            raise OSError("down")
        start = int(url.split("start=")[1].split("&")[0])
        return json.dumps(_lore(start, 100)).encode()
    snap = cm.MarketSnapshot(get=get, path=None)
    rows = snap.rows()
    assert len(rows) == 500 and snap.source == "coinlore" and rows[0]["symbol"] == "L0"
    assert rows[0]["fully_diluted_valuation"] == 2.5 * 5e7 and rows[0]["circulating_supply"] == 4e7


def test_snapshot_picks_the_largest_coin_for_a_shared_ticker():
    rows = [{"id": "small-abc", "symbol": "ABC", "market_cap": 5e6}, {"id": "big-abc", "symbol": "ABC", "market_cap": 9e9},
            {"id": "x", "symbol": "X", "market_cap": None}]
    snap = cm.MarketSnapshot(path=None, sources=(("t", lambda get: rows),))
    snap.MIN_ROWS = 1
    assert snap.by_symbol("abc")["id"] == "big-abc"
    assert snap.caps() == {"ABC": 9e9}
    assert snap.by_symbol("X") is None


class _Snap:
    last_error = None

    def __init__(self, rows):
        self._rows = rows

    def rows(self):
        return self._rows


def test_listings_use_snapshot_metadata_and_binance_prices(monkeypatch):
    rows = cm.normalise_paprika(_paprika(3))
    svc = CoinListingsService(snapshot=lambda: _Snap(rows))
    monkeypatch.setattr(svc, "_get_binance_usdt_pairs", lambda: {"C0USDT", "C2USDT"})
    monkeypatch.setattr(svc, "_binance_tickers", lambda: {"C0USDT": {"lastPrice": "11.5", "priceChangePercent": "3.0",
                                                                     "highPrice": "12", "lowPrice": "9"}})
    res = svc.get_top_listings(per_page=10)
    assert [i["symbol"] for i in res["items"]] == ["C0USDT", "C2USDT"]              # only listed pairs, by rank
    c0, c2 = res["items"]
    assert c0["current_price"] == 11.5 and c0["change_24h_pct"] == 3.0 and c0["name"] == "Coin 0"
    assert c2["current_price"] == 10.0                                               # no ticker: snapshot price
    assert "CoinPaprika" in res["attribution"] and not res["stale"]
    assert svc.connection_status()["state"] == "connected" and svc.connection_status()["source"] == "CoinPaprika"


def test_listings_fall_back_to_binance_when_no_metadata(monkeypatch):
    svc = CoinListingsService(snapshot=lambda: _Snap([]))
    monkeypatch.setattr(svc, "_get_binance_usdt_pairs", lambda: {"AUSDT", "BUSDT"})
    monkeypatch.setattr(svc, "_binance_tickers", lambda: {
        "AUSDT": {"lastPrice": "1", "priceChangePercent": "0", "quoteVolume": "5"},
        "BUSDT": {"lastPrice": "2", "priceChangePercent": "0", "quoteVolume": "9"}})
    res = svc.get_top_listings()
    assert [i["symbol"] for i in res["items"]] == ["BUSDT", "AUSDT"] and res["items"][0]["source"] == "binance_24hr"
    assert svc.connection_status()["state"] == "offline"


def test_unknown_active_pair_universe_fails_closed(monkeypatch):
    svc = CoinListingsService(snapshot=lambda: _Snap(cm.normalise_paprika(_paprika(3))))
    monkeypatch.setattr(svc, "_get_binance_usdt_pairs", lambda: set())
    assert svc.get_top_listings()["items"] == []
