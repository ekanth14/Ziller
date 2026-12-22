"""Chronos-Bolt or TimesFM zero-shot forecasts of the close, judged out of sample (runs in work/environments/chronos).

model: "amazon/chronos-bolt-*" (Chronos-Bolt), "google/timesfm-2.5-200m-pytorch" (TimesFM 2.5) or
"NeoQuasar/Kronos-*" (Kronos, run from the kronos environment); all go through the same rolling-origin evaluation
below, so their reports are comparable bar for bar.

in.json : {candles, interval, horizon, context, eval_share, max_origins, fee_bps, model}
out.json: rolling-origin skill (hit rate, rank IC, MAE vs a no-change forecast, 80 % band coverage), a long-only
          rule on non-overlapping origins after fees, and the latest q10 / q50 / q90 path.
Every origin uses only bars up to and including itself; the model is never fitted to these candles.
"""
import json
import math
import sys
import time


def progress(text):
    print("PROGRESS " + text, flush=True)


def rank(x):
    order = sorted(range(len(x)), key=lambda i: x[i])
    r = [0.0] * len(x)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and x[order[j + 1]] == x[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a, b):
    if len(a) < 8:
        return None
    ra, rb = rank(a), rank(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = math.sqrt(sum((x - ma) ** 2 for x in ra))
    vb = math.sqrt(sum((y - mb) ** 2 for y in rb))
    return cov / (va * vb) if va > 0 and vb > 0 else None


def binom_p(k, n, p=0.5):
    """One-sided P(X >= k) for X ~ Binomial(n, p) (normal approximation with continuity correction)."""
    if n <= 0:
        return None
    mu, sd = n * p, math.sqrt(n * p * (1 - p))
    z = (k - 0.5 - mu) / sd if sd > 0 else 0.0
    return 0.5 * math.erfc(z / math.sqrt(2))


KRONOS_TOKENIZERS = {"neoquasar/kronos-mini": "NeoQuasar/Kronos-Tokenizer-2k"}   # others use Tokenizer-base


def kronos_forecaster(model, ctx, h, candles, samples=8):
    """Kronos (shiyu-coder/Kronos, MIT): a decoder-only foundation model over tokenized OHLCV K-lines. It samples
    paths autoregressively, so the quantiles are taken over `samples` independent draws (seeded, reproducible).
    Needs the candles themselves (OHLCV + timestamps), not only closes: `ends` gives each window's last bar."""
    import os
    import numpy as np
    import pandas as pd
    import torch
    sys.path.insert(0, os.path.join(sys.prefix, "kronos_src"))     # runner.setup puts the repo's model/ there
    from model import Kronos, KronosPredictor, KronosTokenizer
    tok = KronosTokenizer.from_pretrained(KRONOS_TOKENIZERS.get(model.lower(), "NeoQuasar/Kronos-Tokenizer-base"))
    km = Kronos.from_pretrained(model)
    tok.eval()
    km.eval()
    ctx = min(ctx, 2048 if "mini" in model.lower() else 512)
    pr = KronosPredictor(km, tok, device="cpu", max_context=ctx)
    step = candles[1]["open_time"] - candles[0]["open_time"] if len(candles) > 1 else 60

    def frame(t):
        w = candles[max(0, t + 1 - ctx):t + 1]
        df = pd.DataFrame({"open": [b["open"] for b in w], "high": [b["high"] for b in w],
                           "low": [b["low"] for b in w], "close": [b["close"] for b in w],
                           "volume": [b.get("volume", 0.0) for b in w],
                           "amount": [b.get("volume", 0.0) * b["close"] for b in w]})
        xs = pd.Series(pd.to_datetime([b["open_time"] for b in w], unit="s"))
        ys = pd.Series(pd.to_datetime([w[-1]["open_time"] + step * (s + 1) for s in range(h)], unit="s"))
        return df, xs, ys

    def predict(series, ends):
        frames = [frame(t) for t in ends]
        groups = {}
        for j, f in enumerate(frames):                      # predict_batch needs equal lengths
            groups.setdefault(len(f[0]), []).append(j)
        draws = [[None] * len(frames) for _ in range(samples)]
        for s in range(samples):
            torch.manual_seed(1000 + s)
            for idx in groups.values():
                with torch.no_grad():
                    outs = pr.predict_batch([frames[j][0] for j in idx], [frames[j][1] for j in idx],
                                            [frames[j][2] for j in idx], pred_len=h, T=1.0, top_p=0.9,
                                            sample_count=1, verbose=False)
                for j, o in zip(idx, outs):
                    draws[s][j] = o["close"].to_numpy(dtype=float)
        res = []
        for j in range(len(frames)):
            arr = np.array([draws[s][j] for s in range(samples)])
            res.append([(float(np.quantile(arr[:, k], 0.1)), float(np.quantile(arr[:, k], 0.5)),
                         float(np.quantile(arr[:, k], 0.9))) for k in range(h)])
        return res
    return predict


def load_forecaster(model, ctx, h, candles=None, samples=8):
    """predict(list of 1-D float lists, the index of each window's last bar) -> per series, h rows of
    (q10, q50, q90) in price units."""
    import torch
    torch.manual_seed(0)
    torch.set_num_threads(max(1, min(8, torch.get_num_threads())))
    if "kronos" in model.lower():
        return kronos_forecaster(model, ctx, h, candles, samples)
    if "timesfm" in model.lower():
        import numpy as np
        import timesfm
        tfm = timesfm.TimesFM_2p5_200M_torch.from_pretrained(model, torch_compile=False)   # no C compiler needed
        tfm.compile(timesfm.ForecastConfig(max_context=ctx, max_horizon=h, normalize_inputs=True,
                                           use_continuous_quantile_head=True, force_flip_invariance=True,
                                           infer_is_positive=True, fix_quantile_crossing=True,
                                           per_core_batch_size=32))

        def predict(series, _ends=None):
            with torch.no_grad():
                _point, q = tfm.forecast(horizon=h, inputs=[np.asarray(x, dtype=np.float32) for x in series])
            # q[..., 0] is the mean, q[..., 1:10] the deciles 0.1 ... 0.9
            return [[(float(q[j, s, 1]), float(q[j, s, 5]), float(q[j, s, 9])) for s in range(h)]
                    for j in range(len(series))]
        return predict
    from chronos import BaseChronosPipeline
    pipe = BaseChronosPipeline.from_pretrained(model, device_map="cpu", torch_dtype=torch.float32)

    def predict(series, _ends=None):
        q, _mean = pipe.predict_quantiles([torch.tensor(x, dtype=torch.float32) for x in series],
                                          prediction_length=h, quantile_levels=[0.1, 0.5, 0.9])
        return [[(float(q[j, s, 0]), float(q[j, s, 1]), float(q[j, s, 2])) for s in range(h)]
                for j in range(len(series))]
    return predict


def main(inp, outp):
    t0 = time.time()
    cfg = json.load(open(inp, encoding="utf-8"))
    c = cfg["candles"]
    closes = [float(b["close"]) for b in c]
    h = int(cfg.get("horizon", 6))
    ctx = int(cfg.get("context", 512))
    fee = float(cfg.get("fee_bps", 10)) / 10000
    model = cfg.get("model", "amazon/chronos-bolt-small")
    n = len(closes)
    first = max(ctx // 4, int(n * (1 - float(cfg.get("eval_share", 0.3)))))
    origins = list(range(first, n - h))
    cap = int(cfg.get("max_origins", 300))
    if len(origins) > cap:
        step = len(origins) / cap
        origins = [origins[int(i * step)] for i in range(cap)]
    progress(f"loading {model}")
    predict = load_forecaster(model, ctx, h, c, int(cfg.get("samples", 8)))
    preds = {}
    batch = 32
    for i in range(0, len(origins), batch):
        chunk = origins[i:i + batch]
        progress(f"forecasting origins {i + 1}-{i + len(chunk)} of {len(origins)}")
        paths = predict([closes[max(0, t + 1 - ctx):t + 1] for t in chunk], chunk)
        for j, t in enumerate(chunk):
            last = closes[t]
            preds[t] = [v / last - 1 for v in paths[j][h - 1]]
    rows = []
    for t in origins:
        real = closes[t + h] / closes[t] - 1
        lo, mid, hi = preds[t]
        rows.append({"t": t, "pred": mid, "lo": lo, "hi": hi, "real": real})
    pred = [r["pred"] for r in rows]
    real = [r["real"] for r in rows]
    called = [r for r in rows if r["pred"] != 0]
    hits = sum(1 for r in called if (r["pred"] > 0) == (r["real"] > 0))
    n_eff = max(1, len(called) // h)                         # overlapping h-bar windows are not independent
    hit = hits / len(called) if called else None
    up_share = sum(1 for r in real if r > 0) / len(real) if real else None
    mae = sum(abs(r["pred"] - r["real"]) for r in rows) / len(rows)
    mae0 = sum(abs(r["real"]) for r in rows) / len(rows)
    cover = sum(1 for r in rows if r["lo"] <= r["real"] <= r["hi"]) / len(rows)
    # long-only rule on non-overlapping origins: long for h bars when the median forecast beats the round trip
    eq = bh = 1.0
    trades, wins, t = 0, 0, origins[0]
    tradable = set(origins)
    while t + h < n:
        if t in tradable:
            g = closes[t + h] / closes[t]
            bh *= g
            if preds[t][1] > 2 * fee:
                net = g * (1 - fee) ** 2
                eq *= net
                trades += 1
                wins += net > 1
            t += h
        else:
            t += 1
    progress("latest forecast")
    path = predict([closes[-ctx:]], [n - 1])[0]
    latest = [{"step": s + 1, "q10": lo, "q50": mid, "q90": hi} for s, (lo, mid, hi) in enumerate(path)]
    out = {"status": "OK", "model": model, "horizon": h, "context": ctx, "origins": len(rows), "bars": n,
           "eval_from": c[origins[0]]["open_time"], "eval_to": c[origins[-1]]["open_time"],
           "hit_rate": hit, "hit_p_value": binom_p(round(hit * n_eff), n_eff) if hit is not None else None,
           "n_effective": n_eff, "up_share": up_share, "rank_ic": spearman(pred, real),
           "mae": mae, "mae_no_change": mae0, "mae_skill": 1 - mae / mae0 if mae0 > 0 else None,
           "coverage_80": cover,
           "rule": {"return": eq - 1, "buy_hold": bh - 1, "trades": trades, "win_rate": wins / trades if trades else None,
                    "threshold": 2 * fee},
           "last_close": closes[-1], "last_time": c[-1]["open_time"], "latest": latest,
           "recent": rows[-40:], "took_s": round(time.time() - t0, 1)}
    json.dump(out, open(outp, "w", encoding="utf-8"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
