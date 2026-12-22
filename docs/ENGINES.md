# Research engines: VectorBT, NautilusTrader, HftBacktest, TensorTrade (+ the KalshiMarketMaker model)

The Strategy Lab's **RESEARCH ENGINES** panel runs four open-source engines on real Binance data. Each lives in
its own Python environment under `work/environments/<name>` (git-ignored), so their numpy / pandas / numba /
torch / tensorflow pins never touch the app's `.venv`. The app never imports them: `cryptoscope/engines/runner.py`
starts a worker script (`cryptoscope/engines/workers/`) in the engine's environment with JSON in and JSON out,
strips every credential (`BINANCE*`, `EXCHANGE*`, `TELEGRAM*`, the sidecar token) from its environment and stops
it after a time limit. **Research and paper only: no engine holds keys or places an order.**

| Button | Engine | What it answers |
|---|---|---|
| VECTORBT SWEEP | [VectorBT](https://github.com/polakowo/vectorbt) 1.2.2 | Is a grid's best parameter cell skill or noise? |
| NAUTILUS CHECK | [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) 1.231.0 | Does an independent event-driven engine reproduce the Lab's trades? |
| MARKET MAKING | [HftBacktest](https://github.com/nkaz001/hftbacktest) 2.4.4 + Avellaneda-Stoikov | Would quoting this pair pay, with queue position, latency and the maker fee? |
| PICK MM PAIRS | [KalshiMarketMaker](https://github.com/rodlaf/KalshiMarketMaker)'s market selection | Which liquid pairs could pay two maker fees at all? |
| TRAIN PPO | [TensorTrade](https://github.com/tensortrade-org/tensortrade) 1.0.4 + Stable-Baselines3 PPO | Does a reinforcement-learning agent beat buy-and-hold on bars it never saw, across seeds? |
| CHRONOS FORECAST | [Chronos-Bolt](https://huggingface.co/amazon/chronos-bolt-small) (chronos-forecasting 2.3.2, CPU torch) | Does a pretrained time-series model call the next bars better than a coin flip? |
| FORECAST (model select) | [TimesFM 2.5](https://huggingface.co/google/timesfm-2.5-200m-pytorch) (timesfm 3.0.2, same environment) | The same question, asked of a second, independent foundation model |
| FORECAST (model select) | [Kronos](https://github.com/shiyu-coder/Kronos) small / mini (own environment, pinned commit) | The same question, asked of a model pretrained on K-lines (OHLCV) rather than on one price series |

Set up (or repair) the environments: `python scripts/setup_engines.py` (all) or `python scripts/setup_engines.py
vectorbt nautilus`. It uses `uv` when available (Python 3.12), installs the pinned versions from
`runner.ENGINES` and probes that the compiled parts load on this machine. All four load natively on this Windows
machine (Application Control allows these builds; LEAN and the THX-02 sidecar still need WSL).

## VectorBT: walk-forward parameter sweep (`workers/vbt_sweep.py`)
Three grids on the coin / interval / fee chosen at the top of the Lab (1,000 bars): moving-average cross
(174 fast/slow cells), RSI reversion (60 cells), Bollinger reversion (16 cells). Signals are decided on bar *t*'s
close and filled at bar *t+1*'s open (the Lab's rule), long only, fee and slippage per side. The first 70 % of
bars pick each grid's best cell by Sharpe (at least 5 trades); that cell is then judged on the last 30 %. The
panel also shows the share of all cells that made money out of sample and the in-sample vs out-of-sample rank
correlation: near 0 or negative means the grid's "best" cell is noise.
First run (30 Nov, BTCUSDT 1h): the moving-average grid's winner lost out of sample and only 1-2 % of its 174
cells were positive (rank correlation about 0); RSI and Bollinger reversion made +1.4 % / +2.1 % out of sample
while buy-and-hold lost 7 %.

## NautilusTrader: event-driven cross-check (`workers/nautilus_replay.py`)
The Lab strategy's own entries and exits (`engines/jobs.lab_plan`, same rule as `strategy_lab.backtest`) are
replayed in a Nautilus `BacktestEngine`: a `CurrencyPair` on venue BINANCE with the chosen taker fee, a cash
account, NETTING positions, market orders on the signal bar. Round trips are rebuilt from Nautilus' own
`OrderFilled` events and compared with the Lab trade by trade (keyed by the signal bar). Nautilus fills on the
signal bar's close, the Lab on the next bar's open; on a 24/7 market those are nearly the same price.
First run: EMA cross 12/26, RSI-2 and Donchian on BTCUSDT 1h matched 17/17, 7/7 and 8/8 trades, largest
per-trade gap 0.004 %.

## HftBacktest + Avellaneda-Stoikov market making (`l2_recorder.py`, `avellaneda_stoikov.py`, `workers/hft_mm.py`)
1. `l2_recorder.record` captures the Binance spot combined stream (`<sym>@depth@100ms` + `<sym>@trade`) and one
   REST depth snapshot to `work/engines/l2/<SYM>-<UTC>.jsonl.gz` (public data, no keys), with the pair's tick
   and lot size. A recording of the same pair from the last hour is reused.
2. The worker converts it to HftBacktest events (diffs at or before the snapshot's `lastUpdateId` dropped,
   Binance's rule), then replays every book change and trade with a power-probability queue model, 20 ms order
   and response latency, post-only (GTX) quotes and a value fee model.
3. Quotes come from Avellaneda-Stoikov in basis points of the mid (one parameter set fits BTC and DOGE):
   reservation offset `-q γ σ² τ`, total spread `γ σ² τ + (2/γ) ln(1 + γ/κ)`. σ is the EWMA volatility of the
   mid; κ is fitted live from how far beyond the mid trades print (`λ(d) = A e^(-κ d)`, the GLFT calibration),
   on a grid scaled to half a tick. Inventory beyond `max_position` quotes stops on that side.
4. The same quotes run twice: with the maker fee (net) and without (gross edge), so fee drag and adverse
   selection are separate numbers.
First run (DOGEUSDT, 5 min, 10 bp maker fee): 6 fills, κ 0.97/bp, quoted spread 5.4 bp; gross -10 bp of the
quote size (adverse selection), net -70 bp. Spot market making at the standard Binance maker fee does not pay
on liquid pairs, which is what the catalog's "passive market making: no" row already said.

**PICK MM PAIRS** is KalshiMarketMaker's dynamic market selection on Binance: for the 25 most traded USDT pairs,
the live spread, the 1-minute volatility and the Avellaneda-Stoikov spread, scored by
`max(model spread, live spread) - 2 × maker fee`. It is a screen (κ is not measured without a recording);
run MARKET MAKING on a candidate for the queue-aware verdict. KalshiMarketMaker itself trades Kalshi prediction
markets with Kalshi API keys; ZILLERS does not connect to Kalshi, it uses the bot's model on Binance data.

## TensorTrade + PPO (`workers/rl_ppo.py`)
TensorTrade's default environment (simulated exchange with the chosen commission, USDT and coin wallets, BSH
all-in/all-out actions, position-based-return reward, a 20-bar window of log return, RSI, MACD histogram and
volume z-score) trains a Stable-Baselines3 PPO agent on the first 70 % of bars, with three seeds, and judges each
deterministically on the last 30 %. The panel shows every seed: a wide spread between seeds means the result is
mostly luck. TensorTrade fills at the close the agent has just seen (slightly kinder than the Lab's next open).
First run (BTCUSDT 1h, 2,048 steps): out of sample +5.3 %, -1.1 % and -9.1 % by seed vs buy-and-hold -6.9 %.

## Chronos-Bolt forecasts (`workers/chronos_forecast.py`, added 2026-12-04)
amazon/chronos-bolt-small (Apache-2.0) is downloaded once from Hugging Face into `work/engines/hf` (git-ignored).
At every origin in the last 30 % of bars it forecasts the close `horizon` bars ahead (q10 / q50 / q90) from the
512 bars up to that origin, zero-shot. It reports:
- direction hit rate, with a binomial p-value against a coin flip on non-overlapping forecasts only;
- rank IC, and error against a no-change forecast;
- how often the actual close fell inside the 80 % band;
- a long-only rule that holds for `horizon` bars when the median forecast beats the round-trip fee, on
  non-overlapping origins.

The model was released in Nov 2024, so 2026 bars cannot be in its training data.
First run (BTCUSDT 1h, 6 bars, 294 forecasts):
- direction right 55.4 %, p 0.28, so not proven;
- rank IC 0.16; error 3.7 % worse than no change; the 80 % band held 78 %;
- the rule made +3.9 % in 22 trades while buy-and-hold lost 13.9 %.

## TimesFM 2.5 forecasts (same worker, added 2026-12-05)
Google's google/timesfm-2.5-200m-pytorch (200M parameters, Apache-2.0) is the second forecaster. It runs in the
`chronos` environment (`timesfm==3.0.2` needs only numpy, torch, safetensors and huggingface_hub, which Chronos
already pins), and its weights download into `work/engines/hf`. `workers/chronos_forecast.py` chooses the model
from `model`, so both go through the same rolling-origin code and give the same report. Call it with
`jobs.timesfm_forecast(...)` or `jobs.chronos_forecast(..., model=jobs.TIMESFM)`. `jobs.FORECAST_MODELS` lists the
models allowed. TimesFM 3.0's weights are licensed for non-commercial use only, so they are not used here.

Settings: context 512, `normalize_inputs`, the continuous quantile head, flip invariance (each batch is forecast
twice, once on the series and once on its mirror), no quantile crossing and no `torch.compile` (that needs a C
compiler). q10 / q50 / q90 are the model's 0.1 / 0.5 / 0.9 deciles. TimesFM 2.5 came out in Sep 2025, so 2026
bars cannot be in its training data.

The dashboard's `/api/lab/engine?kind=chronos` route takes a `model` parameter (checked against
`jobs.FORECAST_MODELS`); the Lab's model select sends it.

First run, same 999 closed BTCUSDT 1h bars for both. Forecasts 6 bars ahead from 294 origins, 2026-11-23 04:00 to
2026-12-05 09:00 UTC. 10 bp fee.

| | Chronos-Bolt small | TimesFM 2.5 200M |
|---|---|---|
| Direction right (p vs coin flip, n = 49) | 54.8 % (p 0.28) | 45.9 % (p 0.80) |
| Rank IC | +0.11 | −0.09 |
| Error vs no change | 8.7 % worse | 8.3 % worse |
| Close inside the 80 % band | 74 % | 80 % |
| Long-only rule (buy-and-hold −28.0 %) | −19.5 %, 23 trades, 39 % won | −16.8 %, 19 trades, 37 % won |
| Latest median 6 bars on (last close 42,266) | 43,572 (band 41,015 – 45,558) | 42,241 (band 38,248 – 45,820) |
| Run time on this CPU | 16 s | 206 s |

Neither model calls direction better than a coin flip, and neither beats a no-change forecast. TimesFM's band
held 80 % of closes, exactly where an 80 % band should be, but its direction calls ran the wrong way (rank IC
below 0). In a falling market (39 % of windows went up), both rules lost less than buy-and-hold because they were
often out of the market, not because they had an edge. TimesFM's median stays near the last close, while
Chronos's median sits 3 % above it. The two models disagree, which is reason enough not to trade on either
forecast alone.

## Tests
`tests/test_timesfm_forecast.py`: the model allow-list, a synthetic TimesFM run that must give Chronos's report
keys on the same origins, and a real BTCUSDT 1h run (skips offline or without the environment / weights).
`tests/test_research_engines.py`: Avellaneda-Stoikov formulas, κ fit, market selection, the Lab plan and trade
comparison and the credential stripping run everywhere; VectorBT, NautilusTrader and HftBacktest runs (synthetic
candles and a synthetic order-book recording, no network) run when their environment exists; the PPO run also
needs `ZILLERS_SLOW_TESTS=1`.


## Kronos forecasts (same worker, engine `kronos`, added 2026-12-06)
[Kronos](https://github.com/shiyu-coder/Kronos) (MIT) is a foundation model for candlesticks: it tokenises the whole
OHLCV bar, not one price series. It is not on PyPI, so `runner.ENGINES["kronos"]` downloads the GitHub source at a
pinned commit (`67b630e6…`) from codeload.github.com only, unpacks just its `model/` package into
`work/environments/kronos/kronos_src` (with a zip-slip check), and installs torch, pandas, einops, huggingface_hub
and safetensors at pinned versions. Weights: NeoQuasar/Kronos-small (with Kronos-Tokenizer-base) or Kronos-mini
(with Kronos-Tokenizer-2k), downloaded into `work/engines/hf`.

Install once (downloads torch and the source; the weights come on the first forecast):
`python scripts/setup_engines.py kronos`. Then choose **Kronos small** or **Kronos mini** in the Lab's forecast
model select. Kronos samples paths, so each origin draws 8 seeded paths and q10 / q50 / q90 are their quantiles;
the report (pinball loss vs naive, hit rate, coverage) is the same as for Chronos and TimesFM. It is slower:
120 origins at most, one-hour timeout. Like the other forecasters it is research only and never trades.
