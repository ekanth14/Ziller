# Open-source ideas in ZILLERS crypto

Seven open-source trading projects were reviewed. Each feature below is an independent implementation of
an idea from one of them. No code was copied.

| Project | Already in ZILLERS before | Added now |
|---|---|---|
| [freqtrade](https://github.com/freqtrade/freqtrade) | Protections: cooldown, stop-loss guard, low-profit pairs, drawdown lock (`cryptoscope/execution/protections.py`) | **Bias check**: lookahead and startup (recursive) analysis of every Lab candidate. The promotion gate now refuses any strategy that reads future bars. |
| [backtesting.py](https://github.com/kernc/backtesting.py) | SQN and other statistics | **Parameter robustness map**: the `optimize` heatmap idea, used to measure a strategy's fragility, never to pick parameters. |
| [vectorbt](https://github.com/polakowo/vectorbt) | none | **Vectorised sweep**: every grid cell is backtested in one array pass. It matches the Lab's own backtest exactly. |
| [QuantConnect LEAN](https://github.com/QuantConnect/Lean) | Fill, slippage and spread models; time stop; trailing stop; LEAN statistics; insight scoring; rotation weighting | **LEAN cross-check**: the real LEAN engine replays a Lab strategy with its own Binance brokerage and fee models, compared trade by trade. |
| [nautilus_trader](https://github.com/nautechsystems/nautilus_trader) | none | **L2 order-book fills**: paper entries walk Binance depth for their size, and entries are skipped when the book is too thin. |
| [trader-skill](https://github.com/Jakeschincariol/trader-skill) | Risk gates and budget sizing (RiskBot, governor) | **India tax view**: the `trader-tax` idea on the P&L page, with VDA rules. **Price alerts**: the `trader-alerts` idea on the Desk, sent to Telegram. |
| [jpmorganchase/python-training](https://github.com/jpmorganchase/python-training) | none | Nothing. It is teaching notebooks (Python basics, pandas, plotting), with no trading logic to adopt. |

## Bias check (Lab → BIAS CHECK)

**Lookahead.** The strategy is re-run on the history cut at 8 points. A causal rule gives the same decisions
up to each cut. On BTCUSDT 1d all 38 candidates passed.

**Startup.** The strategy is re-run from later start points. "Startup bars" is how long it takes to agree with
the full-history run for good. More than 300 bars is flagged UNSTABLE.

`jump_regime` was UNSTABLE: its jump model was refit on an expanding window counted from the first bar, so a rolling live window gave different states than the backtest. It now fits on the last 250 bars only and refits on calendar-anchored bars (every 25 bars since the epoch). It settles after 270-285 bars on BTC/ETH (1d and 1h) and still passes the lookahead check. The 250/25 settings were chosen before looking at results.

The check takes about a minute and runs as a background job (`/api/lab/bias`). Shift-click re-runs it.

## Parameter robustness map (Lab → PARAMETER ROBUSTNESS)

Ten strategies take their two main parameters on a grid. The defaults are unchanged and proven identical.

- **Plateau:** the median Sharpe of the default's 8 neighbours divided by the default's Sharpe.
- **Cells Sharpe > 0:** the share of the grid with a positive Sharpe.
- **Best cell DSR p:** the best cell's Deflated-Sharpe p-value, counting every cell searched as a trial.

On BTCUSDT 1d even the best cell of every grid has DSR p ≥ 0.5. Choosing it would be fitting noise, which is
why the map never changes a strategy or the gate.

## LEAN cross-check (Lab → LEAN CROSS-CHECK)

`cryptoscope/desk/lean_crosscheck.py` and `cryptoscope/lean/` replay a Lab strategy in LEAN:

1. Exports the Binance bars in LEAN's crypto format (`crypto/binance/<hour|daily>/<sym>_trade.zip`).
2. Writes the Lab's position changes to a job file.
3. Runs `ZillersCryptoAlgorithm` in LEAN with `BrokerageName.Binance` (cash account) and LEAN's
   BinanceFeeModel. The fee is taken in the coin on buys.
4. Compares the two trade lists, keyed by signal bar.

Supports 1h and 1d. Today's bars (UTC) are left out for both engines, because a LEAN backtest ends yesterday at
the latest.

Example results, all at 10 bp:

| Coin | Interval | Strategy | Trades matched | Lab return | LEAN return | Largest per-trade gap |
|---|---|---|---|---|---|---|
| BTC | 1d | EMA cross | 18 / 18 | 18.96 % | 18.97 % | 0.055 % |
| BTC | 1h | EMA cross | 18 / 18 | −21.26 % | −21.28 % | 0.003 % |
| ETH | 1d | Supertrend | 12 / 12 | −19.55 % | −19.59 % | 0.040 % |
| SOL | 1h | Bollinger | 21 / 21 | −8.77 % | −8.77 % | 0.021 % |

**Setup.** LEAN is already built for ZILLERS India.

- **Windows:** LEAN runs in WSL (Ubuntu) from `~/lean`, with the .NET 10 SDK in `~/.dotnet`.
- **macOS/Linux:** the same folders, run natively.
- The first run builds the algorithm into `~/zillers-crypto-lean` (about a minute).
- Jobs and results go to `work/lean-run/`, which is git-ignored.

```bash
git clone --depth 1 https://github.com/QuantConnect/Lean.git ~/lean
curl -fsSL https://dot.net/v1/dotnet-install.sh | bash -s -- --channel 10.0 --install-dir ~/.dotnet
cd ~/lean && ~/.dotnet/dotnet build Launcher/QuantConnect.Lean.Launcher.csproj -c Release
```

## Order-book fills (paper trading)

A paper market entry walks the top 100 ask levels of Binance's `/api/v3/depth` for its quantity and fills at the
volume-weighted price. Quantity beyond the visible book is priced at the last level plus 5 bp.

An entry is skipped when its fill would sit more than `ZILLERS_MAX_ENTRY_IMPACT` above the mid price (default
`0.005`, which is 0.5 %). If no depth is available, the previous best-bid/ask fill is used.

## India tax view (P&L → INDIA TAX VIEW)

Each financial year (April to March, IST) shows the following, from the fleet's closed paper trades:

- **Gains taxed:** each winning sale is taxed at 31.2 % (30 % plus 4 % cess). The gain is before fees, which
  are not deductible.
- **Losses:** losses cannot be set off against gains or carried forward.
- **TDS:** 1 % of each sale is withheld by Indian exchanges. It is credited against the tax, so any excess is
  refundable.

Surcharge is not modelled. It is an estimate, not tax advice.

## Price alerts (Desk → section 4)

- **Access:** admin only (session and CSRF token).
- **Firing:** an alert fires once when the last price crosses its level (above or below). It is checked every
  30 s and sent to the owner's Telegram chat.
- **Orders:** none. Alerts only notify.
- **Storage:** `work/runtime/price_alerts.json`. Turn the checker off with `ZILLERS_PRICE_ALERTS=0`.
