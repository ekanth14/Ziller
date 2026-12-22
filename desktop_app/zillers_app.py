"""ZILLERS desktop app: one window that starts ZILLERS and shows it inside, no browser.

Built into dist/ZILLERS.exe by desktop_app/build.ps1 (PyInstaller + pywebview on the Edge WebView2 engine).

  - Opening the app starts the keep-alive supervisor (scripts/zillers_keepalive.ps1, hidden) if it is not running:
    the dashboard on port 8900 is restarted on a crash or hang until you stop it.
  - The window shows a start-up screen with the supervisor's log until the dashboard answers, then the dashboard.
    If the dashboard restarts, the page's own badge reads OFFLINE and the window reloads the same page when it is
    back. Window events go to work/runtime/app.log.
  - Your sign-in is kept between launches (WebView2 profile in work/runtime/app-webview).
  - Closing the window asks: Yes = stop ZILLERS (dashboard + trading fleet), No = close the window and keep ZILLERS
    running in the background (open the app again to return), Cancel = keep the window.
  - Opening the app a second time brings the open window to the front.
It never starts the trading fleet: START ALL on the page (admin sign-in) as before.
"""
from __future__ import annotations

import ctypes
import html
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

TITLE = "ZILLERS"
PORT = int(os.environ.get("ZILLERS_PORT", "8900"))
URL = f"http://127.0.0.1:{PORT}/"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
MB_YESNOCANCEL, MB_ICONQUESTION, MB_ICONERROR, MB_TOPMOST = 0x3, 0x20, 0x10, 0x40000
IDYES, IDNO = 6, 7


def find_root(start: Optional[Path] = None, baked: Optional[Path] = None) -> Optional[Path]:
    """The zien-crypto folder: ZILLERS_ROOT, then the path baked in at build time, then a parent of the exe/script."""
    cands: List[Path] = []
    if os.environ.get("ZILLERS_ROOT"):
        cands.append(Path(os.environ["ZILLERS_ROOT"]))
    if baked is None:
        baked = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "root.txt"
    if baked.is_file():
        cands.append(Path(baked.read_text(encoding="utf-8-sig").strip()))   # PowerShell 5.1 writes a BOM
    start = start or Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    cands.extend(start.parents)
    for c in cands:
        if (c / "cryptoscope" / "dashboard").is_dir() and (c / "scripts" / "zillers_keepalive.ps1").is_file():
            return c
    return None


def dashboard_up(url: str = URL, timeout: float = 4.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 - fixed local address
            return 200 <= r.status < 500
    except urllib.error.HTTPError as e:                            # 401 / 404: the server answered
        return e.code < 500
    except Exception:
        return False


def log_tail(root: Path, n: int = 6) -> List[str]:
    p = root / "work" / "runtime" / "keepalive.log"
    try:
        lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []
    return [ln for ln in lines if ln.strip()][-n:]


def splash(state: str, detail: str, lines: List[str]) -> str:
    """Start-up screen, matching the dashboard's look (black, chrome wordmark, mint status, mono log)."""
    rows = "".join(f"<div>{html.escape(ln)}</div>" for ln in lines) or "<div>waiting for the supervisor log…</div>"
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{TITLE}</title><style>
html,body{{margin:0;height:100%;background:#050506;color:#e6e8ee;
  font-family:"Bahnschrift","Segoe UI Variable Display","Segoe UI",sans-serif}}
body{{display:grid;place-items:center;background:radial-gradient(1200px 600px at 50% 0%,#14161b 0%,#050506 70%)}}
.box{{width:min(720px,86vw)}}
.word{{font-size:54px;letter-spacing:.34em;font-weight:700;
  background:linear-gradient(180deg,#fff 0%,#c9ced8 38%,#7d838f 52%,#e4e7ee 70%,#9aa0ab 100%);
  -webkit-background-clip:text;color:transparent}}
#state{{margin-top:22px;font-size:13px;letter-spacing:.22em;color:#2ee6a6}}
#state:before{{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:#2ee6a6;
  margin-right:12px;animation:p 1.2s infinite}}
@keyframes p{{50%{{opacity:.2}}}}
#detail{{margin-top:8px;color:#8b919e;font-size:13px}}
#log{{margin-top:26px;padding:14px 16px;border:1px solid rgba(220,225,235,.12);border-radius:6px;
  font:12px/1.7 "JetBrains Mono","Cascadia Mono",Consolas,monospace;color:#8b919e;background:rgba(20,21,25,.82)}}
</style></head><body><div class="box">
<div class="word">ZILLERS</div><div id="state">{html.escape(state)}</div>
<div id="detail">{html.escape(detail)}</div><div id="log">{rows}</div></div></body></html>"""


def splash_update_js(state: str, detail: str, lines: List[str]) -> str:
    rows = "".join(f"<div>{html.escape(ln)}</div>" for ln in lines) or "<div>waiting for the supervisor log…</div>"
    return ("(function(){var s=document.getElementById('state');if(!s)return false;"
            f"s.textContent={json.dumps(state)};document.getElementById('detail').textContent={json.dumps(detail)};"
            f"document.getElementById('log').innerHTML={json.dumps(rows)};return true;}})()")


def _powershell() -> str:
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def start_supervisor(root: Path) -> None:
    """Launch the keep-alive supervisor detached (it outlives this window). It is single-instance per port and leaves
    an already-running dashboard alone, so calling it on every app start is safe."""
    subprocess.Popen([_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File",
                      str(root / "scripts" / "zillers_keepalive.ps1"), "-Port", str(PORT), "-NoBrowser"],
                     cwd=str(root), creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


def stop_everything(root: Path) -> None:
    subprocess.Popen([_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File",
                      str(root / "scripts" / "zillers_stop.ps1")], cwd=str(root),
                     creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS, close_fds=True)


def _message(text: str, flags: int) -> int:
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | MB_TOPMOST)


def _bring_existing_to_front() -> bool:
    hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        return True
    return False


def app_log(root: Path, msg: str) -> None:
    try:
        with open(root / "work" / "runtime" / "app.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except OSError:
        pass


class Watcher:
    """First launch: the start-up screen until the dashboard answers, then the dashboard. After that the window stays
    on the dashboard (its own LIVE / OFFLINE badge shows a restart); when the dashboard is back after being down, the
    page you were on is reloaded."""

    def __init__(self, window, root: Path, up=dashboard_up, log=app_log):
        self.window, self.root, self.up, self.log = window, root, up, log
        self.loaded = False                               # the dashboard has been loaded at least once
        self.down_since: Optional[float] = None
        self.started = time.time()
        self.stop = threading.Event()

    def _current_url(self) -> str:
        try:
            cur = self.window.get_current_url() or ""
        except Exception:
            cur = ""
        return cur if cur.startswith(URL) else URL

    def step(self, now: float) -> None:
        up = self.up()
        if not self.loaded:
            if up:
                self.window.load_url(URL)
                self.loaded = True
                self.log(self.root, f"dashboard answered after {int(now - self.started)} s; loaded {URL}")
            else:
                detail = f"dashboard on {URL} · {int(now - self.started)} s"
                lines = log_tail(self.root)
                try:
                    ok = bool(self.window.evaluate_js(splash_update_js("STARTING", detail, lines)))
                except Exception:
                    ok = False
                if not ok:
                    self.window.load_html(splash("STARTING", detail, lines))
            return
        if not up:
            if self.down_since is None:
                self.down_since = now
                self.log(self.root, "dashboard not answering (restarting?)")
            return
        if self.down_since is not None:
            gone = now - self.down_since
            self.down_since = None
            if gone >= 8:                                  # it was restarted: reload the page you were on
                url = self._current_url()
                self.window.load_url(url)
                self.log(self.root, f"dashboard back after {int(gone)} s; reloaded {url}")

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.step(time.time())
            except Exception as exc:                       # the window may be closing
                self.log(self.root, f"watcher: {type(exc).__name__}: {exc}")
            self.stop.wait(2.0 if not self.loaded else 4.0)


def main() -> int:
    import webview                                         # pywebview: only needed to run the window

    root = find_root()
    if root is None:
        _message("ZILLERS: project folder not found.\nSet ZILLERS_ROOT to the zien-crypto folder.", MB_ICONERROR)
        return 1
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, f"Local\\ZILLERS-app-{PORT}")
    if ctypes.windll.kernel32.GetLastError() == 183:      # ERROR_ALREADY_EXISTS: the window is already open
        _bring_existing_to_front()
        return 0

    if not dashboard_up():
        start_supervisor(root)
        app_log(root, "app opened; started the keep-alive supervisor")
    else:
        app_log(root, "app opened; dashboard already running")
    window = webview.create_window(TITLE, html=splash("STARTING", f"dashboard on {URL}", log_tail(root)),
                                   width=1600, height=960, min_size=(1100, 700), background_color="#050506",
                                   text_select=True)
    watcher = Watcher(window, root)

    def on_closing():
        choice = _message("Stop ZILLERS?\n\nYes: stop the dashboard and the trading fleet.\n"
                          "No: close this window and keep ZILLERS running in the background.\n"
                          "Cancel: keep this window open.", MB_YESNOCANCEL | MB_ICONQUESTION)
        if choice == IDYES:
            watcher.stop.set()
            stop_everything(root)
            return True
        if choice == IDNO:
            watcher.stop.set()
            return True
        return False                                       # Cancel: keep the window

    window.events.closing += on_closing
    storage = root / "work" / "runtime" / "app-webview"
    storage.mkdir(parents=True, exist_ok=True)
    webview.start(lambda: threading.Thread(target=watcher.run, daemon=True, name="zillers-watch").start(),
                  gui="edgechromium", private_mode=False, storage_path=str(storage))
    ctypes.windll.kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
