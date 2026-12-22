"""Strategy Lab: classic long-only spot strategies, backtested identically on real exchange candles.

Every strategy maps closed candles to a target position (1 = long, 0 = cash) decided on bar t's
close and executed at bar t+1's open, paying `fee_bps` per side. No parameter is fitted to the
data, so the second (out-of-sample) part of the history is an honest stability check.

Strategies and formulas
  EMA cross        long while EMA(12) > EMA(26)
  MACD + trend     long while MACD(12,26) > signal(9) and close > EMA(100)
  Donchian (Turtle) enter close > highest high(20) of the previous bars; exit close < lowest low(10)
  Bollinger revert enter close < SMA20 - 2*sd20; exit close >= SMA20
  RSI-2 (Connors)  enter RSI(2) < 10 and close > SMA(100); exit RSI(2) > 70 or close > SMA(5)
  Supertrend       ATR(10), multiplier 3: long while price is above the trailing band
  Keltner break    enter close > EMA20 + 2*ATR(20); exit close < EMA20
  Ichimoku         long while close > cloud (max(Senkou A, Senkou B), displaced 26) and Tenkan(9) > Kijun(26)
  TS momentum      long while 30-bar rate of change > 0 and close > SMA(50)
  Vol breakout     (Williams) enter close > open + 0.5 * previous range; exit after 3 bars or close < SMA(10)
  Heikin-Ashi      long after 2 consecutive bullish HA candles; exit on the first bearish HA candle
  Parabolic SAR    (0.02 / 0.2) long while SAR is below price
  Golden cross     long while SMA(50) > SMA(200)
Candidates added from the research review (all long-only, same backtest):
  Vol-scaled TSMOM enter when 30-bar log return / (sd of 1-bar log returns(30) * sqrt(30)) > 1; exit < 0
  Keltner squeeze  squeeze = Bollinger(20, 2sd) inside Keltner(EMA20 +/- 1.5*ATR20); enter on the first bar
                   out of a squeeze with close > SMA20 and rising; exit close < EMA20
  VWAP reversion   VWAP20 = sum(typical price * volume) / sum(volume) over 20 bars; enter when
                   close - VWAP20 < -2 sd(close - VWAP20, 20); exit close >= VWAP20
  ADX trend        long while ADX(14) > 25 and +DI > -DI
  Aroon trend      long while Aroon up(14) > 70 and up > down
  Stoch-RSI cross  enter %K crosses above %D below 20; exit %K > 80
  CCI reversion    enter CCI(14) crosses back above -100; exit CCI > 0
  MFI reversion    enter MFI(14) < 20; exit MFI > 50
  Hull MA trend    long while close > HMA(55) and HMA rising
  KAMA trend       long while close > KAMA(10, 2, 30) and KAMA rising
  Vortex           long while VI+(14) > VI-(14)
Catalog additions (2026-11-23, docs/QUANT_CATALOG.md; all long-only, closed bars, same gate):
  TRIX / KST / PPO / TSI / KVO crosses   long while the oscillator is above its signal line (PPO also > 0)
  Williams %R      enter %R(14) < -90 with close > SMA100; exit %R > -20
  Ultimate osc.    enter UO(7,14,28) < 30; exit UO > 60
  Fisher cross     enter Fisher(9) crosses above its signal below -1.5; exit when it crosses back below
  Coppock turn     enter Coppock(11,14,10) turns up below 0; exit when it turns down
  Schaff (STC)     enter STC crosses above 25; exit STC crosses below 75
  TTM squeeze      enter on the first bar out of a squeeze with momentum > 0 and rising; exit momentum falls
  Chop-filtered    EMA 12/26 cross only while Choppiness(14) < 38.2 (trending market)
  Efficiency ratio long while Kaufman ER(10) > 0.5 and close > SMA20
  Linear regression long while the 20-bar regression slope > 0 and close > the regression line
  Turtle system 2  enter close > highest high(55); exit close < lowest low(20)
  Dual Thrust      range = max(HH-LC, HC-LL) of 4 bars; enter close > open + 0.5 range; exit close < open - 0.5 range or 5 bars
  OBV trend        long while OBV > EMA20(OBV) and close > EMA50
  Chaikin MF       enter CMF(20) > 0.05 with close > SMA50; exit CMF < 0
  Elder ray        long while EMA13 is rising and bull power > 0
  RSI divergence   enter when close makes a 14-bar low but RSI(14) is above its value at the previous low; exit RSI > 60 or 10 bars
  Turtle soup      enter when a bar breaks the prior 20-bar low and closes back above it; exit after 5 bars or close > SMA10
  Bull engulfing   enter on a bullish engulfing candle after 3 lower closes; exit after 5 bars
  Hammer at low    enter on a hammer (lower wick >= 2x body, small upper wick) at a 20-bar low; exit after 5 bars
  Laguerre RSI     enter LRSI crosses above 0.15; exit LRSI > 0.85
  VWMA trend       long while VWMA(20) > SMA(20) and close > VWMA(20) (volume confirms price)
  QQE cross        long while QQE(14,5) line > its RSI-MA and > 50
  Supertrend + ADX Supertrend(7,3) long and ADX(14) > 20
  MACD histogram   enter histogram turns up below zero; exit it turns down
  Momentum + vol filter  long while 20-bar ROC > 0 and 20-bar realised vol below its 100-bar median
Short-term scalpers (meant for 1m / 5m bars; small target, quick exit; same gate, so none trades until it passes):
  VWAP bounce      enter close < VWAP30 - 1.5 sd and RSI(3) < 15 while EMA200 is rising; exit close >= VWAP30 or 6 bars
  EMA pullback     EMA9 > EMA21 > EMA50; enter when the previous bar's low touched EMA21 and close is back above EMA9;
                   exit close < EMA21 or 8 bars
  Micro breakout   enter close > highest high(12) with volume > 2x median volume(30) and close > EMA50; exit close < EMA9
                   or 4 bars
  RSI-2 snapback   enter RSI(2) < 5 with close > EMA200; exit RSI(2) > 60 or 5 bars
  (Donchian, Bollinger, Keltner, Supertrend, Ichimoku and TS momentum above are gate candidates too.)
Quant-guide additions (2026-12-05; swings confirmed 3 bars later, closed bars only):
  SMC FVG discount after a bullish break of structure, enter when price retraces into an unfilled bullish
                   fair-value gap (low[i] > high[i-2]) in the discount half of the leg; exit on a bearish break
                   or a close below the gap
  SMC OB retest    after a bullish break, enter on a retest of the order block (last down candle before the
                   impulse); exit on a close below the block or a bearish break
  SMC CHoCH        enter on a bullish change of character (first break up after bearish structure); exit on the
                   next bearish break
  AVWAP reclaim    VWAP anchored at the last confirmed swing low; enter when the close reclaims it after a close
                   below it within 5 bars; exit on a close below it
  MTF variants     Supertrend / EMA cross / SMC FVG entries only while the higher timeframe (1h->4h, 4h->1d,
                   1d->1w) closes above a rising EMA50; exit when it does not
  Hurst variants   z-score and Bollinger reversion only when the 100-bar Hurst < 0.35 and OU half-life <= 20 bars;
                   Supertrend only when Hurst > 0.55
Research additions (2026-12-06; cryptoscope/desk/strategy_research.py, sources in docs/STRATEGY_RESEARCH.md):
  Kalman trend     local linear trend filter on log price; enter when the slope's t-stat > 2 above the level;
                   exit when the slope turns negative
  IBS reversion    (close - low) / (high - low) < 0.15 on a bar wider than 0.5 ATR14 above EMA100; exit IBS > 0.7,
                   close > previous high or 8 bars
  Variance ratio   VR(4) over 96 bars > 1.2: momentum entry (4-bar return > 0, close > EMA20); < 0.8: buy a 4-bar
                   drop below -1.5 sd, exit close >= SMA20; at most 16 bars
  Hour drift       mean return of the coming UTC hour over the last 288 bars (one sample a day); enter on the hour
                   when > 8 bp with t > 3 on >= 10 samples; hold the hour (4h: its hour, daily: weekday; flat below 1h)
  Taker flow       OI = 2 * taker_buy_volume / volume - 1, EWMA(4); enter its 96-bar z > 2 on an up bar above
                   EMA50; exit z < 0, close < EMA20 or 8 bars (no taker volume in the candles: no trades)
  Perm. entropy    order-3 permutation entropy of 48 closes in its lowest 20 % of 200 bars, 24-bar return > 0,
                   close > EMA50; exit entropy above its median, close < EMA20 or 16 bars
  Volume shock     log-volume z (previous 96 bars) > 2.5 on an up bar closing in its top 30 % above EMA50; exit
                   close < the shock bar's low or 8 bars
  Clenow momentum  90-bar regression of log price: enter R^2 > 0.6, slope > 0, close > EMA50; exit R^2 < 0.3 or
                   slope < 0

Promotion gate (per candidate, same candles):
  every entry (position 0 -> 1) becomes a bracket trade from StrategyBot.bracket("SCALP", ATR14%):
  target / stop / 4 h time limit, fee max(fee, 10 bp) per side, labelled with the triple barrier.
  OOS trades  trades whose signal and exit sit inside one CPCV group (10 groups)
  DSR p       1 - Deflated Sharpe of per-trade returns, trials = candidates tested
  PBO         CSCV over all candidates (C(10,5) splits, purged + embargoed)
  PASS        OOS trades >= 100, DSR p < 0.05, PBO < 0.3 and expectancy after fees > 0

Metrics: total return, CAGR, annualised volatility, Sharpe, Sortino, max drawdown, Calmar,
trades, win rate, profit factor, average trade, exposure, buy-and-hold comparison, in-sample vs
out-of-sample return, and a permutation p-value (strategy timing vs the same exposure placed at
random; shuffling stops early when luck clearly explains it and goes on, up to 200 shuffles per strategy
compared, when it may not).
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import warnings
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np

from core.quant import rustcore
from core.quant.validation import (deflated_sharpe, group_bounds, probability_of_backtest_overfitting,
                                   triple_barrier_labels)
from cryptoscope.desk.engine import INTERVALS, YEAR_SECONDS, significance
from cryptoscope.orchestrator.bots.strategy_bot import bracket

Candles = Sequence[Dict[str, float]]


# --------------------------------------------------------------------------- indicators
def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(x, n):
    k, out = 2 / (n + 1), []
    for i, v in enumerate(x):
        out.append(v if i == 0 else k * v + (1 - k) * out[-1])
    return out


def stdev(x, n):
    out = [None] * len(x)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        m = sum(w) / n
        out[i] = math.sqrt(sum((v - m) ** 2 for v in w) / n)
    return out


def rsi(x, n):
    out, ag, al = [None] * len(x), 0.0, 0.0
    for i in range(1, len(x)):
        d = x[i] - x[i - 1]
        g, l = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            ag += g / n
            al += l / n
            if i == n:
                out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
        else:
            ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
            out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def atr(c: Candles, n):
    tr = [c[0]["high"] - c[0]["low"]] + [max(c[i]["high"] - c[i]["low"], abs(c[i]["high"] - c[i - 1]["close"]),
                                              abs(c[i]["low"] - c[i - 1]["close"])) for i in range(1, len(c))]
    out, a = [None] * len(c), None
    for i, v in enumerate(tr):  # Wilder smoothing
        if i == n - 1:
            a = sum(tr[:n]) / n
        elif i >= n:
            a = (a * (n - 1) + v) / n
        out[i] = a
    return out


def _hold(enter: Callable[[int], bool], exit_: Callable[[int], bool], n: int, start: int) -> List[int]:
    pos, cur = [0] * n, 0
    for i in range(start, n):
        if cur == 0 and enter(i):
            cur = 1
        elif cur == 1 and exit_(i):
            cur = 0
        pos[i] = cur
    return pos


# --------------------------------------------------------------------------- strategies
def s_ema_cross(c, fast=12, slow=26):
    cl = [b["close"] for b in c]
    f, s = ema(cl, fast), ema(cl, slow)
    return [1 if i >= slow and f[i] > s[i] else 0 for i in range(len(c))]


def s_macd_trend(c):
    cl = [b["close"] for b in c]
    macd = [a - b for a, b in zip(ema(cl, 12), ema(cl, 26))]
    sig, trend = ema(macd, 9), ema(cl, 100)
    return [1 if i >= 100 and macd[i] > sig[i] and cl[i] > trend[i] else 0 for i in range(len(c))]


def s_donchian(c, entry=20, exit=10):
    hi, lo, cl = [b["high"] for b in c], [b["low"] for b in c], [b["close"] for b in c]
    return _hold(lambda i: cl[i] > max(hi[i - entry:i]), lambda i: cl[i] < min(lo[i - exit:i]), len(c),
                 max(entry, exit))


def s_bollinger(c, n=20, k=2.0):
    cl = [b["close"] for b in c]
    m, sd = sma(cl, n), stdev(cl, n)
    return _hold(lambda i: cl[i] < m[i] - k * sd[i], lambda i: cl[i] >= m[i], len(c), n)


def s_rsi2(c, entry=10, trend=100):
    cl = [b["close"] for b in c]
    r, s100, s5 = rsi(cl, 2), sma(cl, trend), sma(cl, 5)
    return _hold(lambda i: r[i] is not None and r[i] < entry and cl[i] > s100[i],
                 lambda i: (r[i] or 0) > 70 or cl[i] > s5[i], len(c), trend)


def s_supertrend(c, n=10, mult=3.0):
    a = atr(c, n)
    pos, up, dn, trend = [0] * len(c), None, None, 1
    for i in range(n, len(c)):
        mid = (c[i]["high"] + c[i]["low"]) / 2
        bu, bd = mid - mult * a[i], mid + mult * a[i]
        prev_close = c[i - 1]["close"]
        up = bu if up is None or prev_close < up else max(bu, up)
        dn = bd if dn is None or prev_close > dn else min(bd, dn)
        if c[i]["close"] > dn:
            trend = 1
        elif c[i]["close"] < up:
            trend = -1
        pos[i] = 1 if trend == 1 else 0
    return pos


def s_keltner(c, n=20, mult=2.0):
    cl = [b["close"] for b in c]
    e, a = ema(cl, n), atr(c, n)
    return _hold(lambda i: cl[i] > e[i] + mult * a[i], lambda i: cl[i] < e[i], len(c), n)


def s_ichimoku(c):
    hi, lo, cl = [b["high"] for b in c], [b["low"] for b in c], [b["close"] for b in c]
    mid = lambda i, n: (max(hi[i - n + 1:i + 1]) + min(lo[i - n + 1:i + 1])) / 2  # noqa: E731
    pos = [0] * len(c)
    for i in range(52 + 26, len(c)):
        tenkan, kijun = mid(i, 9), mid(i, 26)
        j = i - 26  # the cloud plotted at i was computed 26 bars earlier
        span_a = (mid(j, 9) + mid(j, 26)) / 2
        span_b = mid(j, 52)
        pos[i] = 1 if cl[i] > max(span_a, span_b) and tenkan > kijun else 0
    return pos


def s_ts_momentum(c, look=30, trend=50):
    cl = [b["close"] for b in c]
    s50 = sma(cl, trend)
    start = max(look, trend)
    return [1 if i >= start and cl[i] / cl[i - look] - 1 > 0 and cl[i] > s50[i] else 0 for i in range(len(c))]


def s_vol_breakout(c, k=0.5, hold=3):
    cl = [b["close"] for b in c]
    s10 = sma(cl, 10)
    pos, cur, held = [0] * len(c), 0, 0
    for i in range(10, len(c)):
        prev_range = c[i - 1]["high"] - c[i - 1]["low"]
        if cur == 0 and cl[i] > c[i]["open"] + k * prev_range:
            cur, held = 1, 0
        elif cur == 1:
            held += 1
            if held >= hold or cl[i] < s10[i]:
                cur = 0
        pos[i] = cur
    return pos


def s_heikin_ashi(c):
    ha_o, ha_c, pos, cur, streak = [], [], [0] * len(c), 0, 0
    for i, b in enumerate(c):
        hc = (b["open"] + b["high"] + b["low"] + b["close"]) / 4
        ho = (b["open"] + b["close"]) / 2 if i == 0 else (ha_o[-1] + ha_c[-1]) / 2
        ha_o.append(ho)
        ha_c.append(hc)
        bull = hc > ho
        streak = streak + 1 if bull else 0
        if cur == 0 and streak >= 2:
            cur = 1
        elif cur == 1 and not bull:
            cur = 0
        pos[i] = cur
    return pos


def s_psar(c, step=0.02, max_af=0.2):
    if len(c) < 3:
        return [0] * len(c)
    pos, up = [0] * len(c), True
    sar, ep, af = c[0]["low"], c[0]["high"], step
    for i in range(1, len(c)):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, c[i - 1]["low"], c[i - 2]["low"] if i > 1 else c[i - 1]["low"])
            if c[i]["low"] < sar:
                up, sar, ep, af = False, ep, c[i]["low"], step
            elif c[i]["high"] > ep:
                ep, af = c[i]["high"], min(max_af, af + step)
        else:
            sar = max(sar, c[i - 1]["high"], c[i - 2]["high"] if i > 1 else c[i - 1]["high"])
            if c[i]["high"] > sar:
                up, sar, ep, af = True, ep, c[i]["high"], step
            elif c[i]["low"] < ep:
                ep, af = c[i]["low"], min(max_af, af + step)
        pos[i] = 1 if up else 0
    return pos


def s_golden_cross(c, fast=50, slow=200):
    cl = [b["close"] for b in c]
    f, s = sma(cl, fast), sma(cl, slow)
    return [1 if i >= slow and f[i] > s[i] else 0 for i in range(len(c))]


# --------------------------------------------------------------------------- research candidates
def s_vol_tsmom(c, look=30, vol_n=30, enter_z=1.0):
    """Time-series momentum scaled by volatility: the lookback return in units of its own noise."""
    cl = [b["close"] for b in c]
    lr = [0.0] + [math.log(cl[i] / cl[i - 1]) for i in range(1, len(cl))]
    sd = stdev(lr, vol_n)

    def z(i):
        return math.log(cl[i] / cl[i - look]) / (sd[i] * math.sqrt(look)) if sd[i] else 0.0
    return _hold(lambda i: z(i) > enter_z, lambda i: z(i) < 0, len(c), max(look, vol_n) + 1)


def s_keltner_squeeze(c):
    cl = [b["close"] for b in c]
    m, sd, e, a = sma(cl, 20), stdev(cl, 20), ema(cl, 20), atr(c, 20)

    def squeeze(i):
        return m[i] + 2 * sd[i] < e[i] + 1.5 * a[i] and m[i] - 2 * sd[i] > e[i] - 1.5 * a[i]
    return _hold(lambda i: squeeze(i - 1) and not squeeze(i) and cl[i] > m[i] and cl[i] > cl[i - 1],
                 lambda i: cl[i] < e[i], len(c), 21)


def s_vwap_revert(c, n=20, k=2.0):
    cl = [b["close"] for b in c]
    pv = [(b["high"] + b["low"] + b["close"]) / 3 * b["volume"] for b in c]
    vol = [b["volume"] for b in c]
    vw = [None] * len(c)
    for i in range(n - 1, len(c)):
        v = sum(vol[i - n + 1:i + 1])
        vw[i] = sum(pv[i - n + 1:i + 1]) / v if v > 0 else cl[i]
    dev = [cl[i] - vw[i] if vw[i] is not None else 0.0 for i in range(len(c))]
    sd = stdev(dev, n)
    return _hold(lambda i: bool(sd[i]) and dev[i] < -k * sd[i], lambda i: cl[i] >= vw[i], len(c), 2 * n)


def _ta(c, name, **kw):
    """One pandas-ta-classic indicator (from the catalog) as row tuples; NaN becomes None."""
    from cryptoscope.desk.indicator_catalog import candles_frame
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out = getattr(_memo("ta_frame", c, lambda: candles_frame(c)).ta, name)(**kw)
    if not hasattr(out, "columns"):
        out = out.to_frame()
    return [tuple(None if v != v else float(v) for v in row) for row in out.itertuples(index=False)]


def _ok(*vals):
    return all(v is not None for v in vals)


def s_adx_trend(c):
    x = _ta(c, "adx", length=14)  # ADX, +DI, -DI
    return [1 if _ok(*x[i]) and x[i][0] > 25 and x[i][1] > x[i][2] else 0 for i in range(len(c))]


def s_aroon(c):
    x = _ta(c, "aroon", length=14)  # down, up, oscillator
    return [1 if _ok(*x[i]) and x[i][1] > 70 and x[i][1] > x[i][0] else 0 for i in range(len(c))]


def s_stochrsi(c):
    x = _ta(c, "stochrsi")  # %K, %D
    return _hold(lambda i: _ok(*x[i], *x[i - 1]) and x[i - 1][0] <= x[i - 1][1] and x[i][0] > x[i][1] and x[i][0] < 20,
                 lambda i: _ok(x[i][0]) and x[i][0] > 80, len(c), 1)


def s_cci_revert(c):
    x = [r[0] for r in _ta(c, "cci", length=14)]
    return _hold(lambda i: _ok(x[i], x[i - 1]) and x[i - 1] < -100 <= x[i], lambda i: _ok(x[i]) and x[i] > 0, len(c), 1)


def s_mfi_revert(c):
    x = [r[0] for r in _ta(c, "mfi", length=14)]
    return _hold(lambda i: _ok(x[i]) and x[i] < 20, lambda i: _ok(x[i]) and x[i] > 50, len(c), 1)


def _above_rising(c, ma):
    cl = [b["close"] for b in c]
    return [1 if i > 0 and _ok(ma[i], ma[i - 1]) and cl[i] > ma[i] > ma[i - 1] else 0 for i in range(len(c))]


def s_hma_trend(c):
    return _above_rising(c, [r[0] for r in _ta(c, "hma", length=55)])


def s_kama_trend(c):
    return _above_rising(c, [r[0] for r in _ta(c, "kama", length=10, fast=2, slow=30)])


def s_vortex(c):
    x = _ta(c, "vortex", length=14)  # VI+, VI-
    return [1 if _ok(*x[i]) and x[i][0] > x[i][1] else 0 for i in range(len(c))]


# --------------------------------------------------------------------------- research additions (2026-11-21)
# From the deep-research report: exits that let winners run (Kaminski & Lo: stops only help when returns
# trend, so they are wide and volatility-scaled) and well-defined rules not yet tested on crypto. Every
# one is only a CANDIDATE: the gate (OOS trades, DSR, PBO, expectancy after fees) decides.

def _entries_with_trailing_exit(c, entry: Callable[[int], bool], start: int, n_atr: int = 22, mult: float = 3.0,
                                chandelier: bool = True, max_hold: Optional[int] = None) -> List[int]:
    """Enter on `entry`; exit ONLY when the close breaks a ratcheting trailing stop.

    Chandelier (LeBeau): stop = highest high since entry - mult * ATR(n). ATR trail: highest close since
    entry - mult * ATR(n). The stop never moves down. Optional time stop after `max_hold` bars."""
    hi, cl = [b["high"] for b in c], [b["close"] for b in c]
    a = atr(c, n_atr)
    pos, cur, stop, peak, held = [0] * len(c), 0, None, None, 0
    for i in range(max(start, n_atr + 1), len(c)):
        if cur == 0:
            if entry(i) and a[i]:
                cur, peak, held = 1, (hi[i] if chandelier else cl[i]), 0
                stop = peak - mult * a[i]
        else:
            held += 1
            peak = max(peak, hi[i] if chandelier else cl[i])
            if a[i]:
                stop = max(stop, peak - mult * a[i])
            if cl[i] < stop or (max_hold and held >= max_hold):
                cur = 0
        pos[i] = cur
    return pos


def s_donchian_chandelier(c):
    hi, cl = [b["high"] for b in c], [b["close"] for b in c]
    return _entries_with_trailing_exit(c, lambda i: cl[i] > max(hi[i - 20:i]), 20)


def s_tsmom_chandelier(c):
    cl = [b["close"] for b in c]
    s50 = sma(cl, 50)
    return _entries_with_trailing_exit(c, lambda i: i >= 50 and cl[i] / cl[i - 30] > 1 and s50[i] is not None and cl[i] > s50[i], 50)


def s_ema_atr_trail(c):
    cl = [b["close"] for b in c]
    f, s = ema(cl, 12), ema(cl, 26)
    return _entries_with_trailing_exit(c, lambda i: f[i] > s[i] and f[i - 1] <= s[i - 1], 27, n_atr=14, mult=2.5,
                                       chandelier=False)


def s_nr7(c, hold: int = 5):
    """Crabel NR7: the narrowest range of the last 7 bars; go long when a later close breaks its high
    (within 3 bars); exit after `hold` bars or on a close below the NR7 low."""
    hi, lo, cl = [b["high"] for b in c], [b["low"] for b in c], [b["close"] for b in c]
    rng = [h - l for h, l in zip(hi, lo)]
    pos, cur, held, setup = [0] * len(c), 0, 0, None
    for i in range(7, len(c)):
        if cur == 0:
            if setup and i - setup[0] <= 3 and cl[i] > setup[1]:
                cur, held, floor = 1, 0, setup[2]
            elif rng[i - 1] == min(rng[i - 7:i]):
                setup = (i - 1, hi[i - 1], lo[i - 1])
        else:
            held += 1
            if held >= hold or cl[i] < floor:
                cur, setup = 0, None
        pos[i] = cur
    return pos


def s_inside_bar(c, hold: int = 5):
    """Inside bar (high < prior high and low > prior low), long on a close above the mother bar's high;
    exit on a close below the mother bar's low or after `hold` bars."""
    hi, lo, cl = [b["high"] for b in c], [b["low"] for b in c], [b["close"] for b in c]
    pos, cur, held, mother = [0] * len(c), 0, 0, None
    for i in range(2, len(c)):
        if cur == 0:
            if hi[i - 1] < hi[i - 2] and lo[i - 1] > lo[i - 2]:
                mother = (hi[i - 2], lo[i - 2])
            if mother and cl[i] > mother[0]:
                cur, held, floor = 1, 0, mother[1]
        else:
            held += 1
            if held >= hold or cl[i] < floor:
                cur, mother = 0, None
        pos[i] = cur
    return pos


def _percent_rank(xs, i, n):
    """Share of the previous n values strictly below xs[i] (0-100)."""
    window = xs[max(0, i - n):i]
    return 100.0 * sum(1 for v in window if v < xs[i]) / len(window) if window else None


def connors_rsi(c, n_rsi: int = 3, n_streak: int = 2, n_rank: int = 100) -> List[Optional[float]]:
    """Connors RSI = mean(RSI(close, 3), RSI(up/down streak, 2), PercentRank(1-bar return, 100))."""
    cl = [b["close"] for b in c]
    streak = [0.0]
    for i in range(1, len(cl)):
        s = streak[-1]
        streak.append((s + 1 if s >= 0 else 1) if cl[i] > cl[i - 1] else (s - 1 if s <= 0 else -1) if cl[i] < cl[i - 1] else 0)
    r1, r2 = rsi(cl, n_rsi), rsi(streak, n_streak)
    roc = [None] + [cl[i] / cl[i - 1] - 1 for i in range(1, len(cl))]
    out: List[Optional[float]] = [None] * len(cl)
    for i in range(n_rank + 1, len(cl)):
        pr = _percent_rank(roc, i, n_rank)
        if r1[i] is not None and r2[i] is not None and pr is not None:
            out[i] = (r1[i] + r2[i] + pr) / 3
    return out


def s_connors_rsi(c):
    """Long when Connors RSI < 10 above the 200-bar SMA; exit when CRSI > 70."""
    cl = [b["close"] for b in c]
    cr, s200 = connors_rsi(c), sma(cl, 200)
    return _hold(lambda i: cr[i] is not None and s200[i] is not None and cr[i] < 10 and cl[i] > s200[i],
                 lambda i: cr[i] is not None and cr[i] > 70, len(c), 201)


def s_zscore_revert(c, n: int = 20):
    """Long when the close is 2 sd below its n-bar mean in an uptrend (above SMA100); exit at the mean."""
    cl = [b["close"] for b in c]
    m, sd, s100 = sma(cl, n), stdev(cl, n), sma(cl, 100)
    z = lambda i: (cl[i] - m[i]) / sd[i] if m[i] is not None and sd[i] else None  # noqa: E731
    return _hold(lambda i: z(i) is not None and s100[i] is not None and z(i) < -2 and cl[i] > s100[i],
                 lambda i: z(i) is not None and z(i) >= 0, len(c), 100)


def s_turn_of_month(c):
    """Hold from the last day of each month through the 3rd day of the next (UTC). Daily bars only."""
    import datetime as _dt
    out = []
    for b in c:
        d = _dt.datetime.fromtimestamp(b["open_time"], _dt.timezone.utc)
        last = (d + _dt.timedelta(days=1)).month != d.month
        out.append(1 if last or d.day <= 3 else 0)
    span = (c[-1]["open_time"] - c[0]["open_time"]) / max(1, len(c) - 1) if len(c) > 1 else 0
    return out if 80_000 <= span <= 90_000 else [0] * len(c)     # not meaningful on intraday bars


def s_utc_orb(c, first_hours: float = 1.0):
    """Opening-range breakout adapted to 24/7 markets: range = first `first_hours` of the UTC day; long on a
    close above the range high; flat at the end of the UTC day or on a close below the range low.
    Intraday bars (15m-1h) only."""
    span = (c[-1]["open_time"] - c[0]["open_time"]) / max(1, len(c) - 1) if len(c) > 1 else 0
    if not 60 <= span <= 3600:
        return [0] * len(c)
    pos, cur, day, rh, rl = [0] * len(c), 0, None, None, None
    for i, b in enumerate(c):
        d, sec = int(b["open_time"] // 86400), b["open_time"] % 86400
        if d != day:
            day, rh, rl, cur = d, b["high"], b["low"], 0
        elif sec < first_hours * 3600:
            rh, rl = max(rh, b["high"]), min(rl, b["low"])
        elif cur == 0 and b["close"] > rh:
            cur = 1
        elif cur == 1 and b["close"] < rl:
            cur = 0
        if sec + span >= 86400:   # last bar of the UTC day: flat
            cur = 0
        pos[i] = cur
    return pos


def s_jump_regime(c, fit_window=250, refit=25):
    """Long while a statistical jump model says 'bull'. Fitted on the last `fit_window` bars only and refit on
    calendar-anchored bars (every `refit` bars since the epoch), so the state of a bar does not depend on where
    the history starts: a rolling live window and the full backtest agree once both hold a full fit window."""
    from core.quant.jump_model import online_bull_states
    times = [b["open_time"] for b in c] if c and "open_time" in c[0] else None
    states = online_bull_states([b["close"] for b in c], lam=20.0, refit=refit, warmup=150,
                                fit_window=fit_window if times else None, times=times)
    return [1 if s == 1 else 0 for s in states]


# --------------------------------------------------------------------------- catalog additions (2026-11-23)
# Rules from docs/QUANT_CATALOG.md not tested here before. Each is only a CANDIDATE: the bias check and the gate
# (OOS trades, DSR with every candidate counted as a trial, PBO, expectancy after fees) decide.
def _col(c, name, j=0, **kw):
    return [r[j] if r else None for r in _ta(c, name, **kw)]


def _line_above_signal(c, name, **kw):
    x = _ta(c, name, **kw)
    return [1 if _ok(*x[i][:2]) and x[i][0] > x[i][1] else 0 for i in range(len(c))]


def s_trix_cross(c):
    return _line_above_signal(c, "trix")


def s_kst_cross(c):
    return _line_above_signal(c, "kst")


def s_tsi_cross(c):
    return _line_above_signal(c, "tsi")


def s_kvo_cross(c):
    return _line_above_signal(c, "kvo")


def s_ppo_trend(c):
    x = _ta(c, "ppo")  # PPO, histogram, signal
    return [1 if _ok(x[i][0], x[i][2]) and x[i][0] > x[i][2] and x[i][0] > 0 else 0 for i in range(len(c))]


def s_willr_revert(c):
    w, cl = _col(c, "willr", length=14), [b["close"] for b in c]
    s100 = sma(cl, 100)
    return _hold(lambda i: _ok(w[i], s100[i]) and w[i] < -90 and cl[i] > s100[i], lambda i: _ok(w[i]) and w[i] > -20, len(c), 100)


def s_uo_revert(c):
    u = _col(c, "uo")
    return _hold(lambda i: _ok(u[i]) and u[i] < 30, lambda i: _ok(u[i]) and u[i] > 60, len(c), 1)


def s_fisher_cross(c):
    x = _ta(c, "fisher", length=9)  # Fisher, signal
    up = lambda i: _ok(*x[i], *x[i - 1]) and x[i - 1][0] <= x[i - 1][1] and x[i][0] > x[i][1] and x[i][0] < -1.5  # noqa: E731
    down = lambda i: _ok(*x[i]) and x[i][0] < x[i][1]  # noqa: E731
    return _hold(up, down, len(c), 1)


def s_coppock_turn(c):
    k = _col(c, "coppock")
    return _hold(lambda i: _ok(k[i], k[i - 1]) and k[i] < 0 and k[i] > k[i - 1],
                 lambda i: _ok(k[i], k[i - 1]) and k[i] < k[i - 1], len(c), 1)


def s_stc_cycle(c):
    k = _col(c, "stc")
    return _hold(lambda i: _ok(k[i], k[i - 1]) and k[i - 1] <= 25 < k[i],
                 lambda i: _ok(k[i], k[i - 1]) and k[i - 1] >= 75 > k[i], len(c), 1)


def s_ttm_squeeze(c):
    x = _ta(c, "squeeze")  # momentum, on, off, no
    fire = lambda i: _ok(*x[i][:2], *x[i - 1][:2]) and x[i - 1][1] == 1 and x[i][1] == 0  # noqa: E731
    return _hold(lambda i: fire(i) and x[i][0] > 0 and x[i][0] > x[i - 1][0],
                 lambda i: _ok(x[i][0], x[i - 1][0]) and x[i][0] < x[i - 1][0], len(c), 1)


def s_chop_ema_cross(c):
    cl, ch = [b["close"] for b in c], _col(c, "chop", length=14)
    f, s_ = ema(cl, 12), ema(cl, 26)
    return [1 if i >= 26 and _ok(ch[i]) and ch[i] < 38.2 and f[i] > s_[i] else 0 for i in range(len(c))]


def s_efficiency_trend(c):
    er, cl = _col(c, "er", length=10), [b["close"] for b in c]
    s20 = sma(cl, 20)
    return [1 if _ok(er[i], s20[i]) and er[i] > 0.5 and cl[i] > s20[i] else 0 for i in range(len(c))]


def s_linreg_trend(c, n=20):
    cl = [b["close"] for b in c]
    xs = list(range(n))
    xm, sxx = (n - 1) / 2, sum((x - (n - 1) / 2) ** 2 for x in xs)
    pos = [0] * len(c)
    for i in range(n - 1, len(c)):
        w = cl[i - n + 1:i + 1]
        ym = sum(w) / n
        b = sum((x - xm) * (y - ym) for x, y in zip(xs, w)) / sxx
        line = ym + b * (n - 1 - xm)                        # the regression line's value at bar i
        pos[i] = 1 if b > 0 and cl[i] > line else 0
    return pos


def s_turtle55(c):
    return s_donchian(c, entry=55, exit=20)


def s_dual_thrust(c, n=4, k=0.5, hold=5):
    pos, cur, held = [0] * len(c), 0, 0
    for i in range(n, len(c)):
        w = c[i - n:i]
        hh, ll = max(b["high"] for b in w), min(b["low"] for b in w)
        hc, lc = max(b["close"] for b in w), min(b["close"] for b in w)
        rng = max(hh - lc, hc - ll)
        o, cl = c[i]["open"], c[i]["close"]
        if cur == 0 and cl > o + k * rng:
            cur, held = 1, 0
        elif cur == 1:
            held += 1
            if cl < o - k * rng or held >= hold:
                cur = 0
        pos[i] = cur
    return pos


def s_obv_trend(c):
    ob, cl = _col(c, "obv"), [b["close"] for b in c]
    e20 = ema([v or 0.0 for v in ob], 20)
    e50 = ema(cl, 50)
    return [1 if i >= 50 and _ok(ob[i]) and ob[i] > e20[i] and cl[i] > e50[i] else 0 for i in range(len(c))]


def s_cmf_trend(c):
    m, cl = _col(c, "cmf", length=20), [b["close"] for b in c]
    s50 = sma(cl, 50)
    return _hold(lambda i: _ok(m[i], s50[i]) and m[i] > 0.05 and cl[i] > s50[i], lambda i: _ok(m[i]) and m[i] < 0, len(c), 50)


def s_elder_ray(c):
    x, cl = _ta(c, "eri", length=13), [b["close"] for b in c]
    e13 = ema(cl, 13)
    return [1 if i > 13 and _ok(*x[i]) and e13[i] > e13[i - 1] and x[i][0] > 0 else 0 for i in range(len(c))]


def s_rsi_divergence(c, n=14, hold=10):
    cl = [b["close"] for b in c]
    r = rsi(cl, 14)
    pos, cur, held, last_low = [0] * len(c), 0, 0, None
    for i in range(n, len(c)):
        new_low = cl[i] <= min(cl[i - n:i])
        if cur == 0 and new_low and last_low is not None and _ok(r[i], r[last_low]) and r[i] > r[last_low] and i - last_low <= 3 * n:
            cur, held = 1, 0
        elif cur == 1:
            held += 1
            if (r[i] or 0) > 60 or held >= hold:
                cur = 0
        if new_low:
            last_low = i
        pos[i] = cur
    return pos


def s_turtle_soup(c, n=20, hold=5):
    cl = [b["close"] for b in c]
    s10 = sma(cl, 10)
    pos, cur, held = [0] * len(c), 0, 0
    for i in range(n, len(c)):
        prior_low = min(b["low"] for b in c[i - n:i])
        if cur == 0 and c[i]["low"] < prior_low and cl[i] > prior_low:
            cur, held = 1, 0
        elif cur == 1:
            held += 1
            if held >= hold or (s10[i] is not None and cl[i] > s10[i]):
                cur = 0
        pos[i] = cur
    return pos


def _pattern_hold(c, signal, hold=5):
    pos, cur, held = [0] * len(c), 0, 0
    for i in range(len(c)):
        if cur == 0 and signal(i):
            cur, held = 1, 0
        elif cur == 1:
            held += 1
            if held >= hold:
                cur = 0
        pos[i] = cur
    return pos


def s_bull_engulfing(c):
    def sig(i):
        if i < 4:
            return False
        p, b = c[i - 1], c[i]
        falling = all(c[j]["close"] < c[j - 1]["close"] for j in range(i - 3, i))
        return falling and p["close"] < p["open"] and b["close"] > b["open"] and b["open"] <= p["close"] and b["close"] >= p["open"]
    return _pattern_hold(c, sig)


def s_hammer_low(c, n=20):
    def sig(i):
        if i < n:
            return False
        b = c[i]
        body = abs(b["close"] - b["open"])
        lower, upper = min(b["open"], b["close"]) - b["low"], b["high"] - max(b["open"], b["close"])
        rng = b["high"] - b["low"]
        return rng > 0 and lower >= 2 * max(body, 1e-12) and upper <= 0.3 * rng and b["low"] <= min(x["low"] for x in c[i - n:i])
    return _pattern_hold(c, sig)


def s_laguerre_rsi(c):
    k = _col(c, "lrsi")
    return _hold(lambda i: _ok(k[i], k[i - 1]) and k[i - 1] <= 0.15 < k[i], lambda i: _ok(k[i]) and k[i] > 0.85, len(c), 1)


def s_vwma_trend(c):
    v, cl = _col(c, "vwma", length=20), [b["close"] for b in c]
    s20 = sma(cl, 20)
    return [1 if _ok(v[i], s20[i]) and v[i] > s20[i] and cl[i] > v[i] else 0 for i in range(len(c))]


def s_qqe_cross(c):
    x = _ta(c, "qqe")  # QQE line, RSI MA, ...
    return [1 if _ok(x[i][0], x[i][1]) and x[i][1] > x[i][0] and x[i][1] > 50 else 0 for i in range(len(c))]


def s_supertrend_adx(c):
    st, ad = _ta(c, "supertrend", length=7, multiplier=3.0), _ta(c, "adx", length=14)
    return [1 if _ok(st[i][1], ad[i][0]) and st[i][1] > 0 and ad[i][0] > 20 else 0 for i in range(len(c))]


def s_macd_hist_turn(c):
    h = _col(c, "macd", j=1)
    return _hold(lambda i: _ok(h[i], h[i - 1]) and h[i] < 0 and h[i] > h[i - 1],
                 lambda i: _ok(h[i], h[i - 1]) and h[i] < h[i - 1], len(c), 1)


def s_mom_low_vol(c, n=20, m=100):
    cl = [b["close"] for b in c]
    lr = [0.0] + [math.log(cl[i] / cl[i - 1]) for i in range(1, len(cl))]
    sd = stdev(lr, n)
    pos = [0] * len(c)
    for i in range(m + n, len(c)):
        hist = sorted(x for x in sd[i - m:i] if x is not None)
        med = hist[len(hist) // 2] if hist else None
        pos[i] = 1 if med is not None and sd[i] is not None and cl[i] > cl[i - n] and sd[i] < med else 0
    return pos


def _library(cls_name: str, window: int = 120, max_hold: int = 10):
    """Wrap a desk strategy-library rule (cryptoscope/autotrader/strategies) as a Lab position series.

    Replays the rule bar by bar on a trailing window of closed bars only (no lookahead): long on its
    BUY, flat on its SELL or after `max_hold` bars, so it faces the same gate as every other candidate.
    """
    def run(c):
        import cryptoscope.autotrader.strategies as lib
        from cryptoscope.desk.ai_layer import _strategy_indicators
        strat = getattr(lib, cls_name)()
        n, pos, cur, held = len(c), [0] * len(c), 0, 0
        for i in range(60, n):
            rows = [dict(x, close_time=x.get("close_time", x.get("open_time", i))) for x in c[max(0, i - window + 1):i + 1]]
            try:
                side = (strat.evaluate(rows, _strategy_indicators(rows)) or {}).get("side")
            except Exception:
                side = None
            if cur == 0 and side == "BUY":
                cur, held = 1, 0
            elif cur == 1:
                held += 1
                if side == "SELL" or held >= max_hold:
                    cur = 0
            pos[i] = cur
        return pos
    return run



# --------------------------------------------------------------------------- short-term scalpers (1m / 5m bars)
def _timed_hold(c, enter, exit_, start: int, max_bars: int) -> List[int]:
    """Like _hold, with a time stop: flat after `max_bars` bars in the trade."""
    n, pos, cur, held = len(c), [0] * len(c), 0, 0
    for i in range(start, n):
        if cur == 0 and enter(i):
            cur, held = 1, 0
        elif cur == 1:
            held += 1
            if exit_(i) or held >= max_bars:
                cur = 0
        pos[i] = cur
    return pos


def s_scalp_vwap_bounce(c, n=30, k=1.5, hold=6):
    cl = [b["close"] for b in c]
    tp = [(b["high"] + b["low"] + b["close"]) / 3 for b in c]
    vol = [b.get("volume", 0.0) or 0.0 for b in c]
    vwap = [None] * len(c)
    for i in range(n - 1, len(c)):
        v = sum(vol[i - n + 1:i + 1])
        vwap[i] = sum(tp[j] * vol[j] for j in range(i - n + 1, i + 1)) / v if v > 0 else None
    dev = [cl[i] - vwap[i] if vwap[i] is not None else 0.0 for i in range(len(c))]
    sd, r3, e200 = stdev(dev, n), rsi(cl, 3), ema(cl, 200)
    return _timed_hold(c, lambda i: vwap[i] is not None and sd[i] and r3[i] is not None and e200[i] > e200[i - 5]
                       and dev[i] < -k * sd[i] and r3[i] < 15,
                       lambda i: vwap[i] is not None and cl[i] >= vwap[i], 2 * n + 5, hold)


def s_scalp_ema_pullback(c, hold=8):
    cl = [b["close"] for b in c]
    e9, e21, e50 = ema(cl, 9), ema(cl, 21), ema(cl, 50)
    return _timed_hold(c, lambda i: e9[i] > e21[i] > e50[i] and c[i - 1]["low"] <= e21[i - 1] and cl[i] > e9[i],
                       lambda i: cl[i] < e21[i], 60, hold)


def s_scalp_micro_breakout(c, n=12, vol_n=30, hold=4):
    cl = [b["close"] for b in c]
    vol = [b.get("volume", 0.0) or 0.0 for b in c]
    e9, e50 = ema(cl, 9), ema(cl, 50)

    def enter(i):
        hh = max(b["high"] for b in c[i - n:i])
        med = sorted(vol[i - vol_n:i])[vol_n // 2]
        return cl[i] > hh and med > 0 and vol[i] > 2 * med and cl[i] > e50[i]
    return _timed_hold(c, enter, lambda i: cl[i] < e9[i], max(n, vol_n, 60), hold)


def s_scalp_rsi_snapback(c, hold=5):
    cl = [b["close"] for b in c]
    r2, e200 = rsi(cl, 2), ema(cl, 200)
    return _timed_hold(c, lambda i: r2[i] is not None and r2[i] < 5 and cl[i] > e200[i],
                       lambda i: r2[i] is not None and r2[i] > 60, 200, hold)


SCALPERS = ("scalp_vwap_bounce", "scalp_ema_pullback", "scalp_micro_breakout", "scalp_rsi_snapback")


STRATEGIES: Dict[str, tuple] = {
    "ema_cross": ("EMA cross 12/26", "trend", s_ema_cross),
    "macd_trend": ("MACD + EMA100 filter", "trend", s_macd_trend),
    "donchian": ("Donchian / Turtle 20-10", "breakout", s_donchian),
    "bollinger": ("Bollinger mean reversion", "mean reversion", s_bollinger),
    "rsi2": ("RSI-2 (Connors)", "mean reversion", s_rsi2),
    "supertrend": ("Supertrend 10x3", "trend", s_supertrend),
    "keltner": ("Keltner breakout", "breakout", s_keltner),
    "ichimoku": ("Ichimoku cloud", "trend", s_ichimoku),
    "ts_momentum": ("Time-series momentum 30", "momentum", s_ts_momentum),
    "vol_breakout": ("Williams volatility breakout", "breakout", s_vol_breakout),
    "heikin_ashi": ("Heikin-Ashi trend", "trend", s_heikin_ashi),
    "psar": ("Parabolic SAR", "trend", s_psar),
    "golden_cross": ("Golden cross SMA 50/200", "trend", s_golden_cross),
    # research candidates: volatility-scaled momentum, squeeze, VWAP and pandas-ta-classic catalog rules
    "vol_tsmom": ("Vol-scaled TS momentum 30", "momentum", s_vol_tsmom),
    "keltner_squeeze": ("Keltner squeeze breakout", "breakout", s_keltner_squeeze),
    "vwap_revert": ("VWAP reversion 20", "mean reversion", s_vwap_revert),
    "adx_trend": ("ADX + DI trend", "trend", s_adx_trend),
    "aroon": ("Aroon trend", "trend", s_aroon),
    "stochrsi": ("Stoch-RSI cross", "mean reversion", s_stochrsi),
    "cci_revert": ("CCI reversion", "mean reversion", s_cci_revert),
    "mfi_revert": ("MFI reversion", "mean reversion", s_mfi_revert),
    "hma_trend": ("Hull MA 55 trend", "trend", s_hma_trend),
    "kama_trend": ("KAMA trend", "trend", s_kama_trend),
    "vortex": ("Vortex 14", "trend", s_vortex),
    # the desk's strategy library: until now it only showed on the desk, with no route to the bots
    "lib_volume_breakout": ("Library: volume breakout", "breakout", _library("VolumeBreakoutStrategy")),
    "lib_shrink_pullback": ("Library: shrink pullback", "trend", _library("ShrinkPullbackStrategy")),
    "lib_box_oscillation": ("Library: box oscillation", "mean reversion", _library("BoxOscillationStrategy")),
    "lib_vol_compression": ("Library: volatility compression breakout", "breakout",
                            _library("VolatilityCompressionBreakoutStrategy")),
    # deep-research additions: trailing exits on existing entries, then untested-on-crypto pattern rules
    "donchian_chandelier": ("Donchian 20 + Chandelier exit", "trend", s_donchian_chandelier),
    "tsmom_chandelier": ("TS momentum + Chandelier exit", "momentum", s_tsmom_chandelier),
    "ema_atr_trail": ("EMA cross + ATR trailing stop", "trend", s_ema_atr_trail),
    "nr7": ("NR7 breakout (Crabel)", "breakout", s_nr7),
    "inside_bar": ("Inside-bar breakout", "breakout", s_inside_bar),
    "connors_rsi": ("Connors RSI < 10", "mean reversion", s_connors_rsi),
    "zscore_revert": ("Z-score reversion 20", "mean reversion", s_zscore_revert),
    "turn_of_month": ("Turn of month (daily)", "seasonality", s_turn_of_month),
    "utc_orb": ("UTC-day opening-range breakout", "breakout", s_utc_orb),
    "jump_regime": ("Jump-model bull regime", "regime", s_jump_regime),
    # catalog additions (2026-11-23, docs/QUANT_CATALOG.md)
    "trix_cross": ("TRIX signal cross", "momentum", s_trix_cross),
    "kst_cross": ("KST signal cross", "momentum", s_kst_cross),
    "ppo_trend": ("PPO above signal and zero", "momentum", s_ppo_trend),
    "tsi_cross": ("TSI signal cross", "momentum", s_tsi_cross),
    "kvo_cross": ("Klinger volume oscillator cross", "volume", s_kvo_cross),
    "willr_revert": ("Williams %R reversion (uptrend)", "mean reversion", s_willr_revert),
    "uo_revert": ("Ultimate oscillator reversion", "mean reversion", s_uo_revert),
    "fisher_cross": ("Fisher transform cross", "mean reversion", s_fisher_cross),
    "coppock_turn": ("Coppock curve turn", "momentum", s_coppock_turn),
    "stc_cycle": ("Schaff trend cycle", "trend", s_stc_cycle),
    "ttm_squeeze": ("TTM squeeze momentum", "breakout", s_ttm_squeeze),
    "chop_ema_cross": ("EMA cross, choppiness-filtered", "trend", s_chop_ema_cross),
    "efficiency_trend": ("Kaufman efficiency-ratio trend", "trend", s_efficiency_trend),
    "linreg_trend": ("Linear-regression slope trend", "trend", s_linreg_trend),
    "turtle55": ("Turtle system 2 (55/20)", "breakout", s_turtle55),
    "dual_thrust": ("Dual Thrust range breakout", "breakout", s_dual_thrust),
    "obv_trend": ("OBV trend confirmation", "volume", s_obv_trend),
    "cmf_trend": ("Chaikin money flow trend", "volume", s_cmf_trend),
    "elder_ray": ("Elder ray bull power", "trend", s_elder_ray),
    "rsi_divergence": ("RSI bullish divergence", "mean reversion", s_rsi_divergence),
    "turtle_soup": ("Turtle soup (false breakdown)", "mean reversion", s_turtle_soup),
    "bull_engulfing": ("Bullish engulfing after a decline", "pattern", s_bull_engulfing),
    "hammer_low": ("Hammer at a 20-bar low", "pattern", s_hammer_low),
    "laguerre_rsi": ("Laguerre RSI", "mean reversion", s_laguerre_rsi),
    "vwma_trend": ("VWMA trend (volume-confirmed)", "volume", s_vwma_trend),
    "qqe_cross": ("QQE cross", "momentum", s_qqe_cross),
    "supertrend_adx": ("Supertrend + ADX filter", "trend", s_supertrend_adx),
    "macd_hist_turn": ("MACD histogram turn", "momentum", s_macd_hist_turn),
    "mom_low_vol": ("Momentum in low volatility", "momentum", s_mom_low_vol),
    # short-term scalpers for 1m / 5m bars (searched daily by the learning agent; traded only after the gate)
    "scalp_vwap_bounce": ("Scalp: VWAP bounce", "scalp", s_scalp_vwap_bounce),
    "scalp_ema_pullback": ("Scalp: EMA 9/21 pullback", "scalp", s_scalp_ema_pullback),
    "scalp_micro_breakout": ("Scalp: volume micro-breakout", "scalp", s_scalp_micro_breakout),
    "scalp_rsi_snapback": ("Scalp: RSI-2 snapback", "scalp", s_scalp_rsi_snapback),
}


# --------------------------------------------------------------------------- quant-guide additions (2026-12-05)
# From docs/ZILLERS_Quant_Strategies_Setup_Guide: Smart Money Concepts, multi-timeframe confluence, anchored VWAP and a
# Hurst / Ornstein-Uhlenbeck regime gate. All long-only on closed bars, same backtest and promotion gate as the rest.
#   SMC FVG discount   after a bullish break of structure, long when price retraces into an unfilled bullish fair-value
#                      gap while in the discount half of the leg; exit on a bearish break or a close below the gap
#   SMC OB retest      after a bullish break, long on a retest of the order block (last down candle before the
#                      impulse); exit on a close below the block or a bearish break
#   SMC CHoCH          long on a bullish change of character (first break up after a bearish structure); exit on the
#                      next bearish break
#   AVWAP reclaim      VWAP anchored at the last confirmed swing low; long when the close reclaims it after closing
#                      below it within 5 bars; exit on a close below it
#   MTF variants       the base strategy's entries only while the higher timeframe (1h->4h, 4h->1d, 1d->1w ...) is in
#                      an uptrend (HTF close > EMA50 and EMA50 rising, closed HTF bars only); exits when it is not
#   Hurst variants     rolling Hurst (100 bars, lags 2-19) and OU half-life of log price: mean-reversion entries only
#                      when H < 0.35 and half-life <= 20 bars, trend entries only when H > 0.55; leaving the regime exits.
#                      A 100-bar estimate reads a pure random walk at about 0.30-0.45 (small-sample bias), so 0.35,
#                      not the textbook 0.5, is where reversion starts to be more than noise. Even so, on a pure
#                      random walk the reversion gate is open ~19% of bars and the trend gate ~15%: a filter, not
#                      proof; the verdict ladder's nulls decide
_MEMO: Dict[tuple, Any] = {}


def _memo(name: str, c: Candles, fn: Callable[[], Any]) -> Any:
    """Several strategies share one SMC / Hurst pass over the same candles."""
    if not c:
        return fn()
    key = (name, len(c), c[0]["open_time"], c[-1]["open_time"], round(sum(b["close"] for b in c), 8),
           round(sum(b["high"] - b["low"] for b in c), 8))
    if key not in _MEMO:
        if len(_MEMO) > 64:
            _MEMO.clear()
        _MEMO[key] = fn()
    return _MEMO[key]


def _gate_entries(base: Sequence[int], ok: Sequence[Any]) -> List[int]:
    """Take the base strategy's fresh entries only while `ok`; exit when the base exits or `ok` turns off."""
    pos, cur = [0] * len(base), 0
    for i in range(len(base)):
        if cur == 0 and base[i] == 1 and (i == 0 or base[i - 1] == 0) and ok[i]:
            cur = 1
        elif cur == 1 and (base[i] == 0 or not ok[i]):
            cur = 0
        pos[i] = cur
    return pos


def _smc_state(c, k: int = 3):
    from cryptoscope.desk.smc import structure
    return _memo(f"smc{k}", c, lambda: structure(c, k))


def s_smc_fvg_discount(c, k: int = 3):
    st = _smc_state(c, k)
    pos, cur, zone = [0] * len(c), 0, None
    for i, b in enumerate(c):
        s = st[i]
        if cur == 0:
            if s["trend"] == "bull" and s["range_pos"] is not None and s["range_pos"] < 0.5:
                for bot, top, made in s["fvgs"]:
                    if made < i and b["low"] <= top and b["close"] >= bot:
                        cur, zone = 1, (bot, top)
                        break
        elif s["trend"] != "bull" or b["close"] < zone[0]:
            cur, zone = 0, None
        pos[i] = cur
    return pos


def s_smc_ob_retest(c, k: int = 3):
    st = _smc_state(c, k)
    pos, cur, floor = [0] * len(c), 0, None
    for i, b in enumerate(c):
        s = st[i]
        if cur == 0:
            ob = s["ob"]
            if s["trend"] == "bull" and s["event"] is None and ob is not None and ob[2] < i - 1 \
                    and b["low"] <= ob[1] and b["close"] >= ob[0]:
                cur, floor = 1, ob[0]
        elif s["trend"] != "bull" or b["close"] < floor:
            cur, floor = 0, None
        pos[i] = cur
    return pos


def s_smc_choch(c, k: int = 3):
    st = _smc_state(c, k)
    pos, cur = [0] * len(c), 0
    for i in range(len(c)):
        if cur == 0 and st[i]["event"] == "choch_up":
            cur = 1
        elif cur == 1 and st[i]["trend"] != "bull":
            cur = 0
        pos[i] = cur
    return pos


def _sweep_hold(c, entries, max_hold: int = 24):
    """Long from a sweep bar's close; out when the close loses the sweep's extreme (stop), the target trades, or
    after max_hold bars. `entries[i]` is None or (stop, target-or-None)."""
    pos, cur, stop, target, since = [0] * len(c), 0, None, None, 0
    for i, b in enumerate(c):
        if cur == 0:
            if entries[i] is not None:
                cur, (stop, target), since = 1, entries[i], i
        elif b["close"] < stop or (target is not None and b["high"] >= target) or i - since >= max_hold:
            cur, stop, target = 0, None, None
        pos[i] = cur
    return pos


def s_smc_liquidity_sweep(c, k: int = 3):
    """Sell-side liquidity sweep (wick under equal lows, close back above) -> long; target the nearest buy-side pool."""
    from cryptoscope.desk.smc import liquidity
    lq = _memo(f"liq{k}", c, lambda: liquidity(c, k))
    ent = [None] * len(c)
    for i, s in enumerate(lq):
        if s["sweep"] == "sell_side":
            above = [p for p in s["buy_pools"] if p > c[i]["close"]]
            ent[i] = (s["sweep_low"], min(above) if above else None)
    return _sweep_hold(c, ent)


def s_pdl_reclaim(c):
    """Previous-day-low sweep and reclaim (trades under PDL, closes back above) -> long; target PDH."""
    from cryptoscope.desk.smc import previous_period_levels
    lv = _memo("pdl", c, lambda: previous_period_levels(c))
    ent = [None] * len(c)
    for i, b in enumerate(c):
        pl, ph = lv[i]["prev_low"], lv[i]["prev_high"]
        if pl is not None and b["low"] < pl < b["close"]:
            ent[i] = (b["low"], ph if ph is not None and ph > b["close"] else None)
    return _sweep_hold(c, ent)


def s_avwap_reclaim(c, k: int = 3, lookback: int = 5):
    from cryptoscope.desk.smc import anchored_vwap
    av = anchored_vwap(c, k)
    cl = [b["close"] for b in c]

    def enter(i):
        if av[i] is None or cl[i] <= av[i]:
            return False
        return any(av[j] is not None and cl[j] < av[j] for j in range(max(0, i - lookback), i))
    return _hold(enter, lambda i: av[i] is None or cl[i] < av[i], len(c), k + 2)


def _htf_ok(c):
    from cryptoscope.desk.mtf import htf_uptrend
    return _memo("htf", c, lambda: htf_uptrend(c))


def _variant(fn: Callable, on: Callable[[Candles, List[int]], List[int]], name: str) -> Callable:
    """A strategy that filters another one's positions. `base` and `on` let `position_runner` reuse the base's run."""
    def gated(c):
        return on(c, fn(c))
    gated.__name__, gated.base, gated.on = name, fn, on
    return gated


def position_runner(c: Candles) -> Callable[[Callable], List[int]]:
    """run(strategy) -> positions on `c`, computing a base strategy once however many variants share it."""
    done: Dict[Callable, List[int]] = {}

    def run(fn):
        base = getattr(fn, "base", fn)
        if base not in done:
            done[base] = base(c)
        return done[base] if base is fn else fn.on(c, done[base])
    return run


def _mtf(fn: Callable) -> Callable:
    return _variant(fn, lambda c, pos: _gate_entries(pos, _htf_ok(c)), f"mtf_{getattr(fn, '__name__', 'strategy')}")


def hurst_ou(c: Candles, window: int = 100, max_lag: int = 20) -> List[Optional[tuple]]:
    """(Hurst, OU half-life in bars) of log closes over the trailing `window` bars, per bar (None while warming up).
    Half-life from the AR(1) fit dx_t = a + b x_{t-1}: -ln 2 / ln(1 + b) when -1 < b < 0, else infinite."""
    lp = np.log(np.maximum(np.array([b["close"] for b in c], dtype=float), 1e-12))
    lags = np.arange(2, max_lag)
    out: List[Optional[tuple]] = [None] * len(c)
    for i in range(window - 1, len(c)):
        w = lp[i - window + 1:i + 1]
        tau = np.array([np.std(w[k:] - w[:-k]) for k in lags])
        if tau.min() <= 0:
            continue
        h = float(np.polyfit(np.log(lags), np.log(tau), 1)[0])
        x, dx = w[:-1], np.diff(w)
        vx = float(np.var(x))
        b = float(np.mean((x - x.mean()) * (dx - dx.mean())) / vx) if vx > 0 else 0.0
        hl = -math.log(2) / math.log(1 + b) if -1 < b < 0 else math.inf
        out[i] = (h, hl)
    return out


def _hurst_ok(c, want: str):
    reg = _memo("hurst_ou", c, lambda: hurst_ou(c))
    if want == "revert":
        return [r is not None and r[0] < 0.35 and r[1] <= 20 for r in reg]
    return [r is not None and r[0] > 0.55 for r in reg]


def _hurst(fn: Callable, want: str) -> Callable:
    return _variant(fn, lambda c, pos: _gate_entries(pos, _hurst_ok(c, want)), f"{getattr(fn, '__name__', 'strategy')}_hurst_{want}")


STRATEGIES.update({
    "smc_fvg_discount": ("SMC: FVG retest in discount after BOS", "smc", s_smc_fvg_discount),
    "smc_ob_retest": ("SMC: order-block retest after BOS", "smc", s_smc_ob_retest),
    "smc_choch": ("SMC: bullish change of character", "smc", s_smc_choch),
    "smc_liquidity_sweep": ("SMC: sell-side liquidity sweep under equal lows, reclaim", "smc", s_smc_liquidity_sweep),
    "pdl_reclaim": ("Previous-day-low sweep and reclaim, target PDH", "smc", s_pdl_reclaim),
    "avwap_reclaim": ("Anchored VWAP reclaim (swing-low anchor)", "vwap", s_avwap_reclaim),
    "mtf_supertrend": ("Supertrend, higher timeframe uptrend only", "mtf", _mtf(s_supertrend)),
    "mtf_ema_cross": ("EMA 12/26 cross, higher timeframe uptrend only", "mtf", _mtf(s_ema_cross)),
    "mtf_smc_fvg": ("SMC FVG retest, higher timeframe uptrend only", "mtf", _mtf(s_smc_fvg_discount)),
    "zscore_revert_hurst": ("Z-score reversion, Hurst < 0.35 + short OU half-life", "hurst regime",
                            _hurst(s_zscore_revert, "revert")),
    "bollinger_hurst": ("Bollinger reversion, Hurst < 0.35 + short OU half-life", "hurst regime",
                        _hurst(s_bollinger, "revert")),
    "supertrend_hurst": ("Supertrend, Hurst > 0.55 (persistent trend)", "hurst regime", _hurst(s_supertrend, "trend")),
})

# Research additions (2026-12-06): Kalman trend, IBS, variance-ratio switch, hour-of-day drift, taker order flow,
# permutation entropy, volume shock, Clenow momentum. Same backtest, same gate; see cryptoscope/desk/strategy_research.py.
from cryptoscope.desk.strategy_research import RESEARCH_STRATEGIES  # noqa: E402  (self-contained, no cycle)

STRATEGIES.update(RESEARCH_STRATEGIES)


# --------------------------------------------------------------------------- regime-gated variants
# Market regime per bar (closed bars only): trend_up = Kaufman efficiency ratio(20) > 0.35, close > EMA50 and EMA50
# above its value 10 bars ago; range = ER(20) < 0.20; otherwise mixed. A variant "<key>@trend" trades its base
# strategy only while the regime is trend_up (trend / breakout / momentum / volume families); "<key>@range" only
# while it is range (mean-reversion / pattern / scalp families). Leaving the regime closes the position. The daily
# strategy search (learning/adapt.py) gates base strategies and variants together on recent bars, so what the
# fleet trades changes with the market - and only what passes the gate is traded.
def regime_labels(c: Candles, n: int = 20) -> List[Optional[str]]:
    cl = [b["close"] for b in c]
    fast = rustcore.regime_labels(cl, n)
    if fast is not None:
        return fast
    e50 = ema(cl, 50)
    out: List[Optional[str]] = [None] * len(c)
    for i in range(max(n, 60), len(c)):
        move = abs(cl[i] - cl[i - n])
        path = sum(abs(cl[j] - cl[j - 1]) for j in range(i - n + 1, i + 1))
        er = move / path if path > 0 else 0.0
        if er > 0.35 and cl[i] > e50[i] and e50[i] > e50[i - 10]:
            out[i] = "trend"
        elif er < 0.20:
            out[i] = "range"
        else:
            out[i] = "mixed"
    return out


def _in_regime(fn: Callable, want: str) -> Callable:
    def on(c, pos):
        lab = regime_labels(c)
        return [p if lab[i] == want else 0 for i, p in enumerate(pos)]
    return _variant(fn, on, f"{getattr(fn, '__name__', 'strategy')}_in_{want}")


_REGIME_OF = {"trend": "trend", "breakout": "trend", "momentum": "trend", "volume": "trend",
              "mean reversion": "range", "pattern": "range", "scalp": "range"}
REGIME_STRATEGIES: Dict[str, tuple] = {
    f"{k}@{_REGIME_OF[fam]}": (f"{label} · {_REGIME_OF[fam]} regime only", f"{fam} / regime", _in_regime(fn, _REGIME_OF[fam]))
    for k, (label, fam, fn) in STRATEGIES.items() if fam in _REGIME_OF}


def meta_label_report(c: Candles, key: str, interval: str, fee_bps: float = 10.0,
                      train_window: Optional[int] = None) -> Dict[str, Any]:
    """Meta-labeling (core/quant/meta_ml.py) on one Lab strategy's entries, with the bot's own bracket."""
    from core.quant.meta_ml import evaluate_meta_label
    if key not in STRATEGIES:
        raise ValueError("unknown strategy")
    a = atr(c, 14)
    pcts = sorted(a[i] / c[i]["close"] for i in range(len(c)) if a[i] and c[i]["close"])
    atr_pct = pcts[len(pcts) // 2] if pcts else 0.015
    stop, target, horizon = bracket("SCALP", atr_pct)
    res = evaluate_meta_label(c, STRATEGIES[key][2](c), stop, target, horizon, fee=fee_bps / 10000, train_window=train_window)
    return {**res, "strategy": key, "label": STRATEGIES[key][0], "interval": interval,
            "bracket": {"stop": stop, "target": target, "horizon_bars": horizon, "atr_pct": atr_pct}}


# --------------------------------------------------------------------------- backtest
def backtest(c: Candles, pos: Sequence[int], fee_bps: float, bars_per_year: float, oos_split: float = 0.7,
             slippage_bps: float = 0.0, detail: bool = True, tests: int = 1) -> Dict[str, object]:
    """Position decided on bar t close, executed at bar t+1 open. `slippage_bps` per side is added to the fee
    (LEAN ConstantSlippageModel). MAE / MFE use each held bar's low / high (LEAN TradeStatistics).
    `detail=False` leaves out the luck test, the extra metrics and the report data (half the time); `tests` is the
    number of strategies compared on this history, for the luck test."""
    n, fee = len(c), (fee_bps + slippage_bps) / 10000
    eq, curve, rets = 1.0, [1.0], []
    trades, cur, entry, held_bars = [], 0, None, 0
    lo_seen = hi_seen = None
    maes, mfes = [], []
    for t in range(1, n):
        want = pos[t - 1]
        o, cl, prev = c[t]["open"], c[t]["close"], c[t - 1]["close"]
        r = 0.0
        if want == 1 and cur == 0:
            r = (cl / o) * (1 - fee) - 1
            cur, entry = 1, o
            lo_seen, hi_seen = c[t].get("low", o), c[t].get("high", o)
        elif want == 0 and cur == 1:
            r = (o / prev) * (1 - fee) - 1
            trades.append((o / entry) * (1 - fee) ** 2 - 1)
            maes.append(min(lo_seen, o) / entry - 1)
            mfes.append(max(hi_seen, o) / entry - 1)
            cur, entry = 0, None
        elif cur == 1:
            r = cl / prev - 1
            lo_seen, hi_seen = min(lo_seen, c[t].get("low", cl)), max(hi_seen, c[t].get("high", cl))
        held_bars += cur
        eq *= 1 + r
        curve.append(eq)
        rets.append(r)
    if cur == 1:  # mark open trade at last close
        trades.append((c[-1]["close"] / entry) * (1 - fee) - 1)
    peak, mdd = 1.0, 0.0
    for v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) if len(rets) > 1 else 0.0
    down = [r for r in rets if r < 0]
    dsd = math.sqrt(sum(r * r for r in down) / len(rets)) if rets and down else 0.0
    years = len(rets) / bars_per_year if bars_per_year else 0
    cagr = curve[-1] ** (1 / years) - 1 if years > 0 and curve[-1] > 0 else None
    wins, losses = [x for x in trades if x > 0], [x for x in trades if x <= 0]
    split = max(1, int(n * oos_split))
    out = {
        "total_return": curve[-1] - 1, "cagr": cagr,
        "vol": sd * math.sqrt(bars_per_year), "sharpe": mean / sd * math.sqrt(bars_per_year) if sd else 0.0,
        "sortino": mean / dsd * math.sqrt(bars_per_year) if dsd else None,
        "max_drawdown": mdd, "calmar": (cagr / -mdd) if cagr is not None and mdd < 0 else None,
        "trades": len(trades), "win_rate": len(wins) / len(trades) if trades else None,
        "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
        "avg_trade": sum(trades) / len(trades) if trades else None,
        "exposure": held_bars / max(1, n - 1),
        "in_sample_return": curve[split - 1] - 1, "out_of_sample_return": curve[-1] / curve[split - 1] - 1,
        "curve": curve,
    }
    if not detail:
        return out
    fwd = [c[t + 1]["close"] / c[t]["close"] - 1 for t in range(n - 1)]
    p = significance([1 if x else -1 for x in pos[:-1]], fwd, tests=tests) if any(pos) and not all(pos) else None
    return {
        **out, "p_value": p,
        # PSR, MinTRL, Ulcer/UPI, Omega, tail ratio, gain-to-pain, SQN, K-ratio, MAR (core/quant/metrics_extra.py)
        **_extra_metrics(rets, curve, trades, bars_per_year),
        # QuantConnect LEAN statistics and report data
        **_lean_report(c, rets, curve, trades, maes, mfes, bars_per_year),
    }


def _lean_report(c, rets, curve, trades, maes, mfes, bars_per_year):
    from core.quant import metrics_extra as mx
    try:
        times = [b.get("open_time", i) for i, b in enumerate(c)]
        bench = [c[t]["close"] / c[t - 1]["close"] - 1 for t in range(1, len(c))]
        window = int(min(max(20, bars_per_year / 2), max(20, len(rets) // 4)))   # ~6 months, capped
        return {
            **mx.capm_stats(rets, bench, bars_per_year), **mx.trade_stats_lean(trades),
            "var95": mx.var_parametric(rets, 0.95), "var99": mx.var_parametric(rets, 0.99),
            "avg_mae": (sum(maes) / len(maes)) if maes else None, "avg_mfe": (sum(mfes) / len(mfes)) if mfes else None,
            "worst_mae": min(maes) if maes else None, "best_mfe": max(mfes) if mfes else None,
            "report": {"monthly": mx.monthly_returns(curve, times), "drawdowns": mx.drawdown_periods(curve, times),
                       "rolling_sharpe": mx.rolling_sharpe(rets, times[1:], window, bars_per_year),
                       "rolling_window": window, "trade_returns": [round(x, 5) for x in trades]},
        }
    except Exception:   # report data must never break a backtest
        return {}


def _extra_metrics(rets, curve, trades, bars_per_year):
    from core.quant.formulas_extra import full_extra_report
    from core.quant.metrics_extra import full_report
    try:
        out = full_report(rets, curve, trades, bars_per_year)
    except Exception:   # a metric must never break a backtest
        out = {}
    try:                # catalog additions: Sterling, Burke, Pain, Martin, Kappa-3, Rachev, Cornish-Fisher VaR, ...
        out.update({k: v for k, v in full_extra_report(rets, bars_per_year, trades).items() if k not in out})
    except Exception:
        pass
    return out


def all_strategies() -> Dict[str, tuple]:
    """Built-in candidates plus the survivors of strategy discovery (desk/strategy_discovery.py)."""
    try:
        from cryptoscope.desk.strategy_discovery import discovered_strategies
        return {**STRATEGIES, **REGIME_STRATEGIES, **discovered_strategies()}
    except Exception:  # a broken discovery file never takes the Lab down
        return {**STRATEGIES, **REGIME_STRATEGIES}


def run_lab(c: Candles, interval: str = "1d", fee_bps: float = 10.0, only: Optional[List[str]] = None, slippage_bps: float = 0.0,
            catalog: bool = True, detail: bool = True) -> Dict[str, object]:
    """Backtest and gate every strategy (or those in `only`). `detail=False` is for searches that read the gate alone."""
    if interval not in INTERVALS:
        raise ValueError("Unsupported interval")
    if len(c) < 150:
        return {"status": "INSUFFICIENT_DATA", "bars": len(c), "required": 150}
    bpy = YEAR_SECONDS / INTERVALS[interval]
    bh_curve = [b["close"] / c[0]["open"] for b in c]
    bh = {"total_return": c[-1]["close"] / c[0]["open"] - 1,
          "max_drawdown": min(v / max(bh_curve[:i + 1]) - 1 for i, v in enumerate(bh_curve))}
    rows, positions, run = [], {}, position_runner(c)
    # regime variants run in the daily strategy search only
    chosen = {k: v for k, v in all_strategies().items() if (k in only if only else k not in REGIME_STRATEGIES)}
    for key, (label, family, fn) in chosen.items():
        try:
            pos = run(fn)
            m = backtest(c, pos, fee_bps, bpy, slippage_bps=slippage_bps, detail=detail, tests=len(chosen))
        except Exception as exc:  # one broken strategy never takes the lab down
            rows.append({"key": key, "label": label, "family": family, "error": type(exc).__name__})
            continue
        positions[key] = pos
        m["beats_hold"] = m["total_return"] > bh["total_return"]
        rows.append({"key": key, "label": label, "family": family, **m})
    ok = [r for r in rows if "error" not in r]
    m_tests = max(1, len(ok))
    for r in ok if detail else ():  # Bonferroni across all strategies tested on the same data
        r["significant"] = r["p_value"] is not None and r["p_value"] < 0.05 / m_tests
    try:
        gate = gate_candidates(c, positions, interval, fee_bps)
    except Exception as exc:  # the gate failing must never look like a pass
        gate = {"status": "ERROR", "error": type(exc).__name__, "candidates": {}}
    for r in ok:
        r["gate"] = gate["candidates"].get(r["key"]) or {"passed": False, "reasons": ["not evaluated"]}
        if r["gate"].get("passed"):
            _refuse_lookahead(r["gate"], all_strategies()[r["key"]][2], c)
    ok.sort(key=lambda r: -r["sharpe"])
    step = max(1, len(c) // 300)
    out = {"status": "OK", "interval": interval, "bars": len(c), "fee_bps": fee_bps,
           "from": c[0]["open_time"], "to": c[-1]["open_time"], "buy_hold": bh,
           "times": [int(b["open_time"]) for b in c[::step]],
           "buy_hold_curve": bh_curve[::step],
           "results": [{**r, "curve": r["curve"][::step]} for r in ok] + [r for r in rows if "error" in r],
           "gate": {k: v for k, v in gate.items() if k != "candidates"},
           "method": __doc__.split("Strategies and formulas", 1)[1].strip()}
    if catalog:
        out["catalog"] = _catalog(c)
    return out


def _refuse_lookahead(gate: Dict[str, Any], fn: Callable, c: Candles) -> None:
    """A candidate that passed the statistics is only promoted if cutting the future away changes none of
    its decisions (freqtrade lookahead-analysis idea, cryptoscope/desk/bias_check.py)."""
    from cryptoscope.desk.bias_check import lookahead
    try:
        res = lookahead(fn, c, cuts=4)
    except Exception as exc:
        res = {"status": "ERROR", "detail": type(exc).__name__}
    gate["lookahead"] = res["status"]
    if res["status"] != "PASS":
        gate["passed"] = False
        gate["reasons"] = list(gate.get("reasons") or []) + [
            "lookahead bias: decisions change when future bars are removed" if res["status"] == "FAIL"
            else "lookahead check failed to run"]


def _catalog(c: Candles) -> Dict[str, object]:
    try:
        from cryptoscope.desk.indicator_catalog import catalog_summary, compute_catalog
        return catalog_summary(compute_catalog(c))
    except Exception as exc:  # the catalog is informational; the lab still runs without it
        return {"status": "UNAVAILABLE", "error": type(exc).__name__}


# --------------------------------------------------------------------------- promotion gate
GATE = {"min_oos_trades": 100, "max_dsr_p": 0.05, "max_pbo": 0.30, "min_expectancy": 0.0,
        "min_fee_bps": 10.0, "profile": "SCALP", "cpcv_groups": 10}


def gate_candidates(c: Candles, positions: Dict[str, Sequence[int]], interval: str, fee_bps: float,
                    n_trials: Optional[int] = None) -> Dict[str, Any]:
    """Out-of-sample gate for every candidate (see the module docstring, "Promotion gate").

    Entries are the bars where a candidate's position turns 0 -> 1. Each becomes the bracket trade the
    bot would place: StrategyBot.bracket(profile, ATR14 / close) for target and stop, the profile's
    time limit converted to this interval's bars, fee >= 10 bp per side. One PBO is computed for the
    whole candidate set (the selection process is what overfits), and the DSR is deflated by the
    number of candidates tried (or `n_trials` when more ideas than these were tried, e.g. by discovery).
    """
    n, iv = len(c), INTERVALS[interval]
    fee = max(float(fee_bps), GATE["min_fee_bps"]) / 10000
    o, h, lo, cl = ([b[k] for b in c] for k in ("open", "high", "low", "close"))
    a = atr(c, 14)
    stops, targets, has_atr = [0.0] * n, [0.0] * n, [False] * n
    horizon15 = bracket(GATE["profile"], 0.01)[2]
    for i in range(n):
        if a[i] is not None and cl[i] > 0:
            stops[i], targets[i], _ = bracket(GATE["profile"], a[i] / cl[i])
            has_atr[i] = True
    hbars = max(1, round(horizon15 * 900 / iv))
    groups = group_bounds(n, GATE["cpcv_groups"])
    group_of = np.zeros(n, dtype=int)
    for g, (s, e) in enumerate(groups):
        group_of[s:e] = g
    keys = list(positions)
    mat = np.zeros((n, max(1, len(keys))))
    label_end = np.arange(n)
    per: Dict[str, Dict[str, Any]] = {}
    for j, key in enumerate(keys):
        pos = positions[key]
        sig = [1 if t > 0 and pos[t] == 1 and pos[t - 1] == 0 and has_atr[t] else 0 for t in range(n)]
        trades = triple_barrier_labels(o, h, lo, cl, sig, stops, targets, hbars, fee=fee)
        oos = [t for t in trades if group_of[t["signal"]] == group_of[t["exit"]]]
        for t in trades:
            mat[t["signal"], j] = t["ret"]
            label_end[t["signal"]] = max(label_end[t["signal"]], t["exit"])
        rets = [t["ret"] for t in oos]
        per[key] = {"trades": len(trades), "oos_trades": len(oos), "rets": rets,
                    "expectancy": float(np.mean(rets)) if rets else None,
                    "win_rate": (sum(r > 0 for r in rets) / len(rets)) if rets else None,
                    "targets": sum(t["barrier"] == 1 for t in oos), "stops": sum(t["barrier"] == -1 for t in oos),
                    "timeouts": sum(t["barrier"] == 0 for t in oos)}
    pbo = None
    splits = 0
    if len(keys) >= 2:
        res = probability_of_backtest_overfitting(mat, n_groups=GATE["cpcv_groups"], label_end=label_end,
                                                  embargo=max(hbars, math.ceil(0.01 * n)))
        pbo, splits = res["pbo"], res["splits"]
    srs = [float(np.mean(p["rets"]) / np.std(p["rets"], ddof=1)) for p in per.values()
           if len(p["rets"]) >= 4 and np.std(p["rets"], ddof=1) > 1e-12]
    var_sr = float(np.var(srs, ddof=1)) if len(srs) >= 2 else None
    out: Dict[str, Dict[str, Any]] = {}
    for key, p in per.items():
        d = deflated_sharpe(p.pop("rets"), n_trials=max(len(keys), n_trials or 0), var_sharpe=var_sr)
        reasons = []
        if p["oos_trades"] < GATE["min_oos_trades"]:
            reasons.append(f"{p['oos_trades']} OOS trades < {GATE['min_oos_trades']}")
        if d["p_value"] >= GATE["max_dsr_p"]:
            reasons.append(f"DSR p {d['p_value']:.2f} >= {GATE['max_dsr_p']}")
        if pbo is None or pbo >= GATE["max_pbo"]:
            reasons.append("PBO n/a" if pbo is None else f"PBO {pbo:.2f} >= {GATE['max_pbo']}")
        if p["expectancy"] is None or p["expectancy"] <= GATE["min_expectancy"]:
            reasons.append("expectancy after fees <= 0")
        out[key] = {**p, "sharpe_per_trade": d["sharpe"], "dsr": d["dsr"], "dsr_p": d["p_value"], "pbo": pbo,
                    "passed": not reasons, "reasons": reasons}
    return {"status": "OK", "candidates": out, "pbo": pbo, "pbo_splits": splits, "n_candidates": len(keys),
            "horizon_bars": hbars, "fee_bps": round(fee * 10000, 4), "thresholds": {k: GATE[k] for k in
            ("min_oos_trades", "max_dsr_p", "max_pbo", "min_expectancy", "profile")}}


PROMOTED_PATH = Path(__file__).resolve().parents[2] / "work" / "runtime" / "promoted_strategies.json"
_promo_lock = threading.Lock()


def record_promotions(result: Dict[str, Any], symbol: str, path: Optional[Path] = None,
                      keys: Optional[set] = None) -> Dict[str, Any]:
    """Write this run's gate passes to promoted_strategies.json, replacing earlier entries for the same
    symbol and interval (a strategy that stops passing is demoted). With `keys`, only entries for those strategies
    are replaced (a scalper-only run never demotes other strategies). Returns the file's new content."""
    path = Path(path or PROMOTED_PATH)
    if result.get("status") != "OK" or result.get("gate", {}).get("status") != "OK":
        return {"promoted": load_promoted_strategies(path)}
    interval = result["interval"]
    passed = [{"symbol": symbol, "interval": interval, "strategy": r["key"], "label": r["label"],
               "family": r["family"], "fee_bps": result["gate"]["fee_bps"], "bars": result["bars"],
               "from": result["from"], "to": result["to"], "promoted_at": time.time(),
               **{k: r["gate"][k] for k in ("oos_trades", "expectancy", "win_rate", "dsr_p", "pbo")}}
              for r in result.get("results", []) if r.get("gate", {}).get("passed")]
    with _promo_lock:
        keep = [e for e in load_promoted_strategies(path)
                if not (e.get("symbol") == symbol and e.get("interval") == interval
                        and (keys is None or e.get("strategy") in keys))]
        doc = {"updated_at": time.time(), "gate": result["gate"]["thresholds"], "promoted": keep + passed}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:  # a read-only disk must not take the Lab page down
            return {**doc, "error": type(exc).__name__}
    return doc


def load_promoted_strategies(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Promoted strategies (symbol, interval, strategy key, gate metrics); [] when none or unreadable."""
    try:
        doc = json.loads(Path(path or PROMOTED_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = doc.get("promoted") if isinstance(doc, dict) else None
    known = all_strategies()
    return [e for e in items if isinstance(e, dict) and e.get("strategy") in known] if isinstance(items, list) else []
