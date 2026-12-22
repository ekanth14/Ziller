# Strategy research, 2026-12-06

Eight new long-only strategies for the Strategy Lab (`cryptoscope/desk/strategy_research.py`), registered in
`strategy_lab.STRATEGIES` (now 89; 75 regime variants). They go through the same backtest and the same promotion
gate as every other Lab strategy, and **none trades before it passes that gate**. All decide on bar *t*'s close
from bars up to *t* only (the Lab's lookahead check passes on all eight) and settle within 300 bars of history
(`bias_check.startup`), so what the Lab measures is what the live LabSignalBot would do.

| key | idea | rule (defaults) | source |
|---|---|---|---|
| `kalman_trend` | local linear trend filter | level + slope Kalman filter on log price, noise from an EWMA of squared returns; long when the slope's t-stat > 2 with price above the level, out when the slope turns negative | Harvey (1989), *Forecasting, Structural Time Series Models and the Kalman Filter* |
| `ibs_revert` | internal bar strength | IBS = (close − low) / (high − low) < 0.15 on a bar wider than 0.5 × ATR14, above EMA100; out at IBS > 0.7, a close above the previous high, or 8 bars | Pagonidis (2014), *The IBS Effect: Mean Reversion in Equity ETFs* |
| `vr_switch` | variance-ratio regime switch | VR(4) over 96 bars; VR > 1.2 → momentum entry (4-bar return > 0, close > EMA20), VR < 0.8 → buy a 4-bar drop below −1.5 sd, out at SMA20; ≤ 16 bars | Lo & MacKinlay (1988), variance-ratio test |
| `hour_drift` | time-of-day seasonality | mean return of the coming UTC hour over the last 288 bars (one sample a day), > 8 bp with t > 3 on ≥ 10 samples → hold that hour; 4h bars use their hour, daily bars the weekday; flat below 1h | intraday seasonality, learned causally (no fixed hour is hard-coded) |
| `taker_flow` | aggressive order flow | OI = 2·taker_buy/volume − 1, EWMA(4), 96-bar z > 2 on an up bar above EMA50; out at z < 0, close < EMA20 or 8 bars | Chordia & Subrahmanyam (2004), order imbalance and returns |
| `pe_trend` | permutation entropy | order-3 permutation entropy of 48 closes in its lowest 20 % of 200 bars, 24-bar return > 0, close > EMA50; out above its median, close < EMA20 or 16 bars | Bandt & Pompe (2002), permutation entropy |
| `volume_shock` | high-volume return premium | log-volume z vs the previous 96 bars > 2.5 on an up bar closing in its top 30 % above EMA50; out below the shock bar's low or after 8 bars | Gervais, Kaniel & Mingelgrin (2001), *The High-Volume Return Premium* |
| `clenow_momentum` | regression momentum | 90-bar least-squares fit of log price: R² > 0.6, slope > 0, close > EMA50; out at R² < 0.3 or slope < 0 | Clenow (2015), *Stocks on the Move* |

`taker_flow` needs Binance's taker-buy volume (klines field 9). `desk/feed.fetch_klines` and
`learning/features.klines` now keep it as `taker_buy_volume`, and `features._bar` sums it when every
1-minute bar has it. Candles without it give no trades. They never get a guessed value.

## How they were tested

`gate_research.py`: the fleet's 23 coins, 30 days of closed 15m Binance bars each. Every Lab strategy, the six
regime variants of the new ones, and the fleet's own `trend_structure` rule (AnalystBot, EMA9 > EMA21 with
close > EMA9) as a baseline ran through `strategy_lab.gate_candidates`: each entry becomes the SCALP bracket the
bot would place (target 0.5–1 %, stop sized to ATR, 4 h time limit, ≥ 10 bp fee per side). The gate counts only
trades that stay inside one CPCV group, deflates the Sharpe ratio by every strategy tried, and computes one PBO for
the whole candidate set.

### Results

**No strategy passed the gate, new or old, on any coin.** The 30 days tested were a steep fall: the 23 coins' median
buy-and-hold was −36.6 %. The gate charges ≥ 10 bp per side, so 20 bp of every trade's result goes to fees before
any edge shows.

15m bars, 30 days, 23 coins (2,880 bars each, median PBO 0.16), 96 candidates:

| strategy | OOS trades | expectancy per trade, after fees | win rate | coins with expectancy > 0 |
|---|---:|---:|---:|---:|
| `trend_structure` (the fleet's current rule) | 2,634 | −30.3 bp | 38 % | 0 |
| `kalman_trend` | 522 | −18.0 bp | 47 % | 1 |
| `taker_flow` | 372 | −22.0 bp | 43 % | 4 |
| `taker_flow@trend` | 134 | −21.2 bp | 43 % | 6 |
| `vr_switch` | 1,006 | −23.9 bp | 43 % | 0 |
| `ibs_revert` | 1,918 | −25.1 bp | 41 % | 0 |
| `pe_trend` | 616 | −29.0 bp | 40 % | 1 |
| `clenow_momentum` | 179 | −34.6 bp | 35 % | 2 |
| `volume_shock` | 136 | −48.5 bp | 29 % | 1 |
| `hour_drift` | 0 | (needs 1h bars) | | |
| best of all 96: `vol_tsmom` | 527 | −11.4 bp | 50 % | 7 |
| median of all 96 | | −27.0 bp | | |

1h bars, 120 days, same coins (the research strategies and the baseline):

| strategy | OOS trades | expectancy per trade, after fees | win rate |
|---|---:|---:|---:|
| `trend_structure` | 3,452 | −25.1 bp | 41 % |
| `pe_trend` | 822 | −16.3 bp | 49 % |
| `clenow_momentum` | 170 | −20.1 bp | 45 % |
| `taker_flow` | 407 | −23.1 bp | 43 % |
| `kalman_trend` | 551 | −27.6 bp | 39 % |
| `ibs_revert` | 2,134 | −29.4 bp | 40 % |
| `vr_switch` | 1,101 | −30.1 bp | 40 % |
| `hour_drift` | 157 | −40.3 bp | 33 % |
| `volume_shock` | 205 | −44.5 bp | 35 % |

What this means:

- Every rule lost money per trade in this period after fees, the fleet's own rule included.
- On 15m bars `kalman_trend` and `taker_flow` lost 8–12 bp less per trade than the fleet's `trend_structure`. On 1h bars
  the order changes (`pe_trend` first, `kalman_trend` behind the baseline). A ranking that flips between timeframes
  is noise, not an edge. None of the eight trades: the LabSignalBot only trades what passes the gate. The daily
  strategy search keeps testing them, with their @trend / @range variants, as the market changes.
- `trend_structure` (AnalystBot: long whenever EMA9 > EMA21 and close > EMA9) is the one rule the fleet trades without
  the gate. In this period it is among the weakest on 15m: −30.3 bp per trade over 2,634 trades. Paper test mode is
  there to test it, and these numbers are its test result.

## QuantBot, the fleet's second signal bot

QuantBot (`orchestrator/bots/quant_bot.py`) had never emitted a signal. It read `divergence["bullish_absorption"]`
and the regime `COMPRESSION`, but the analysers return `divergence["divergence"] == "BULLISH_ABSORPTION"` and the
regime `COMPRESSION_SQUEEZE`. After the repair, its BUY signals were replayed on 29.7k stored 15m bars of 33 coins
with the fleet's bracket (0.8 % / 0.8 %, 16 bars, 20 bp round trip): **−29.0 bp per trade, 42 % wins**, against
−26.5 bp and 43 % for an entry on every bar. That is no edge. Its signals are therefore **shadow** by default:
journaled and shown on the LIVE page as the `quant_alpha` source, but not traded. `ZILLERS_QUANT_TRADES=1` lets them
trade.
