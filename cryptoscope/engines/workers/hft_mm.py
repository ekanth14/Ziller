"""HftBacktest market-making backtest with Avellaneda-Stoikov quotes. Runs in work/environments/hftbacktest.

in.json : {"file": "<recording .jsonl.gz from l2_recorder>", "tick_size": .., "lot_size": .., "maker_fee_bps": 10,
           "taker_fee_bps": 10, "gamma": 0.1, "tau_s": 60, "order_notional": 100, "max_position": 5,
           "entry_latency_ms": 20, "response_latency_ms": 20, "step_ms": 100, "warmup_s": 30}
out.json: net (with the maker fee) and gross (no fee) results of the same quoting policy, fills, inventory,
          fitted kappa / sigma, and an equity curve sample.

What HftBacktest adds over a bar backtest: every order-book diff and trade is replayed, our quotes wait in the
queue behind what was there before them (power probability queue model), and orders and cancels take
`entry_latency_ms` / `response_latency_ms` to reach the exchange. Quotes are post-only (GTX): never cross.
Spot note: a negative position means selling base inventory the market maker already holds.
"""
import gzip
import json
import math
import sys

import numpy as np
from numba import njit

from hftbacktest import (BUY_EVENT, GTX, LIMIT, SELL_EVENT, BacktestAsset, HashMapMarketDepthBacktest)
from hftbacktest.data.validation import correct_event_order, correct_local_timestamp, validate_event_order
from hftbacktest.recorder import Recorder
from hftbacktest.types import DEPTH_CLEAR_EVENT, DEPTH_EVENT, DEPTH_SNAPSHOT_EVENT, TRADE_EVENT, event_dtype

from cryptoscope.engines import avellaneda_stoikov as avs   # same formula as the app

# numba resolves the helpers `quotes` calls through the module's globals: compile them first (this process only)
avs.reservation_offset_bps = njit(avs.reservation_offset_bps)
avs.spread_bps = njit(avs.spread_bps)
quotes = njit(avs.quotes)
MS = 1_000_000


def progress(text):
    print("PROGRESS " + text, flush=True)


def convert(path):
    """Binance spot combined stream + REST snapshot -> HftBacktest events. Diffs at or before the snapshot's
    lastUpdateId are dropped (Binance's rule); the snapshot is inserted just before the first newer diff."""
    msgs, snap = [], None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            ts, payload = line.split(" ", 1)
            m = json.loads(payload)
            if "snapshot" in m:
                snap = m["snapshot"]
            else:
                msgs.append((int(ts), m["data"]))
    if snap is None:
        raise SystemExit("recording has no snapshot")
    last_id = int(snap["lastUpdateId"])
    rows, started = [], False
    for local, d in msgs:
        if d["e"] == "depthUpdate":
            if int(d["u"]) <= last_id:
                continue
            exch = int(d["E"]) * MS
            if not started:
                t_ex, t_lo = exch - 1, local - 1
                for side, key in ((BUY_EVENT, "bids"), (SELL_EVENT, "asks")):
                    levels = snap[key]
                    if levels:
                        rows.append((DEPTH_CLEAR_EVENT | side, t_ex, t_lo, float(levels[-1][0]), 0.0, 0, 0, 0.0))
                        rows += [(DEPTH_SNAPSHOT_EVENT | side, t_ex, t_lo, float(p), float(q), 0, 0, 0.0) for p, q in levels]
                started = True
            rows += [(DEPTH_EVENT | BUY_EVENT, exch, local, float(p), float(q), 0, 0, 0.0) for p, q in d["b"]]
            rows += [(DEPTH_EVENT | SELL_EVENT, exch, local, float(p), float(q), 0, 0, 0.0) for p, q in d["a"]]
        elif d["e"] == "trade" and started:
            # m = buyer is the maker -> the aggressor sold
            rows.append((TRADE_EVENT | (SELL_EVENT if d["m"] else BUY_EVENT), int(d["T"]) * MS, local,
                         float(d["p"]), float(d["q"]), 0, 0, 0.0))
    data = np.array(rows, dtype=event_dtype)
    data = correct_local_timestamp(data, 0)
    data = correct_event_order(data, np.argsort(data["exch_ts"], kind="mergesort"),
                               np.argsort(data["local_ts"], kind="mergesort"))
    validate_event_order(data)
    return data


@njit
def market_maker(hbt, rec, step_ns, warmup_steps, gamma, tau, qty, max_pos, tick, out):
    """out[i] = (sigma, kappa, quoted spread bps, kappa fitted 0/1) per step, for the report."""
    asset_no = 0
    grid_n = 41                                   # arrival-depth grid 0 .. 20 bps in 0.5 bps steps
    window = 600                                  # steps of arrival history used for the kappa fit
    depths = np.full(window, -1.0)
    var = 0.0
    prev_mid = np.nan
    kappa = 1.0
    fitted = 0.0
    sigma = 0.0
    i = 0
    while hbt.elapse(step_ns) == 0:
        hbt.clear_inactive_orders(asset_no)
        depth = hbt.depth(asset_no)
        bb, ba = depth.best_bid, depth.best_ask
        if not (bb > 0 and ba > bb):
            rec.record(hbt)
            i += 1
            continue
        mid = (bb + ba) / 2.0
        # arrival depth this step: the farthest a trade printed beyond the previous mid, in bps
        arrival = 0.0
        trades = hbt.last_trades(asset_no)
        if prev_mid == prev_mid:
            for t in range(len(trades)):
                ev = trades[t].ev
                px = trades[t].px
                if ev & BUY_EVENT == BUY_EVENT:
                    d = (px - prev_mid) / prev_mid * 1e4
                else:
                    d = (prev_mid - px) / prev_mid * 1e4
                if d > arrival:
                    arrival = d
            r = math.log(mid / prev_mid) * 1e4
            var = 0.98 * var + 0.02 * r * r if i > 1 else r * r
        hbt.clear_last_trades(asset_no)
        depths[i % window] = arrival if len(trades) > 0 else -1.0
        sigma = math.sqrt(var / (step_ns / 1e9))
        if i % 50 == 0 and i >= 100:              # refit lambda(d) = A exp(-kappa d)
            seconds = min(i, window) * step_ns / 1e9
            grid_step = max(0.25, 0.5 * tick / mid * 1e4)     # half a tick: coarse ticks (DOGE ~1.7 bps) still fit
            sx = 0.0
            sy = 0.0
            sxx = 0.0
            sxy = 0.0
            n = 0
            for g in range(grid_n):
                dd = g * grid_step
                c = 0
                for k in range(window):
                    if depths[k] >= dd:
                        c += 1
                if c > 0:
                    y = math.log(c / seconds)
                    sx += dd
                    sy += y
                    sxx += dd * dd
                    sxy += dd * y
                    n += 1
            if n >= 3:
                slope = (n * sxy - sx * sy) / (n * sxx - sx * sx)
                if slope < 0:
                    kappa = min(max(-slope, 0.05), 50.0)
                    fitted = 1.0
        prev_mid = mid
        out[i % out.shape[0], 0] = sigma
        out[i % out.shape[0], 1] = kappa
        out[i % out.shape[0], 3] = fitted
        if i >= warmup_steps and sigma > 0:
            q = hbt.position(asset_no) / qty
            bid, ask = quotes(mid, q, gamma, sigma, tau, kappa)
            out[i % out.shape[0], 2] = (ask - bid) / mid * 1e4
            bid_tick = min(math.floor(bid / tick), round(bb / tick))
            ask_tick = max(math.ceil(ask / tick), round(ba / tick))
            if q >= max_pos:
                bid_tick = 0
            if q <= -max_pos:
                ask_tick = 0
            orders = hbt.orders(asset_no)
            values = orders.values()
            while values.has_next():
                o = values.get()
                if o.cancellable and ((o.side == 1 and o.price_tick != bid_tick) or (o.side == -1 and o.price_tick != ask_tick)):
                    hbt.cancel(asset_no, o.order_id, False)
            if bid_tick > 0 and bid_tick not in orders:
                hbt.submit_buy_order(asset_no, bid_tick, bid_tick * tick, qty, GTX, LIMIT, False)
            if ask_tick > 0 and ask_tick not in orders:
                hbt.submit_sell_order(asset_no, ask_tick, ask_tick * tick, qty, GTX, LIMIT, False)
        rec.record(hbt)
        i += 1
    return i


def run_once(data, cfg, fee_bps, steps_cap):
    tick, lot = float(cfg["tick_size"]), float(cfg["lot_size"])
    asset = (BacktestAsset().add_data(data).linear_asset(1.0)
             .constant_order_latency(int(cfg.get("entry_latency_ms", 20) * MS), int(cfg.get("response_latency_ms", 20) * MS))
             .power_prob_queue_model(2.0).no_partial_fill_exchange()
             .trading_value_fee_model(fee_bps / 1e4, float(cfg.get("taker_fee_bps", 10)) / 1e4)
             .tick_size(tick).lot_size(lot).last_trades_capacity(10_000))
    hbt = HashMapMarketDepthBacktest([asset])
    rec = Recorder(1, steps_cap)
    mids = data["px"][(data["ev"] & DEPTH_SNAPSHOT_EVENT) == DEPTH_SNAPSHOT_EVENT]
    mid0 = float(np.median(mids)) if len(mids) else 1.0
    qty = max(lot, math.floor(float(cfg.get("order_notional", 100)) / mid0 / lot) * lot)
    step_ns = int(cfg.get("step_ms", 100) * MS)
    warm = int(float(cfg.get("warmup_s", 30)) * 1000 / cfg.get("step_ms", 100))
    diag = np.zeros((steps_cap, 4))
    n = market_maker(hbt, rec.recorder, step_ns, warm, float(cfg.get("gamma", 0.1)), float(cfg.get("tau_s", 60)),
                     qty, float(cfg.get("max_position", 5)), tick, diag)
    hbt.close()
    r = rec.get(0)[:n]
    eq = r["balance"] + r["position"] * r["price"] - r["fee"]
    gross = r["balance"] + r["position"] * r["price"]
    notional = qty * mid0
    act = diag[warm:n] if n > warm else diag[:0]
    quoted = act[act[:, 2] > 0, 2]
    pick = np.linspace(0, len(r) - 1, num=min(len(r), 300)).astype(int) if len(r) else np.array([], dtype=int)
    return {"fee_bps": fee_bps, "steps": int(n), "seconds": float(n * step_ns / 1e9), "order_qty": qty,
            "order_notional": notional, "fills": int(r["num_trades"][-1]) if len(r) else 0,
            "traded_value": float(r["trading_value"][-1]) if len(r) else 0.0,
            "fees_paid": float(r["fee"][-1]) if len(r) else 0.0,
            "pnl": float(eq[-1]) if len(r) else 0.0, "pnl_before_fees": float(gross[-1]) if len(r) else 0.0,
            "pnl_bps_of_quote": float(eq[-1] / notional * 1e4) if len(r) and notional else 0.0,
            "max_inventory_units": float(np.max(np.abs(r["position"])) / qty) if len(r) else 0.0,
            "end_inventory_units": float(r["position"][-1] / qty) if len(r) else 0.0,
            "sigma_bps_per_sqrt_s": float(np.median(act[:, 0])) if len(act) else None,
            "kappa_per_bps": float(np.median(act[:, 1])) if len(act) else None,
            "kappa_fitted": bool(len(act) and act[-1, 3] > 0),
            "quoted_spread_bps": float(np.median(quoted)) if len(quoted) else None,
            "curve": [{"t": int(r["timestamp"][k] // 1_000_000_000), "pnl": float(eq[k]), "inv": float(r["position"][k] / qty)}
                      for k in pick]}


def main():
    src, dst = sys.argv[1], sys.argv[2]
    cfg = json.load(open(src, encoding="utf-8"))
    progress("converting the recording")
    data = convert(cfg["file"])
    span = (data["local_ts"].max() - data["local_ts"].min()) / 1e9
    steps_cap = int(span * 1000 / cfg.get("step_ms", 100)) + 100
    progress(f"backtesting {span:.0f} s of book data with the maker fee")
    net = run_once(data, cfg, float(cfg.get("maker_fee_bps", 10)), steps_cap)
    progress("same quotes without fees (gross edge)")
    gross = run_once(data, cfg, 0.0, steps_cap)
    json.dump({"status": "OK", "events": int(len(data)), "recorded_seconds": float(span), "net": net, "gross": gross,
               "params": {k: cfg.get(k) for k in ("gamma", "tau_s", "order_notional", "max_position", "maker_fee_bps",
                                                  "entry_latency_ms", "response_latency_ms", "step_ms", "warmup_s")},
               "hftbacktest": __import__("hftbacktest").__version__ if hasattr(__import__("hftbacktest"), "__version__") else "2.4.4"},
              open(dst, "w", encoding="utf-8"))


if __name__ == "__main__":
    main()
