"""External research engines, each in its own Python environment (work/environments/<name>).

    vectorbt     VectorBT (github.com/polakowo/vectorbt): vectorised parameter-grid sweeps with a walk-forward
                 split, so a grid's best cell is judged on bars it never saw.
    nautilus     NautilusTrader (github.com/nautechsystems/nautilus_trader): event-driven replay of a Lab
                 strategy's position changes with Nautilus' own matching engine, fees and cash account; compared
                 trade by trade with the Lab (like the LEAN cross-check).
    hftbacktest  HftBacktest (github.com/nkaz001/hftbacktest): queue-position and latency-aware market-making
                 backtest on Binance spot order-book data recorded here, quoting with Avellaneda-Stoikov
                 (the model KalshiMarketMaker uses; see avellaneda_stoikov.py).
    tensortrade  TensorTrade (github.com/tensortrade-org/tensortrade) + Stable-Baselines3 PPO: a reinforcement
                 learning agent trained on one window of candles and judged on the next.

All of them are research and paper only: no engine holds exchange keys or places orders (runner.py strips every
credential from the child process). The app never imports them; it runs a worker script in the engine's
environment with JSON in and JSON out. Set the environments up with `python scripts/setup_engines.py`.
"""
