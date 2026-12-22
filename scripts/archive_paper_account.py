"""Archive the paper account: back up every runtime database and write a trade report with the win rate.

    python scripts/archive_paper_account.py [--name LABEL] [--clear-open]

Writes work/archive/<date>-<label>/ with
  REPORT.md       closed trades: win rate, P&L, profit factor, expectancy, by account, strategy, coin and exit reason;
                  open positions marked to the last 1m close
  trades.csv      every closed trade, with the strategy it is attributed to
  open_positions.csv
  db/             consistent copies (SQLite backup API) of work/runtime/*.db plus the JSON state files
--clear-open removes the open PAPER positions from the execution book AFTER the backup (they are recorded in the
report at their mark, not as closed trades, so the learning agent's statistics are not distorted). Paper only:
it refuses to touch a position whose mode is not PAPER.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RT = ROOT / "work" / "runtime"
EXIT_FEE = 0.00075


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def backup(dest: Path) -> list:
    (dest / "db").mkdir(parents=True, exist_ok=True)
    done = []
    for db in sorted(RT.glob("*.db")):
        with closing(_ro(db)) as src, closing(sqlite3.connect(dest / "db" / db.name)) as dst:
            src.backup(dst)
        done.append(db.name)
    for js in sorted(RT.glob("*.json")):
        shutil.copy2(js, dest / "db" / js.name)
        done.append(js.name)
    return done


def stats(rows: list) -> dict:
    pnl = [r["pnl_usd"] for r in rows]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p <= 0]
    n = len(pnl)
    return {"trades": n, "wins": len(wins), "losses": len(losses),
            "win_rate": len(wins) / n if n else None, "net_usd": sum(pnl),
            "avg_win": sum(wins) / len(wins) if wins else None, "avg_loss": sum(losses) / len(losses) if losses else None,
            "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
            "expectancy_usd": sum(pnl) / n if n else None,
            "best": max(pnl) if pnl else None, "worst": min(pnl) if pnl else None,
            "avg_hold_min": (sum(r["duration_seconds"] or 0 for r in rows) / n / 60) if n else None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="paper-account")
    ap.add_argument("--clear-open", action="store_true")
    a = ap.parse_args(argv)
    from cryptoscope.execution import paper_capital as pc
    from cryptoscope.learning.adapt import closed_by_strategy  # noqa: F401  (attribution rule documented there)
    dest = ROOT / "work" / "archive" / f"{time.strftime('%Y-%m-%d-%H%M')}-{a.name}"
    copied = backup(dest)

    cap = pc.load() or {}
    acct_start = pc.account_start() or 0.0
    try:
        from cryptoscope.fx.rate_service import FxRateService
        usd_inr = float(FxRateService().get_rate("INR").get("rate") or cap.get("usd_inr") or 0) or None
    except Exception:
        usd_inr = cap.get("usd_inr")
    inr = (lambda usd: f"Rs {usd * usd_inr:,.0f}") if usd_inr else (lambda usd: "")

    with closing(_ro(RT / "trading_journal.db")) as j:
        j.row_factory = sqlite3.Row
        closes = [dict(r) for r in j.execute("SELECT * FROM positions_closed ORDER BY timestamp")]
        approved = j.execute("SELECT r.timestamp, r.symbol, i.strategy_id FROM risk_decisions r JOIN trade_intents i "
                             "USING(intent_id) WHERE r.decision='APPROVED' ORDER BY r.timestamp").fetchall()
        fees = j.execute("SELECT COALESCE(SUM(fee_usd),0), COUNT(*) FROM fills").fetchone()
        decisions = j.execute("SELECT decision, COUNT(*) FROM risk_decisions GROUP BY decision").fetchall()
    for r in closes:
        r["strategy"] = next((s for t, sy, s in reversed(approved) if sy == r["symbol"] and t <= r["timestamp"]), None) or "unknown"
        r["account"] = "current" if r["timestamp"] >= acct_start else "previous"
        r["closed_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["timestamp"]))

    with closing(sqlite3.connect(RT / "orchestrator_execution.db", timeout=30)) as ex:
        ex.row_factory = sqlite3.Row
        open_pos = [dict(r) for r in ex.execute("SELECT * FROM positions")]
    from cryptoscope.desk.feed import fetch_klines
    for p in open_pos:
        try:
            p["mark"] = float(fetch_klines(p["symbol"], "1m", 2)[-1]["close"])
        except Exception:
            p["mark"] = None
        q, e = float(p["quantity"]), float(p["entry_price"])
        p["unrealised_usd"] = round(q * (p["mark"] - e) - q * p["mark"] * EXIT_FEE, 4) if p["mark"] else None
        p["value_usd"] = round(q * p["mark"], 2) if p["mark"] else None

    with open(dest / "trades.csv", "w", newline="", encoding="utf-8") as f:
        cols = ["closed_at", "account", "symbol", "strategy", "side", "entry_price", "exit_price", "quantity", "pnl_usd",
                "pnl_pct", "duration_seconds", "exit_reason"]
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(closes)
    with open(dest / "open_positions.csv", "w", newline="", encoding="utf-8") as f:
        cols = ["symbol", "mode", "quantity", "entry_price", "stop_price", "target_price", "mark", "value_usd", "unrealised_usd"]
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(open_pos)

    def fmt(v, kind="usd"):
        if v is None:
            return "—"
        if kind == "pct":
            return f"{v:.1%}"
        return (f"-${-v:,.2f}" if v < 0 else f"${v:,.2f}") if kind == "usd" else f"{v:,.2f}"

    def table(title, groups):
        out = [f"### {title}", "", "| | Trades | Win rate | Net P&L | Avg win | Avg loss | Profit factor |",
               "|---|---|---|---|---|---|---|"]
        for k, rows in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            s = stats(rows)
            out.append(f"| {k} | {s['trades']} | {fmt(s['win_rate'], 'pct')} | {fmt(s['net_usd'])} | {fmt(s['avg_win'])} | "
                       f"{fmt(s['avg_loss'])} | {fmt(s['profit_factor'], 'num')} |")
        return out + [""]

    def group(key):
        g = {}
        for r in closes:
            g.setdefault(r[key] or "—", []).append(r)
        return g

    s_all = stats(closes)
    unreal = sum(p["unrealised_usd"] or 0 for p in open_pos)
    lines = [f"# ZILLERS paper trading report · archived {time.strftime('%Y-%m-%d %H:%M')} IST", "",
             f"Account archived: {fmt(cap.get('usdt'))} paper account ({inr(cap.get('usdt') or 0)}), started "
             f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(acct_start)) if acct_start else 'at the beginning'}. "
             f"INR at Rs {usd_inr:.2f}/USD." if usd_inr else "", "",
             "## All closed trades", "",
             "| Trades | Wins | Losses | Win rate | Net P&L | Expectancy / trade | Profit factor | Best | Worst | Avg hold |",
             "|---|---|---|---|---|---|---|---|---|---|",
             f"| {s_all['trades']} | {s_all['wins']} | {s_all['losses']} | **{fmt(s_all['win_rate'], 'pct')}** | "
             f"**{fmt(s_all['net_usd'])}** ({inr(s_all['net_usd'])}) | {fmt(s_all['expectancy_usd'])} | "
             f"{fmt(s_all['profit_factor'], 'num')} | {fmt(s_all['best'])} | {fmt(s_all['worst'])} | "
             f"{fmt(s_all['avg_hold_min'], 'num')} min |", "",
             f"Fills: {fees[1]} · fees paid {fmt(fees[0])} · risk decisions: "
             + ", ".join(f"{d} {n:,}" for d, n in decisions), ""]
    lines += table("By account", group("account"))
    lines += table("By strategy (strategy of the last approved entry on the coin)", group("strategy"))
    lines += table("By exit reason", group("exit_reason"))
    lines += table("By coin", group("symbol"))
    lines += ["## Open positions at archive time (marked to the last 1-minute close, after an estimated exit fee)", "",
              "| Coin | Qty | Entry | Mark | Value | Unrealised |", "|---|---|---|---|---|---|"]
    lines += [f"| {p['symbol']} | {float(p['quantity']):,.6g} | {float(p['entry_price']):,.6g} | "
              f"{p['mark'] if p['mark'] is not None else '—'} | {fmt(p['value_usd'])} | {fmt(p['unrealised_usd'])} |"
              for p in open_pos]
    lines += ["", f"Open positions: {len(open_pos)} · unrealised {fmt(unreal)} ({inr(unreal)})",
              f"**Closed + open: {fmt(s_all['net_usd'] + unreal)} ({inr(s_all['net_usd'] + unreal)})**", "",
              "Files: `trades.csv` (every closed trade), `open_positions.csv`, `db/` (backups of " + ", ".join(copied[:6])
              + (" …" if len(copied) > 6 else "") + ")."]

    if a.clear_open:
        bad = [p["symbol"] for p in open_pos if str(p.get("mode") or "PAPER").upper() != "PAPER"]
        if bad:
            print(json.dumps({"error": f"refusing to clear non-paper positions: {bad}"}))
            return 2
        with closing(sqlite3.connect(RT / "orchestrator_execution.db", timeout=30)) as ex:
            syms = [p["symbol"] for p in open_pos]
            ex.executemany("DELETE FROM positions WHERE symbol=? AND (mode IS NULL OR upper(mode)='PAPER')", [(s,) for s in syms])
            tables = {t for (t,) in ex.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "position_details" in tables:
                ex.executemany("DELETE FROM position_details WHERE symbol=?", [(s,) for s in syms])
            ex.commit()
        lines += ["", f"The {len(open_pos)} open paper positions were removed from the execution book after this backup "
                  "(not recorded as closed trades)."]
    (dest / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"archive": str(dest.relative_to(ROOT)), "closed": s_all["trades"], "win_rate": s_all["win_rate"],
                      "net_usd": round(s_all["net_usd"], 2), "open": len(open_pos), "unrealised_usd": round(unreal, 2),
                      "cleared_open": bool(a.clear_open)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
