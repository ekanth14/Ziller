# Self-improving trading system (2026-11-23)

The fleet improves itself in two ways. The learning agent (`cryptoscope/learning/`) reviews every decision every hour. Its new adapt step (`cryptoscope/learning/adapt.py`) changes settings that the fleet reads before its next entry, so nothing needs a restart.

| What | Rule | Where it acts |
|---|---|---|
| **Lessons** (existing) | Losing contexts found with false-discovery-rate control; ACTIVE vetoes, CAUTION halves size, RETIRED when no longer true | RiskBot |
| **Edge sizer** (your choice: grow with proven edge) | Uses each strategy's closed trades in the current account (last 30 days, after fees):<br>• fewer than 30 trades: ×1<br>• t ≥ 2: up to ×1.94, so 33% of NAV per order<br>• losing (t ≤ −1, n ≥ 15): ×0.5 | RiskBot sizing |
| **Decay shut-off** | Losing with 95% confidence over at least 20 trades switches the strategy's controller off. Only you can switch it back on, from the Bots page. | Controllers |
| **Market regime** | Jump model on BTC 4h closes. A bear regime halves every strategy's budget. | Controllers |
| **Scale-out** | Every decision is replayed both ways. Scale-out turns on when it beats the plain bracket with paired t ≥ 2 over at least 40 decisions. | ExecutionBot (paper) |
| **Scalper search** (daily) | Four 1m/5m scalpers go through the Lab gate on the fleet's coins. A pass is promoted; a later fail demotes it. | LabSignalBot |
| **Open-risk cap** | Total loss if every stop hits stays at or below 2% of NAV (`ZILLERS_MAX_OPEN_RISK_PCT`) | RiskBot |
| **Analysts** | News, fundamentals and derivatives positioning (open-interest pump, crowded longs). They can only veto. | DebateBot |

Everything is paper trading. Daily-loss, drawdown, halt latch and governor are unchanged.

## Short-term scalping, measured honestly
The four scalpers are VWAP bounce, EMA 9/21 pullback, volume micro-breakout and RSI-2 snapback. Each takes a small profit and exits quickly. The fleet trades one only after it passes the same promotion gate as everything else:
- at least 100 out-of-sample trades
- Deflated Sharpe p < 0.05
- PBO < 0.3
- positive expectancy after fees

Measured on 23 Nov 2026 on UNI, NEAR, ENA and XRP (5m over 30 days, 1m over 7 days, BNB fees):
- **Result:** every scalper lost between 0.11% and 0.39% per trade after fees, so none trades.
- **Cause:** the round-trip cost (about 0.15–0.2%) is larger than the small moves they capture.
- **Re-check:** the daily search re-tests them and promotes any that start to pass.

True HFT (holding for seconds) is not possible here. The round trip to Binance takes about 210 ms, and one fee is larger than a typical sub-minute move.

## Seeing it work
- **START ALL checklist:**
  - "News / fundamental / derivatives analysts"
  - "Self-improving loop"
  - "Maker + BNB fills · open-risk cap · TradingView"
- **P&L page → Learning agent → SELF-IMPROVING:** size, scale-out, on/off and the reason for each strategy, plus the regime and the last scalper search.
- **P&L page:** RISK OF RUIN (Monte Carlo) and results by entry hour and by weekday.
- **Bots page → STRATEGY CONTROLLERS:** shows what the loop changed. You can override any of it.

## Update: meme coins, regime switching, decision models (2026-11-23, later)

**Meme-coin sleeve** (`desk/meme_coins.py`)
- **Selection:** the most-traded meme coins on Binance spot, ranked by 24h USDT volume. A coin needs at least $5M of volume to qualify; the default is the top 4. Change both with `python -m cryptoscope.desk.meme_coins --picks 10 --min-volume 1000000`. On TESTNET, a coin whose testnet price is wrong gives its place to the next one.
- **Fleet list:** they join after your pinned coins.
- **Size:** RiskBot trades them at half size (`ZILLERS_MEME_SIZE_MULT`).
- **Today:** only DOGE and PEPE were liquid enough.

**Strategies change with the market** (`strategy_lab.REGIME_STRATEGIES`, daily strategy search in `learning/adapt.py`)
- Each bar gets a regime label from closed bars only: trend_up, range or mixed.
- Every Lab strategy also has a regime-gated variant:
  - trend, breakout and momentum strategies trade only in trend_up
  - mean-reversion, pattern and scalper strategies trade only in range
- **Daily gate:** all 140 (70 strategies plus 69 regime variants) are gated on each fleet coin's last 60 days of 15m bars.
  - Passes are promoted, and the ones that stop passing are demoted.
  - Regime variants trade only while their regime holds.
- **On 23 Nov (NEAR, 60 days of 15m bars):**
  - Regime gating helped slightly: the VWAP scalper went from −0.011% to +0.022% per trade.
  - Nothing reached significance, so nothing was promoted.

**Decision models** (`learning/decision_model.py`)
- **What I measured** across 385 replayed decisions:
  - **LLM debate (qwen3:8b, local):** approves 92% of ideas. Approved ones averaged −0.195%; rejected ones −0.007%. Median latency is 17 s, with no busy skips and no timeouts. Speed is not the bottleneck, so a smaller LLM would not help.
  - **THX-02:** ideas it said to take averaged −0.70%; ideas it said to skip averaged −0.47%. It is a general ticket-routing and moderation classifier, not a market model.
- **ZILLERS decision model:** a LightGBM model trained on the fleet's own outcomes and validated walk-forward with a 6h embargo.
  - It vetoes trades only once proven: 30+ trades on each side, take beats skip with t ≥ 2, and at least 3 days of history.
  - Today it runs in shadow, because the decisions cover only 1.2 days.
  - It retrains every 6 hours.
- **THX-02 and Laya:** enforced by the same evidence rule. They are in shadow today. `ZILLERS_META_ENFORCE=0/1` still overrides.

**Hugging Face `VedantPadwal/quantitative-finance-reasoning`**
- It is a dataset, not a model: 128 Q&A pairs, mostly options theory and Black-Scholes derivations.
- It has no spot-crypto or market data, is too small to fine-tune on, and there is no GPU here. It was evaluated and not used.
