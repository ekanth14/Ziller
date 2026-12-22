# Third open-source feature pass (2026-12-06)

Source: a list of 17 trading-AI repositories. Each was checked against what ZILLERS already has. Ideas were
re-implemented as independent code (no code copied, except Kronos, which runs as its own pinned, MIT-licensed engine).

The same rules as before:
- paper only;
- research, display or veto-only context: nothing here places, sizes or promotes a trade;
- every new Lab strategy is only a candidate until it passes the bias check and the promotion gate (≥ 100
  out-of-sample trades, Deflated-Sharpe p < 0.05, PBO < 0.3, positive expectancy after fees).

## What was added

| # | Repository | Feature | Where | How to use |
|---|---|---|---|---|
| 1 | joshyattridge/smart-money-concepts | Liquidity pools + sweeps, previous-day high/low/close, trading sessions; 2 Lab strategies (`smc_liquidity_sweep`, `pdl_reclaim`) | `desk/smc.py`, `desk/strategy_lab.py` | Lab → strategy list (family `smc`) |
| 2 | flowsurface | Order-flow footprint: bid × ask volume per price row, 3:1 diagonal imbalance, stacked imbalances, POC / value area, delta, CVD, absorption | `desk/footprint.py`, `GET /api/orderflow/footprint` | Lab → **ORDER-FLOW FOOTPRINT** |
| 3 | ccxt + EnriqueKhai/JaneStreetETC22 | Arbitrage scanner: cross-exchange (6 venues, public quotes) and Binance triangular loops, net of taker fees; every scan logged | `desk/arb_scanner.py`, `GET /api/arb/scan`, `/api/arb/history` | Lab → **ARBITRAGE SCANNER**, or `python -m cryptoscope.desk.arb_scanner` |
| 4 | roan-maverick/tradingview-indicator-for-ai-agents | Chart digest: closed-bar facts (trend, momentum, volatility, SMC, liquidity, levels) written as text into the AI debate prompt | `agents/chart_digest.py`, `orchestrator/bots/debate_bot.py`, `GET /api/agent/chart-digest` | Automatic in the debate; Desk → section **5**. `ZILLERS_CHART_DIGEST=0` turns it off |
| 5 | microsoft/RD-Agent | Factor-mining agent: the local LLM proposes factors in a whitelisted grammar (never `eval`), each judged by cross-sectional rank IC with a Bonferroni bar over every trial | `research/factor_agent.py`, `learning/adapt.py` (daily), `GET /api/lab/factor-agent` | Lab → **FACTOR AGENT**. `ZILLERS_FACTOR_AGENT=0` turns off the daily run |
| 6 | shiyu-coder/Kronos | Kronos K-line forecaster as a third foundation model next to Chronos and TimesFM | `engines/runner.py` (`kronos`), `engines/workers/chronos_forecast.py`, `engines/jobs.py` | `python scripts/setup_engines.py kronos`, then Lab → forecast model **Kronos** |
| 7 | Jakeschincariol/day-trader-skill | Daily plan per fleet coin: PDH/PDL/PDC, 7-day range, opening range, VWAP, ATR → LONG BIAS / NEUTRAL / CAUTION / STAND ASIDE | `desk/day_plan.py`, `GET /api/desk/day-plan` | Desk → section **6** |
| 8 | Textualize/textual | Read-only terminal UI over the dashboard API | `cryptoscope/tui/` | `python -m cryptoscope.tui` (keys r, p, a, q) |
| 9 | (all) | Startup check, catalog entries | `desk/startup.py` (`repos`), `research/catalog.py` | START ALL shows the **repos** line |

### Measured on first runs
- **Arbitrage:** the best cross-exchange spread after both taker fees was −17 bp; 884 Binance triangular loops,
  0 positive after 3 fees. As expected for a retail spot account, the scanner finds no free money; its log
  measures how often (if ever) that changes.
- **Factor agent:** with qwen3:8b, a 2-round run takes about 20 seconds. Factors that pass are research leads,
  not strategies.
- **Day plan:** in today's bear regime the coins show CAUTION.

## Already in ZILLERS (nothing to add)

| Repository | Why nothing was added |
|---|---|
| TauricResearch/TradingAgents | The multi-agent debate, news / fundamental / derivatives analysts and risk team already exist (second pass). |
| Gemini-TradingAgents | Same design on Gemini; ZILLERS keeps its LLMs local (Ollama). |
| google-research/timesfm | TimesFM 2.5 already runs in the `chronos` engine. |
| tradingview/lightweight-charts | Already the Desk / Live chart library. |
| hummingbot | Maker entries, per-strategy controllers and market-making research already came from it. |
| freqtrade | Protections, hyperopt-style walk-forward and FreqAI ideas are already in. |

## Skipped

| Repository | Why |
|---|---|
| OpenBB | A large research platform; its crypto data is the same public exchange data ZILLERS already reads, and it would add a heavy dependency for no new capability. |
| anthropics/claude-code | A developer tool, not a trading feature. |
| JaneStreetETC22 (market making against bots) | Only its arbitrage idea fits; its market-making assumes an exchange simulation with bots, not Binance spot. |
| microsoft/RD-Agent (code-writing agent) | Only the factor loop was taken. Letting an LLM write and run Python is not safe here, so it proposes expressions in a fixed grammar instead. |
| flowsurface (desktop app) | Only the footprint method; the app itself is a separate Rust GUI. |

## Switches

| Variable | Default | Effect |
|---|---|---|
| `ZILLERS_CHART_DIGEST` | on | `0` stops the debate from fetching candles for a chart digest |
| `ZILLERS_FACTOR_AGENT` | on | `0` stops the daily factor-agent run in the learning loop |

Both are off in the test suites (`tests/conftest.py`, `cryptoscope/tests/conftest.py`).

## Dependencies
`ccxt==4.5.96` and `textual==8.2.8` are in `requirements-research.txt`. Both are optional: without ccxt the
cross-exchange scan reports each venue as failed (the Binance triangular scan does not need it), and without
Textual `python -m cryptoscope.tui` says how to install it. ccxt pins `cffi==2.0.0` while curl-cffi needs ≥ 2.1.1;
cffi 2.1.1 is installed and both libraries import, so `pip check` shows a warning that can be ignored.
