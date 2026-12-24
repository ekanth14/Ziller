"""Start/stop the multi-bot autotrading fleet (cryptoscope.orchestrator) from the dashboard.

- Only PAPER and TESTNET are allowed here. LIVE is never started from the web UI; it stays
  behind the five-gate governor and the orchestrator itself refuses it.
- Exchange keys are read by the orchestrator from .env in its own process; they never pass
  through the browser or this module.
- One fleet at a time. Output goes to work/logs/fleet-<timestamp>.log.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptoscope.desk.feed import SYMBOL_RE
from cryptoscope.trading_universe import filter_symbols

ALLOWED_MODES = {"PAPER", "TESTNET"}
# Keys the OBSERVE-only dashboard launcher blanks; the fleet must load them from .env itself.
_STRIP_KEYS = ("EXCHANGE_API_KEY", "EXCHANGE_API_SECRET", "BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_API_SECRET",
               "BINANCE_LIVE_API_KEY", "BINANCE_LIVE_API_SECRET", "TELEGRAM_BOT_TOKEN", "TELEGRAM_OWNER_CHAT_ID",
               "TELEGRAM_OWNER_USER_ID", "TRADING_MODE", "LIVE_TRADING")
_SECRETISH = re.compile(r"(api[_-]?key|secret|token|signature)\s*[=:]\s*\S+", re.I)


class FleetManager:
    def __init__(self, root: Path, python: str = sys.executable):
        self.root = Path(root)
        self.python = python
        self._proc: Optional[subprocess.Popen] = None
        self._meta: Dict[str, Any] = {}
        self._lock = threading.Lock()
        self._sale = threading.Lock()                   # a second stop waits for the first one's sale

    def _child_env(self, mode: str) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in _STRIP_KEYS}
        env.update(TRADING_MODE=mode, LIVE_TRADING="false", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        # CPU-only Gemma 12B generates ~1 token/s here, so one debate takes ~60-100 s; 35/90 s made them all fail closed.
        env.setdefault("DEBATE_TIMEOUT_SEC", "180")
        return env

    def start(self, mode: str, symbols: List[str], actor: str) -> Dict[str, Any]:
        mode = str(mode or "").upper()
        if mode not in ALLOWED_MODES:
            raise ValueError("Fleet can only be started in PAPER or TESTNET from the dashboard")
        symbols, dropped = filter_symbols(symbols)
        from cryptoscope.desk.fleet_coins import max_fleet_symbols
        symbols = symbols[:max_fleet_symbols()]
        if not symbols:
            raise ValueError(f"No tradable symbols: {', '.join(dropped)} excluded from autotrading" if dropped
                             else "Provide valid USDT symbols")
        bad = [s for s in symbols if not SYMBOL_RE.match(s)]
        if bad:
            raise ValueError(f"Provide valid USDT symbols, not {', '.join(bad)}")
        with self._lock:
            if self._proc and self._proc.poll() is None:
                raise RuntimeError("Fleet is already running; stop it first")
            if mode == "PAPER":   # fleet is stopped here: safe to rebuild split positions from the journal
                try:
                    from cryptoscope.execution.paper_repair import repair_paper_positions
                    runtime = self.root / "work" / "runtime"
                    self.repaired = repair_paper_positions(runtime / "orchestrator_execution.db",
                                                           runtime / "trading_journal.db")
                except Exception as exc:   # never block a start on bookkeeping
                    self.repaired = [{"error": type(exc).__name__}]
            logs = self.root / "work" / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            log_path = logs / f"fleet-{time.strftime('%Y%m%d-%H%M%S')}.log"
            handle = open(log_path, "w", encoding="utf-8")  # noqa: SIM115 - owned by the child for its lifetime
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            # The fleet stamps its control / health files with this id. Its own os.getpid() is not proc.pid on
            # Windows: the venv's python.exe is a launcher that starts the real interpreter as a child process.
            run_id = uuid.uuid4().hex
            env = self._child_env(mode)
            env["ZILLERS_FLEET_RUN_ID"] = run_id
            self._proc = subprocess.Popen(
                [self.python, "-B", "-m", "cryptoscope.orchestrator", "--mode", mode, "--symbols", *symbols],
                cwd=str(self.root), env=env, stdout=handle, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=flags,
            )
            self._meta = {"mode": mode, "symbols": symbols, "started_at": time.time(), "started_by": actor,
                          "log": str(log_path.relative_to(self.root)), "pid": self._proc.pid, "run_id": run_id}
        return self.status()

    def notify(self, text: str) -> Dict[str, Any]:
        """Send one Telegram message via a child process (the dashboard never holds the token)."""
        try:
            out = subprocess.run([self.python, "-B", "-m", "cryptoscope.telegram.notify", "--text", text], cwd=str(self.root),
                                 env={k: v for k, v in os.environ.items() if not k.startswith("TELEGRAM_")},
                                 capture_output=True, text=True, timeout=20)
            import json as _json
            return _json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {"ok": False, "error": "no output"}
        except Exception as exc:
            return {"ok": False, "error": type(exc).__name__}

    def stop(self, timeout: float = 15.0, reason: str = "stopped from the dashboard", sell: bool = False) -> Dict[str, Any]:
        """End the fleet program. With `sell`, the owner stopped it: it sells everything it holds first, which can take a
        minute. Without, trades stay in the books (a rotation to other coins, a plain halt)."""
        with self._lock:
            proc = self._proc
        if not proc or proc.poll() is not None:
            return self.status()
        if not sell:
            return self._end(proc, timeout, reason)
        with self._sale:
            if proc.poll() is None:
                from cryptoscope.desk.sell_out import sell_out
                from cryptoscope.orchestrator.commands import CommandQueue
                with self._lock:
                    self._meta["selling"] = True
                try:
                    sold = sell_out(CommandQueue(self.root / "work" / "runtime" / "fleet_commands.db"),
                                    lambda: proc.poll() is None, reason)
                except Exception as exc:                # the fleet is stopped all the same
                    sold = {"ok": False, "message": f"Nothing was sold ({type(exc).__name__})"}
                with self._lock:
                    if self._proc is proc:
                        self._meta["sold"] = sold
                if proc.poll() is None:
                    self._end(proc, timeout, f"{reason} · {sold['message']}")
                with self._lock:
                    self._meta.pop("selling", None)
        return self.status()

    def _end(self, proc: subprocess.Popen, timeout: float, reason: str) -> Dict[str, Any]:
        try:
            if os.name == "nt":
                # CTRL_BREAK reaches the new process group and lets asyncio unwind; hard kill only as fallback.
                import signal
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.terminate()
            proc.wait(timeout=timeout)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)
        with self._lock:
            self._meta["stopped_at"] = time.time()
            meta = dict(self._meta)
        threading.Thread(target=self.notify, daemon=True, args=(
            f"⏹️ <b>Autotrader fleet stopped</b>\nMode: {meta.get('mode')} · reason: {reason}",)).start()
        return self.status()

    def tail(self, lines: int = 40) -> List[str]:
        log = self._meta.get("log")
        if not log:
            return []
        path = self.root / log
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 16000))
                text = f.read().decode("utf-8", errors="replace")
        except OSError:
            return []
        return [_SECRETISH.sub(r"\1=<redacted>", ln) for ln in text.splitlines()[-lines:]]

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._proc and self._proc.poll() is None)

    def _control(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads((self.root / "work" / "runtime" / "fleet_control.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def health(self, max_age: float = 30.0) -> Optional[Dict[str, Any]]:
        """Per-bot health the running fleet writes every 5 s (work/runtime/fleet_health.json), or None when the
        fleet is off, the file belongs to another process, or it is stale."""
        with self._lock:
            proc = self._proc
        if not proc or proc.poll() is not None:
            return None
        try:
            h = json.loads((self.root / "work" / "runtime" / "fleet_health.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not self._is_ours(h) or time.time() - float(h.get("updated_at") or 0) > max_age:
            return None
        return h

    def _is_ours(self, state: Dict[str, Any]) -> bool:
        """Whether a control / health file was written by the fleet process this manager started."""
        with self._lock:
            proc, run_id = self._proc, self._meta.get("run_id")
        return bool(proc and (state.get("pid") == proc.pid or (run_id and state.get("run_id") == run_id)))

    def status(self) -> Dict[str, Any]:
        with self._lock:
            proc, meta = self._proc, dict(self._meta)
        running = bool(proc and proc.poll() is None)
        out = {"running": running, "allowed_modes": sorted(ALLOWED_MODES), **meta}
        if not running:
            out.pop("selling", None)
        if proc and not running:
            out["exit_code"] = proc.returncode
        if running:
            out["uptime_s"] = round(time.time() - meta["started_at"])
            ctl = self._control()
            if ctl and self._is_ours(ctl):                  # live state written by the fleet's CommandBot
                out["symbols"] = ctl.get("symbols", out.get("symbols"))
                out["exit_only"] = ctl.get("exit_only") or []     # held coins kept only to manage their exit
                out["paused"], out["pause_reason"] = bool(ctl.get("paused")), ctl.get("pause_reason", "")
        out["log_tail"] = self.tail()
        return out
