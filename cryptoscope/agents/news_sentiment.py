"""finBERT news sentiment (idea from ProsusAI/finBERT; model ProsusAI/finbert, Apache-2.0, run unchanged).

The news analyst (agents/analyst_team.py) already reads crypto-news RSS headlines and scores them with a finance
word list. This adds a learned score: every new headline is classified positive / negative / neutral by finBERT,
once, in the `chronos` engine environment (it already holds torch + transformers; the app's .venv stays light).

  work/runtime/news_sentiment.json   {"model", "updated_at", "headlines": {title: {"time", "source", "label",
                                      "score" (= P(positive) - P(negative)), "positive", "negative", "neutral",
                                      "scored_at"}}}   (epoch seconds; headlines older than 7 days are dropped)

A background thread in the dashboard scores new headlines every 15 minutes; the debate never waits for the
model: NewsAnalyst only reads this file. The score is CONTEXT, logged with every debate in the journal so its
value can be measured later; it adds no veto and never approves a trade. ZILLERS_FINBERT=0 turns the scoring off.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "work" / "runtime" / "news_sentiment.json"
MODEL = "ProsusAI/finbert"
KEEP_S = 7 * 86400
# Heads-up for coins the fleet holds: fresh, several and clearly negative headlines. Context only, no action.
ALERT_WINDOW_H = 6.0
ALERT_MIN_N = 3
ALERT_TONE = -0.5
ALERT_EVERY_S = 12 * 3600


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    path = STORE if path is None else path
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("headlines"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"model": MODEL, "updated_at": None, "headlines": {}}


_read_cache: Dict[str, Any] = {"key": None, "data": None}


def read_cached(path: Optional[Path] = None) -> Dict[str, Any]:
    """load(), re-read only when the file changes (NewsAnalyst calls this on every debate)."""
    path = STORE if path is None else path
    try:
        st = Path(path).stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return {"model": MODEL, "updated_at": None, "headlines": {}}
    if _read_cache["key"] != key:
        _read_cache.update(key=key, data=load(path))
    return _read_cache["data"]


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Mean finBERT score and label counts over scored headlines."""
    scored = [r for r in rows if r.get("score") is not None]
    n = len(scored)
    count = {k: sum(1 for r in scored if r.get("label") == k) for k in ("positive", "negative", "neutral")}
    mean = sum(float(r["score"]) for r in scored) / n if n else None
    tone = None if mean is None else "positive" if mean > 0.15 else "negative" if mean < -0.15 else "mixed / neutral"
    return {"headlines": n, "mean_score": mean, "tone": tone, **count}


def coin_view(symbol: str, data: Optional[Dict[str, Any]] = None, now: Optional[float] = None,
              window_h: float = 24.0) -> Dict[str, Any]:
    """finBERT view of the headlines that mention `symbol` in the last `window_h` hours."""
    from cryptoscope.agents.analyst_team import mentions
    now = time.time() if now is None else now
    data = read_cached() if data is None else data
    rows = [{"title": t, **h} for t, h in data["headlines"].items()
            if (h.get("time") is None or now - float(h["time"]) <= window_h * 3600) and mentions(symbol, t)]
    rows.sort(key=lambda r: -(r.get("time") or 0))
    return {"model": data.get("model", MODEL), "updated_at": data.get("updated_at"), **summarise(rows),
            "examples": [{"title": r["title"][:140], "label": r.get("label"), "score": r.get("score"),
                          "time": r.get("time"), "source": r.get("source")} for r in rows[:5]]}


def tone_bucket(symbol: str, t: float, data: Optional[Dict[str, Any]] = None, window_h: float = 24.0) -> str:
    """The coin's finBERT tone over the `window_h` hours before `t`, from headlines published by then only (a
    learning feature: the same answer for a past decision and a live one). "n/a" when the scorer did not cover the
    window: before its first run, after the window was pruned, or when the store is more than an hour stale."""
    from cryptoscope.agents.analyst_team import mentions
    data = read_cached() if data is None else data
    first, upd = data.get("first_run_at"), data.get("updated_at")
    if first is None or upd is None or t < float(first) or float(upd) < t - 3600 \
            or t - window_h * 3600 < float(upd) - KEEP_S:
        return "n/a"
    rows = [h for title, h in data["headlines"].items()
            if h.get("time") is not None and t - window_h * 3600 <= float(h["time"]) <= t and mentions(symbol, title)
            and h.get("score") is not None]
    if not rows:
        return "no news"
    m = sum(float(h["score"]) for h in rows) / len(rows)
    return "negative" if m <= -0.15 else "positive" if m >= 0.15 else "neutral"


def news_alerts(held: List[str], data: Dict[str, Any], now: float) -> List[Dict[str, Any]]:
    """Held coins whose last ALERT_WINDOW_H hours have >= ALERT_MIN_N headlines with a mean finBERT score
    <= ALERT_TONE, and no alert for that coin in the last ALERT_EVERY_S seconds."""
    sent = data.get("alerts") or {}
    out = []
    for sym in sorted(set(held)):
        if now - float(sent.get(sym, 0)) < ALERT_EVERY_S:
            continue
        v = coin_view(sym, data=data, now=now, window_h=ALERT_WINDOW_H)
        scored = (v.get("positive") or 0) + (v.get("negative") or 0) + (v.get("neutral") or 0)
        if scored >= ALERT_MIN_N and v.get("mean_score") is not None and v["mean_score"] <= ALERT_TONE:
            top = (v.get("examples") or [{}])[0].get("title", "")
            out.append({"symbol": sym, "mean_score": v["mean_score"], "headlines": scored,
                        "text": f"NEWS · {sym}: finBERT tone {v['mean_score']:+.2f} over {scored} headlines in the last "
                                f"{ALERT_WINDOW_H:g} h ({v.get('negative', 0)} negative). Heads-up only: nothing was "
                                f"changed or traded.\nLatest: {top}"})
    return out


def market_view(data: Optional[Dict[str, Any]] = None, now: Optional[float] = None, window_h: float = 24.0,
                limit: int = 60) -> Dict[str, Any]:
    now = time.time() if now is None else now
    data = read_cached() if data is None else data
    rows = [{"title": t, **h} for t, h in data["headlines"].items()
            if h.get("time") is None or now - float(h["time"]) <= window_h * 3600]
    rows.sort(key=lambda r: -(r.get("time") or 0))
    return {"model": data.get("model", MODEL), "updated_at": data.get("updated_at"), "window_h": window_h,
            **summarise(rows), "rows": rows[:limit]}


class FinbertNews:
    """Scores headlines that have no finBERT score yet and keeps the store on disk."""

    def __init__(self, headlines: Optional[Callable[[], List[Dict[str, Any]]]] = None, path: Optional[Path] = None,
                 run: Optional[Callable[..., Dict[str, Any]]] = None, model: str = MODEL,
                 held: Optional[Callable[[], List[str]]] = None, notify: Optional[Callable[[str], Any]] = None):
        if headlines is None:
            from cryptoscope.agents.analyst_team import NewsAnalyst
            headlines = NewsAnalyst().headlines
        if run is None:
            from cryptoscope.engines import runner
            run = runner.run
        self.headlines, self.path, self.run, self.model = headlines, Path(STORE if path is None else path), run, model
        self.held, self.notify = held, notify
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {"running": False, "last_run": None, "last_error": None, "last_scored": 0}

    def available(self) -> bool:
        from cryptoscope.engines import runner
        return runner.installed("chronos")

    def refresh(self, now: Optional[float] = None) -> Dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"status": "BUSY"}
        try:
            self.state["running"] = True
            now = time.time() if now is None else now
            data = load(self.path)
            store = data["headlines"]
            fresh = {}
            for h in self.headlines():
                if h.get("title") and h["title"] not in store and h["title"] not in fresh:
                    fresh[h["title"]] = h
            scored = 0
            if fresh:
                titles = list(fresh)
                out = self.run("chronos", "finbert_sentiment.py", {"texts": titles, "model": self.model, "batch": 16},
                               timeout=900)
                for title, s in zip(titles, out.get("scores") or []):
                    store[title] = {"time": fresh[title].get("time"), "source": fresh[title].get("source"),
                                    **{k: s.get(k) for k in ("label", "score", "positive", "negative", "neutral")},
                                    "scored_at": now}
                    scored += 1
            cut = now - KEEP_S
            data["headlines"] = {t: h for t, h in store.items() if (h.get("time") or h.get("scored_at") or now) >= cut}
            data.update(model=self.model, updated_at=now)
            if data.get("first_run_at") is None:      # coverage start for tone_bucket (older stores: first score)
                data["first_run_at"] = min([float(h["scored_at"]) for h in data["headlines"].values()
                                            if h.get("scored_at")] or [now])
            alerts = []
            if self.held and self.notify:
                try:
                    alerts = news_alerts(list(self.held() or []), data, now)
                except Exception:                      # held coins unknown: no alert this round
                    alerts = []
                for a in alerts:
                    try:
                        self.notify(a["text"])
                    except Exception:
                        pass
                    data.setdefault("alerts", {})[a["symbol"]] = now
                data["alerts"] = {k: t for k, t in (data.get("alerts") or {}).items() if now - float(t) < KEEP_S}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.path)
            self.state.update(last_run=now, last_error=None, last_scored=scored)
            return {"status": "OK", "scored": scored, "stored": len(data["headlines"]), "alerts": [a["symbol"] for a in alerts]}
        except Exception as exc:                       # scoring is optional context: report, never raise into callers
            self.state.update(last_run=time.time(), last_error=f"{type(exc).__name__}: {str(exc)[:200]}")
            return {"status": "ERROR", "error": self.state["last_error"]}
        finally:
            self.state["running"] = False
            self._lock.release()

    def start(self, every_s: float = 900.0, first_after_s: float = 90.0) -> bool:
        """Background scoring loop (daemon). Off with ZILLERS_FINBERT=0 or when the chronos engine is missing."""
        if os.environ.get("ZILLERS_FINBERT", "1") == "0" or not self.available():
            return False

        def loop():
            time.sleep(first_after_s)
            while True:
                self.refresh()
                time.sleep(every_s)
        threading.Thread(target=loop, name="finbert-news", daemon=True).start()
        return True
