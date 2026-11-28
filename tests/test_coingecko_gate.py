"""One CoinGecko gateway: shared 429 back-off, shared top-500 snapshot, and the analyst answering from it."""
import io
import json
import urllib.error

import pytest

from cryptoscope.agents.analyst_team import FundamentalAnalyst
from cryptoscope.market_data import coingecko_gate as gate


@pytest.fixture(autouse=True)
def _fresh_gate(monkeypatch):
    monkeypatch.setenv("ZILLERS_COINGECKO_MIN_GAP_S", "0")
    monkeypatch.setitem(gate._state, "next", 0.0)
    monkeypatch.setitem(gate._state, "backoff_until", 0.0)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_429_starts_a_shared_backoff_and_later_calls_do_not_go_out(monkeypatch):
    calls = []

    def limited(req, timeout=0):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "40"}, None)
    with pytest.raises(urllib.error.HTTPError):
        gate.gecko_get("https://api.coingecko.com/api/v3/ping", opener=limited)
    assert 35 < gate.backoff_remaining() <= 40
    with pytest.raises(RuntimeError, match="rate limited"):
        gate.gecko_get("https://api.coingecko.com/api/v3/coins/markets", opener=limited)
    assert len(calls) == 1                                  # the second caller never reached CoinGecko


def test_demo_key_header_is_sent_when_configured(monkeypatch):
    seen = {}

    def ok(req, timeout=0):
        seen.update(req.headers)
        return _Resp(b"{}")
    monkeypatch.setenv("COINGECKO_API_KEY", "demo-test-value")
    assert gate.gecko_get("https://api.coingecko.com/api/v3/ping", opener=ok) == b"{}"
    assert seen.get("X-cg-demo-api-key") == "demo-test-value"


def _rows(n, start=0):
    return [{"id": f"c{i}", "symbol": f"s{i}", "market_cap": 1e9 - i, "fully_diluted_valuation": 2e9,
             "total_volume": 1e8, "market_cap_rank": i + 1, "extra": "dropped"} for i in range(start, start + n)]


def test_snapshot_caches_persists_and_keeps_last_good(tmp_path):
    calls = []

    def get(url):
        calls.append(url)
        return json.dumps(_rows(250, 0 if "page=1" in url else 250)).encode()
    snap = gate.MarketSnapshot(get=get, path=tmp_path / "m.json")
    assert len(snap.rows()) == 500 and len(calls) == 2
    snap.rows()
    assert len(calls) == 2                                  # cached for an hour
    assert "extra" not in snap.rows()[0]
    restarted = gate.MarketSnapshot(get=lambda url: (_ for _ in ()).throw(AssertionError("no call")), path=tmp_path / "m.json")
    assert len(restarted.rows()) == 500                     # a restart reads the file instead of calling
    failing = gate.MarketSnapshot(get=lambda url: (_ for _ in ()).throw(TimeoutError()), path=tmp_path / "m.json", ttl=0)
    assert len(failing.rows()) == 500                       # an outage keeps the last good snapshot


def test_snapshot_picks_the_largest_coin_for_a_shared_ticker(tmp_path):
    rows = [{"id": "small-abc", "symbol": "abc", "market_cap": 5e6}, {"id": "big-abc", "symbol": "ABC", "market_cap": 9e9},
            {"id": "x", "symbol": "x", "market_cap": None}]
    snap = gate.MarketSnapshot(get=lambda url: json.dumps(rows).encode(), path=None, pages=1)
    assert snap.by_symbol("abc")["id"] == "big-abc"
    assert snap.caps() == {"ABC": 9e9}
    assert snap.by_symbol("X") is None


def test_fundamental_analyst_answers_large_coins_from_the_snapshot_without_calls():
    def no_calls(url):
        raise AssertionError("must not call CoinGecko for a coin in the snapshot")
    row = {"id": "ethereum", "symbol": "eth", "market_cap": 3e11, "fully_diluted_valuation": 3e11,
           "total_volume": 2e10, "market_cap_rank": 2}
    r = FundamentalAnalyst(get=no_calls, snapshot_row=lambda base: row if base == "ETH" else None).assess("ETHUSDT")
    assert r["opinion"] == "no objection" and r["coin"] == "ethereum" and r["rank"] == 2


def test_fundamental_analyst_falls_back_to_its_own_lookup_for_small_coins():
    def get(url):
        if "/search" in url:
            return json.dumps({"coins": [{"id": "tiny", "symbol": "TINY", "market_cap_rank": 900}]}).encode()
        return json.dumps([{"market_cap": 50e6, "fully_diluted_valuation": 60e6, "total_volume": 5e6}]).encode()
    r = FundamentalAnalyst(get=get, snapshot_row=lambda base: None).assess("TINYUSDT")
    assert r["veto"].startswith("SMALL_CAP")
