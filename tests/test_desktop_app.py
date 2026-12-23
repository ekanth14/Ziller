"""ZILLERS desktop app (desktop_app/zillers_app.py): finding the project and the window's load / reconnect logic.
No pywebview, network or GUI needed: the window and the health check are fakes."""
from pathlib import Path

import pytest

zapp = pytest.importorskip("desktop_app.zillers_app")


class FakeWindow:
    def __init__(self):
        self.calls, self.url = [], None

    def load_url(self, url):
        self.calls.append(("url", url)); self.url = url

    def load_html(self, html):
        self.calls.append(("html", "ZILLERS" in html))

    def evaluate_js(self, js):
        self.calls.append(("js", "STARTING" in js)); return True

    def get_current_url(self):
        return self.url


def _watcher(tmp_path, states):
    seq = iter(states)
    w = FakeWindow()
    return w, zapp.Watcher(w, tmp_path, up=lambda: next(seq), log=lambda root, msg: None)


def test_start_screen_until_the_dashboard_answers_then_the_dashboard(tmp_path):
    w, wa = _watcher(tmp_path, [False, False, True, True])
    for t in (0, 2, 4, 8):
        wa.step(float(t))
    assert [c[0] for c in w.calls] == ["js", "js", "url"] and w.url == zapp.URL


def test_a_restart_reloads_the_page_you_were_on(tmp_path):
    w, wa = _watcher(tmp_path, [True, False, False, False, True])
    wa.step(0.0)
    w.url = zapp.URL + "live"                               # the user moved to the Live page
    for t in (10, 14, 18, 22):
        wa.step(float(t))
    assert w.calls[-1] == ("url", zapp.URL + "live") and len([c for c in w.calls if c[0] == "url"]) == 2
    assert not any(c[0] == "html" for c in w.calls)          # no swap to the start screen after the first load


def test_a_slow_request_does_not_reload(tmp_path):
    w, wa = _watcher(tmp_path, [True, False, True])
    for t in (0, 4, 8):                                      # down for only 4 s
        wa.step(float(t))
    assert len([c for c in w.calls if c[0] == "url"]) == 1


def test_find_root_from_the_baked_path_with_a_bom(tmp_path):
    root = tmp_path / "proj"
    (root / "cryptoscope" / "dashboard").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / "scripts" / "zillers_keepalive.ps1").write_text("#", encoding="utf-8")
    baked = tmp_path / "root.txt"
    baked.write_text("\ufeff" + str(root), encoding="utf-8")   # PowerShell 5.1 writes a BOM
    assert zapp.find_root(start=tmp_path / "elsewhere" / "ZILLERS.exe", baked=baked) == root
    assert zapp.find_root(start=tmp_path / "x" / "ZILLERS.exe", baked=tmp_path / "missing.txt") is None


def test_find_root_finds_this_repo():
    assert zapp.find_root(start=Path(zapp.__file__).resolve()) == Path(zapp.__file__).resolve().parents[1]


def test_helpers_are_hidden_but_not_detached(monkeypatch, tmp_path):
    """Windows PowerShell started with DETACHED_PROCESS exits at once, without an error, on Windows Server 2025: the app
    opened but the dashboard never started. CREATE_NO_WINDOW alone hides it, and it still outlives the window."""
    flags = []
    monkeypatch.setattr(zapp.subprocess, "Popen", lambda args, **kw: flags.append(kw["creationflags"]))
    zapp.start_supervisor(tmp_path)
    zapp.stop_everything(tmp_path)
    assert flags == [0x08000000, 0x08000000]


def test_the_exe_on_this_pc_is_built_from_this_code():
    """On 2026-12-23 the app opened without its dashboard: the fix above was in the code, but dist/ZILLERS.exe had been
    built three hours before it and nobody noticed. Fails until desktop_app/build.ps1 has been run again."""
    dist = Path(zapp.__file__).resolve().parents[1] / "dist"
    if not (dist / "ZILLERS.exe").is_file():
        pytest.skip("the desktop app is not built here")
    built_from = dist / "ZILLERS.built_from.py"              # a copy of the source, left by build.ps1
    assert built_from.is_file() and built_from.read_text(encoding="utf-8") == Path(zapp.__file__).read_text(encoding="utf-8"), \
        "dist/ZILLERS.exe is older than desktop_app/zillers_app.py: run desktop_app/build.ps1"
