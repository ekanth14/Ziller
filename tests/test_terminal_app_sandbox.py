"""ZILLERS Terminal (terminal_app/): the Windows sandbox around the engine, and the bridge between window and engine.
The sandbox tests start real AppContainers with Windows' own cmd.exe and curl.exe; nothing goes to the internet."""
import io
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import psutil
import pytest

if os.name != "nt":
    pytest.skip("the sandbox is a Windows feature", allow_module_level=True)

from terminal_app import sandbox as sb
from terminal_app import window as win

SYS = Path(os.environ["SYSTEMROOT"]) / "System32"
NAME = "ZILLERS.Terminal.Tests"


@pytest.fixture(scope="module", autouse=True)
def _remove_the_test_container():
    yield
    sb.forget(NAME)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "private.txt").write_text("a private line", encoding="utf-8")
    return tmp_path


def _inside(folder, exe, *args):
    box = sb.Sandbox(SYS / exe, args, writes=folder / "data", name=NAME)
    try:
        return box.rx.read()
    finally:
        box.stop()


def _outside(exe, *args):
    return subprocess.run([str(SYS / exe), *map(str, args)], capture_output=True, text=True, timeout=20).stdout


# ------------------------------------------------------------------ what Windows blocks
def test_it_cannot_read_files_outside_its_folder(folder):
    line = ("cmd.exe", "/d", "/c", "type", folder / "private.txt")
    assert "a private line" in _outside(*line)                             # the same line works without the sandbox
    assert "a private line" not in _inside(folder, *line)


def test_it_can_write_its_own_records_and_nowhere_else(folder):
    _inside(folder, "cmd.exe", "/d", "/c", "copy", "/y", SYS / "drivers" / "etc" / "hosts", folder / "data" / "mine")
    _inside(folder, "cmd.exe", "/d", "/c", "copy", "/y", SYS / "drivers" / "etc" / "hosts", folder / "other")
    assert (folder / "data" / "mine").exists() and not (folder / "other").exists()


def test_it_cannot_reach_localhost(folder):
    came = []
    with socket.create_server(("127.0.0.1", 0)) as srv:
        srv.settimeout(6)

        def wait():
            try:
                while True:
                    c, _ = srv.accept()
                    came.append(1)
                    c.close()
            except OSError:
                pass
        threading.Thread(target=wait, daemon=True).start()
        url = f"http://127.0.0.1:{srv.getsockname()[1]}/"
        _outside("curl.exe", "-s", "-m", "2", url)
        assert len(came) == 1
        _inside(folder, "curl.exe", "-s", "-m", "2", url)
        assert len(came) == 1


def test_it_gets_no_settings_or_keys_from_this_pc(folder, monkeypatch):
    monkeypatch.setenv("BINANCE_TESTNET_SECRET", "not-a-real-one")
    seen = _inside(folder, "cmd.exe", "/d", "/c", "set")
    assert "SystemRoot" in seen or "SYSTEMROOT" in seen
    assert "BINANCE" not in seen and "not-a-real-one" not in seen


def test_it_cannot_start_other_programs(folder):
    line = ("cmd.exe", "/d", "/c", "cmd.exe", "/d", "/c", "echo", "it-ran")
    assert "it-ran" in _outside(*line)
    assert "it-ran" not in _inside(folder, *line)


# ------------------------------------------------------------------ never without the sandbox, never left behind
def test_without_a_sandbox_nothing_is_started(folder, monkeypatch):
    monkeypatch.setattr(sb, "is_contained", lambda process: False)
    before = _started_here("cmd.exe")
    with pytest.raises(sb.SandboxError):
        sb.Sandbox(SYS / "cmd.exe", ("/d", "/k"), writes=folder / "data", name=NAME)
    time.sleep(0.3)
    assert _started_here("cmd.exe") <= before


def test_a_container_that_cannot_be_made_is_an_error(folder):
    with pytest.raises(sb.SandboxError):
        sb.Sandbox(SYS / "cmd.exe", (), writes=folder / "data", name="x" * 200)


def test_it_ends_when_its_owner_lets_go(folder):
    box = sb.Sandbox(SYS / "cmd.exe", ("/d", "/k"), writes=folder / "data", name=NAME)
    assert box.running() and _started_here("cmd.exe") == 1
    box.stop()
    assert not box.running() and _started_here("cmd.exe") == 0


def _started_here(name):
    """How many programs with this name these tests have running. Other programs on the PC open command windows at any time."""
    found = 0
    for child in psutil.Process().children(recursive=True):
        try:
            found += child.name().lower() == name
        except psutil.NoSuchProcess:
            pass
    return found


# ------------------------------------------------------------------ the bridge
class FakeEngine:
    """Two in-memory pipes and a scripted other end."""

    def __init__(self, reply):
        r, w = os.pipe()
        self.rx, self._out = os.fdopen(r, "r", encoding="utf-8"), os.fdopen(w, "w", encoding="utf-8")
        self.reply, self.tx, self.stopped = reply, self, False

    def write(self, line):
        for m in self.reply(json.loads(line)):
            self._out.write(json.dumps(m) + "\n")

    def flush(self):
        self._out.flush()

    def die(self):
        self._out.close()

    def stop(self):
        self.stopped = True


def _bridge(reply, limit=2.0):
    made, events = [], []

    def launch():
        made.append(FakeEngine(reply))
        return made[-1]
    e = win.Engine(launch, events.append, limit=limit)
    e.start()
    return e, made, events


def test_answers_find_their_question(folder):
    held = []

    def reply(m):                                                          # answers the first question last
        held.append(m)
        return [{"id": x["id"], "view": x["text"]} for x in held[::-1]] if len(held) == 2 else []
    e, _, _ = _bridge(reply)
    got = {}
    ts = [threading.Thread(target=lambda t=t: got.update({t: e.ask({"do": "run", "text": t})})) for t in ("A", "B")]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    assert got["A"]["view"] == "A" and got["B"]["view"] == "B"


def test_the_page_can_only_ask_for_known_things():
    seen = []
    e, _, _ = _bridge(lambda m: seen.append(m) or [{"id": m["id"]}])
    for bad in ({"do": "shell"}, {}, None, "run", {"do": "run", "text": "x" * 5000}):
        assert "error" in e.ask(bad)
    assert seen == []


def test_a_silent_engine_is_reported_and_an_order_is_never_repeated():
    e, _, _ = _bridge(lambda m: [], limit=0.2)
    assert "BLTR" in e.ask({"do": "order", "ticket": 1})["error"]


def test_a_stopped_engine_is_started_again_but_not_for_ever():
    e, made, events = _bridge(lambda m: [{"id": m["id"], "view": 1}])
    for n in range(1, win.RESTARTS + 1):
        made[-1].die()
        _until(lambda n=n: len(made) == n + 1)
        assert e.ask({"do": "run", "text": "GP"})["view"] == 1
    made[-1].die()
    _until(lambda: any(x["event"] == "stopped" for x in events))
    assert len(made) == win.RESTARTS + 1 and "error" in e.ask({"do": "run", "text": "GP"})


def test_closing_the_window_does_not_start_it_again():
    e, made, _ = _bridge(lambda m: [])
    e.close()
    made[0].die()
    time.sleep(0.2)
    assert made[0].stopped and len(made) == 1


def _until(done, seconds=5):
    end = time.time() + seconds
    while not done():
        assert time.time() < end
        time.sleep(0.01)


def test_the_page_has_no_way_to_the_internet_and_is_one_piece():
    page = win.page()
    assert "default-src 'none'" in page and "connect-src" not in page
    for bad in ("http://", "https://", "src=\"", "<link", "localhost", "127.0.0.1", "eval(", "innerHTML"):
        assert bad not in page.replace("http://www.w3.org/2000/svg", ""), bad
    assert io.StringIO(page).readline().lower().startswith("<!doctype html>") and len(page.encode()) < 1_500_000


def test_the_installed_app_is_built_from_this_code():
    """A window built before a fix looks the same as one built after it. Fails until terminal_app/build.ps1 has run again."""
    copy, source = Path.home() / "ZILLERS Terminal" / "built_from", Path(win.__file__).parent
    if not copy.exists():
        pytest.skip("ZILLERS Terminal is not installed on this PC")
    files = [f for f in source.rglob("*") if f.suffix in (".py", ".html", ".css", ".js")]
    assert files
    old = [f.name for f in files if not (copy / f.relative_to(source)).exists() or (copy / f.relative_to(source)).read_bytes() != f.read_bytes()]
    assert not old, f"the installed app is older than {old}: run terminal_app/build.ps1"


def test_a_second_start_finds_the_app_and_not_a_folder_with_the_same_name(monkeypatch):
    """An Explorer tab showing the app's folder has the same title as the app's window."""
    import ctypes
    u = ctypes.WinDLL("user32")
    u.CreateWindowExW.restype = ctypes.c_void_p
    monkeypatch.setattr(win, "TITLE", "ZILLERS Terminal test window")
    other = ctypes.c_void_p(u.CreateWindowExW(0, "Static", win.TITLE, 0, 0, 0, 10, 10, None, None, None, None))
    try:
        assert other.value and win.first_window() is None
    finally:
        u.DestroyWindow(other)
