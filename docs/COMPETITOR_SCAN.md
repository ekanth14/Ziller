# Scan of similar projects (2026-12-04)

Searched GitHub, Hugging Face, the LLMQuant `awesome-trading-agents` list, 2026 "best open-source bot" round-ups and
news / social coverage of the nof1 Alpha Arena contest. 31 projects are below. Most 2026 round-ups are vendor or SEO
pages with conflicting star counts, so stars are only quoted where the repository page itself showed them.

**What ZILLERS already had** (from earlier passes, see `docs/OPEN_SOURCE_FEATURES_2.md`, `docs/ENGINES.md`,
`docs/agent-research/`): freqtrade-style lookahead/recursive checks, FreqAI-style retraining, protections, Qlib-style
ML ranking, Jesse intrabar checks and Monte Carlo, Hummingbot controllers and triple-barrier brackets,
TradingAgents-style debate, analysts and decision journal, deflated Sharpe, PBO / CSCV, a permutation test, Telegram
commands, a TradingView webhook, LEAN, VectorBT, NautilusTrader, HftBacktest (Avellaneda-Stoikov), TensorTrade PPO.
So most famous features were already present; this pass looked for what was still missing.

## The projects

| # | Project | Where | What it is | Distinctive idea | In ZILLERS now |
|---|---|---|---|---|---|
| 1 | freqtrade | [GitHub](https://github.com/freqtrade/freqtrade) | Python crypto bot, web UI + Telegram, GPL-3 | FreqAI, hyperopt, lookahead-analysis, protections, pairlists | yes (earlier passes) |
| 2 | Hummingbot | [GitHub](https://github.com/hummingbot/hummingbot) | Market making / arbitrage framework, Apache-2 | V2 controllers + executors, many CEX/DEX connectors | controllers, A-S market making |
| 3 | OctoBot | [GitHub](https://github.com/Drakkar-Software/OctoBot) | GUI bot with prebuilt strategies | Beginner GUI, grid / DCA, cloud option | not needed (ZILLERS has its own UI) |
| 4 | Jesse | [GitHub](https://github.com/jesse-ai/jesse) | Research-first backtest + live framework | Intrabar fills, Monte Carlo, Optuna optimiser | intrabar, Monte Carlo |
| 5 | Passivbot | [GitHub](https://github.com/enarjord/passivbot) | Perpetual-futures grid bot | Grid with "unstuck" logic, evolutionary optimiser | no: futures-only |
| 6 | Superalgos | [GitHub](https://github.com/Superalgos/Superalgos) | Visual strategy designer | Node-based visual scripting | no: different UX |
| 7 | CCXT | [GitHub](https://github.com/ccxt/ccxt) | Exchange library | One API for 100+ exchanges | Binance only by design |
| 8 | TradingAgents (TauricResearch) | [GitHub](https://github.com/TauricResearch/TradingAgents) | LLM multi-agent trading firm | Analyst team, bull/bear debate, risk debate, reflection | debate + analysts + journal |
| 9 | CryptoTradingAgents (Tomortec) | [GitHub](https://github.com/Tomortec/CryptoTradingAgents) | TradingAgents for crypto | External TA instead of LLM-only analysis | same idea present |
| 10 | TradingAgents-crypto (0x0funky) | [GitHub](https://github.com/0x0funky/tradingagents-crypto) | LangGraph crypto fork | 24/7 web UI, WebSocket feeds | present |
| 11 | ai-hedge-fund-crypto (51bitquant) | [GitHub](https://github.com/51bitquant/ai-hedge-fund-crypto) | Crypto fork of virattt/ai-hedge-fund | Multi-timeframe strategy ensemble | "Hedge-fund committee" system |
| 12 | QuantDinger | [GitHub](https://github.com/OpenByteInc/QuantDinger) | AI quant platform | Signal-only accounts, multi-exchange routing | decision journal (earlier) |
| 13 | Vibe-Trading (HKUDS) | [GitHub](https://github.com/HKUDS/Vibe-Trading) | Multi-agent research workspace | Natural-language strategy drafts | reviewed earlier |
| 14 | AI-Trader (HKUDS) | [GitHub](https://github.com/HKUDS/AI-Trader) | Agent-native trading platform | Agents register via SKILL.md, copy trading | no: hosted service |
| 15 | ValueCell | [GitHub](https://github.com/ValueCell-ai/valuecell) | Community finance workspace | Research / strategy / news agents, desktop apps | covered |
| 16 | NOFX | [GitHub](https://github.com/NoFxAiOS/nofx) (13.4k stars) | Self-hosted LLM trading terminal, AGPL-3 | LLM proposes, a Go runtime enforces hard limits; uncertain orders are reconciled, not resent; leaderboard | governor + RiskBot already enforce limits |
| 17 | Hyper-Alpha-Arena | [GitHub](https://github.com/HammerGPT/Hyper-Alpha-Arena) (1.2k stars) | Hyperliquid / Binance futures AI platform | **86 factors scored by IC, ICIR, win rate, decay half-life; P5-P95 thresholds**; attribution; multi-trader arena | **added: Factor IC lab** |
| 18 | nof0 | [GitHub](https://github.com/wquguru/nof0) (2.8k stars) | Open-source Alpha Arena replica | Several LLMs trade the same market, ranked by live P&L | **added: skill-vs-luck on the AI scoreboard** |
| 19 | nof1 Alpha Arena | news / social coverage (Season 1: Qwen3-Max +22 %, GPT-5 about -63 %, 4 of 6 models lost) | Live LLM trading contest | nof1 itself said early results "may be the result of luck" and fees dominated over-trading | same lesson applied to the scoreboard |
| 20 | crypto-trading-arena | [GitHub](https://github.com/ryan-yuuu/crypto-trading-arena) | Claude agents compete on live data | Head-to-head agents | scoreboard covers it |
| 21 | 0xarchive-quant | [GitHub](https://github.com/0xArchiveIO/0xarchive-quant) (100 stars) | Agent skill + deterministic Rust backtester | **Trial ledger, deflated Sharpe over every trial, sealed holdout, flipped / random nulls, clock gauntlet, verdict ladder, result hashes** | **added: Strategy verdict** |
| 22 | ai-market-maker (olaxbt) | [GitHub](https://github.com/olaxbt/ai-market-maker) (2.1k stars) | LangGraph desks + Risk Guard | Hard veto before execution; data pinned by sha256 manifest | veto exists; **data / result hashes added** in the verdict |
| 23 | LLM-TradeBot → AIStock | [GitHub](https://github.com/EthanAlgoX/LLM-TradeBot) | Now a stock research workspace | Expert roundtable (pipeline / debate / vote) | debate exists |
| 24 | MAHORAGA | [GitHub](https://github.com/ygwyg/MAHORAGA) | TypeScript crypto agent | Social sentiment + adaptive learning | analysts + learning agent |
| 25 | CloddsBot | [GitHub](https://github.com/alsk1992/CloddsBot) | Agent across CEX, DEX, prediction markets | Breadth of venues | risk modules reviewed earlier |
| 26 | Lumibot | [GitHub](https://github.com/Lumiwealth/lumibot) | Backtest / paper / live agent runtime | Same loop in backtest and live | ZILLERS paper == live path |
| 27 | Microsoft RD-Agent(Q) | [GitHub](https://github.com/microsoft/RD-Agent), [paper](https://arxiv.org/abs/2505.15155) | LLM agent that mines factors and models on Qlib (NeurIPS 2025) | Hypothesis → code → backtest → feedback loop for factors | strategy discovery is the same loop; factor IC lab now scores factors |
| 28 | Kronos (NeoQuasar) | [Hugging Face](https://huggingface.co/NeoQuasar/Kronos-small), [paper](https://huggingface.co/papers/2508.02739) | Foundation model for K-lines | Pretrained on 45+ exchanges | was vendored once, deleted in a cleanup; not on PyPI |
| 29 | Chronos-Bolt / Chronos-2 (Amazon) | [Hugging Face](https://huggingface.co/amazon/chronos-bolt-small) | General time-series foundation models, Apache-2 | Zero-shot quantile forecasts, packaged on PyPI | **added: Chronos engine** |
| 30 | CryptoBERT (ElKulako) | [Hugging Face](https://huggingface.co/ElKulako/cryptobert) | Crypto social-media sentiment classifier | Bullish / neutral / bearish on 3.2M posts | not added (see below) |
| 31 | OpenAlgo (marketcalls) | [GitHub](https://github.com/marketcalls/openalgo) | Indian broker bridge incl. FYERS, AGPL-3 | One REST / WebSocket API over 30+ Indian brokers | relevant to the India terminal, not crypto |

## What was added (all research / paper only; no risk gate changed)

1. **Strategy verdict** (`cryptoscope/desk/verdict.py`, Lab → STRATEGY VERDICT). From 0xarchive-quant and olaxbt.
   - A trial ledger (`work/runtime/trial_ledger.db`) records every strategy the Lab backtests and every verdict, per
     coin and interval. The deflated Sharpe counts all of them, not only the strategies in one run.
   - Null tests: the flipped twin (long exactly when the strategy is flat), and 500 random placements of the same
     trades with the same holding lengths and exposure.
   - A clock gauntlet: the same bars rebuilt with the clock shifted (1h from 15m at :00/:15/:30/:45, 1d from 4h at six
     phases). A sign flip is flagged as clock luck.
   - A sealed forward holdout. SEAL (admin) commits a strategy with its code fingerprint. Its holdout is the bars that
     close **after** the seal, so nothing can have been tuned on them. It opens once and the first result is kept.
   - Data and result hashes on every verdict.
   - First real run, BTCUSDT 1h (Oct 23 to Dec 4): RSI-2, EMA cross and Bollinger all "lose after costs". RSI-2 lost
     5 % against buy-and-hold's -37 %. It failed the random-placement null (p 0.73) but was clock-stable. The 1d Lab
     run alone logged 71 strategies into the ledger.
2. **Factor IC lab** (`cryptoscope/quant/factor_ic.py`, Lab → FACTOR IC LAB). From Hyper-Alpha-Arena, Qlib and
   RD-Agent.
   - 22 factors over the 25-60 most traded real crypto pairs. Stablecoins, gold and tokenized stocks are excluded via
     the CoinPaprika list and a peg-volatility floor.
   - Each factor gets cross-sectional rank IC at 1-20 bars, ICIR, win rate, a non-overlapping t-stat with the
     t >= 3 bar, decay half-life, top and bottom quintile excess, and today's best five coins.
   - First run (37 coins, 424 daily bars): six factors pass t >= 3, all the same story. Low volatility,
     low idiosyncratic volatility, a small 20-day max return, high liquidity and being near the 20-day high predict
     a better next day across coins (IC about -0.07, t about -4.4).
   - That is the known low-volatility / MAX effect. It is a ranking edge before fees, and the quintile columns show it
     sits mostly in avoiding the wildest coins. That bears directly on "trade more coins": spread across calmer
     liquid coins and avoid lottery-like ones.
3. **Chronos-Bolt forecasts** (engine `chronos`, Lab → RESEARCH ENGINES → CHRONOS FORECAST). From Hugging Face
   (amazon/chronos-bolt-small).
   - Zero-shot quantile forecasts at every origin in the last 30 % of bars.
   - Measured by hit rate (tested against a coin flip on non-overlapping forecasts only), rank IC, error against a
     no-change forecast, 80 % band coverage, and a long-only rule after fees.
   - Released Nov 2024, so the 2026 bars cannot be in its training data.
   - First run, BTCUSDT 1h, 6 bars ahead, 294 forecasts:
     - direction right 55.4 %, p 0.28, so not proven;
     - rank IC 0.16; error 3.7 % worse than "no change"; the 80 % band held 78 % (well calibrated);
     - the rule made +3.9 % in 22 trades while buy-and-hold lost 13.9 %.
   - Interesting but not evidence yet.
4. **Skill vs luck on the AI scoreboard** (`cryptoscope/desk/ai_journal.py`, Desk → AI SCOREBOARD). From the Alpha
   Arena and nof0 lesson.
   - Every system is compared with the best ALWAYS-BUY / ALWAYS-SELL / ALWAYS-HOLD rule on the same bars.
   - A binomial test counts overlapping horizons once.
   - On the existing journal (BTCUSDT 1m), every AI system, including the LLM panel, the committee and the final
     decision, scored 18-23 % against 45 % for always-BUY, p > 0.97. None shows skill yet.

## Considered and not added

- **CryptoBERT news sentiment.** The news analyst is veto-only and already catches the serious headlines with
  keywords. A 500 MB model would only refine the "clearly negative" count, which is low value per megabyte.
- **Kronos.** Not packaged on PyPI. A previous integration was deleted in a cleanup. Chronos fills the same research
  slot with a maintained package, and Kronos can be added as a second model in the same worker if wanted.
- **Hyperliquid / perpetual-futures features** (NOFX, Hyper-Alpha-Arena, Passivbot, nof0). ZILLERS is spot-only.
  Leverage would change the risk model, so they were left out.
- **Copy trading, x402 payments, prediction markets.** Out of scope for a spot desk.

Tests: `tests/test_competitor_features.py` (17).
