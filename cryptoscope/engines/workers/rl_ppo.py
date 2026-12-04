"""TensorTrade + Stable-Baselines3 PPO: a reinforcement-learning agent trained on one window, judged on the next.
Runs in work/environments/tensortrade. Research only: the agent never trades.

in.json : {"candles": [...], "interval": "1h", "fee_bps": 10, "train_fraction": 0.7, "timesteps": 20000,
           "window": 20, "seed": 7}
out.json: the agent's out-of-sample net worth vs buy-and-hold on the same bars, trades, drawdown, and the
          training reward curve.

Environment (TensorTrade default env): one simulated exchange with `fee_bps` commission, a USDT wallet and a coin
wallet, the BSH action scheme (all cash or all coin), position-based-return reward (PBR), and an observation of
the last `window` bars of features: log return, RSI(14)/100, MACD histogram / price, volume z-score.
TensorTrade fills at the bar's close the agent has just seen, which is slightly kinder than the Lab's next-open.
"""
import json
import math
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")


def progress(text):
    print("PROGRESS " + text, flush=True)


def features(df):
    close = df["close"]
    out = pd.DataFrame(index=df.index)
    out["lr"] = np.log(close).diff().fillna(0) * 100
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 14).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 14).mean()
    out["rsi"] = (100 - 100 / (1 + up / dn.replace(0, np.nan))).fillna(50) / 100
    macd = close.ewm(span=12).mean() - close.ewm(span=26).mean()
    out["macd"] = ((macd - macd.ewm(span=9).mean()) / close * 100).fillna(0)
    v = df["volume"]
    out["vz"] = ((v - v.rolling(50, min_periods=5).mean()) / v.rolling(50, min_periods=5).std()).fillna(0).clip(-5, 5)
    return out


def make_env(df, fee, window, base):
    import tensortrade.env.default as default
    from tensortrade.env.default.actions import BSH
    from tensortrade.env.default.rewards import PBR
    from tensortrade.feed.core import DataFeed, Stream
    from tensortrade.oms.exchanges import Exchange, ExchangeOptions
    from tensortrade.oms.instruments import Instrument
    from tensortrade.oms.services.execution.simulated import execute_order
    from tensortrade.oms.wallets import Portfolio, Wallet
    usdt = Instrument("USDT", 2, "Tether")
    coin = Instrument(base, 8, base)
    price = Stream.source(list(df["close"]), dtype="float").rename(f"USDT-{base}")
    exchange = Exchange("binance", service=execute_order, options=ExchangeOptions(commission=fee))(price)
    cash, asset = Wallet(exchange, 10_000 * usdt), Wallet(exchange, 0 * coin)
    portfolio = Portfolio(usdt, [cash, asset])
    f = features(df)
    feed = DataFeed([Stream.source(list(f[c]), dtype="float").rename(c) for c in f.columns])
    reward = PBR(price=price)
    action = BSH(cash=cash, asset=asset).attach(reward)
    env = default.create(feed=feed, portfolio=portfolio, action_scheme=action, reward_scheme=reward,
                         window_size=window, max_allowed_loss=0.9)
    return env, portfolio


def run_policy(env, portfolio, model):
    obs, _ = env.reset()
    worth, actions, done = [], [], False
    while not done:
        a, _ = model.predict(obs, deterministic=True)
        obs, _r, terminated, truncated, _i = env.step(int(a))
        done = terminated or truncated
        actions.append(int(a))
        worth.append(float(portfolio.net_worth))
    return worth, actions


def main():
    src, dst = sys.argv[1], sys.argv[2]
    cfg = json.load(open(src, encoding="utf-8"))
    from stable_baselines3 import PPO
    from stable_baselines3.common.callbacks import BaseCallback
    import tensortrade
    df = pd.DataFrame(cfg["candles"])
    if len(df) < 300:
        raise SystemExit("need at least 300 candles")
    fee = float(cfg.get("fee_bps", 10)) / 1e4
    window = int(cfg.get("window", 20))
    cut = int(len(df) * float(cfg.get("train_fraction", 0.7)))
    base = str(cfg.get("base", "COIN"))[:10]
    train, test = df.iloc[:cut].reset_index(drop=True), df.iloc[cut - window:].reset_index(drop=True)
    steps = int(cfg.get("timesteps", 20_000))
    seeds = [int(x) for x in cfg.get("seeds", [7, 11, 23])][:5]
    from stable_baselines3.common.monitor import Monitor
    oos_close = test["close"].iloc[window:]
    bh = float(oos_close.iloc[-1] / oos_close.iloc[0] * (1 - fee) ** 2 - 1) if len(oos_close) > 1 else 0.0
    t0 = int(df["open_time"].iloc[cut])
    step_s = int(df["open_time"].iloc[1] - df["open_time"].iloc[0])
    runs = []
    for n_seed, seed in enumerate(seeds):
        curve = []

        class Log(BaseCallback):
            def _on_rollout_end(self):
                r = self.model.ep_info_buffer
                if r:
                    curve.append({"t": int(self.num_timesteps), "ep_reward": float(np.mean([e["r"] for e in r]))})
                progress(f"PPO seed {n_seed + 1}/{len(seeds)}: {self.num_timesteps}/{steps} steps")

            def _on_step(self):
                return True
        env, _pf = make_env(train, fee, window, base)
        model = PPO("MlpPolicy", Monitor(env), seed=seed, verbose=0, n_steps=512, batch_size=128,
                    learning_rate=3e-4, gamma=0.99, device="cpu")
        model.learn(total_timesteps=steps, callback=Log())
        test_env, test_pf = make_env(test, fee, window, base)
        worth, actions = run_policy(test_env, test_pf, model)
        tr_env, tr_pf = make_env(train, fee, window, base)
        tr_worth, _ = run_policy(tr_env, tr_pf, model)
        w = np.array(worth) if worth else np.array([10_000.0])
        peak = np.maximum.accumulate(w)
        pick = np.linspace(0, len(w) - 1, num=min(len(w), 200)).astype(int)
        runs.append({"seed": seed, "in_sample_return": float(tr_worth[-1] / 10_000 - 1) if tr_worth else None,
                     "out_of_sample_return": float(w[-1] / 10_000 - 1), "max_drawdown": float((w / peak - 1).min()),
                     "position_changes": int(sum(1 for a, b in zip(actions, actions[1:]) if a != b)),
                     "time_in_market": float(np.mean(actions)) if actions else 0.0,
                     "net_worth": [{"t": t0 + int(k) * step_s, "v": float(w[k])} for k in pick],
                     "training": curve[-40:]})
    oos = [r["out_of_sample_return"] for r in runs]
    json.dump({"status": "OK", "tensortrade": tensortrade.__version__, "timesteps": steps, "bars": len(df),
               "train_bars": cut, "test_bars": len(df) - cut, "fee_bps": fee * 1e4, "buy_and_hold_oos": bh,
               "seeds": len(runs), "oos_mean": float(np.mean(oos)), "oos_min": float(min(oos)), "oos_max": float(max(oos)),
               "beat_buy_and_hold": int(sum(1 for x in oos if x > bh)), "runs": runs},
              open(dst, "w", encoding="utf-8"))


if __name__ == "__main__":
    main()
