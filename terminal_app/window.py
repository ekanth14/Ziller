"""ZILLERS Terminal: the window. It draws the panels and passes messages to the engine, which runs in the Windows sandbox.

There is no web server and no open port. The page is handed to the window as one piece of text, and its own policy forbids
it every request; the only way out is `ask`, which accepts four kinds of message.
"""
from __future__ import annotations

import ctypes
import itertools
import json
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

TITLE = "ZILLERS Terminal"
ALLOWED = {"run", "order", "cancel", "reset"}
RESTARTS = 3                  # within RESTART_S; after that something is really wrong and the person is told
RESTART_S = 600.0


class Engine:
    """Questions to the sandboxed engine and its answers, matched by number."""

    def __init__(self, launch: Callable[[], Any], event: Callable[[Dict[str, Any]], None], limit: float = 40.0):
        self._launch, self._event, self._limit = launch, event, limit
        self._ids, self._lock, self._write = itertools.count(1), threading.Lock(), threading.Lock()
        self._open: Dict[int, "queue.Queue[Dict[str, Any]]"] = {}
        self._process: Any = None
        self._restarts: List[float] = []
        self._closing = False

    def start(self) -> None:
        self._process = process = self._launch()
        threading.Thread(target=self._read, args=(process,), daemon=True, name="engine-answers").start()

    def ask(self, msg: Any) -> Dict[str, Any]:
        if not isinstance(msg, dict) or msg.get("do") not in ALLOWED or len(json.dumps(msg)) > 1000:
            return {"error": "the terminal does not know this action"}
        box: "queue.Queue[Dict[str, Any]]" = queue.Queue(1)
        with self._lock:
            n = next(self._ids)
            self._open[n] = box
        try:
            with self._write:
                self._process.tx.write(json.dumps({**msg, "id": n}) + "\n")
                self._process.tx.flush()
            return box.get(timeout=self._limit)
        except (OSError, ValueError, AttributeError):
            return {"error": "the engine is not running"}
        except queue.Empty:
            return {"error": self._lost(msg)}
        finally:
            with self._lock:
                self._open.pop(n, None)

    @staticmethod
    def _lost(msg: Dict[str, Any]) -> str:
        """An order whose answer never came may have been filled, so it is never sent again by itself."""
        return "no answer in time" + ("" if msg["do"] == "run" else ". Look at BLTR before you order again")

    def _read(self, process: Any) -> None:
        try:
            for line in process.rx:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "event" in msg:
                    self._event(msg)
                    continue
                with self._lock:
                    box = self._open.get(msg.pop("id", None))
                if box is not None and box.empty():
                    box.put(msg)
        except (OSError, ValueError):
            pass
        self._ended(process)

    def _ended(self, process: Any) -> None:
        with self._lock:
            waiting = list(self._open.values())
        for box in waiting:
            if box.empty():
                box.put({"error": "the engine stopped. Look at BLTR before you order again"})
        if self._closing:
            return
        process.stop()
        now = time.monotonic()
        self._restarts = [t for t in self._restarts if now - t < RESTART_S]
        if len(self._restarts) < RESTARTS:
            self._restarts.append(now)
            try:
                self.start()
                return
            except Exception:                              # noqa: BLE001 - reported below
                pass
        self._process = None
        self._event({"event": "stopped"})

    def close(self) -> None:
        self._closing = True
        if self._process is not None:
            self._process.stop()


class Bridge:
    """What the page may call."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def ask(self, msg: Any) -> Dict[str, Any]:
        return self._engine.ask(msg)


# ------------------------------------------------------------------ the page
def _ui() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "ui"


def page() -> str:
    """The screen as one text: no file, address or font is loaded from anywhere."""
    ui = _ui()
    html, css, js = ((ui / f"terminal.{x}").read_text(encoding="utf-8") for x in ("html", "css", "js"))
    return html.replace("/*CSS*/", css).replace("/*JS*/", js)


def trouble(text: str) -> str:
    safe = text.replace("&", "&amp;").replace("<", "&lt;")
    return ("<!doctype html><meta charset=utf-8><body style='background:#071a20;color:#f2a33a;font:18px Bahnschrift,sans-serif;"
            f"padding:12vh 12vw'><p>ZILLERS Terminal did not start.</p><p style='color:#d8d2c4'>{safe}.</p>"
            "<p style='color:#8d8677'>It never runs without its sandbox. Nothing was ordered and your records are unchanged.</p>")


# ------------------------------------------------------------------ the program
def first_window() -> Optional[int]:
    """The app's open window. The title alone is not enough: an Explorer tab showing the app's folder has the same one."""
    user, name, handle = ctypes.WinDLL("user32"), ctypes.create_unicode_buffer(64), None
    user.FindWindowExW.restype = ctypes.c_void_p
    while True:
        handle = user.FindWindowExW(None, ctypes.c_void_p(handle), None, TITLE)
        if not handle:
            return None
        user.GetClassNameW(ctypes.c_void_p(handle), name, 64)
        if name.value.startswith("WindowsForms10."):
            return handle


def _only_one() -> bool:
    """Two windows would both keep the same practice account, so the second start shows the first window instead."""
    kernel, user = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32")
    _only_one.mutex = kernel.CreateMutexW(None, False, "Local\\ZILLERS.Terminal")            # kept until the program ends
    if ctypes.get_last_error() != 183:
        return True
    handle = ctypes.c_void_p(first_window())
    if handle:
        if user.IsIconic(handle):
            user.ShowWindow(handle, 9)                     # only from the taskbar: this would also shrink a full-size window
        user.SetForegroundWindow(handle)
    return False


def main() -> None:
    from terminal_app.sandbox import Sandbox
    import webview

    if not _only_one():
        return
    home = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1] / "work" / "terminal-app"
    data = home / "data"
    data.mkdir(parents=True, exist_ok=True)
    webview.settings["ALLOW_DOWNLOADS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    shown: Dict[str, Any] = {}

    def event(msg: Dict[str, Any]) -> None:
        if shown.get("window") is not None:
            text = json.dumps(msg).replace("<", "\\u003c")
            shown["window"].evaluate_js(f"window.zt && zt.event({text})")

    engine = Engine(lambda: Sandbox(home / "engine" / "engine.exe", [data], writes=data, reads=home / "engine"), event)
    try:
        engine.start()
        html = page()
    except Exception as exc:                               # noqa: BLE001 - shown to the person; never run without the sandbox
        html = trouble(str(exc))
    shown["window"] = webview.create_window(TITLE, html=html, js_api=Bridge(engine), width=1360, height=820,
                                            min_size=(960, 600), maximized=True, background_color="#071a20", text_select=True)
    try:
        webview.start(private_mode=True, debug=False)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
