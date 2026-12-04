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

## Tests
`tests/test_research_engines.py`: Avellaneda-Stoikov formulas, κ fit, market selection, the Lab plan and trade
comparison and the credential stripping run everywhere; VectorBT, NautilusTrader and HftBacktest runs (synthetic
candles and a synthetic order-book recording, no network) run when their environment exists; the PPO run also
needs `ZILLERS_SLOW_TESTS=1`.
