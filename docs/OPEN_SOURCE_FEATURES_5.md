# Fifth open-source feature pass: the 20-repo "AI trading stack" list (2026-12-11)

Source: a post listing 20 GitHub projects in four layers (data, signals, engine, agent brain). Each was checked
against what ZILLERS already has. Ideas were re-implemented as independent code; models run unchanged in the
isolated engine environments (`work/environments/<name>`), never in the app's `.venv`.

The same rules as every pass:
- paper / testnet only;
- research, display or context only: nothing added here places, sizes, approves or promotes a trade, and no
  risk gate was changed;
- a Lab finding is a research lead until it passes the bias check and the promotion gate.

## What was added

| # | Repository | Feature | Where | How to use |
|---|---|---|---|---|
| 7 | shiyu-coder/Kronos | Wired in the third pass, but its weights had never been downloaded or run. Now run for real (weights `NeoQuasar/Kronos-small` + `Kronos-Tokenizer-base` in `work/engines/hf`); result below | `engines/runner.py` (`kronos`), `engines/workers/chronos_forecast.py` | Lab → **ENGINES** → forecast model **Kronos**; MCP tool `forecast` |
| 8 | ProsusAI/finBERT | finBERT sentiment of every crypto-news headline (Cointelegraph, CoinDesk, Decrypt), scored once, every 15 min, in the `chronos` engine env (already has torch + transformers). The news analyst attaches the coin's 24 h finBERT mean to every debate, so the journal records it next to the trade's outcome. Context only: no new veto | `agents/news_sentiment.py`, `engines/workers/finbert_sentiment.py`, `agents/analyst_team.py`, `GET /api/news/sentiment` | Lab → **NEWS SENTIMENT**. `ZILLERS_FINBERT=0` stops the scoring |
| 6 | TA-Lib/ta-lib-python | 17 candlestick patterns (TA-Lib's CDL idea; no C library), each with an edge test on the chosen coin: next-open entry, h-bar hold, net of fees, vs the same trade on every bar, Bonferroni over 16 directional patterns. The last closed bar's patterns go into the chart digest the debate reads | `desk/candle_patterns.py`, `agents/chart_digest.py`, `GET /api/desk/candle-patterns` | Lab → **CANDLESTICK PATTERNS** |
| 5, 18 | alpacahq/alpaca-mcp-server, HKUDS/AI-Trader | ZILLERS as an MCP server: an AI agent (Claude Code / Desktop, any MCP client) reads P&L, the daily log, fleet and governor state, day plan, chart digest, candle patterns, news sentiment, lessons, and starts or reads a Lab forecast. Read-only: no order, cancel or setting tools; it only talks to the local dashboard | `cryptoscope/mcp/` | `claude mcp add zillers -- .venv/Scripts/python.exe -m cryptoscope.mcp` (set `ZILLERS_URL` for a port other than 8900) |

### Measured on first runs (BTCUSDT, 2026-12-11)
- **Kronos-small, 1h, 6 bars ahead, 120 out-of-sample origins (830 s on CPU):** hit rate 49 % (p = 0.59),
  rank IC −0.01, MAE 10 % worse than a no-change forecast, 80 % band covered 42 % of outcomes (too narrow);
  its long-only rule lost 17 % vs −20 % buy-and-hold over a falling month. No forecasting skill on BTC 1h,
  the same finding as Chronos-Bolt and TimesFM: keep it as a research comparison, not a signal.
- **finBERT:** 92 headlines scored in 119 s including the one-time ~440 MB download; later runs take about 20 s.
  Market tone over 24 h: −0.16 (5 positive, 19 negative, 31 neutral); BTC headlines −0.27 (1 / 8 / 9).
- **Candlestick patterns:** 1,000 closed bars each on 1h, 4h and 1d: no pattern passes the bar after fees.
  Most patterns are too rare (< 30 occurrences); the common ones (engulfing, harami) show no edge. As with the
  arbitrage scanner, the test mostly confirms that textbook patterns are not free money on BTC.

## Already in ZILLERS (nothing to add)

| # | Repository | Where it already is |
|---|---|---|
| 1 | ccxt/ccxt | Cross-exchange arbitrage scanner reads 6 venues through ccxt (third pass). Trading itself stays on Binance's own API. |
| 10 | AI4Finance/FinRL | Reinforcement learning: TensorTrade + Stable-Baselines3 PPO engine (`tensortrade`, Lab → ENGINES → RL). |
| 11 | freqtrade | Protections, hyperopt-style walk-forward, FreqAI-style filter, dry-run = paper fleet. |
| 12 | nautilus_trader | NautilusTrader event-driven cross-check engine (`nautilus`). |
| 13 | hummingbot | Maker entries, per-strategy controllers, market-making research (HftBacktest Avellaneda-Stoikov). |
| 14 | jesse | Intrabar (minute-level) bracket replay, permutation test, walk-forward optimiser. |
| 15 | lumibot | One loop for backtest and paper: the fleet's paper path is the live path. |
| 16 | TauricResearch/TradingAgents | Bull / bear debate, news / fundamental / derivatives analysts, risk team (second pass). |
| 17 | virattt/ai-hedge-fund | `core/agents/hedge_fund_committee.py`: investor personas + risk officer (Desk AI layer). |
| 20 | langchain-ai/langgraph | The orchestrator already keeps state between steps in the trading journal (signal → idea → debate → risk → order → fill), each step a row; a graph framework would add a dependency, not a capability. |

## Skipped

| # | Repository | Why |
|---|---|---|
| 2 | OpenBB | Same reason as the third pass: its crypto data is the public exchange data ZILLERS already reads; a large dependency for no new capability. |
| 3 | alpaca-py | US stocks / crypto broker SDK. ZILLERS is Binance spot only; only the MCP idea (row 5) fits. |
| 4 | ib_async | Interactive Brokers (stocks, futures, options). Not a Binance spot venue. |
| 9 | AI4Finance/FinGPT | Finance-tuned LLMs (LoRA on Llama-class models): heavy to run locally, and its headline-sentiment task is what finBERT now does. The debate keeps its local Ollama models. |
| 19 | AI4Finance/FinRobot | Equity-research report agents (10-K / earnings analysis). Crypto coins have no filings; the analyst team, chart digest and debate cover the crypto equivalent. |
| 18 | HKUDS/AI-Trader (platform) | A hosted agent marketplace with copy trading. Only the agent-native access idea was taken (MCP server); no copy trading. |

## Switches

| Variable | Default | Effect |
|---|---|---|
| `ZILLERS_FINBERT` | on | `0` stops the 15-minute finBERT scoring (the news analyst then reports no finBERT field) |
| `ZILLERS_URL` | `http://127.0.0.1:8900` | which local dashboard the MCP server reads (non-local hosts are refused) |

## Tests

`tests/test_repo_features_5.py`: finBERT store (score once, drop rows older than 7 days, failures reported not
raised), the analyst's context field without a new veto, pattern detection (hammer, engulfing), no lookahead, a
random walk yielding no edge, and the MCP handshake, read-only tool list, argument checks, local-only URL and stdio
loop.

## Speed pass (2026-12-14)

Every dashboard GET endpoint was timed on a fresh check instance (port 8921). The slow ones and the fixes:

| What | Before | After | Fix |
|---|---|---|---|
| Any check of a stopped local service (Ollama, model sidecar) | 2 s (`127.0.0.1`) / 4 s (`localhost`) per call: Windows retries a refused connect | 0.3 s / 0.6 s | `cryptoscope/netprobe.py`: a 0.3 s connect probe before the HTTP call, loopback only. Used by the sidecar client, `LayaProvider.models`, the consensus model check and the LLM panel. A running service accepts in under 1 ms, so nothing changes when it is up. `ZILLERS_NETPROBE=0` turns it off (tests do). |
| `/api/models/sidecar` | 2.0 s every poll | 0.3 s | the probe above |
| `/api/dashboard` | 2.0 s every 30 s (Ollama health) | 27 ms | the probe above |
| `/api/learning` (polled every 30 s) | 1.2 s | 0.5 s | `lessons.evaluate` finds a context's rows by set intersection over a (feature, value) index instead of testing every row twice (1.3 M calls); output checked identical on the live 2,834 decisions |
| `/api/insights/scores` (cold) | 8.7 s | 2.7 s | the 47 coins' candles are fetched 8 at a time |
| Lab panels on one coin (patterns, digest, walk-forward, ...) | each fetched the same 1,000 candles | 25 ms on a repeat | the dashboard's candle fetch keeps each (coin, interval, size) for 15 s; 1 m candles (paper bots) are never cached; callers get copies |
| Kronos rolling evaluation | 830 s for 120 origins | unchanged | tried: all 8 sample paths in one batch instead of 8 calls gave 0.98x (CPU-bound). Faster needs fewer origins / samples, Kronos-mini, or a GPU |

## Forecast scoreboard (2026-12-14)

`cryptoscope/research/forecast_board.py`, Lab → **FORECAST SCOREBOARD**, `GET /api/lab/forecast-board` (`?run=1` runs now).

- Every night at 02:00 IST, Chronos-Bolt small, TimesFM 2.5 and Kronos small forecast 6 h ahead on BTC, ETH, SOL,
  BNB and XRP (1 h bars). Each coin's 1,000 closed candles are fetched once and given to all three models, and all
  three are judged on the same 120 rolling windows, so the table compares models, not days.
- The verdict compares each model's direction hit rate with the best constant call on the same bars (always up or
  always down), pooled over the coins, one-sided binomial test on n / horizon effective calls, Bonferroni over the
  three models. Nights are not pooled (their test windows overlap by ~90 %); the night-by-night trend is shown.
- Results: `work/runtime/forecast_board.json` (last 60 nights). `ZILLERS_FORECAST_BOARD=0` stops the nightly run.
- Research only; nothing reads it to trade.

## Follow-up features (2026-12-14)

All eight items from the "next" list are now in:

| # | Feature | Where | Switch / use |
|---|---|---|---|
| 1 | finBERT tone as a learning input: `news` = the coin's mean finBERT score over the 24 h **before** the decision, from headlines published by then (negative <= -0.15 < neutral < 0.15 <= positive, or "no news"). "n/a" when the scorer did not cover the window (before its first run, pruned after 7 days, store more than 1 h stale); "n/a" is never turned into a lesson | `learning/features.py`, `agents/news_sentiment.tone_bucket` | automatic; lessons need ~2 weeks of covered decisions |
| 2 | Candle pattern as a learning input: `candle15` = bull pattern / bear pattern / doji / mixed / none on the last **closed** 15 m bar | `learning/features.py` `candle_bucket` | automatic |
| 3 | Nightly forecast scoreboard | see the section above | Lab → FORECAST SCOREBOARD |
| 4 | Gzip of JSON / HTML / JS / CSS responses over 2 KB when the browser accepts it (never downloads) | `dashboard/__main__.py` `send()` | automatic |
| 5 | Ollama starts with the dashboard (background thread; not while the kill switch is on); the System page shows why it is down when it is | `dashboard/__main__.py` `_boot_ollama`, `system.js` | `ZILLERS_START_OLLAMA=0` = only START ALL starts it |
| 6 | MCP prompts `morning_brief` and `loss_review` (tz IST / UTC), and an instant `forecast_board` tool | `cryptoscope/mcp/server.py` | in Claude Code: the zillers server's prompts |
| 7 | Telegram heads-up when a coin the fleet holds has >= 3 headlines in 6 h with a mean finBERT score <= -0.5; at most once per coin per 12 h; nothing is changed or traded | `agents/news_sentiment.news_alerts`, `FinbertNews(held=, notify=)` | follows `ZILLERS_FINBERT` |
| 8 | A finished Lab forecast (or the nightly scoreboard's) is kept on disk for an hour and shown at once, also after a restart; REFRESH still starts a new run | `research/forecast_board.cache_get/cache_put`, `work/runtime/forecast_cache.json` | automatic |

## What could be added next (14 Dec list; all added, see above)

1. **finBERT tone as a learning feature.** The news analyst now logs each coin's 24 h finBERT mean with every
   debate. Add it (bucketed: negative / neutral / positive) to the learning agent's decision features, so the
   existing lesson finder (Benjamini-Hochberg over contexts) can tell whether "negative news" trades lose. Needs
   ~2 weeks of logged debates before it can say anything; `learning/features.py` was being edited by another session.
2. **Last-bar candle pattern as a learning feature**, the same way. The edge test found no pattern edge on BTC alone;
   the fleet's own trades are a different (conditional) question.
3. ~~Nightly forecast scoreboard~~ — added 14 Dec (section above).
4. **Gzip for large JSON responses.** `/api/lab` sends 1.7 MB, `/api/markets` 307 KB, `/api/scanner` 144 KB on every
   load. Irrelevant on localhost, but the dashboard is also opened from a phone over the tunnel.
5. **Start Ollama with the dashboard (or show why it is down).** Ollama was not running during this check, so the
   debate, consensus and LLM panel all ran without their local model. START ALL starts it; a plain dashboard
   restart does not.
6. **MCP: register it and add two prompts** ("morning brief", "why did the fleet lose today"), so Claude Code can
   produce them from the read-only tools in one step.
7. **Per-coin news alert.** When a held coin's finBERT tone drops below -0.5 on 3+ fresh headlines, send one
   Telegram line (context only; no automatic action).
8. **Cache the Kronos / Chronos latest forecast per coin for an hour**, so the MCP `forecast` tool and the Lab can
   show the last result instantly instead of starting a 10-minute job.
