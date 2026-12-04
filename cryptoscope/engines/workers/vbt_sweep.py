"""VectorBT parameter-grid sweep with a walk-forward split. Runs in work/environments/vectorbt.

in.json : {"candles": [{open_time, open, high, low, close, volume}], "interval": "1h", "fee_bps": 10,
           "slippage_bps": 0, "is_fraction": 0.7}
out.json: per strategy family, the best in-sample cell and how that cell did out of sample, how many cells were
          positive out of sample, and the in-sample vs out-of-sample rank correlation (near 0 or negative = the
          grid's "best" is noise).

Signals are decided on bar t's close and filled at bar t+1's open (same rule as the Strategy Lab), long only,
`fee_bps` per side plus `slippage_bps`.
"""
import json
import math
import sys
import warnings

import numpy as np
import pandas as pd
import vectorbt as vbt

warnings.filterwarnings("ignore")
FREQ = {"1m": "1min", "5m": "5min", "15m": "15min", "1h": "1h", "4h": "4h", "1d": "1D"}
MIN_TRADES = 5


def progress(text):
    print("PROGRESS " + text, flush=True)


def grids(close):
    """name -> (label, list of params, entries DataFrame, exits DataFrame); columns are parameter tuples."""
    out = {}
    fast, slow = np.arange(5, 55, 5), np.arange(20, 210, 10)
    ma_f = vbt.MA.run(close, fast, short_name="fast")
    ma_s = vbt.MA.run(close, slow, short_name="slow")
    pairs = [(f, s) for f in fast for s in slow if f < s]
    ent = pd.DataFrame({p: ma_f.ma[p[0]].gt(ma_s.ma[p[1]]) & ~ma_f.ma[p[0]].shift(1).gt(ma_s.ma[p[1]].shift(1))
                        for p in pairs})
    ext = pd.DataFrame({p: ma_f.ma[p[0]].lt(ma_s.ma[p[1]]) & ~ma_f.ma[p[0]].shift(1).lt(ma_s.ma[p[1]].shift(1))
                        for p in pairs})
    out["ma_cross"] = ("Moving-average cross (fast, slow)", pairs, ent, ext)

    windows, lows, highs = [7, 14, 21], [20, 25, 30, 35], [55, 60, 65, 70, 75]
    rsi = vbt.RSI.run(close, windows)
    cells = [(w, lo, hi) for w in windows for lo in lows for hi in highs]
    ent = pd.DataFrame({c: rsi.rsi[c[0]].lt(c[1]) for c in cells})
    ext = pd.DataFrame({c: rsi.rsi[c[0]].gt(c[2]) for c in cells})
    out["rsi_reversion"] = ("RSI reversion (window, buy below, sell above)", cells, ent, ext)

    bw, bs = [10, 20, 30, 40], [1.5, 2.0, 2.5, 3.0]
    cells, ent, ext = [], {}, {}
    for w in bw:
        mid = close.rolling(w).mean()
        sd = close.rolling(w).std()
        for s in bs:
            cells.append((w, s))
            ent[(w, s)] = close.lt(mid - s * sd)
            ext[(w, s)] = close.gt(mid)
    out["bollinger_reversion"] = ("Bollinger reversion (window, std): buy under the lower band, sell at the middle",
                                  cells, pd.DataFrame(ent), pd.DataFrame(ext))
    return out


def metrics(pf, col):
    tr = pf.trades.records_readable
    tr = tr[tr["Column"] == col] if "Column" in tr else tr
    n = int(len(tr))
    ret = float(pf.total_return()[col])
    sharpe = float(pf.sharpe_ratio()[col])
    dd = float(pf.max_drawdown()[col])
    win = float((tr["PnL"] > 0).mean()) if n else None
    return {"total_return": ret, "sharpe": None if not math.isfinite(sharpe) else sharpe, "max_drawdown": dd,
            "trades": n, "win_rate": win}


def portfolio(df, ent, ext, fee, slip, freq):
    # decided on bar t's close -> executed at bar t+1's open
    return vbt.Portfolio.from_signals(df["close"], entries=ent.shift(1, fill_value=False),
                                      exits=ext.shift(1, fill_value=False), price=df["open"], fees=fee,
                                      slippage=slip, init_cash=10_000.0, freq=freq)


def main():
    src, dst = sys.argv[1], sys.argv[2]
    cfg = json.load(open(src, encoding="utf-8"))
    c = cfg["candles"]
    if len(c) < 200:
        raise SystemExit("need at least 200 candles")
    df = pd.DataFrame(c)
    df.index = pd.to_datetime(df["open_time"], unit="s", utc=True)
    freq = FREQ.get(cfg.get("interval", "1h"), "1h")
    fee = float(cfg.get("fee_bps", 10)) / 1e4
    slip = float(cfg.get("slippage_bps", 0)) / 1e4
    cut = int(len(df) * float(cfg.get("is_fraction", 0.7)))
    progress("building grids")
    families = grids(df["close"])
    result = {"status": "OK", "bars": len(df), "in_sample": [str(df.index[0]), str(df.index[cut - 1])],
              "out_of_sample": [str(df.index[cut]), str(df.index[-1])], "fee_bps": fee * 1e4,
              "slippage_bps": slip * 1e4, "vectorbt": vbt.__version__, "families": {}}
    is_df, oos_df = df.iloc[:cut], df.iloc[cut:]
    bh = lambda d: float(d["close"].iloc[-1] / d["open"].iloc[0] - 1)       # noqa: E731
    result["buy_and_hold"] = {"in_sample": bh(is_df), "out_of_sample": bh(oos_df)}
    for name, (label, cells, ent, ext) in families.items():
        progress(f"{name}: {len(cells)} cells")
        pf_is = portfolio(is_df, ent.iloc[:cut], ext.iloc[:cut], fee, slip, freq)
        pf_oos = portfolio(oos_df, ent.iloc[cut:], ext.iloc[cut:], fee, slip, freq)
        s_is, s_oos = pf_is.sharpe_ratio(), pf_oos.sharpe_ratio()
        r_oos = pf_oos.total_return()
        n_is = pf_is.trades.count()
        ok = [col for col in s_is.index if n_is[col] >= MIN_TRADES and math.isfinite(s_is[col])]
        if not ok:
            result["families"][name] = {"label": label, "cells": len(cells), "status": "NO_TRADES"}
            continue
        best = max(ok, key=lambda col: s_is[col])
        both = pd.DataFrame({"is": s_is, "oos": s_oos}).replace([np.inf, -np.inf], np.nan).dropna()
        rank_corr = float(both["is"].rank().corr(both["oos"].rank())) if len(both) > 5 else None
        top = sorted(ok, key=lambda col: -s_is[col])[:10]
        result["families"][name] = {
            "label": label, "cells": len(cells), "status": "OK",
            "best_params": list(best) if isinstance(best, tuple) else [best],
            "in_sample": metrics(pf_is, best), "out_of_sample": metrics(pf_oos, best),
            "oos_positive_share": float((r_oos > 0).mean()),
            "oos_mean_return": float(r_oos.mean()),
            "is_oos_rank_corr": None if rank_corr is None or not math.isfinite(rank_corr) else rank_corr,
            "top_in_sample": [{"params": list(t), "is_sharpe": float(s_is[t]), "oos_return": float(r_oos[t])}
                              for t in top],
        }
    json.dump(result, open(dst, "w", encoding="utf-8"))


if __name__ == "__main__":
    main()
