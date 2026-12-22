# Flow, funding and derivatives: the roadmap paper checked against ZILLERS (2026-12-23)

Source: "Ziller Repository Analysis and Roadmap". Every item was compared with the code. What was missing and useful was
built; the rest is listed with the reason. Nothing here places a real order, and no new signal can open a trade: the one
new trading filter can only block.

## What was built

| Paper item | What ZILLERS has now | Where |
|---|---|---|
| Funding intervals (P0) | Each contract's real interval (1, 2, 4 or 8 hours). Before, every contract was read as 8-hourly, which understated the yearly rate of 4-hour contracts by half | `market_data/funding_intervals.py`, `quant/market_filters.py`, `desk/market_structure.py` |
| Delisting risk | Reads Binance's delisting notices and blocks new buys of a coin about to leave the spot market | `market_data/delistings.py`, filter `delisting` |
| Cross-exchange funding with walked slippage and breakeven hours (P1) | One board over Binance, Bybit, OKX, Bitget and Hyperliquid. Costs come from walking the live order books. A pair passes only if it was really paid over the last three days | `derivatives/venues.py`, `derivatives/funding.py` |
| Per-leg liquidation alerts, two-leg trades (P1, P2) | Paper trades with a margin check on each side and an alert as a side nears liquidation | `derivatives/carry.py` |
| Spot against perpetual CVD, regime matrix (P1) | Twelve patterns from price, open interest, spot flow and perpetual flow, each with its measured record | `derivatives/regime.py` |
| Open-interest concentration (P2) | Share per exchange and the HHI | `derivatives/regime.py` |
| Liquidation heatmap (P2) | An estimate from open interest and assumed leverage, with a test of whether the price is drawn to it | `derivatives/liquidity.py` |
| Spoof-wall detector (P2) | Follows large orders in the live book and reports whether they traded or were pulled once the price reached them | `derivatives/walls.py` |
| Order blocks that do not repaint, with an archive (P0) | Each zone's state and history from closed candles, scored against ordinary price levels | `desk/zones.py` |
| Market profile, TPO (P2) | Value area, most-traded price, single prints, levels not revisited | `desk/profile.py` |
| Calibrated probabilities with an abstain option (P1) | A report on whether the AI models' probabilities match results. It changes no decision | `learning/calibration.py` |
| Loss-weighted trade memory (P3) | The costliest losses first: loss against plan, hours ZILLERS was off, and how the same situation usually ended | `learning/postmortem.py` |
| Event-loop lag monitor (P0) | Measures how late the trading loop runs, shows it on the Live page and alerts when it was blocked for over 2 seconds | `orchestrator/loop_lag.py` |
| More MCP tools (P3) | `flow_regime`, `funding_board`, `price_zones`, `loss_review_data`, all read-only | `mcp/server.py` |

All panels are on the **Flow** page (`/flow`, or `FLOW` in the command bar).

## What the measurements say

Measured on 22 and 23 December 2026. Treat these as a starting point: they cover a few coins and weeks.

- **Funding:** of about 1,230 coins, one or no pair at a time paid back its costs at the rate really settled over three
  days. The largest advertised rates were one-day spikes, thin coins or coins being delisted.
- **Regimes:** no pattern was followed by a move that chance would not explain (ETH, PEPE, STRK).
- **Liquidation map:** no pull towards the estimated clusters beyond chance on the same coins.
- **Order blocks:** they held about as often as ordinary levels on five coins and three timeframes.
- **AI probabilities:** over 280 separate cases THX-02 said 74% on average and 43% won; Laya said 61%. Neither number
  can be taken at face value. THX-02 ranks trades slightly better than guessing (0.60 against 0.50).
- **Losses:** $1,388 of the first $1,686 lost on paper came from 35 trades that were open while ZILLERS was off, when
  nothing checks a paper stop. The other 42 losses averaged 1.2 times the planned loss.

This is why the regimes, the liquidation map and the order blocks are shown as information and not used to trade.

## Already there

Authenticated local Laya server with preload, footprint chart, order-book imbalance and microprice, risk engine and kill
switch, market data recorder and replay, local MCP server, and the outcome memory behind the learning agent.

## Left out

| Paper item | Why |
|---|---|
| Two-leg trading with real orders | ZILLERS trades spot on paper or testnet only. The paper version is there to show whether it would pay |
| `uvloop` | It does not support Windows |
| `orjson` | Measured: parsing the live feed takes 0.03% of one processor core today, so a new dependency would gain nothing noticeable |
| Laya 0.5 (vega-U) | A large model download that needs the operator's approval first |
| Polars, DuckDB and Parquet store | The existing recorder and replay cover today's use; the live databases total under 30 MB |
| Shared `zien-quant` core with the stock project | It would change a second repository |

## Settings

| Setting | Default | Effect |
|---|---|---|
| `ZILLERS_DELISTING_FILTER` | `1` | `0` turns the delisting filter off |
| `ZILLERS_PAPER_BOTS` | `1` | `0` also stops the paper carry trades from being updated (for a second, look-only dashboard) |
