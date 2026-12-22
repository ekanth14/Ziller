# Client trade audit

Judges a crypto strategy from its list of past trades, without its rules. Use it when a strategy isn't coded in the Lab.

**Where:** Lab → CLIENT TRADE AUDIT (admin sign-in). Code: `cryptoscope/desk/trade_audit.py`.

## Run an audit

1. Choose the CSV file and type the coin as Binance writes it, such as `BTCUSDT`.
2. Set the cost per side. 10 bps (0.10%) is the usual Binance spot fee.
3. Set the time zone the file was exported in. If it is wrong, the audit says so and offers the right one.
4. Enter how many versions of the strategy were tried. Ask the client for this number: more versions mean a higher bar.
5. Press **AUDIT TRADES**, then open or download the client report. To make a PDF, print the report from the browser.

One file is audited at a time. Results stay in memory for an hour and are gone after a dashboard restart, so download the
report. The trades are never saved to disk; Binance is asked only for the coin's candles on those dates.

## Files it reads

| Source | Needs |
|---|---|
| Any CSV, one row per trade | `entry_time`, `exit_time`, `side`, `entry_price`, `exit_price`. Optional: `symbol`, `pnl_pct` |
| TradingView "List of trades" | Trade number, type, date and price columns, two rows per trade |
| freqtrade trades | `open_date`, `close_date`, `open_rate`, `close_rate`, `is_short`, `pair` |

```
entry_time,exit_time,side,entry_price,exit_price
2026-01-02 03:00,2026-01-02 09:00,long,100,103
```

- Dates must be `YYYY-MM-DD HH:MM`, ISO with an offset, or a Unix time. `03/04/2026` is refused because it could be March or
  April.
- Commas, semicolons and tabs all work, and so do decimal commas in semicolon files.
- Rows that can't be used are counted and explained in the report. Repeated rows count once.
- Limits: 1.8 MB and 20,000 rows. One coin per audit.

The TradingView and freqtrade readers were tested on files made to match those formats, not on real client exports. Check
the first real one by hand.

## The checks

The first failed check is the verdict.

| Check | Passes when | Verdict if it fails |
|---|---|---|
| Prices | At least 90% of fills lie inside the market's range at that time (0.3% allowance for other exchanges) | The prices do not match the market |
| Costs | Money is left after the cost per side | Loses money after costs |
| Enough trades | At least 30 separate trades; overlapping ones count once | Too few trades to judge |
| Luck | At most 5% of 2,000 random placements of the same trades do as well | No better than luck |
| Later trades | The last 30% of trades make money | Stops working in the later trades |
| Versions tried | Deflated Sharpe of at least 95% | Not strong enough to rule out luck |

- **Random placements** keep each trade's side and length, and keep overlapping trades together. Only the timing changes.
- **Perfect fills don't pass.** The luck check runs twice: at the client's prices and at candle opens. Both must pass, so a list
  that always buys the low and sells the high at random times fails.
- **Very short trades** give "Timing could not be tested" when over a quarter of them open and close inside one candle.
- **Candle size** is the finest that covers the period in 30,000 candles, or the size of the client's chart if that is larger.

## How far to trust it

- On 700 simulated lists of purely random trades, the luck check passed 5-7% of them (it is set to 5%), and 18 lists (about 3
  in 100) passed every check. A pass is evidence, not proof. The report says this.
- On real Binance data it matched the Lab exactly for RSI-2 on Bitcoin: -1.9093% over 19 daily trades and +0.5360% over 11
  four-hour trades.
- Its luck percentage differs slightly from STRATEGY VERDICT's, because a trade list doesn't show how long the strategy
  waited before its first trade or after its last.

## What it cannot check

- Whether the trades were really placed.
- The rules themselves: look-ahead errors, or the clock test in STRATEGY VERDICT. For those, code the strategy in the Lab.
- Whether the list was picked from several, or tuned on the same dates.
- Order size, liquidity, funding and borrowing. Shorts and futures are checked against spot prices.
- Options, or coins that Binance spot doesn't list.
- Files whose clock changes for summer time. Ask for an export in UTC.

## API (admin only)

- `POST /api/lab/audit` with `{csv, symbol, fee_bps, tz_minutes, variants, label}` returns `{id}`. It needs the CSRF token.
- `GET /api/lab/audit?id=…` returns the progress or the result.
- `GET /api/lab/audit/report?id=…` returns the client report; add `&download=1` to save it.

Tests: `tests/test_trade_audit.py`.
