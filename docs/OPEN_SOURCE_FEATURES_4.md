# Terminal features, the blocking fix and the fund-size algorithm (2026-12-06)

Sources: the Bloomberg / TradingView replacement list at fck-bloomberg-tradingview.fullist.dev and the Jane Street
kits at fck-janestreet.fullist.dev. Everything below is an independent implementation. Nothing here places an
order on its own: each feature is research, display, or a RiskBot veto / shrink.

## 1. Why coins stopped trading, and the fix

**Cause.** On 6 Dec at 17:15 the learning agent's decay rule saw `trend_structure` losing with 95 % confidence
(n ≥ 20, mean + 1.96·se < 0) and set `enabled = false`. Nothing ever switched it back on. `trend_structure` was the
fleet's only idea source, so RiskBot vetoed all 302 intents that followed (`CONTROLLER_OFF`) and the funnel
showed 0 fills.

**Fix** (`cryptoscope/learning/adapt.py`, `cryptoscope/execution/controllers.py`):

| Situation | Before | Now |
|---|---|---|
| Decayed | off forever | off, with `retry_at` = now + 48 h × 2^off_count (14 days at most) |
| Off by learning, evidence cleared | stays off | back on at ≤ 0.5× size |
| Off by learning, retry time passed, PAPER | stays off | paper probation at 0.25× size |
| Pinned by the operator, PAPER | — | stays on at 0.25× size even while decayed |
| Switched off by an admin | — | never touched |
| LIVE / SHADOW | — | the rule only ever switches off |

- Each controller now records `off_by` (admin or learning), `retry_at`, `off_count` and `pinned`. The Bots page shows
  a Pinned column and who switched a strategy off.
- A new startup check, `controllers`, warns when any strategy is off.
- `trend_structure` was switched back on and pinned, as the operator decided on 6 Dec.

## 2. Fund-size algorithm (`cryptoscope/execution/fund_profile.py`)

The account's NAV sets the tier, and the tier sets how the strategies trade:

| Tier | NAV | Positions | Order share | Risk to stop | Max participation of 24 h volume |
|---|---|---|---|---|---|
| micro | < $500 | 3 | 30 % | 1.00 % | 0.20 % |
| small | < $5k | 6 | 18 % | 0.75 % | 0.10 % |
| medium | < $50k | 10 | 10 % | 0.50 % | 0.05 % |
| large | < $500k | 15 | 7 % | 0.35 % | 0.02 % |
| institutional | ≥ $500k | 20 | 5 % | 0.25 % | 0.01 % |

- **Smallest position:** Binance's $5 minimum notional × 2.2 when the strategy scales out, so a half exit still
  clears the minimum.
- **Impact:** square-root law, impact = 0.7 · σ_daily · √(order / 24 h volume).
- **Round trip:** 2 fees + spread + 2 × impact.

**RiskBot gate** (`ZILLERS_FUND_PROFILE` = `apply` | `report` | `off`). It vetoes or shrinks, and never sizes up:
- `FUND_MAX_POSITIONS`: the fund already holds as many positions as its tier allows.
- `FUND_LIQUIDITY`: the coin's 24 h volume can't absorb the smallest position.
- `FUND_COST`: the target is less than 2.5× the round-trip cost at this size.
- **Shrinks:** to the order share, the coin's liquidity cap, and the tier's risk to the stop.
- **At fleet start:** the only raise lifts the per-order cap so a tiny fund's orders clear the minimum. The position
  count is tightened only outside paper test mode.
- **Paper test mode:** keeps its own position count and 1/N size. Only liquidity caps it.

**Where it runs:**
- Market data (volume, spread, Parkinson σ) comes from Binance's public 24 h ticker. The learning agent refreshes it
  every 6 h.
- The P&L page has a FUND PROFILE panel, including a what-if NAV and a ladder from $100 to $10M.

**Calibration:** a cost bar of 0.25 would have vetoed 35 of the last 74 approved trades, rebuilding the blocking
problem. At 0.40 it vetoes 4 of 74.

## 3. Features mapped from the two sites

| Function (site) | ZILLERS | Status |
|---|---|---|
| GP price chart | Desk chart (Lightweight Charts) | existing |
| EQS screener | Scanner page | existing |
| ECO economic calendar | Markets → US macro calendar | existing |
| Positioning (COT) | Markets → CME futures positioning | existing |
| ALRT alerts | Desk alerts + Telegram, **now also ntfy push** (`NTFY_TOPIC`, `NTFY_SERVER`) | added |
| PORT portfolio risk (Riskfolio-Lib) | P&L → PORTFOLIO RISK: VaR / CVaR 95 % 1 day, risk shares, diversification, correlation, all-stops loss | added |
| YCRV yield curve (FRED / Treasury) | Markets → US TREASURY YIELD CURVE: today vs a month ago, 2s10s, 3m10y, inversion | added |
| FXIP currencies (Frankfurter) | Markets → DOLLAR table, 1-month change, broad dollar move | added |
| Relative rotation | Markets → RELATIVE ROTATION vs BTC (RRG with tails) | added |
| Terminal command line | `/` or `` ` `` on any page: `BTC GP`, `ETH FP`, `PORT`, `YCRV`, `RRG`, `LL`, `MRK` … | added |
| Order flow (Flowsurface) | Lab footprint | existing (third pass) |
| Backtesting / paper trading (vectorbt, Freqtrade) | Lab, paper fleet | existing |
| Data export (CCXT) | arbitrage scanner | existing (third pass) |
| Jane Street: adverse selection | P&L → MARKOUTS at 1 / 5 / 15 / 60 min after each entry, with a verdict | added |
| Jane Street: information propagation | Markets → LEAD-LAG: does BTC move first? 5 % and Bonferroni bars | added |
| Jane Street ETC bot / Hummingbot market making | arbitrage scanner; market making is not a retail edge here | existing / skipped |
| FA / CF / HDS company financials, filings, 13F | equities only | skipped |
| OMON options chain, YAS bonds, WIRP rate odds | no crypto spot equivalent the fleet could use | skipped |
| IB chat | Telegram commands | existing |
| TOP news | not built: headlines don't feed any gate, and a news feed needs a third-party source | skipped |

## 4. Routes

| Route | What |
|---|---|
| `GET /api/fund/profile?nav=` | fund profile + ladder (NAV 1 … 1e9) |
| `GET /api/macro/rates` | yield curve + FX (1 h cache) |
| `GET /api/markets/rrg?interval=4h\|1d\|1w` | RRG of the fleet's coins vs BTC |
| `GET /api/lab/lead-lag?interval=1m\|5m\|15m\|1h` | lead-lag table |
| `GET /api/pnl/markouts` | markouts of this account's entries |
| `GET /api/pnl/port-risk` | portfolio risk of the open book |

**Tests:** `tests/test_terminal_features.py` (26 offline tests).
