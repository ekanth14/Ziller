"""Meme sleeve, regime-switching strategy variants and the fleet-trained decision model."""
import json
import random
import time

import pytest

from cryptoscope.desk import meme_coins as mc


def test_meme_discovery_ranks_by_volume_and_keeps_liquid(tmp_path, monkeypatch):
    monkeypatch.setenv("ZILLERS_MEME_MIN_VOLUME", "5000000")
    monkeypatch.delenv("ZILLERS_MEMES", raising=False)
    tick = [{"symbol": "DOGEUSDT", "quoteVolume": "90000000", "priceChangePercent": "3"},
            {"symbol": "PEPEUSDT", "quoteVolume": "40000000", "priceChangePercent": "-2"},
            {"symbol": "BONKUSDT", "quoteVolume": "1000000", "priceChangePercent": "9"},          # too thin
            {"symbol": "XRPUSDT", "quoteVolume": "999999999", "priceChangePercent": "1"}]        # not a meme
    d = mc.discover(lambda: tick, path=tmp_path / "m.json", now=1000)
    assert d["selected"] == ["DOGEUSDT", "PEPEUSDT"] and [r["symbol"] for r in d["ranked"]] == ["DOGEUSDT", "PEPEUSDT", "BONKUSDT"]
    mc.set_picks(1, tmp_path / "m.json")
    assert mc.discover(lambda: tick, path=tmp_path / "m.json", now=5000)["selected"] == ["DOGEUSDT"]
    with pytest.raises(ValueError):
        mc.set_picks(11, tmp_path / "m.json")


def test_meme_coins_trade_at_half_size_and_merge_after_pinned():
    from cryptoscope.desk.fleet_coins import merge
    assert mc.size_mult("PEPEUSDT") == 0.5 and mc.size_mult("XRPUSDT") == 1.0
    assert merge(["AUSDT"], ["BUSDT", "DOGEUSDT", "CUSDT"], 2, ["DOGEUSDT"]) == ["AUSDT", "DOGEUSDT", "BUSDT"]


def test_risk_bot_halves_meme_size(tmp_path, monkeypatch):
    import asyncio
    from cryptoscope.orchestrator.bots.risk_bot import RiskBot
    from cryptoscope.orchestrator.event_bus import EventBus
    from cryptoscope.orchestrator.events import DebateResult, RiskDecision, TradeIntent
    monkeypatch.setenv("ZILLERS_MAX_OPEN_RISK_PCT", "0")

    def size(sym):
        async def go():
            bot = RiskBot(EventBus(), initial_nav=1000, max_order_pct=0.17, max_per_coin_pct=0.17)
            it = TradeIntent(strategy_id="s", symbol=sym, direction="BUY", entry_price=1.0, stop_loss=0.99, take_profit=1.02)
            bot.cached_intents[it.intent_id] = it
            out = []

            async def emit(ev):
                out.append(ev)
            bot.emit = emit
            await bot._evaluate_risk(DebateResult(intent_id=it.intent_id, symbol=sym, verdict="APPROVE", conviction_score=8))
            return next(e for e in out if isinstance(e, RiskDecision)).position_size_usd
        return asyncio.run(go())
    assert size("DOGEUSDT") == pytest.approx(size("XRPUSDT") * 0.5, rel=1e-3)


def _trend_then_range(n=600):
    px, out = 100.0, []
    for i in range(n):
        px *= 1.004 if i < n // 2 else (1.002 if i % 2 else 0.998)
        out.append({"open_time": i * 900.0, "open": px, "high": px * 1.002, "low": px * 0.998, "close": px, "volume": 10.0})
    return out


def test_regime_labels_are_causal_and_switch():
    from cryptoscope.desk.strategy_lab import regime_labels
    c = _trend_then_range()
    lab = regime_labels(c)
    assert lab[250] == "trend" and lab[-1] == "range"
    assert regime_labels(c[:400]) == lab[:400]                          # adding future bars changes no past label


def test_regime_variants_gate_positions_and_stay_out_of_default_runs():
    from cryptoscope.desk.bias_check import lookahead
    from cryptoscope.desk.strategy_lab import REGIME_STRATEGIES, STRATEGIES, regime_labels, run_lab
    c = _trend_then_range()
    fn = REGIME_STRATEGIES["ema_cross@trend"][2]
    pos, lab = fn(c), regime_labels(c)
    assert all(p == 0 for p, l in zip(pos, lab) if l != "trend") and any(pos)
    assert lookahead(fn, c, cuts=4)["status"] == "PASS"
    assert len(REGIME_STRATEGIES) >= 60 and all("@" in k for k in REGIME_STRATEGIES)
    keys = {r["key"] for r in run_lab(c, "15m", 10)["results"]}
    assert keys <= set(STRATEGIES) | {k for k in keys if k.startswith(("disc", "lib"))} and not any("@" in k for k in keys)


def test_strategy_search_promotes_per_coin_with_regime_report(tmp_path, monkeypatch):
    from cryptoscope.learning import adapt
    c = _trend_then_range()
    res = adapt.gate_search(lambda *a: c, ["XUSDT"], 10, 600 * 900.0 + 1000, (("15m", 60),),
                            ["ema_cross", "ema_cross@trend", "bollinger@range"], tmp_path / "p.json", lambda _t: None, "strategy")
    assert res["tested"] == 3 and res["regime_now"] == {"XUSDT": "range"} and "XUSDT:15m" in res["closest"]


def _rows(n, signal):
    rng = random.Random(3)
    rows, t0 = [], 1_790_000_000.0
    for k in range(n):
        good = rng.random() < 0.5
        feats = {"strategy": "s", "symbol": "XUSDT", "profile": "SCALP", "hour_utc": "00-05", "weekend": "weekday",
                 "rr": "1-1.5", "vol": "low <0.4%" if good else "high >0.8%", "trend15": "above EMA50",
                 "move24h": "flat ±3%", "btc_regime": "BTC up", "debate": "approve weak", "meta": "n/a"}
        ret = (0.004 if good else -0.006) + rng.gauss(0, 0.002) if signal else rng.gauss(-0.001, 0.005)
        rows.append({"intent_id": f"i{k}", "ts": t0 + k * 1800, "features": feats, "ret": ret})
    return rows


def test_decision_model_enforces_only_with_walk_forward_proof(tmp_path):
    from cryptoscope.learning.decision_model import DecisionModel
    dm = DecisionModel(tmp_path)
    assert dm.train(_rows(100, True))["status"] == "INSUFFICIENT_DATA" and dm.gate({"vol": "x"})["veto"] is False
    doc = dm.train(_rows(400, True))
    assert doc["status"] == "OK" and doc["enforced"] is True and doc["auc_oos"] > 0.8
    bad = {**_rows(1, True)[0]["features"], "vol": "high >0.8%"}
    good = {**bad, "vol": "low <0.4%"}
    assert dm.gate(bad)["veto"] is True and dm.gate(good)["veto"] is False
    noise = DecisionModel(tmp_path / "n").train(_rows(400, False))
    assert noise["enforced"] is False                                   # no real signal: shadow only


def test_meta_enforcement_follows_evidence_unless_operator_overrides(tmp_path, monkeypatch):
    from cryptoscope.agents import decision_models as dmod
    monkeypatch.setattr(dmod, "RUNTIME_FILE", tmp_path / "models_sidecar.json")
    monkeypatch.delenv("ZILLERS_META_ENFORCE", raising=False)
    assert dmod.enforce_enabled() is False
    (tmp_path / "meta_enforce.json").write_text(json.dumps({"enforce": True}))
    assert dmod.enforce_enabled() is True
    monkeypatch.setenv("ZILLERS_META_ENFORCE", "0")
    assert dmod.enforce_enabled() is False


def test_guard_vetoes_with_enforced_decision_model(tmp_path):
    from cryptoscope.learning.decision_model import DecisionModel
    from cryptoscope.learning.guard import LessonGuard
    DecisionModel(tmp_path).train(_rows(400, True))

    class Intent:
        symbol, strategy_id, entry_price, stop_loss, take_profit = "XUSDT", "s", 1.0, 0.99, 1.01
    g = LessonGuard(tmp_path / "lessons.json", fetch=lambda *a: [], ttl=0)
    g._model().gate = lambda feats: {"p": 0.2, "veto": True, "enforced": True}
    import cryptoscope.learning.guard as gm
    orig = gm.context
    gm.context = lambda *a, **k: {"vol": "high >0.8%"}
    try:
        r = g.check(Intent(), now=time.time())
    finally:
        gm.context = orig
    assert r["veto"] is True and any("decision model" in m for m in r["matched"]) and r["model_p"] == 0.2
