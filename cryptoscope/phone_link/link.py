"""Waits for the paired phone, opens ZILLERS for a signed start, passes commands on, and tells the app how things stand."""
from __future__ import annotations

import json
import logging
import queue
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cryptoscope.auth.phone import VALID_S, PhoneRefused, check_command, read_links, signed_body, unb64
from cryptoscope.phone_link import box

log = logging.getLogger("zillers.phone_link")
SEND_EVERY_S = 4.0          # progress; the message service allows 250 messages a day
ANSWER_EVERY_S = 1.0        # answers to the phone itself
HELLO_S, LONGEST_S = 120, 900               # while it is on screen the app says hello again after two to fifteen minutes
LATE_S = 30                                 # and may be a little late


class Desk:
    """The ZILLERS dashboard on this PC."""

    def __init__(self, port: int = 8900):
        self.port, self.base = port, f"http://127.0.0.1:{port}/api/phone/"

    def _call(self, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 10) -> Dict[str, Any]:
        data = None if body is None else json.dumps(body).encode()
        try:
            with urlopen(Request(self.base + path, data=data, headers={"Content-Type": "application/json"}), timeout=timeout) as r:
                return json.loads(r.read())
        except HTTPError as exc:                # a refusal comes with its reason
            return {"ok": False, "why": str(json.loads(exc.read()).get("error") or exc.code)}

    def status(self) -> Optional[Dict[str, Any]]:
        """How ZILLERS stands, None while it is closed."""
        try:
            # Windows takes two seconds to refuse a closed port, an open one answers at once.
            socket.create_connection(("127.0.0.1", self.port), timeout=0.4).close()
            state = self._call("state", timeout=4)
            return state if "on" in state else None
        except (OSError, ValueError):
            return None

    def _ask(self, path: str, payload: Any, signature: Any) -> Dict[str, Any]:
        try:
            return self._call(path, {"p": payload, "s": signature}, timeout=30)
        except (OSError, ValueError):
            return {"ok": False, "why": "ZILLERS did not answer on the PC"}

    def offer(self, payload: Any, signature: Any) -> Dict[str, Any]:
        return self._ask("offer", payload, signature)

    def do(self, payload: Any, signature: Any) -> Dict[str, Any]:
        return self._ask("do", payload, signature)


@dataclass
class Phone:
    link: Dict[str, Any]
    paired: bool
    up: bytes = b""
    down: bytes = b""
    stop: threading.Event = field(default_factory=threading.Event)
    app_open_until: float = 0.0
    answer: bool = False                        # the phone waits for a status
    sent_at: float = 0.0
    told: str = ""
    last: Optional[Dict[str, Any]] = None       # what became of the last command
    waiting: Optional[Dict[str, Any]] = None    # a start, until ZILLERS is open
    done: Dict[str, float] = field(default_factory=dict)


class PhoneLink:
    def __init__(self, key_file: Path, desk: Any, open_app: Callable[[], bool], relay: Callable[[str], Any],
                 books: Callable[[], Dict[str, Any]], clock: Callable[[], float] = time.time):
        self.key_file, self.desk, self.open_app, self.relay = Path(key_file), desk, open_app, relay
        self.books, self.clock = books, clock           # books: the account while ZILLERS is closed
        self.phones: Dict[str, Phone] = {}
        self._stamp: Any = None
        self._inbox: "queue.Queue" = queue.Queue()
        self._news = threading.Event()

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("the phone link goes on after an error")
            self._news.wait(1.0 if any(self._busy(p) for p in self.phones.values()) else 2.0)
            self._news.clear()

    def step(self) -> None:
        """One turn: new or removed phones, their messages, a start that waits for ZILLERS, and news for the app."""
        self._read_key_file()
        while True:
            try:
                channel, text = self._inbox.get_nowait()
            except queue.Empty:
                break
            if channel in self.phones:
                self._read(self.phones[channel], text)
        for phone in list(self.phones.values()):
            if self._busy(phone):
                self._tell(phone)

    def _busy(self, phone: Phone) -> bool:
        return phone.paired and (phone.waiting is not None or self.clock() < phone.app_open_until)

    # ------------------------------------------------------------------------------------------- which phones there are
    def _read_key_file(self) -> None:
        try:
            stamp = self.key_file.stat().st_mtime_ns
        except OSError:
            stamp = None
        waiting = any(not p.paired for p in self.phones.values())
        if stamp == self._stamp and not waiting:
            return
        self._stamp = stamp
        links, now = read_links(self.key_file), self.clock()
        wanted = {}
        if links["pending"] and now <= links["pending"]["expires_at"] + VALID_S + 10:      # the code, then the six digits
            wanted[links["pending"]["channel"]] = (links["pending"], False)
        if links["paired"]:
            wanted[links["paired"]["channel"]] = (links["paired"], True)
        for channel in [c for c in self.phones if c not in wanted]:
            phone = self.phones.pop(channel)
            self._send(phone, {"k": "gone"})
            phone.stop.set()
        for channel, (link, paired) in wanted.items():
            if channel not in self.phones:
                self._listen(channel, Phone(link, paired, *box.keys(unb64(link["secret"]), channel)))
            phone = self.phones[channel]
            if paired and not phone.paired:
                phone.link, phone.paired, phone.app_open_until, phone.answer = link, True, now + HELLO_S + LATE_S, True
                self._send(phone, {"k": "paired"})

    def _listen(self, channel: str, phone: Phone) -> None:
        self.phones[channel] = phone

        def on_message(text: str) -> None:
            self._inbox.put((channel, text))
            self._news.set()
        threading.Thread(target=self.relay(phone.link["relay"]).listen, args=(channel + "-u", on_message, phone.stop),
                         daemon=True, name="phone-listen").start()

    # ------------------------------------------------------------------------------------------------------- messages
    def _read(self, phone: Phone, text: str) -> None:
        try:
            body = box.unseal(phone.up, "up", phone.link["channel"], text)
        except box.Unreadable:
            return
        silent = body.get("s")                  # for so many seconds the app will not say anything
        if type(silent) is not int or not HELLO_S <= silent <= LONGEST_S:
            silent = HELLO_S
        phone.app_open_until = max(phone.app_open_until, self.clock() + silent + LATE_S)
        kind = body.get("k")
        if kind == "hello":
            phone.answer = True
        elif kind == "pair" and phone.paired:
            try:                                # its screen was off when the numbers were confirmed
                signed_body(body.get("p"), body.get("s"), unb64(phone.link["key"]))
            except PhoneRefused:
                return
            self._send(phone, {"k": "paired"})
            phone.answer = True
        elif kind == "pair":
            got = self.desk.offer(body.get("p"), body.get("s"))
            self._send(phone, {"k": "pair", "r": got["reveal"]} if got.get("ok") else {"k": "gone", "why": got.get("why")})
        elif kind == "do" and phone.paired:
            self._command(phone, body)

    def _command(self, phone: Phone, body: Dict[str, Any]) -> None:
        now, number = self.clock(), body.get("n")
        phone.done = {n: t for n, t in phone.done.items() if now - t < 3 * VALID_S}
        if not isinstance(number, str) or not re.fullmatch(r"[\w-]{1,64}", number, re.ASCII) or number in phone.done:
            return                              # unreadable, or the message service delivered it twice
        phone.done[number] = now
        try:
            # The dashboard checks all of this again. Here it keeps anything else from opening ZILLERS.
            command = check_command(body.get("p"), body.get("s"), unb64(phone.link["key"]), now)
        except PhoneRefused as why:
            return self._result(phone, number, False, str(why))
        phone.waiting = None
        if self.desk.status() is not None:
            return self._pass_on(phone, number, body)
        if command["a"] != "start":
            return self._result(phone, number, False, "ZILLERS is closed on the PC")
        if not self.open_app():
            return self._result(phone, number, False, "ZILLERS.exe is missing on the PC")
        log.info("opening ZILLERS for a start from the phone")
        phone.last, phone.answer = None, True
        phone.waiting = {"number": number, "body": body, "mode": command["m"], "until": command["t"] + VALID_S - 5}

    def _pass_on(self, phone: Phone, number: str, body: Dict[str, Any]) -> None:
        got = self.desk.do(body.get("p"), body.get("s"))
        self._result(phone, number, bool(got.get("ok")), str(got.get("why") or ""))

    def _result(self, phone: Phone, number: str, ok: bool, why: str) -> None:
        log.info("command from the phone: %s%s", "done" if ok else "refused", f" ({why})" if why else "")
        phone.waiting, phone.last, phone.answer = None, {"n": number, "ok": ok, "why": why[:200]}, True

    # ------------------------------------------------------------------------------------------------- news for the app
    def _tell(self, phone: Phone) -> None:
        now, state = self.clock(), self.desk.status()
        if phone.waiting and state is not None:
            self._pass_on(phone, phone.waiting["number"], phone.waiting["body"])
            state = self.desk.status()
        elif phone.waiting and now > phone.waiting["until"]:
            self._result(phone, phone.waiting["number"], False, "ZILLERS did not open on the PC")
        if state is None:
            state = {"on": "opening", "mode": phone.waiting["mode"]} if phone.waiting else {"on": "closed", **self.books()}
        # A profit that moves is no news; trades that open or close are.
        closed = sum(book[1] for book in (state.get("pnl") or {}).get("closed", {}).values())
        news = json.dumps({**state, "open": [row[:2] for row in state.get("open") or []], "pnl": closed, "last": phone.last}, sort_keys=True)
        if not phone.answer and news == phone.told:
            return
        if now - phone.sent_at < (ANSWER_EVERY_S if phone.answer else SEND_EVERY_S):
            return
        phone.told, phone.answer = news, False
        self._send(phone, {"k": "status", **state, "last": phone.last})

    def _send(self, phone: Phone, body: Dict[str, Any]) -> None:
        now = self.clock()
        phone.sent_at, body = now, {**body, "t": round(now, 3)}
        text = box.seal(phone.down, "down", phone.link["channel"], body)
        while len(text) > box.MAX_TEXT and body.get("open"):
            body = {**body, "open": body["open"][: len(body["open"]) * 3 // 4]}
            text = box.seal(phone.down, "down", phone.link["channel"], body)
        try:
            self.relay(phone.link["relay"]).publish(phone.link["channel"] + "-d", text)
        except Exception as exc:
            log.warning("could not reach the phone: %s", type(exc).__name__)
