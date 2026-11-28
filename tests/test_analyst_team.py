"""News + fundamental analysts (TradingAgents idea): offline parsing, thresholds, and veto-only wiring in DebateBot."""
import asyncio
import json
import time
from email.utils import formatdate

from cryptoscope.agents.analyst_team import AnalystTeam, DerivativesAnalyst, FundamentalAnalyst, NewsAnalyst
from cryptoscope.orchestrator.bots.debate_bot import DebateBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import RiskPreApproved


def _rss(*items):
    body = "".join(f"<item><title>{t}</title><pubDate>{formatdate(ts)}</pubDate></item>" for t, ts in items)
    return f"<?xml version='1.0'?><rss><channel>{body}</channel></rss>".encode()


def test_news_flags_serious_headlines_only_for_the_coin_and_window():
    now = time.time()
    feed = _rss(("Solana DeFi protocol hacked, $40M drained", now - 3600),
                ("Bitcoin rallies to record high", now - 7200),
                ("Solana exploit from last month", now - 5 * 86400))          # outside the 24 h window
    news = NewsAnalyst(get=lambda url: feed, feeds=("https://x.test/rss",))
    sol = news.assess("SOLUSDT", now=now)
    assert sol["veto"] and sol["veto"].startswith("NEWS_RISK") and sol["headlines"] == 1
    btc = news.assess("BTCUSDT", now=now)
    assert btc["veto"] is None and btc["score"] > 0
    assert news.assess("ADAUSDT", now=now)["headlines"] == 0


def test_news_words_match_whole_words_and_negative_needs_several_headlines():
    now = time.time()
    feed = _rss(("Ethereum falls as liquidations hit", now - 60), ("Ether drops; lawsuit filed", now - 120),
                ("Hacker News discusses Cardano", now - 60))        # 'hacker' must not match 'hack'
    news = NewsAnalyst(get=lambda url: feed, feeds=("https://x.test/rss",))
    eth = news.assess("ETHUSDT", now=now)
    assert eth["veto"] and eth["veto"].startswith("NEWS_NEGATIVE")
    assert news.assess("ADAUSDT", now=now)["veto"] is None


def test_news_without_any_feed_gives_no_opinion():
    def down(url):
        raise OSError("offline")
    r = NewsAnalyst(get=down, feeds=("https://x.test/rss",)).assess("BTCUSDT")
    assert r["opinion"] is None and not r.get("veto")


def _gecko(cap, fdv):
    def get(url):
        if "/search" in url:
            return json.dumps({"coins": [{"id": "fake-coin", "symbol": "FAKE", "market_cap_rank": 300},
                                         {"id": "other", "symbol": "FAKEX"}]}).encode()
        return json.dumps([{"market_cap": cap, "fully_diluted_valuation": fdv, "total_volume": cap / 10,
                            "market_cap_rank": 300}]).encode()
    return get


def test_fundamental_vetoes_small_caps_and_heavy_dilution():
    assert FundamentalAnalyst(get=_gecko(50e6, 60e6)).assess("FAKEUSDT")["veto"].startswith("SMALL_CAP")
    r = FundamentalAnalyst(get=_gecko(500e6, 3e9)).assess("FAKEUSDT")
    assert r["veto"].startswith("DILUTION_RISK") and abs(r["fdv_ratio"] - 6.0) < 1e-9
    ok = FundamentalAnalyst(get=_gecko(2e9, 2.5e9)).assess("FAKEUSDT")
    assert ok["veto"] is None and ok["coin"] == "fake-coin"


def test_fundamental_unreachable_gives_no_opinion():
    def down(url):
        raise OSError("offline")
    assert FundamentalAnalyst(get=down).assess("FAKEUSDT")["opinion"] is None


class _Team:
    def __init__(self, vetoes):
        self.vetoes = vetoes

    def assess(self, symbol):
        return {"vetoes": self.vetoes, "reports": [{"role": "news", "opinion": "veto" if self.vetoes else "no objection",
                                                    "veto": self.vetoes[0] if self.vetoes else None}]}


def _run(llm_verdict, team):
    async def go():
        bot = DebateBot(EventBus(), timeout_seconds=5)
        bot.analysts = team
        out = []

        async def emit(ev):
            out.append(ev)
        bot.emit = emit

        async def no_meta(pre):
            return {}
        bot._meta_assess = no_meta
        bot.deliberation_engine.deliberate_combined = lambda **_: {
            "verdict": llm_verdict, "conviction_score": 7, "bull_thesis": "b", "bear_thesis": "r", "reason": "x", "fallback_used": False}
        await bot._deliberate_pre_approved(RiskPreApproved(intent_id="i1", symbol="SOLUSDT", direction="BUY", entry_price=1.0,
                                                           stop_loss=0.98, take_profit=1.04, strategy_id="t"))
        return bot, out[-1]
    return asyncio.run(go())


def test_analyst_veto_turns_approve_into_reject_and_is_recorded():
    bot, res = _run("APPROVE", _Team(["NEWS_RISK: hack"]))
    assert res.verdict == "REJECT" and "NEWS_RISK" in res.bear_thesis and bot.analyst_vetoes == 1
    assert res.meta["analysts"]["vetoes"] == ["NEWS_RISK: hack"]


def test_analysts_never_turn_a_reject_into_approve():
    _, res = _run("REJECT", _Team([]))
    assert res.verdict == "REJECT"
    _, res = _run("APPROVE", _Team([]))
    assert res.verdict == "APPROVE" and "Analysts:" in res.risk_summary


def test_team_survives_an_analyst_crash():
    class Boom:
        def assess(self, symbol):
            raise RuntimeError("x")
    r = AnalystTeam(news=Boom(), fundamental=Boom(), derivatives=Boom()).assess("BTCUSDT")
    assert r["vetoes"] == [] and all(x["opinion"] is None for x in r["reports"])


def _futures(oi0, oi1, p0, p1, ratio):
    def get(url):
        if "openInterestHist" in url:
            return json.dumps([{"sumOpenInterest": str(oi0)}] + [{"sumOpenInterest": str(oi1)}]).encode()
        if "LongShort" in url:
            return json.dumps([{"longShortRatio": str(ratio)}]).encode()
        return json.dumps([[0, str(p0), 0, 0, str(p0)], [0, str(p1), 0, 0, str(p1)]]).encode()
    return get


def test_derivatives_analyst_flags_leveraged_pumps_and_crowding():
    assert DerivativesAnalyst(get=_futures(100, 140, 1.0, 1.08, 1.5)).assess("XUSDT")["veto"].startswith("LEVERAGED_PUMP")
    assert DerivativesAnalyst(get=_futures(100, 140, 1.0, 1.01, 1.5)).assess("XUSDT")["veto"] is None   # OI up, price flat
    assert DerivativesAnalyst(get=_futures(100, 101, 1.0, 1.01, 3.6)).assess("XUSDT")["veto"].startswith("CROWDED_LONGS")

    def down(url):
        raise OSError("no perpetual")
    assert DerivativesAnalyst(get=down).assess("XUSDT")["opinion"] is None
