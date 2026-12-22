# Sixth pass: a luck test that can be passed, and a faster daily search (2026-12-22)

## What was measured first

| Finding | Where |
|---|---|
| The Lab's luck test could not be passed: 1,000 shuffles give p >= 1 / 1,001, the bar for 91 strategies is 0.00055 | `desk/engine.py` `significance` |
| The learning agent's search computed every report statistic, the luck test and the indicator catalog, then read only the gate | `learning/adapt.py` `gate_search` |
| Every `@trend` / `@range`, `mtf_` and `_hurst` variant ran its base strategy again | `desk/strategy_lab.py` |

## What was compared

| Work | Decision | Why |
|---|---|---|
| [Sequential Monte-Carlo testing by betting](https://arxiv.org/html/2401.07365v5) (Fischer & Ramdas), which generalises Besag & Clifford (1991) | **Used: the Besag-Clifford rule** | Fewer shuffles for hopeless rules, more for strong ones, and still a valid p-value. The betting version adds a parameter to tune and is not needed at a fixed stopping rule |
| [RaptorBT](https://pypi.org/project/raptorbt/) (Rust backtester with Python bindings) | Not used | It would replace ZILLERS' own fill, fee and bracket rules, which the fleet trades by |
| [wickra](https://github.com/kingchenc/wickra) (indicators updated bar by bar) | Not used | The repeated indicator work it would speed up mostly disappeared once variants share their base strategy |

## Result (real Binance candles, 15m, 60 days, 166 strategies)

| Coin | Search before | Search now | Gate results |
|---|---|---|---|
| BTCUSDT | 23.8 s | 6.2 s | identical |
| ETHUSDT | 26.0 s | 7.3 s | identical |
| DOGEUSDT | 25.9 s | 7.3 s | identical |

Lab page (91 strategies, 1h): 3.0 s before, 2.0 s now.

Luck test at the bar for 91 strategies: a planted edge of 20 bp per bar is marked in 100 of 100 trials (before: 0), and
4,000 pure-noise rules are marked no more often than the bar allows. On the real candles above no strategy is marked, so
"no strategy beats random timing" is now a measured result.

The luck test is shown on the Lab page only. It does not decide what the fleet trades: the promotion gate does, and its
rules did not change.

Tests: `tests/test_strategy_search_speed.py`, `tests/test_rust_core.py`.
