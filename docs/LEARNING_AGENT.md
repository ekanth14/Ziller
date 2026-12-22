# Learning agent

ZILLERS crypto reviews its own trade decisions every hour and learns which contexts lose money. RiskBot then
avoids those contexts, and the agent unlearns a lesson when it stops being true. Code: `cryptoscope/learning/`.

## Paper only, and restrictions only

Lessons can only veto an entry or halve its size. They never add a trade, enlarge one or loosen any other
gate. If the lessons file or the market data is unavailable, nothing changes and every other gate still
applies.

## What it does, every hour

1. **Score.** Every TradeIntent whose time limit has passed is replayed on the 1-minute Binance candles that
   followed it. This includes vetoed intents, so it is "what would have happened". Each replay uses the
   intent's own stop, target and time limit (4 h scalp, 12 h swing):
   - The fee is 0.1 % per side.
   - A candle that touches both the stop and the target counts as a stop.
   - A gap through the stop fills at the worse price.
2. **Describe.** The agent records each decision's context, using only bars that had closed before it:
   - strategy, coin and profile (scalp or swing);
   - time of day and weekend;
   - ATR volatility and the trend against EMA50 (15-minute bars);
   - BTC's 1-hour regime and the coin's 24-hour move;
   - reward-to-risk, the debate verdict and the THX-02/Laya probability.
3. **Learn.** It finds contexts (one feature, or two together) where taking the trade lost money:

   | Status | What RiskBot does | Needs |
   |---|---|---|
   | ACTIVE | Vetoes matching entries | ≥ 20 decisions on ≥ 3 different days. Average below zero and below the other decisions. Benjamini–Hochberg q < 0.10 across every context tested. The newest 30 % also lost money. |
   | CAUTION | Halves the size | ≥ 12 decisions, p < 0.05 before the false-discovery correction |
   | RETIRED | Nothing | Was ACTIVE or CAUTION, but ≥ 15 matching decisions since then made money, or the evidence faded. It can only return after 7 days. |

   Every lesson must be a context, not the whole system. It covers at most half of the decisions, and at least
   20 fall outside it. Contexts that select the same decisions are merged into the simplest one. Only the last
   60 days count, and hysteresis stops lessons flickering on and off.
4. **Apply.** ACTIVE and CAUTION lessons are written to `work/runtime/lessons.json`. RiskBot reads that file
   before every entry (`cryptoscope/learning/guard.py`) and computes the live context with the same code.
5. **Report.**
   - The P&L page's LEARNING AGENT panel shows the system's edge, the lessons, contexts it is watching, the
     gate audit and a log of changes.
   - Every change goes to Telegram.
   - The gate audit shows what each existing veto blocked. It is a report only; gates are never loosened
     automatically.

## Commands and settings

```bash
python -m cryptoscope.learning            # one review now (the dashboard runs one every hour)
python -m cryptoscope.learning --status   # the lessons in force
```

| Setting | Effect |
|---|---|
| `ZILLERS_LEARNING=0` | Do not run the hourly review in the dashboard |
| `ZILLERS_LEARNING_EVERY_MIN` | Review interval in minutes (default 60) |
| `ZILLERS_LESSONS=0` | RiskBot ignores lessons |

## First review (23 Nov 2026)

The first review scored 321 decisions from about 28 hours of fleet activity:

- **All decisions:** −0.23 % on average after fees (95 % range −0.31 % to −0.15 %). The current strategy has
  no edge.
- **Approved trades:** −0.84 % on average (24 of them).
- **Vetoed trades:** −0.19 % on average (295 of them).
- **Lessons:** 23 CAUTION lessons, including high volatility, coins already up or down more than 3 % in
  24 hours, and NEAR, UNI, HYPE, TAO and CRCLB.
- **Model confidence:** a THX-02/Laya probability above 0.55 did worse than the rest (−0.85 %).
- **ACTIVE vetoes:** none yet. The evidence covers 1–2 days, and a veto needs 3.

Lessons cut the worst contexts. They cannot turn a strategy without an edge into a profitable one; that is
the Strategy Lab gate's job.
