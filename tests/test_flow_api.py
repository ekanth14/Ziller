"""The Flow page's endpoints over a real local server: sign-in and CSRF on every paper trade, checked input, and
agent tools that leave the chart points out."""
import json
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from cryptoscope.derivatives import carry, funding, regime
from cryptoscope.mcp import server as mcp
from tests.test_manual_trading import _post, server  # noqa: F401  (the server fixture)


def _get(base, path):
    try:
        with urlopen(base + path, timeout=20) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture()
def paper(monkeypatch, tmp_path):
    """Keeps the carry book out of work/runtime and off the network."""
    calls = []

    class Book(carry.CarryBook):
        def __init__(self, _path, **kw):
            super().__init__(tmp_path / "carry.db", **{**kw, "period": 0})

        def open(self, base, notional, leverage, actor):
            calls.append((base, notional, leverage, actor))
            if base == "NONE":
                raise ValueError("no spread for NONE")
            return {"id": "x1", "base": base}

    monkeypatch.setattr(carry, "CarryBook", Book)
    return calls


def test_a_paper_carry_trade_needs_admin_and_csrf(paper, server):  # noqa: F811
    base, token, csrf, _tmp = server
    body = {"coin": "eth", "size": 1000, "leverage": 2}
    assert _post(base, "/api/flow/carry/open", body)[0] == 401
    assert _post(base, "/api/flow/carry/open", body, token)[0] == 403
    assert paper == []
    code, out = _post(base, "/api/flow/carry/open", body, token, csrf)
    assert (code, out["base"]) == (200, "ETH") and paper[0][:3] == ("ETH", 1000.0, 2.0)
    assert _post(base, "/api/flow/carry/open", {**body, "coin": "NONE"}, token, csrf) == (400, {"error": "no spread for NONE"})
    assert _post(base, "/api/flow/carry/open", {**body, "coin": "A/../B"}, token, csrf)[0] == 400
    assert _post(base, "/api/flow/carry/open", {**body, "size": "lots"}, token, csrf)[0] == 400
    assert _post(base, "/api/flow/carry/nope/close", {}, token, csrf)[0] == 404
    assert _post(base, "/api/flow/carry/nope/explode", {}, token, csrf)[0] == 404


def test_flow_panels_check_their_input(paper, server, monkeypatch):  # noqa: F811
    base = server[0]
    monkeypatch.setattr(funding, "board", lambda *a, **k: {"status": "OK", "pairs": []})
    monkeypatch.setattr(regime, "build", lambda *a, **k: (_ for _ in ()).throw(ValueError("no candles")))
    for bad in ("regime?symbol=../x", "regime?symbol=ETHBTC", "regime?interval=1m", "walls?seconds=900", "walls?seconds=x",
                "funding?size=1", "funding?leverage=100", "funding?size=nan", "zones?interval=9h"):
        assert _get(base, "/api/flow/" + bad)[0] == 400, bad
    assert _get(base, "/api/flow/other")[0] == 404
    assert _get(base, "/api/flow/funding")[1]["job"] in ("RUNNING", "DONE")
    with urlopen(base + "/flow", timeout=10) as r:
        assert r.status == 200 and b"/flow.js" in r.read()


def test_agent_tools_leave_the_chart_points_out():
    seen = []

    def get(path, params=None):
        seen.append((path, params))
        return {"title": "Rise", "series": [1] * 999, "map": {"cells": [1] * 999, "t": [1], "close": [1], "magnet": {"z": 0}},
                "bars": [1] * 999, "zones": {"live": [1], "archive": [1] * 99}, "profile": {"range": {"poc": 1, "levels": [1]}, "days": [{"poc": 2, "levels": [1]}]}}
    r = json.loads(mcp.call_tool("flow_regime", {"symbol": "ETHUSDT"}, get)["content"][0]["text"])
    assert "series" not in r and r["map"] == {"magnet": {"z": 0}} and seen[0] == ("/api/flow/regime", {"symbol": "ETHUSDT", "interval": "1h"})
    z = json.loads(mcp.call_tool("price_zones", {"symbol": "ETHUSDT"}, get)["content"][0]["text"])
    assert "bars" not in z and z["zones"] == {"live": [1]} and z["profile"] == {"range": {"poc": 1}, "days": [{"poc": 2}]}
    still_running = lambda path, params=None: {"job": "RUNNING", "progress": "starting"}  # noqa: E731
    assert not mcp.call_tool("flow_regime", {"symbol": "ETHUSDT"}, still_running)["isError"]
