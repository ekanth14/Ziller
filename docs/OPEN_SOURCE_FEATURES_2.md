# Second open-source feature pass (2026-11-23)

Ideas taken from freqtrade (FreqAI), Microsoft Qlib, Jesse, Hummingbot, TradingAgents and TradingView-webhook bots.
All of it is independent code. All of it is paper-only. All of it is **restriction-first**: nothing here raises a trade's size or bypasses the debate, the governor or RiskBot.

| # | Feature | Where | How to use |
|---|---|---|---|
| 1 | Maker entries + BNB fee discount | `execution/fill_model.py`, `execution/paper_capital.py`, `orchestrator/bots/execution_bot.py` | `python -m cryptoscope.execution.paper_capital --entry maker --maker-wait 60 --bnb-fees on` |
| 2 | Walk-forward optimiser | `desk/walk_forward.py`, Lab → parameter panel → **WALK-FORWARD** | Shows the out-of-sample Sharpe of re-optimised parameters vs the defaults, plus a verdict |
| 3 | FreqAI-style retraining + outlier (DI) check | `core/quant/meta_ml.py`, Lab → meta-label panel (window select) | Trains on only the last N trades; skips trades whose features look unlike anything in training |
| 4 | Qlib-style ML coin ranking | `desk/ml_ranker.py`, Lab → rotation → selection **ML ranker** | A LightGBM ranker is trained only on rebalances that have finished |
| 5 | Jesse-style 1-minute intrabar check | `desk/intrabar.py`, Strategy Report → **INTRABAR CHECK** | Uses 1-minute bars to decide whether the stop or the target was hit first inside a bar |
| 6 | Hummingbot-style strategy controllers | `execution/controllers.py`, Bots page → **STRATEGY CONTROLLERS** | Per-strategy switch, budget %, max positions and coin list, applied live. Admin only. |
| 7 | News + fundamental analysts | `agents/analyst_team.py`, wired into `DebateBot` | Veto-only (see below). `ZILLERS_ANALYSTS=0` turns them off. |
| 8 | TradingView webhook | `desk/tradingview.py`, `POST /api/webhook/tradingview` | Setup steps below |

## Analysts (feature 7)

- **News analyst**
  - Reads Cointelegraph, CoinDesk and Decrypt RSS headlines from the last 24 hours.
  - Vetoes a coin with a serious headline: hack, exploit, delisting, regulator charges or insolvency.
  - Also vetoes a coin with clearly negative coverage: at least 2 headlines with a sentiment score of −3 or lower.
- **Fundamental analyst**
  - Reads the shared coin-market snapshot (CoinPaprika, CoinLore fallback).
  - Vetoes a market cap below $100M.
  - Vetoes a fully diluted value more than 4× the market cap, which signals heavy future token unlocks.
- **How they act on the debate**
  - They can turn an APPROVE into a REJECT, and nothing else.
  - If a source is unreachable they give no opinion.
  - Their reports are saved in the debate result (`meta.analysts`) and appended to the risk summary.

## TradingView webhook (feature 8)

1. Create the secret. It is printed once, and only its SHA-256 hash is stored in `work/runtime/tradingview.json`:
   `python -m cryptoscope.desk.tradingview --new-secret`
2. TradingView can only call public HTTPS URLs, so expose the dashboard through a tunnel (for example `ngrok http 8920` or `cloudflared tunnel --url http://localhost:8920`). Then allow the tunnel's host name:
   `python -m cryptoscope.desk.tradingview --host abc.ngrok-free.app`
3. In the TradingView alert, set the webhook URL to `https://abc.ngrok-free.app/api/webhook/tradingview` and the message to:
   ```json
   {"secret": "<your secret>", "action": "buy", "symbol": "{{ticker}}", "strategy": "my_rsi", "stop_pct": 2, "target_pct": 4}
   ```
4. To turn the webhook off: `python -m cryptoscope.desk.tradingview --off`.

What happens to an alert:
- A **buy** alert becomes an ordinary trade idea, `tradingview:my_rsi`. It goes through:
  - the pre-trade checks
  - the LLM debate and the analysts
  - the strategy controller (you can switch it off or cap its budget on the Bots page)
  - every RiskBot limit
- A **close** alert only closes a position that the same TradingView strategy opened.
- Alerts are refused while the halt latch is engaged or the fleet is not running.
- The same alert repeated within 60 seconds is ignored, because TradingView retries.

**Security**
- The endpoint does not use a session, because TradingView cannot sign in. It accepts only:
  - requests that carry the secret (compared in constant time)
  - Host headers that are localhost or listed with `--host`
  - at most 30 requests a minute per IP
- Anyone with the tunnel URL and the secret can send trade ideas. Keep the secret private, and rotate it with `--new-secret`.
