"""Fail fast on local services that are not running.

On Windows a TCP connect to a closed port on 127.0.0.1 is not refused at once: the stack retries the SYN and
gives up after about 2 s (4 s for "localhost", which tries ::1 and then 127.0.0.1). Every health check against
a stopped Ollama or model sidecar therefore blocked a dashboard thread for 2-4 s. A running local service
accepts in well under a millisecond, so a short connect probe tells the two apart without slowing the happy path.

Only loopback hosts are probed; anything else returns False (not known to be down) and the caller goes ahead.
"""
from __future__ import annotations

import os
import socket
from typing import Tuple
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
PROBE_S = 0.3
# No "remember it was down" cache on purpose: START ALL starts Ollama / the sidecar and checks them a moment
# later, and a remembered failure would report a service missing that has just come up.


def _host_port(url: str) -> Tuple[str, int]:
    u = urlsplit(url if "://" in url else "http://" + url)
    return (u.hostname or ""), (u.port or (443 if u.scheme == "https" else 80))


def local_down(url: str, timeout: float = PROBE_S) -> bool:
    """True when `url` points at this machine and nothing accepts on its port. ZILLERS_NETPROBE=0 turns it off."""
    host, port = _host_port(url)
    if host not in LOOPBACK or os.environ.get("ZILLERS_NETPROBE", "1") == "0":
        return False
    try:
        addrs = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        addrs = []
    for family, kind, proto, _name, addr in addrs:
        try:
            with socket.socket(family, kind, proto) as s:
                s.settimeout(timeout)
                s.connect(addr)
            return False
        except OSError:
            continue
    return True
