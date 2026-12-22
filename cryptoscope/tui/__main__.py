"""ZILLERS terminal UI: Bloomberg-style panes in a terminal, built on Textual (Textualize/textual).

    python -m cryptoscope.tui                       # reads http://127.0.0.1:8920
    python -m cryptoscope.tui --url http://127.0.0.1:8921

READ-ONLY by design: it calls the dashboard's public GET endpoints and has no button that starts, stops or trades.
Keys: r refresh now · p day plan · a arbitrage history · q quit.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.request import Request, urlopen

try:
    import textual  # noqa: F401
except ImportError:                                      # optional research dependency (requirements-research.txt)
    raise SystemExit("The terminal UI needs Textual: pip install textual==8.2.8")
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Footer, Header, Static

DEFAULT_URL = os.environ.get("ZILLERS_URL", "http://127.0.0.1:8920")


def http_get(base: str) -> Callable[[str], Dict[str, Any]]:
    def get(path: str) -> Dict[str, Any]:
        req = Request(base.rstrip("/") + path, headers={"User-Agent": "ZILLERS-TUI/1.0"})
        with urlopen(req, timeout=8) as r:            # noqa: S310 - the operator's own dashboard
            return json.loads(r.read().decode("utf-8"))
    return get


def money(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:+,.2f}"


def pct(v: Optional[float], d: int = 2) -> str:
    return "—" if v is None else f"{v * 100:+.{d}f}%"


class ZillersTUI(App):
    CSS = """
    Screen { background: #080a0f; }
    #status { height: 3; padding: 0 1; color: #c9d1d9; background: #0d1117; }
    .pane { border: round #263040; padding: 0 1; }
    .title { color: #7c8cff; text-style: bold; }
    DataTable { height: 1fr; }
    #left { width: 3fr; }
    #right { width: 2fr; }
    """
    BINDINGS = [("r", "refresh", "Refresh"), ("p", "plan", "Day plan"), ("a", "arb", "Arbitrage"), ("q", "quit", "Quit")]
    TITLE = "ZILLERS"
    SUB_TITLE = "read-only terminal"

    def __init__(self, get: Callable[[str], Dict[str, Any]], every: float = 10.0) -> None:
        super().__init__()
        self.get = get
        self.every = every
        self.last_error: Optional[str] = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("connecting…", id="status")
        with Horizontal():
            with Vertical(id="left", classes="pane"):
                yield Static("COINS", classes="title")
                yield DataTable(id="coins", zebra_stripes=True)
                yield Static("RECENT TRADES", classes="title")
                yield DataTable(id="trades", zebra_stripes=True)
            with Vertical(id="right", classes="pane"):
                yield Static("PROTECTIONS", classes="title")
                yield DataTable(id="locks")
                yield Static("DAY PLAN / ARBITRAGE", classes="title", id="side-title")
                yield DataTable(id="side", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#coins", DataTable).add_columns("Coin", "Price", "24h", "Realized", "Trades", "Status")
        self.query_one("#trades", DataTable).add_columns("Time", "Coin", "Kind", "P&L", "Reason")
        self.query_one("#locks", DataTable).add_columns("Pair", "Guard", "Left", "Reason")
        self.side = "plan"
        self.action_refresh()
        self.set_interval(self.every, self.action_refresh)

    def _fetch(self, path: str) -> Optional[Dict[str, Any]]:
        try:
            return self.get(path)
        except Exception as err:                         # the dashboard may be restarting
            self.last_error = f"{path}: {type(err).__name__}"
            return None

    def action_refresh(self) -> None:
        self.last_error = None
        live = self._fetch("/api/live")
        if live:
            t = live.get("totals") or {}
            run = "RUNNING" if live.get("running") else "STOPPED"
            paused = " · PAUSED: " + (live.get("pause_reason") or "") if live.get("paused") else ""
            self.query_one("#status", Static).update(
                f"fleet {run} · {live.get('mode', '?')}{paused} · coins {t.get('coins', 0)} · in position "
                f"{t.get('in_position', 0)} · realized {money(t.get('realized'))} · fees {money(t.get('fees'))} · "
                f"net {money(t.get('net'))}")
            ct = self.query_one("#coins", DataTable)
            ct.clear()
            for c in sorted(live.get("coins") or [], key=lambda c: -(abs(c.get("realized") or 0))):
                ct.add_row(c.get("symbol", ""), f"{c.get('price') or 0:,.6g}", pct(c.get("change_24h")),
                           money(c.get("realized")), str(c.get("closed_trades", 0)), str(c.get("status", ""))[:28])
            tt = self.query_one("#trades", DataTable)
            tt.clear()
            for tr in (live.get("trades") or [])[:15]:
                tt.add_row(time.strftime("%m-%d %H:%M", time.localtime(tr.get("ts", 0))), tr.get("symbol", ""),
                           tr.get("kind", ""), money(tr.get("pnl")), str(tr.get("reason", ""))[:18])
        pr = self._fetch("/api/protections")
        lt = self.query_one("#locks", DataTable)
        lt.clear()
        for lk in (pr or {}).get("locks", []):
            lt.add_row(lk.get("pair", ""), lk.get("guard", ""), f"{int(lk.get('remaining_s', 0)) // 60} min",
                       str(lk.get("reason", ""))[:40])
        self._side()
        if self.last_error:
            self.query_one("#status", Static).update(f"dashboard unreachable ({self.last_error})")

    def _side(self) -> None:
        st = self.query_one("#side", DataTable)
        st.clear(columns=True)
        if self.side == "plan":
            self.query_one("#side-title", Static).update("DAY PLAN  (a: arbitrage)")
            st.add_columns("Coin", "Verdict", "ATR", "Why / conditions")
            plan = self._fetch("/api/desk/day-plan")
            for p in (plan or {}).get("coins", []):
                st.add_row(p.get("symbol", ""), p.get("verdict", p.get("status", "")), pct(p.get("atr_pct"), 1),
                           "; ".join((p.get("conditions") or []) + (p.get("why") or []))[:70])
        else:
            self.query_one("#side-title", Static).update("ARBITRAGE HISTORY  (p: day plan)")
            st.add_columns("Measure", "Value")
            h = (self._fetch("/api/arb/history") or {})
            for k in ("scans", "cross_positive_share", "cross_best_bps", "cross_median_best_bps",
                      "tri_positive_share", "tri_best_bps", "tri_median_best_bps"):
                st.add_row(k.replace("_", " "), str(h.get(k, "—")))

    def action_plan(self) -> None:
        self.side = "plan"
        self._side()

    def action_arb(self) -> None:
        self.side = "arb"
        self._side()


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="ZILLERS read-only terminal UI")
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--every", type=float, default=10.0, help="seconds between refreshes")
    a = ap.parse_args(argv)
    ZillersTUI(http_get(a.url), a.every).run()


if __name__ == "__main__":
    main()
