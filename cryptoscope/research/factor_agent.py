"""Factor-mining agent: hypothesis -> factor -> out-of-sample test -> feedback (Microsoft RD-Agent's loop, here for
crypto alphas; independent code).

Each round the local LLM (Ollama, the debate model) is shown the factor grammar and what already worked or failed,
and proposes new factors with a one-line hypothesis. Without the LLM, a seeded random generator proposes them, so the
loop always runs. Every proposal is parsed by a small whitelist grammar (no eval, no code execution), computed on
closed candles, and judged by cross-sectional rank IC (Spearman between the factor and the next-bar return across the
coins at each bar, Qlib style):

  train     first 70 % of bars; test = the last 30 % the proposal never influenced
  t-stat    mean(IC_t) / sd(IC_t) * sqrt(n) on the test bars
  passes    the test IC has the train IC's sign AND |t| clears a Bonferroni bar over EVERY factor ever tried in the
            ledger (two-sided 5 %), so trying more ideas makes passing harder, not easier

Research only: a passing factor is a candidate for the Lab, never a trading signal by itself. The ledger is
work/runtime/factor_agent.json.

Grammar (functions only; n is a whole number of bars 2-100, or 1-100 for delta and ret):
  fields     open high low close volume taker_buy        (taker_buy = taker-buy share of volume, 0-1)
  unary      log(x) abs(x) sign(x) neg(x)
  binary     add(x, y) sub(x, y) mul(x, y) div(x, y)
  windowed   mean(x, n) std(x, n) max(x, n) min(x, n) sum(x, n) ema(x, n) delta(x, n) ret(x, n) rank(x, n) zscore(x, n)
  pairwise   corr(x, y, n)
  example    div(sub(close, mean(close, 20)), std(close, 20))
"""
from __future__ import annotations

import json
import math
import random
import re
import statistics
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "work" / "runtime" / "factor_agent.json"
FIELDS = ("open", "high", "low", "close", "volume", "taker_buy")
UNARY = ("log", "abs", "sign", "neg")
BINARY = ("add", "sub", "mul", "div")
WINDOW = ("mean", "std", "max", "min", "sum", "ema", "delta", "ret", "rank", "zscore")
PAIR = ("corr",)
COINS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT", "AVAXUSDT",
         "LTCUSDT", "DOTUSDT", "TRXUSDT")
MAX_NODES = 24
MAX_DEPTH = 6

Node = Tuple[Any, ...]


class FactorError(ValueError):
    pass


# --------------------------------------------------------------------------- parse
_TOK = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|([A-Za-z_][A-Za-z_0-9]*)|(.))")


def _tokens(text: str) -> List[str]:
    out = []
    for num, name, other in _TOK.findall(text):
        if num:
            out.append(num)
        elif name:
            out.append(name.lower())
        elif other.strip():
            if other not in "(),":
                raise FactorError(f"Unexpected character {other!r}")
            out.append(other)
    return out


def parse(text: str) -> Node:
    """Expression -> AST. Raises FactorError on anything outside the grammar."""
    if not isinstance(text, str) or not text.strip() or len(text) > 400:
        raise FactorError("Empty or too long")
    toks = _tokens(text)
    pos = 0
    count = 0

    def expect(t):
        nonlocal pos
        if pos >= len(toks) or toks[pos] != t:
            raise FactorError(f"Expected {t!r}")
        pos += 1

    def window_arg(low: int = 2) -> int:
        nonlocal pos
        if pos >= len(toks) or not re.fullmatch(r"\d+", toks[pos]):
            raise FactorError("Window must be a whole number")
        n = int(toks[pos])
        pos += 1
        if not low <= n <= 100:
            raise FactorError(f"Window must be {low}-100 bars")
        return n

    def node(depth: int) -> Node:
        nonlocal pos, count
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise FactorError("Too complex")
        if pos >= len(toks):
            raise FactorError("Unexpected end")
        t = toks[pos]
        pos += 1
        if t in FIELDS:
            return ("field", t)
        if re.fullmatch(r"\d+(?:\.\d+)?", t):
            return ("const", float(t))
        if t in UNARY + BINARY + WINDOW + PAIR:
            expect("(")
            a = node(depth + 1)
            if t in UNARY:
                expect(")")
                return (t, a)
            expect(",")
            if t in WINDOW:
                n = window_arg(1 if t in ("delta", "ret") else 2)
                expect(")")
                return (t, a, n)
            b = node(depth + 1)
            if t in PAIR:
                expect(",")
                n = window_arg()
                expect(")")
                return (t, a, b, n)
            expect(")")
            return (t, a, b)
        raise FactorError(f"Unknown name {t!r}")

    tree = node(0)
    if pos != len(toks):
        raise FactorError("Trailing tokens")
    if not _uses_field(tree):
        raise FactorError("A factor must use at least one price/volume field")
    return tree


def _uses_field(n: Node) -> bool:
    return n[0] == "field" or any(isinstance(x, tuple) and _uses_field(x) for x in n[1:])


def canonical(n: Node) -> str:
    if n[0] == "field":
        return n[1]
    if n[0] == "const":
        return f"{n[1]:g}"
    return f"{n[0]}(" + ", ".join(canonical(x) if isinstance(x, tuple) else str(x) for x in n[1:]) + ")"


# --------------------------------------------------------------------------- compute (causal: bar t uses bars <= t)
def _roll(x: np.ndarray, n: int, fn) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    win = np.lib.stride_tricks.sliding_window_view(x, n)
    with np.errstate(all="ignore"):
        out[n - 1:] = fn(win)
    return out


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    k = 2.0 / (n + 1)
    prev = np.nan
    for i, v in enumerate(x):
        if np.isnan(v):
            out[i] = prev
            continue
        prev = v if np.isnan(prev) else prev + k * (v - prev)
        out[i] = prev
    return out


def evaluate(n: Node, data: Dict[str, np.ndarray]) -> np.ndarray:
    op = n[0]
    if op == "field":
        return data[n[1]].astype(float)
    if op == "const":
        return np.full(len(data["close"]), n[1])
    with np.errstate(all="ignore"):
        if op in UNARY:
            a = evaluate(n[1], data)
            return {"log": lambda v: np.log(np.where(v > 0, v, np.nan)), "abs": np.abs, "sign": np.sign,
                    "neg": np.negative}[op](a)
        if op in BINARY:
            a, b = evaluate(n[1], data), evaluate(n[2], data)
            if op == "div":
                return np.where(np.abs(b) > 1e-12, a / np.where(np.abs(b) > 1e-12, b, 1.0), np.nan)
            return {"add": np.add, "sub": np.subtract, "mul": np.multiply}[op](a, b)
        if op in WINDOW:
            a, w = evaluate(n[1], data), n[2]
            if op == "delta":
                out = np.full(len(a), np.nan)
                out[w:] = a[w:] - a[:-w]
                return out
            if op == "ret":
                out = np.full(len(a), np.nan)
                out[w:] = np.where(np.abs(a[:-w]) > 1e-12, a[w:] / np.where(np.abs(a[:-w]) > 1e-12, a[:-w], 1) - 1, np.nan)
                return out
            if op == "ema":
                return _ema(a, w)
            if op == "rank":
                return _roll(a, w, lambda m: (m < m[:, -1:]).sum(axis=1) / (w - 1))
            if op == "zscore":
                return _roll(a, w, lambda m: (m[:, -1] - m.mean(axis=1)) / np.where(m.std(axis=1) > 0, m.std(axis=1), np.nan))
            fn = {"mean": lambda m: m.mean(axis=1), "std": lambda m: m.std(axis=1), "max": lambda m: m.max(axis=1),
                  "min": lambda m: m.min(axis=1), "sum": lambda m: m.sum(axis=1)}[op]
            return _roll(a, w, fn)
        if op == "corr":
            a, b, w = evaluate(n[1], data), evaluate(n[2], data), n[3]
            out = np.full(len(a), np.nan)
            if len(a) >= w:
                wa = np.lib.stride_tricks.sliding_window_view(a, w)
                wb = np.lib.stride_tricks.sliding_window_view(b, w)
                da, db = wa - wa.mean(axis=1, keepdims=True), wb - wb.mean(axis=1, keepdims=True)
                den = np.sqrt((da ** 2).sum(axis=1) * (db ** 2).sum(axis=1))
                out[w - 1:] = np.where(den > 0, (da * db).sum(axis=1) / np.where(den > 0, den, 1), np.nan)
            return out
    raise FactorError(f"Unknown op {op}")


def frame(candles: Sequence[Dict[str, float]]) -> Dict[str, np.ndarray]:
    vol = np.array([b.get("volume", 0.0) or 0.0 for b in candles], dtype=float)
    tb = np.array([b.get("taker_buy_volume", np.nan) for b in candles], dtype=float)
    return {"open": np.array([b["open"] for b in candles], dtype=float),
            "high": np.array([b["high"] for b in candles], dtype=float),
            "low": np.array([b["low"] for b in candles], dtype=float),
            "close": np.array([b["close"] for b in candles], dtype=float),
            "volume": vol, "taker_buy": np.where(vol > 0, tb / np.where(vol > 0, vol, 1), np.nan)}


# --------------------------------------------------------------------------- judge
def _spearman_rows(f: np.ndarray, r: np.ndarray) -> np.ndarray:
    """Per-row (bar) Spearman correlation across columns (coins), NaNs dropped per row."""
    out = np.full(f.shape[0], np.nan)
    for t in range(f.shape[0]):
        m = ~(np.isnan(f[t]) | np.isnan(r[t]))
        if m.sum() < 5:
            continue
        a = np.argsort(np.argsort(f[t][m])).astype(float)
        b = np.argsort(np.argsort(r[t][m])).astype(float)
        if a.std() == 0 or b.std() == 0:
            continue
        out[t] = np.corrcoef(a, b)[0, 1]
    return out


def judge(tree: Node, panel: Dict[str, Dict[str, np.ndarray]], horizon: int = 1, train_share: float = 0.7,
          trials: int = 1) -> Dict[str, Any]:
    coins = sorted(panel)
    n = min(len(panel[c]["close"]) for c in coins)
    f = np.column_stack([evaluate(tree, {k: v[-n:] for k, v in panel[c].items()}) for c in coins])
    cl = np.column_stack([panel[c]["close"][-n:] for c in coins])
    fwd = np.full_like(cl, np.nan)
    fwd[:-horizon] = cl[horizon:] / cl[:-horizon] - 1
    f[~np.isfinite(f)] = np.nan
    ic = _spearman_rows(f, fwd)
    cut = int(n * train_share)

    def stats(x):
        x = x[~np.isnan(x)]
        if len(x) < 20:
            return None, None, len(x)
        sd = x.std(ddof=1)
        return float(x.mean()), float(x.mean() / sd * math.sqrt(len(x))) if sd > 0 else None, len(x)
    ic_tr, t_tr, n_tr = stats(ic[:cut])
    ic_te, t_te, n_te = stats(ic[cut:n - horizon])
    z = statistics.NormalDist().inv_cdf(1 - 0.025 / max(1, trials))
    coverage = float(np.mean(~np.isnan(f[cut:]))) if n > cut else 0.0
    ok = (ic_tr is not None and ic_te is not None and t_te is not None and ic_tr * ic_te > 0 and abs(t_te) >= z)
    return {"ic_train": ic_tr, "t_train": t_tr, "ic_test": ic_te, "t_test": t_te, "bars_test": n_te,
            "bar_needed": round(z, 2), "coverage": round(coverage, 3), "passed": bool(ok)}


# --------------------------------------------------------------------------- propose
def random_factor(rng: random.Random, depth: int = 0) -> str:
    """Seeded fallback proposer: small, readable expressions from the grammar."""
    w = rng.choice((3, 5, 10, 14, 20, 30, 50))
    base = rng.choice(("close", "close", "volume", "high", "low", "taker_buy"))
    if depth >= 2 or rng.random() < 0.35:
        return rng.choice((f"ret(close, {w})", f"zscore({base}, {w})", f"rank({base}, {w})",
                           f"div(sub(close, mean(close, {w})), std(close, {w}))",
                           f"div(volume, mean(volume, {w}))", f"mean(taker_buy, {w})",
                           f"div(sub(high, low), close)", f"corr(close, volume, {w})"))
    op = rng.choice(("sub", "mul", "div", "zscore", "rank", "ema", "neg"))
    a = random_factor(rng, depth + 1)
    if op in ("zscore", "rank", "ema"):
        return f"{op}({a}, {w})"
    if op == "neg":
        return f"neg({a})"
    return f"{op}({a}, {random_factor(rng, depth + 1)})"


def llm_prompt(ledger: Dict[str, Any], k: int) -> str:
    tried = sorted(ledger.get("trials", []), key=lambda r: -abs(r.get("t_test") or 0))
    good = [f"{r['expr']}  test IC {r['ic_test']:+.4f} t {r['t_test']:+.2f}" for r in tried[:5] if r.get("ic_test") is not None]
    bad = [r["expr"] for r in tried[-5:]]
    return (
        "You research crypto alpha factors. Propose " + str(k) + " NEW factors that might rank which coins rise "
        "most over the next bar. Use ONLY this function grammar (no operators, no other names):\n"
        "fields: open high low close volume taker_buy (taker-buy share 0-1)\n"
        "unary: log abs sign neg; binary: add sub mul div; windowed (x, n): mean std max min sum ema delta ret "
        "rank zscore; corr(x, y, n). n is an integer 2-100 (1-100 for delta and ret).\n"
        "Example: div(sub(close, mean(close, 20)), std(close, 20))\n"
        "Best so far (avoid copying them):\n" + ("\n".join(good) or "none yet") +
        "\nAlready tried and weak:\n" + ("\n".join(bad) or "none") +
        '\nAnswer JSON: {"factors": [{"hypothesis": "one short sentence", "expr": "..."}]}')


# --------------------------------------------------------------------------- loop
def load_ledger(path: Path = LEDGER) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"trials": [], "runs": []}


def save_ledger(ledger: Dict[str, Any], path: Path = LEDGER) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=1), encoding="utf-8")
    tmp.replace(path)


def build_panel(klines: Callable[[str, str, int], List[Dict[str, float]]], interval: str,
                coins: Sequence[str] = COINS, bars: int = 1000,
                progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Dict[str, np.ndarray]]:
    from cryptoscope.desk.engine import INTERVALS
    panel = {}
    for sym in coins:
        progress(f"candles {sym}")
        try:
            c = [b for b in klines(sym, interval, bars) if b["open_time"] + INTERVALS[interval] <= time.time()]
        except Exception:
            continue
        if len(c) >= 200:
            panel[sym] = frame(c)
    if len(panel) < 5:
        raise ValueError("Need candles for at least 5 coins")
    return panel


def run(klines: Callable[[str, str, int], List[Dict[str, float]]], interval: str = "1d", rounds: int = 2,
        per_round: int = 6, ask: Optional[Callable[[str], Dict[str, Any]]] = None, seed: Optional[int] = None,
        ledger_path: Path = LEDGER, coins: Sequence[str] = COINS,
        progress: Callable[[str], None] = lambda _t: None) -> Dict[str, Any]:
    if interval not in ("1h", "4h", "1d"):
        raise ValueError("Pick 1h, 4h or 1d")
    rounds, per_round = max(1, min(int(rounds), 5)), max(1, min(int(per_round), 12))
    panel = build_panel(klines, interval, coins, progress=progress)
    ledger = load_ledger(ledger_path)
    seen = {r["expr"] for r in ledger["trials"]}
    rng = random.Random(seed if seed is not None else int(time.time()))
    added: List[Dict[str, Any]] = []
    rejected: List[Dict[str, str]] = []
    source_used = "random"
    for rnd in range(rounds):
        proposals: List[Dict[str, str]] = []
        if ask is not None:
            progress(f"round {rnd + 1}: asking the model")
            try:
                ans = ask(llm_prompt(ledger, per_round)) or {}
                proposals = [{"expr": str(p.get("expr", "")), "hypothesis": str(p.get("hypothesis", ""))[:200],
                              "source": "llm"} for p in (ans.get("factors") or [])[:per_round] if isinstance(p, dict)]
                source_used = "llm"
            except Exception as err:
                rejected.append({"expr": "(model)", "error": type(err).__name__})
        while len(proposals) < per_round:
            proposals.append({"expr": random_factor(rng), "hypothesis": "random grammar sample", "source": "random"})
        for p in proposals:
            try:
                tree = parse(p["expr"])
            except FactorError as err:
                rejected.append({"expr": p["expr"][:120], "error": str(err)})
                continue
            expr = canonical(tree)
            if expr in seen:
                continue
            seen.add(expr)
            progress(f"round {rnd + 1}: judging {expr[:60]}")
            res = judge(tree, panel, trials=len(ledger["trials"]) + 1)
            row = {"expr": expr, "hypothesis": p["hypothesis"], "source": p["source"], "interval": interval,
                   "coins": len(panel), "at": round(time.time()), **res}
            ledger["trials"].append(row)
            added.append(row)
    ledger["runs"].append({"at": round(time.time()), "interval": interval, "added": len(added),
                           "passed": sum(1 for r in added if r["passed"]), "source": source_used})
    ledger["runs"] = ledger["runs"][-200:]
    save_ledger(ledger, ledger_path)
    return {"status": "OK", "interval": interval, "coins": sorted(panel), "added": added, "rejected": rejected,
            "source": source_used, "summary": summary(ledger), "method": __doc__}


def summary(ledger: Dict[str, Any], top: int = 15) -> Dict[str, Any]:
    tr = ledger.get("trials", [])
    ranked = sorted((r for r in tr if r.get("t_test") is not None), key=lambda r: -abs(r["t_test"]))
    return {"trials": len(tr), "passed": sum(1 for r in tr if r.get("passed")),
            "from_llm": sum(1 for r in tr if r.get("source") == "llm"), "leaderboard": ranked[:top],
            "last_run": (ledger.get("runs") or [None])[-1]}
