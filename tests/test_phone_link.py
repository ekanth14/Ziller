"""The small program that waits for the phone. It opens no port, reads only what the paired phone sealed, opens ZILLERS only
for a command the phone really signed, and the message service in between sees nothing but random-looking text."""
import json
import logging
import re
import threading
from pathlib import Path

import pytest

from cryptoscope.auth.phone import PhoneAuth, PhoneRefused, b64, read_links, unb64
from cryptoscope.auth.store import AuthStore
from cryptoscope.phone_link import box
from cryptoscope.phone_link.link import LONGEST_S, PhoneLink
from cryptoscope.phone_link.relay import Relay
from tests.test_phone_auth import Pixel

PNL = {"cur": "INR", "start": 925851.27, "since": 20808, "day": 20811, "won": 1200, "open": -12345.67, "days": [[-123456.78, 123]] * 7,
       "closed": {"PAPER": [-1234567.89, 1234, -123456.78, 123], "TESTNET": [-1234567.89, 1234, -123456.78, 123]}}
TRADING = {"on": "trading", "mode": "TESTNET", "coins": 66, "marks": "+" * 30, "open": [["PENGU", "TESTNET", -0.4]]}


# -------------------------------------------------------------------------------------------------------- sealed messages
def test_only_the_other_end_can_read_a_message():
    secret, channel = bytes(range(32)), "zchannel"
    up, down = box.keys(secret, channel)
    text = box.seal(up, "up", channel, {"k": "hello", "coin": "PENGU"})
    assert box.unseal(up, "up", channel, text) == {"k": "hello", "coin": "PENGU"}
    assert "PENGU" not in text and b"PENGU" not in unb64(text, 4096)
    assert text != box.seal(up, "up", channel, {"k": "hello", "coin": "PENGU"})
    other = box.keys(bytes(32), channel)[0]
    for args in [(down, "down", channel, text), (up, "down", channel, text), (up, "up", "zother", text), (other, "up", channel, text),
                 (up, "up", channel, text[:-2] + ("AA" if text[-2:] != "AA" else "BB")), (up, "up", channel, ""), (up, "up", channel, "?")]:
        with pytest.raises(box.Unreadable):
            box.unseal(*args)


# ---------------------------------------------------------------------------------------------------------- the program
class FakeRelay:
    def __init__(self):
        self.sent, self.listening = [], {}

    def publish(self, topic, text):
        self.sent.append((topic, text))

    def listen(self, topic, on_message, stop):
        self.listening[topic] = (on_message, stop)


class Desk:
    """The dashboard, with the real phone checks."""

    def __init__(self, auth):
        self.auth, self.open, self.state, self.done, self.asked = auth, False, {"on": "off"}, [], 0

    def status(self):
        self.asked += 1
        return dict(self.state) if self.open else None

    def offer(self, p, s):
        try:
            return {"ok": True, **self.auth.offer(p, s)}
        except PhoneRefused as why:
            return {"ok": False, "why": str(why)}

    def do(self, p, s):
        try:
            self.done.append(self.auth.accept(p, s))
            return {"ok": True, "why": "Starting"}
        except PhoneRefused as why:
            return {"ok": False, "why": str(why)}


class World:
    def __init__(self, tmp_path):
        store = AuthStore(tmp_path / "users.db")
        self.admin = store.create_user("admin@example.com", "correct horse battery 9", role="admin", invite_code="i")
        self.now, self.opened = [1_000_000.0], []
        self.auth = PhoneAuth(store, tmp_path / "phone_link.key", clock=lambda: self.now[0])
        self.desk, self.relay, self.pixel = Desk(self.auth), FakeRelay(), Pixel()
        self.books = {"open": None, "open_n": None, "pnl": None}                   # nothing known
        self.link = PhoneLink(self.auth.key_file, self.desk, lambda: self.opened.append(1) or True, lambda base: self.relay,
                              lambda: dict(self.books), clock=lambda: self.now[0])

    def scan(self):
        offer = self.pixel.scan(self.auth.begin_pairing(self.admin, "https://relay.example")["uri"])
        self.channel = self.pixel.qr["c"]
        self.up, self.down = box.keys(unb64(self.pixel.qr["k"]), self.channel)
        return offer

    def pair(self):
        p, s = self.scan()
        self.link.step()
        self.say({"k": "pair", "p": p, "s": s})
        self.auth.confirm_pairing()
        self.link.step()
        self.now[0] += 1                                                           # its answers are at least a second apart
        self.link.step()
        self.now[0] += 1
        self.relay.sent.clear()
        return self

    def say(self, body, channel=None):
        on_message, stop = self.relay.listening[(channel or self.channel) + "-u"]
        assert not stop.is_set()
        on_message(box.seal(self.up, "up", self.channel, body))
        self.link.step()

    def do(self, action, n="n1", **more):
        t = more.pop("t", self.now[0])
        p, s = self.pixel.command(action, t, n, **more)
        self.say({"k": "do", "n": n, "p": p, "s": s})

    def heard(self):
        out = [box.unseal(self.down, "down", self.channel, text) for topic, text in self.relay.sent if topic == self.channel + "-d"]
        self.relay.sent.clear()
        return out

    def wait(self, seconds, change=None):
        for i in range(int(seconds)):
            self.now[0] += 1
            if change:
                change(i)
            self.link.step()


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("INVITE_CODE", "i")
    return World(tmp_path)


def test_without_a_phone_it_contacts_nobody(world):
    world.wait(5)
    assert world.relay.listening == {} and world.relay.sent == [] and world.desk.asked == 0


def test_pairing_goes_through_and_both_ends_hear_about_it(world):
    p, s = world.scan()
    world.link.step()
    world.say({"k": "pair", "p": p, "s": s})
    reveal = world.heard()[0]
    assert reveal["k"] == "pair" and world.pixel.number(reveal["r"]) == world.auth.pairing()["number"]
    world.do("start", m="PAPER")
    assert world.desk.done == [] and world.opened == []                            # not confirmed yet: no commands
    world.heard()
    world.auth.confirm_pairing()
    world.link.step()
    assert "paired" in [m["k"] for m in world.heard()]


@pytest.mark.parametrize("end", ["cancelled", "expired"])
def test_the_phone_hears_when_pairing_ends_without_it(world, end):
    p, s = world.scan()
    world.link.step()
    world.say({"k": "pair", "p": p, "s": s})
    world.heard()
    if end == "cancelled":
        world.auth.cancel_pairing()
    else:
        world.now[0] += 300                                                        # ZILLERS was closed in the meantime
    world.link.step()
    assert [m["k"] for m in world.heard()] == ["gone"]
    assert world.relay.listening[world.channel + "-u"][1].is_set()                 # and it stops listening


def test_a_greeting_is_answered_even_while_zillers_is_closed(world):
    world.pair().say({"k": "hello"})
    status, = world.heard()
    assert status["k"] == "status" and status["on"] == "closed" and status["t"] == world.now[0]
    assert world.opened == []
    world.desk.open, world.desk.state = True, TRADING
    world.now[0] += 2
    world.say({"k": "hello"})
    status, = world.heard()
    assert status["on"] == "trading" and status["open"] == [["PENGU", "TESTNET", -0.4]]


def test_a_start_opens_zillers_once_and_then_reaches_it(world):
    world.pair().do("start", m="TESTNET")
    assert world.opened == [1] and world.desk.done == []
    status = world.heard()[-1]
    assert (status["on"], status["mode"]) == ("opening", "TESTNET")                # the wheel in the app stays where it was turned to
    world.wait(20)
    assert world.opened == [1]
    world.desk.open, world.desk.state = True, {"on": "checks", "mode": "TESTNET", "marks": ">" + "." * 29}
    world.wait(1)
    assert [c["m"] for c in world.desk.done] == ["TESTNET"]
    world.wait(4)
    last = world.heard()[-1]
    assert last["on"] == "checks" and last["last"] == {"n": "n1", "ok": True, "why": "Starting"}


def test_zillers_that_does_not_open_is_reported(world):
    world.pair().do("start", m="PAPER")
    world.wait(125)
    assert world.desk.done == [] and world.heard()[-1]["last"]["ok"] is False


@pytest.mark.parametrize("what", ["wrong key", "old", "LIVE", "resume", "garbage", "unsealed"])
def test_nothing_else_opens_zillers_or_reaches_it(world, what):
    world.pair()
    if what == "wrong key":
        p, s = Pixel().command("start", world.now[0], m="PAPER")
        world.say({"k": "do", "n": "n1", "p": p, "s": s})
    elif what == "old":
        world.do("start", m="PAPER", t=world.now[0] - 121)
    elif what == "LIVE":
        world.do("start", m="LIVE")
    elif what == "resume":
        world.do("resume")
    elif what == "garbage":
        world.say({"k": "do", "n": ["x"], "p": 5, "s": None})
    else:
        world.relay.listening[world.channel + "-u"][0]("start please")
        world.link.step()
    world.wait(3)
    assert world.opened == [] and world.desk.done == []


def test_a_phone_that_slept_while_it_was_paired_hears_it_when_it_asks_again(world):
    p, s = world.scan()
    world.link.step()
    world.say({"k": "pair", "p": p, "s": s})
    world.auth.confirm_pairing()
    world.wait(5)
    world.heard()                                                                  # its screen was off, so all of this is lost
    world.say({"k": "pair", "p": p, "s": s})
    assert [m["k"] for m in world.heard()][:1] == ["paired"]

    stranger = Pixel()                                                             # somebody who only saw the code
    stranger.qr = world.pixel.qr
    p, s = stranger.sign({"v": 1, "a": "pair", "key": b64(stranger.spki), "name": "Other"})
    world.say({"k": "pair", "p": p, "s": s})
    assert "paired" not in [m["k"] for m in world.heard()]


def test_a_message_that_arrives_twice_counts_once(world):
    world.pair()
    world.desk.open = True
    p, s = world.pixel.command("stop", world.now[0], "n7")
    for _ in range(3):
        world.say({"k": "do", "n": "n7", "p": p, "s": s})
    assert len(world.desk.done) == 1
    assert all(m["last"]["ok"] for m in world.heard() if m.get("last"))


@pytest.mark.parametrize("action, more", [("stop", {}), ("signin", {"id": "x", "num": 42})])
def test_stop_and_sign_in_do_not_open_zillers(world, action, more):
    world.pair().do(action, **more)
    assert world.opened == [] and "closed" in world.heard()[-1]["last"]["why"]


def test_progress_is_sent_at_most_every_four_seconds_and_only_while_the_app_is_open(world):
    world.pair()
    world.desk.open = True
    world.say({"k": "hello"})
    world.heard()
    steps = lambda i: world.desk.state.update(on="checks", marks="+" * i + "." * (30 - i))  # noqa: E731
    world.wait(30, steps)
    assert 6 <= len(world.heard()) <= 8
    world.wait(200, lambda i: None)
    world.heard()
    world.wait(30, steps)                                                          # the app was closed long ago
    assert world.heard() == []


def test_an_app_that_stays_open_says_for_how_long_it_will_be_silent(world):
    world.desk.open, world.desk.state = True, dict(TRADING)
    world.pair().say({"k": "hello", "s": 900})
    world.wait(300)
    world.say({"k": "hello"})                                   # its owner looked at the results: that does not shorten it
    world.wait(580)
    world.heard()
    world.desk.state["coins"] = 65
    world.wait(5)
    assert [m["coins"] for m in world.heard()] == [65]          # almost fifteen minutes later, news still reach it
    world.wait(60)
    world.desk.state["coins"] = 64
    world.wait(5)
    assert world.heard() == []                                  # it did not say hello again, so it is closed


def test_only_a_sensible_silence_counts(world):
    world.desk.open, world.desk.state = True, dict(TRADING)
    world.pair()
    for seconds in [None, "900", True, -5, 0, 901, 10**9, float("nan"), float("inf"), [900], {}]:
        world.say({"k": "hello", "s": seconds})
        world.wait(140)
        world.heard()
        world.desk.state["coins"] += 1
        world.wait(5)
        assert len(world.heard()) == 1, seconds                 # two minutes, as without it
        world.wait(10)
        world.desk.state["coins"] += 1
        world.wait(5)
        assert world.heard() == [], seconds


def test_a_moving_profit_is_no_reason_for_a_message(world):
    world.pair()
    world.desk.open, world.desk.state = True, {**TRADING}
    world.say({"k": "hello"})
    world.heard()
    world.wait(20, lambda i: world.desk.state.update(open=[["PENGU", "TESTNET", i / 10]]))
    assert world.heard() == []
    world.wait(5, lambda i: world.desk.state.update(open=[]))
    assert len(world.heard()) == 1


def test_moving_results_are_no_reason_for_a_message_but_a_closed_trade_is(world):
    """The message service takes 250 messages a day. With one for every new price the phone could soon stop nothing any more."""
    world.pair()
    world.desk.open, world.desk.state = True, {**TRADING, "pnl": PNL}
    world.say({"k": "hello"})
    assert world.heard()[-1]["pnl"] == PNL
    moving = lambda i: {**PNL, "open": i / 10, "start": 925851 + i, "days": [[i, 123]] * 7,  # noqa: E731
                        "closed": {mode: [i, 1234, i, 123] for mode in ("PAPER", "TESTNET")}}
    world.wait(30, lambda i: world.desk.state.update(pnl=moving(i)))
    assert world.heard() == []
    world.wait(8, lambda i: world.desk.state.update(pnl={**PNL, "closed": {**PNL["closed"], "PAPER": [9.0, 1235, 9.0, 124]}}))
    assert [m["pnl"]["closed"]["PAPER"][1] for m in world.heard()] == [1235]
    world.wait(8, lambda i: world.desk.state.update(pnl=None))                     # unknown for once
    assert len(world.heard()) <= 1


BOOKS = {"open": [["DOGE", "PAPER", -0.9]], "open_n": 1, "pnl": PNL}


def test_the_account_can_be_seen_while_zillers_is_closed(world):
    world.books = BOOKS
    world.pair().say({"k": "hello"})
    status, = world.heard()
    assert status["on"] == "closed" and {k: status[k] for k in BOOKS} == BOOKS


def test_an_open_zillers_is_asked_not_its_files(world):
    world.pair()
    world.books = BOOKS
    world.desk.open, world.desk.state = True, {**TRADING, "pnl": None}
    world.say({"k": "hello"})
    status, = world.heard()
    assert status["on"] == "trading" and status["pnl"] is None and status["open"] == TRADING["open"]


def test_moving_prices_cost_no_messages_while_zillers_is_closed(world):
    world.books = {**BOOKS}
    world.pair().say({"k": "hello"})
    assert world.heard()[-1]["pnl"] == PNL
    world.wait(30, lambda i: world.books.update(open=[["DOGE", "PAPER", i / 10]], pnl={**PNL, "open": i / 10}))
    assert world.heard() == []


def test_an_account_that_takes_long_to_read_is_sent_when_it_is_there(world):
    world.pair().say({"k": "hello"})
    assert world.heard()[-1]["pnl"] is None
    world.books = BOOKS
    world.wait(8)
    assert [m["pnl"] for m in world.heard()] == [PNL]


def test_a_removed_phone_is_told_and_cut_off(world):
    world.pair()
    world.auth.remove()
    world.link.step()
    assert [m["k"] for m in world.heard()] == ["gone"]
    assert world.relay.listening[world.channel + "-u"][1].is_set() and read_links(world.auth.key_file)["paired"] is None


def test_the_message_service_never_sees_anything_readable(world):
    p, s = world.scan()
    world.link.step()
    world.say({"k": "pair", "p": p, "s": s})
    world.auth.confirm_pairing()
    world.desk.open, world.desk.state = True, TRADING
    world.say({"k": "hello"})
    world.wait(1)
    world.do("stop")
    assert len(world.relay.sent) >= 3
    for topic, text in world.relay.sent:
        raw = text.encode() + unb64(text, 4096)
        for word in (b"PENGU", b"TESTNET", b"trading", b"status", b"Pixel", b"admin", b"zillers", b"ZILLERS"):
            assert word not in raw and word not in topic.encode()


def test_a_long_list_of_trades_still_fits_in_one_message(world):
    world.pair()
    world.desk.open = True
    world.desk.state = {**TRADING, "open": [[f"LONGCOINNAME{i}", "TESTNET", -1.23] for i in range(300)], "open_n": 300, "pnl": PNL}
    world.say({"k": "hello"})
    assert len(world.relay.sent[-1][1]) <= 4000
    status = world.heard()[-1]
    assert status["open_n"] == 300 and 10 <= len(status["open"]) < 300 and status["pnl"] == PNL


def test_a_dead_message_service_does_not_stop_the_program(world):
    world.pair()

    def broken(topic, text):
        raise OSError("no network")
    world.relay.publish = broken
    world.say({"k": "hello"})
    world.wait(5)


# ------------------------------------------------------------------------------------------------ the message service
class Reply:
    def __init__(self, lines, headers=None):
        self.lines, self.headers = lines, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self.lines)

    def read(self):
        return b"{}"


def test_it_listens_again_from_where_it_was_cut_off():
    asked, got, stop = [], [], threading.Event()
    line = lambda **e: json.dumps(e).encode() + b"\n"  # noqa: E731

    def opener(req, timeout):
        asked.append(req.full_url)
        if len(asked) == 1:
            return Reply([line(event="open"), line(event="message", id="m1", message="one"), b"not json\n", line(event="keepalive")])
        if len(asked) == 2:
            raise OSError("cut off")
        stop.set()
        return Reply([line(event="message", id="m2", message="two")])
    Relay("https://relay.example", opener=opener, pause=lambda s: None).listen("t-u", got.append, stop)
    assert got[0] == "one" and asked[0].startswith("https://relay.example/t-u/json?since=")
    assert asked[1].endswith("since=m1") and asked[2].endswith("since=m1")


def test_what_the_pc_sends_is_not_stored_and_names_nobody():
    sent = []

    def opener(req, timeout):
        sent.append(req)
        return Reply([])
    Relay("https://relay.example", opener=opener).publish("t-d", "sealed")
    head = {k.lower(): v for k, v in sent[0].header_items()}
    assert sent[0].full_url == "https://relay.example/t-d" and sent[0].data == b"sealed"
    assert head["cache"] == "no" and head["firebase"] == "no" and "zillers" not in head["user-agent"].lower()


def test_the_pc_waits_as_long_as_the_app_says():
    """The app never announces more than its longest pause (StateTest.kt), and the PC must accept that."""
    app = (Path(__file__).resolve().parents[1] / "phone_app/app/src/main/kotlin/online/zienorganisation/zillers/Remote.kt").read_text(encoding="utf-8")
    assert int(re.search(r"LONGEST_MS = ([0-9_]+)L", app)[1]) == LONGEST_S * 1000


def test_the_same_messages_work_on_the_phone():
    """phone_app reads this file too: what one side writes, the other must be able to read."""
    v = json.loads((Path(__file__).resolve().parents[1] / "phone_app/app/src/test/resources/vectors.json").read_text(encoding="utf-8"))
    up, down = box.keys(unb64(v["secret"]), v["channel"])
    assert (b64(up), b64(down)) == (v["up_key"], v["down_key"])
    assert box.unseal(up, "up", v["channel"], v["up_text"]) == v["up_body"]
    assert box.unseal(down, "down", v["channel"], v["down_text"]) == v["down_body"]
    assert box.seal(down, "down", v["channel"], v["down_body"], nonce=unb64(v["nonce"])) == v["down_text"]
    from cryptoscope.auth.phone import check_command, pair_number
    assert pair_number(unb64(v["phone_key"]), unb64(v["reveal"])) == v["pair_number"]
    assert check_command(v["command"], v["signature"], unb64(v["phone_key"]), v["command_body"]["t"]) == v["command_body"]


def test_the_program_reads_the_account_itself(tmp_path, monkeypatch):
    """What Windows starts, on a PC where ZILLERS never ran."""
    from cryptoscope.fx.rate_service import FxRateService
    from scripts import phone_link as program
    started = []
    monkeypatch.setattr(program, "ROOT", tmp_path)
    monkeypatch.setattr("cryptoscope.phone_link.only_one", lambda: True)
    monkeypatch.setattr(PhoneLink, "run", lambda self, stop: started.append(self))
    monkeypatch.setattr(FxRateService, "_fetch_locked", lambda self, now: False)   # no network in tests
    monkeypatch.setattr(logging.getLogger("zillers.phone_link"), "handlers", [])
    assert program.main() == 0
    books = started[0].books()
    assert books["open"] == [] and books["open_n"] == 0 and books["pnl"]["closed"] == {} and books["pnl"]["open"] == 0


def test_zillers_opens_like_a_double_click(tmp_path):
    from scripts.phone_link import open_zillers
    ran = []
    assert open_zillers(tmp_path, ran.append) is False and ran == []
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "ZILLERS.exe").write_bytes(b"")
    assert open_zillers(tmp_path, ran.append) is True
    assert ran == [["explorer.exe", str(tmp_path / "dist" / "ZILLERS.exe")]]       # never as a child of this program


def test_zillers_opens_from_the_folder_of_the_windows_download(tmp_path):
    """The release zip has ZILLERS.exe at the top of the folder; only a build from source puts it in dist."""
    from scripts.phone_link import open_zillers
    ran = []
    (tmp_path / "ZILLERS.exe").write_bytes(b"")
    assert open_zillers(tmp_path, ran.append) is True and ran == [["explorer.exe", str(tmp_path / "ZILLERS.exe")]]
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "ZILLERS.exe").write_bytes(b"")
    assert open_zillers(tmp_path, ran.append) is True and ran[-1] == ["explorer.exe", str(tmp_path / "dist" / "ZILLERS.exe")]
