"""ntfy (https://ntfy.sh, or your own): send a text to a topic, and listen to one. No account, no open port."""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

log = logging.getLogger("zillers.phone_link")
AGENT = {"User-Agent": "phone-link/1"}


class Relay:
    def __init__(self, base: str, opener=urlopen, pause: Callable[[float], None] = time.sleep):
        self.base, self.opener, self.pause = base.rstrip("/"), opener, pause

    def publish(self, topic: str, text: str) -> None:
        """Only for whoever listens right now: not stored, not passed on to Google's push service."""
        head = {**AGENT, "Cache": "no", "Firebase": "no", "Content-Type": "text/plain"}
        with self.opener(Request(f"{self.base}/{topic}", data=text.encode(), headers=head), timeout=15) as r:
            r.read()

    def listen(self, topic: str, on_message: Callable[[str], None], stop: threading.Event) -> None:
        """Hand over every message until `stop` is set. A lost connection continues after the last message received."""
        since, wait = "2m", 2.0                 # commands older than two minutes do not count anyway
        while not stop.is_set():
            try:
                # The service sends a sign of life every 45 s; 100 s of silence means the connection is dead (after sleep).
                with self.opener(Request(f"{self.base}/{topic}/json?since={since}", headers=AGENT), timeout=100) as r:
                    for line in r:
                        if stop.is_set():
                            return
                        wait = 2.0
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if event.get("event") == "message":
                            since = event.get("id") or since
                            on_message(event.get("message") or "")
            except Exception as exc:
                log.info("message service: %s", type(exc).__name__)
                wait = max(wait, 60.0) if isinstance(exc, HTTPError) and exc.code == 429 else wait
            if not stop.is_set():
                self.pause(wait)
                wait = min(60.0, wait * 2)
