"""What the paired phone may do inside ZILLERS: the same START ALL as the button, a stop that really stops, and signing in."""
import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from cryptoscope.auth.phone import PhoneAuth, PhoneRefused, unb64
from cryptoscope.auth.security import AccountLockoutManager, RateLimiter
from cryptoscope.auth.store import AuthStore
from cryptoscope.desk.phone_books import PhoneBooks
from cryptoscope.desk.phone_control import PhoneControl
from cryptoscope.desk.scanner import Autopilot
from cryptoscope.desk.startup import Check, StartupRunner
from tests.test_phone_auth import Pixel

ROOT = Path(__file__).resolve().parents[1]
EMAIL, PASSWORD = "admin@example.com", "correct horse battery 9"


# ------------------------------------------------------------------------------------------------ START ALL can be cancelled
def test_a_cancelled_start_launches_nothing():
    gate, ran = threading.Event(), []
    r = StartupRunner(lambda mode: [Check("slow", "Slow", "G", lambda: (gate.wait(5), ("ok", ""))[1]),
                                    Check("next", "Next", "G", lambda: ran.append("next") or ("ok", "")),
                                    Check("fleet", "Fleet", "B", lambda: ran.append("fleet") or ("ok", ""), launch=True)])
    r.start("PAPER", "a")
    r.cancel()
    assert r.status()["cancelled"] and r.status()["running"]
    gate.set()
    r.wait(5)
    s = r.status()
    assert ran == [] and not s["running"] and [x["status"] for x in s["steps"]] == ["ok", "skipped", "skipped"]
    assert s["summary"] == "Stopped before the launch." and s["on_board"] is None


def test_a_launch_that_was_just_running_is_undone():
    gate, going, undone = threading.Event(), threading.Event(), []
    r = StartupRunner(lambda mode: [Check("fleet", "Fleet", "B", lambda: (going.set(), gate.wait(5), ("ok", ""))[2], launch=True)],
                      undo=lambda: undone.append(1))
    r.start("PAPER", "a")
    assert going.wait(5)
    r.cancel()
    gate.set()
    r.wait(5)
    assert undone == [1] and not r.status()["running"]


def test_the_next_start_is_not_cancelled():
    r = StartupRunner(lambda mode: [Check("a", "A", "G", lambda: ("ok", ""))])
    r.cancel()                                                                     # nothing runs: nothing to cancel
    r.start("PAPER", "a")
    r.wait(5)
    assert r.status()["on_board"] is True and not r.status()["cancelled"]


# ------------------------------------------------------------------------------------------------ a stop while coins are scanned
class Fleet:
    def __init__(self):
        self.running, self.mode, self.symbols, self.stops = False, None, [], []
        self.selling, self.sale = False, None           # an Event while selling takes time

    def status(self):
        return {"running": self.running, "mode": self.mode, "symbols": self.symbols, "paused": False, "pause_reason": "",
                "selling": self.selling}

    def start(self, mode, symbols, actor):
        self.running, self.mode, self.symbols, self.actor = True, mode, symbols, actor

    def stop(self, reason="", sell=False):
        self.stops.append(reason + (" (sells)" if sell else ""))
        self.selling = sell and self.sale is not None
        if self.selling:
            self.sale.wait(5)
        self.running = self.selling = False


class SlowScanner:
    top_n = min_quote_volume = 0

    def __init__(self):
        self.scanning, self.go_on = threading.Event(), threading.Event()

    def scan(self, mode, force=False):
        self.scanning.set()
        self.go_on.wait(5)
        return {"top": ["ADAUSDT"], "all": [], "tiers": {}}


def test_a_stop_during_the_scan_keeps_the_fleet_off():
    """The scan takes about nine seconds. It used to start the fleet afterwards, whatever had been pressed meanwhile."""
    fleet, scanner = Fleet(), SlowScanner()
    pilot = Autopilot(scanner, fleet, lambda: 0)
    t = threading.Thread(target=pilot.start, args=("PAPER", "a"))
    t.start()
    assert scanner.scanning.wait(5)
    pilot.stop()
    fleet.stop()
    scanner.go_on.set()
    t.join(5)
    assert not fleet.running and pilot.last["action"] == "stopped"
    pilot.start("PAPER", "a")                                                      # and the next start works again
    assert fleet.running and pilot._thread.is_alive()
    pilot.stop()


# ------------------------------------------------------------------------------------------------ what the phone sees and does
class Halt:
    halted = False


class Pilot:
    enabled, mode, last = False, "PAPER", {}

    def stop(self):
        self.enabled = False


class World:
    def __init__(self, tmp_path):
        store = AuthStore(tmp_path / "users.db")
        self.store, self.admin = store, store.create_user(EMAIL, PASSWORD, role="admin", invite_code="i")
        self.now = [1_000_000.0]
        self.auth, self.pixel = PhoneAuth(store, tmp_path / "phone_link.key", clock=lambda: self.now[0]), Pixel()
        self.auth.offer(*self.pixel.scan(self.auth.begin_pairing(self.admin, "https://relay.example")["uri"]))
        self.auth.confirm_pairing()
        self.fleet, self.pilot, self.halt, self.trades, self.pnl = Fleet(), Pilot(), Halt(), [], {"cur": "INR"}
        self.gate, self.checks = threading.Event(), [("a", "First check", "ok", ""), ("b", "Second check", "ok", "")]
        self.startup = StartupRunner(self._checks)
        self.books = PhoneBooks(lambda: self.trades, lambda: self.pnl)
        self.control = PhoneControl(self.auth, self.startup, self.pilot, self.fleet, self.halt, self.books, clock=lambda: self.now[0])
        self.n = 0

    def _checks(self, mode):
        def make(key, label, status, detail):
            return Check(key, label, "G", lambda: (self.gate.wait(5), (status, detail))[1], critical=True)

        def launch():
            self.pilot.enabled, self.pilot.mode = True, mode
            self.fleet.start(mode, ["ADAUSDT", "XRPUSDT"], "start-all")
            return "ok", ""
        return [make(*c) for c in self.checks] + [Check("autopilot", "Autopilot + fleet", "Launch", launch, launch=True)]

    def do(self, action, **more):
        self.n += 1
        return self.control.do(*self.pixel.command(action, self.now[0], f"n{self.n}", **more))


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("INVITE_CODE", "i")
    w = World(tmp_path)
    yield w
    w.gate.set()
    w.startup.wait(5)


def test_a_start_runs_start_all_and_the_phone_sees_every_check(world):
    assert world.control.state()["on"] == "off"
    assert world.do("start", m="TESTNET") == "Starting"
    for _ in range(100):                                                           # until its thread has begun
        s = world.control.state()
        if s["step"]:
            break
        threading.Event().wait(0.02)
    assert (s["on"], s["mode"], s["marks"], s["step"]) == ("checks", "TESTNET", ">..", "First check")
    world.gate.set()
    world.startup.wait(5)
    s = world.control.state()
    assert (s["on"], s["mode"], s["coins"], s["marks"]) == ("trading", "TESTNET", 2, "+++")
    assert "Pixel" in world.startup.status()["actor"]


@pytest.mark.parametrize("why, words", [("halt", "halt"), ("trading", "already trading"), ("starting", "already")])
def test_a_start_is_refused_when_the_button_would_be(world, why, words):
    if why == "halt":
        world.halt.halted = True
    elif why == "trading":
        world.fleet.start("PAPER", ["ADAUSDT"], "x")
    else:
        world.do("start", m="PAPER")
    with pytest.raises(PhoneRefused, match=words):
        world.do("start", m="PAPER")


def test_a_stop_ends_the_autopilot_and_the_fleet(world):
    world.gate.set()
    world.do("start", m="PAPER")
    world.startup.wait(5)
    assert world.fleet.running and world.pilot.enabled
    assert world.do("stop") == "Stopped"
    assert not world.fleet.running and not world.pilot.enabled and "phone" in world.fleet.stops[-1]
    s = world.control.state()
    assert s["on"] == "off" and s["marks"] == "" and s["why"] == ""


def test_a_stop_from_the_phone_sells_and_the_phone_sees_it(world):
    world.gate.set()
    world.do("start", m="TESTNET")
    world.startup.wait(5)
    world.fleet.sale = threading.Event()
    assert world.do("stop") == "Selling your open trades"                          # it does not wait for the last coin
    s = world.control.state()
    assert (s["on"], s["mode"], s["marks"], s["step"]) == ("stopping", "TESTNET", "", "")
    assert world.fleet.stops == ["stopped from the phone (sells)"]
    world.fleet.sale.set()
    for _ in range(100):
        if world.control.state()["on"] == "off":
            break
        threading.Event().wait(0.02)
    assert world.control.state()["on"] == "off"


def test_a_stop_during_the_checks_cancels_the_launch(world):
    world.do("start", m="PAPER")
    world.do("stop")
    assert world.control.state()["on"] == "stopping"                               # the check that runs is finishing
    world.gate.set()
    world.startup.wait(5)
    assert world.control.state()["on"] == "off" and not world.fleet.running


def test_a_stop_works_during_a_halt(world):
    world.halt.halted = True
    assert world.do("stop") == "Stopped"


def test_the_phone_hears_why_a_start_failed(world):
    world.checks[1] = ("b", "Binance testnet account", "fail", "keys are missing")
    world.gate.set()
    world.do("start", m="TESTNET")
    world.startup.wait(5)
    s = world.control.state()
    assert s["on"] == "off" and s["marks"] == "+x-" and s["why"] == "Binance testnet account: keys are missing"


def test_a_halt_and_a_pause_are_named(world):
    world.halt.halted = True
    s = world.control.state()
    assert s["halt"] and "password" in s["why"]
    world.halt.halted = False
    world.fleet.start("PAPER", ["ADAUSDT"], "x")
    world.fleet.status = lambda: {"running": True, "mode": "PAPER", "symbols": ["ADAUSDT"], "paused": True, "pause_reason": "4 stop-losses"}
    assert world.control.state()["why"] == "No new buys: 4 stop-losses"


def test_an_autopilot_without_coins_is_waiting_not_off(world):
    world.pilot.enabled, world.pilot.mode, world.pilot.last = True, "TESTNET", {"action": "no eligible symbols"}
    s = world.control.state()
    assert s["on"] == "waiting" and s["mode"] == "TESTNET" and "No coin" in s["why"]


def test_open_trades_come_worst_first_and_are_counted(world):
    world.trades = [("ADAUSDT", "PAPER", 0.012), ("PENGUUSDT", "TESTNET", -0.0042), ("XYZUSDT", "PAPER", None)]
    s = world.control.state()
    assert s["open"] == [["PENGU", "TESTNET", -0.42], ["ADA", "PAPER", 1.2], ["XYZ", "PAPER", None]] and s["open_n"] == 3


def test_trades_that_cannot_be_read_do_not_hide_the_state(world):
    def broken():
        raise OSError("locked")
    world.books.trades = broken
    s = world.control.state()
    assert s["on"] == "off" and s["open"] is None and s["open_n"] is None


def test_the_trades_are_not_read_again_every_second(world):
    asked = []
    world.books.trades = lambda: asked.append(1) or []
    for _ in range(20):
        world.control.state()
    assert asked == [1]


def test_the_results_go_along_and_neither_hides_the_other(world):
    def broken():
        raise OSError("locked")
    world.trades = [("ADAUSDT", "PAPER", 0.012)]
    s = world.control.state()
    assert s["pnl"] == {"cur": "INR"} and s["open_n"] == 1
    world.control.books = PhoneBooks(lambda: world.trades, broken)
    s = world.control.state()
    assert s["on"] == "off" and s["pnl"] is None and s["open_n"] == 1
    world.control.books = PhoneBooks(broken, lambda: world.pnl)
    s = world.control.state()
    assert s["on"] == "off" and s["pnl"] == {"cur": "INR"} and s["open"] is None


def test_slow_prices_do_not_hold_up_the_state(world):
    """The link program waits four seconds for the state, then it tells the phone that ZILLERS is closed."""
    prices = threading.Event()
    world.books.trades = lambda: prices.wait(20) and []
    started = time.monotonic()
    s = world.control.state()
    assert time.monotonic() - started < 3 and s["on"] == "off" and s["open"] is None and s["pnl"] is None
    prices.set()
    while world.control.state()["open"] is None and time.monotonic() - started < 10:
        time.sleep(0.01)
    s = world.control.state()
    assert s["open"] == [] and s["pnl"] == {"cur": "INR"}


def test_numbers_from_hours_ago_do_not_pass_for_new_ones(world):
    """Nobody reads the books while the app is closed. Opened again on a slow network, it must not get yesterday's."""
    now, prices = [0.0], threading.Event()
    world.trades = [("ADAUSDT", "PAPER", 0.012)]
    world.control.books = books = PhoneBooks(lambda: world.trades, lambda: world.pnl, clock=lambda: now[0])
    assert world.control.state()["open_n"] == 1
    books.trades = lambda: prices.wait(20) and []
    now[0] += 10
    assert world.control.state()["open_n"] == 1                                    # ten seconds old: good enough
    now[0] += 3600
    s = world.control.state()
    assert s["open"] is None and s["pnl"] is None
    prices.set()


def test_the_phone_signs_in_the_browser_that_asked(world):
    ask = world.auth.ask_signin()
    s = world.control.state()["signin"]
    shared = json.loads((ROOT / "phone_app/app/src/test/resources/vectors.json").read_text(encoding="utf-8"))
    assert {k: type(x) for k, x in s.items()} == {k: type(x) for k, x in shared["signin"].items()}      # the app tests its answer with it
    assert s["num"] == ask["number"] and "ticket" not in json.dumps(world.control.state())
    assert world.do("signin", id=s["id"], num=s["num"]) == "Signed in on the PC"
    assert world.control.state()["signin"] is None
    assert world.auth.collect_signin(ask["ticket"]) == world.admin


def test_what_the_phone_did_is_in_the_sign_in_log(world):
    world.do("start", m="PAPER")
    world.do("stop")
    events = [e["event"] for e in world.store.sign_in_history()]
    assert events[-2:] == ["phone_start_paper", "phone_stop"]


# ------------------------------------------------------------------------------------------------ over the dashboard
class Site:
    def __init__(self, tmp_path, monkeypatch):
        from cryptoscope import phone_link
        from cryptoscope.dashboard import __main__ as dashboard
        from cryptoscope.dashboard.data import DashboardData
        from cryptoscope.market_data.aggregator import MarketDataAggregator
        monkeypatch.setenv("INVITE_CODE", "i")
        monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
        monkeypatch.setenv("ZILLERS_DISCOVERY_SCHEDULER", "0")
        monkeypatch.setattr(phone_link, "running", lambda: True)
        import segno
        draw, self.codes = segno.make, []
        monkeypatch.setattr(segno, "make", lambda text, **kw: self.codes.append(text) or draw(text, **kw))
        self.key_file, self.pixel, self.store = tmp_path / "phone_link.key", Pixel(), AuthStore(tmp_path / "users.db")
        self.store.create_user(EMAIL, PASSWORD, role="admin", invite_code="i")
        self.store.create_user("reader@example.com", PASSWORD, role="user", invite_code="i")
        data = DashboardData(Path(__file__).resolve().parents[1], {"symbols": ["BTCUSDT"], "interval": "15m", "model": "m",
                             "ollama_url": "http://127.0.0.1:9", "model_timeout_seconds": 1, "model_max_output_tokens": 10,
                             "model_thinking": False})
        handler = dashboard.handler_for(data, self.store, RateLimiter(limit=50, window_sec=60), AccountLockoutManager(), None,
                                        MarketDataAggregator(["BTCUSDT"]))
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base, self.auth = f"http://127.0.0.1:{self.srv.server_address[1]}", {}

    def call(self, path, body=None, headers=None):
        """(status, answer, cookie)"""
        req = Request(self.base + "/api/phone/" + path if not path.startswith("/") else self.base + path,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urlopen(req, timeout=20) as r:
                return r.status, json.load(r), (r.headers["Set-Cookie"] or "")
        except HTTPError as e:
            return e.code, json.load(e), ""

    def sign_in(self, email=EMAIL):
        _, me, cookie = self.call("/api/auth/login", {"email": email, "password": PASSWORD})
        return {"Cookie": cookie.split(";", 1)[0], "X-CSRF-Token": me["csrf_token"]}

    def pair(self):
        admin = self.sign_in()
        code, out, _ = self.call("pair", {"password": PASSWORD}, admin)
        assert code == 200 and out["qr"].startswith("data:image/svg+xml")
        p, s = self.pixel.scan(self.codes[-1])
        code, got, _ = self.call("offer", {"p": p, "s": s})
        assert code == 200
        shown = self.call("status", headers=admin)[1]["pairing"]
        assert shown["number"] == self.pixel.number(got["reveal"]) and len(unb64(got["reveal"])) == 16
        assert self.call("confirm", {}, admin)[0] == 200
        return admin


@pytest.fixture
def site(tmp_path, monkeypatch):
    s = Site(tmp_path, monkeypatch)
    yield s
    s.srv.shutdown()
    s.srv.server_close()


def test_pairing_needs_the_admin_and_the_password(site):
    admin, reader = site.sign_in(), site.sign_in("reader@example.com")
    assert site.call("pair", {"password": PASSWORD})[0] == 401
    assert site.call("pair", {"password": PASSWORD}, {"Cookie": admin["Cookie"]})[0] == 403          # no CSRF token
    assert site.call("pair", {"password": PASSWORD}, reader)[0] == 403
    assert site.call("pair", {"password": "wrong"}, admin)[0] == 401
    assert not site.key_file.exists()
    for path in ("confirm", "cancel", "remove"):
        assert site.call(path, {"password": PASSWORD}, reader)[0] == 403
        assert site.call(path, {"password": PASSWORD})[0] == 401


def test_pairing_says_so_when_nothing_would_hear_the_phone(site, monkeypatch):
    from cryptoscope import phone_link
    monkeypatch.setattr(phone_link, "running", lambda: False)
    code, out, _ = site.call("pair", {"password": PASSWORD}, site.sign_in())
    assert code == 409 and "schedule_phone_link.ps1" in out["error"]


def test_a_message_service_without_https_is_named(site, monkeypatch):
    monkeypatch.setenv("ZILLERS_PHONE_RELAY", "http://ntfy.example.com")
    code, out, _ = site.call("pair", {"password": PASSWORD}, site.sign_in())
    assert code == 409 and "ZILLERS_PHONE_RELAY" in out["error"] and not site.key_file.exists()


def test_the_whole_way_from_the_code_to_a_sign_in(site):
    admin = site.pair()
    assert site.call("status")[1] == {"paired": True}                              # signed out: nothing more
    mine = site.call("status", headers=admin)[1]
    assert mine["paired"]["name"] == "Pixel 9" and mine["pairing"] is None and "key" not in json.dumps(mine).lower()
    code, ask, _ = site.call("signin", {})
    assert code == 200
    assert site.call("signin/collect", {"ticket": ask["ticket"]})[1] == {"waiting": True}
    want = site.call("state")[1]["signin"]
    assert want["num"] == ask["number"]
    import time
    p, s = site.pixel.command("signin", time.time(), "s1", id=want["id"], num=want["num"])
    assert site.call("do", {"p": p, "s": s})[1] == {"ok": True, "why": "Signed in on the PC"}
    code, out, cookie = site.call("signin/collect", {"ticket": ask["ticket"]})
    assert code == 200 and out["user"]["role"] == "admin" and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    me = site.call("/api/auth/me", headers={"Cookie": cookie.split(";", 1)[0]})[1]
    assert me["authenticated"] and me["email"] == EMAIL
    assert site.call("signin/collect", {"ticket": ask["ticket"]})[0] != 200                          # once
    assert site.call("do", {"p": p, "s": s})[0] == 403


def test_the_dashboard_sends_the_results_of_the_account(site):
    for _ in range(10):                                                            # a busy PC may need longer than one answer waits
        pnl = site.call("state")[1]["pnl"]
        if pnl:
            break
    assert pnl["cur"] in ("INR", "USD") and pnl["start"] > 0 and len(pnl["days"]) == 7 and set(pnl["closed"]) <= {"PAPER", "TESTNET"}


@pytest.mark.parametrize("path, body, sells", [("/api/fleet/stop", {}, True), ("/api/governor/kill_switch", {"action": "HALT_FLATTEN"}, True),
                                              ("/api/governor/kill_switch", {"action": "HALT"}, False)])
def test_the_buttons_on_the_pc_sell_when_they_say_so(site, monkeypatch, path, body, sells):
    from cryptoscope.desk.fleet import FleetManager
    from cryptoscope.desk.scanner import Autopilot
    asked, pilot = [], []
    monkeypatch.setattr(FleetManager, "stop", lambda self, reason="", sell=False, **kw: asked.append(sell) or {"running": False})
    monkeypatch.setattr(Autopilot, "stop", lambda self: pilot.append(1))
    assert site.call(path, body, site.sign_in())[0] == 200
    assert asked == [sells] and pilot                                              # and no autopilot that buys again later


def test_the_page_asks_before_it_sells():
    static = Path(__file__).resolve().parents[1] / "cryptoscope" / "dashboard" / "static"
    js = (static / "system.js").read_text(encoding="utf-8")
    ask, send = js.index("sells everything it holds"), js.index("post('/api/fleet/stop')")
    assert "confirm(" in js[ask - 200:ask] and ask < send
    assert "f.selling" in js and "f.sold" in js


def test_another_website_cannot_use_these_routes(site):
    site.pair()
    evil = {"Origin": "https://evil.example"}
    for path, body in (("signin", {}), ("signin/collect", {"ticket": "x"}), ("offer", {}), ("do", {})):
        assert site.call(path, body, evil)[0] == 403, path
    own = {"Origin": site.base}
    assert site.call("signin", {}, own)[0] == 200
    assert site.call("do", {}, own)[0] == 403                                      # only the link program sends commands


def test_the_phone_never_resumes_or_changes_anything_else(site):
    import time
    site.pair()
    for i, (action, more) in enumerate([("resume", {}), ("start", {"m": "LIVE"}), ("start", {}), ("pair", {}), ("settings", {})]):
        p, s = site.pixel.command(action, time.time(), f"x{i}", **more)
        code, out, _ = site.call("do", {"p": p, "s": s})
        assert code == 403 and out["error"], action


def test_removing_the_phone_needs_the_password_and_works_at_once(site):
    import time
    admin = site.pair()
    assert site.call("remove", {"password": "wrong"}, admin)[0] == 401
    assert site.call("remove", {"password": PASSWORD}, admin)[0] == 200
    assert site.call("status")[1] == {"paired": False}
    p, s = site.pixel.command("stop", time.time(), "z1")
    code, out, _ = site.call("do", {"p": p, "s": s})
    assert code == 403 and "not paired" in out["error"]
    assert site.call("signin", {})[0] == 409


def test_every_page_with_a_sign_in_box_offers_the_phone():
    static = Path(__file__).resolve().parents[1] / "cryptoscope" / "dashboard" / "static"
    pages = [p for p in static.glob("*.html") if 'type="password"' in p.read_text(encoding="utf-8")]
    assert len(pages) >= 7
    for p in pages:
        assert '<script src="/phone-signin.js"></script>' in p.read_text(encoding="utf-8"), p.name
