"""Network path to api.telegram.org: IPv4 by default.

On this machine Windows resolves api.telegram.org to its IPv6 address first, and the IPv6 route drops connections:
a 2-minute probe (28 Nov 2026) saw 9 of 29 IPv6 connections time out or reset, against 0 of 29 over IPv4. Those drops
are the "Telegram could not connect: httpx.ConnectError" / "Network delivery failed" lines in the fleet logs. Every
Telegram call (the fleet's python-telegram-bot client and the dashboard's one-shot notify.py) therefore connects over
IPv4. ZILLERS_TELEGRAM_IPV4=0 goes back to the system's default address order.
"""
from __future__ import annotations

import http.client
import os
import socket
import ssl
import urllib.request


def prefer_ipv4() -> bool:
    return os.environ.get("ZILLERS_TELEGRAM_IPV4", "1") != "0"


def ptb_request(pool_size: int = 256):
    """A python-telegram-bot HTTPXRequest that connects over IPv4 and retries a failed connect twice
    (httpx retries only connection set-up, never a request that may have reached Telegram)."""
    import httpx
    from telegram.request import HTTPXRequest
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0", retries=2,
                                         limits=httpx.Limits(max_connections=pool_size))
    return HTTPXRequest(connection_pool_size=pool_size, httpx_kwargs={"transport": transport})


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        err: OSError = OSError(f"no IPv4 address for {self.host}")
        for *_, addr in socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM):
            try:
                sock = socket.create_connection(addr, self.timeout, self.source_address)
                break
            except OSError as exc:
                err = exc
        else:
            raise err
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_IPv4HTTPSConnection, req, context=ssl.create_default_context())


def urlopen(req, timeout: float = 10.0):
    """urllib.request.urlopen over IPv4 (or the system default when ZILLERS_TELEGRAM_IPV4=0)."""
    if not prefer_ipv4():
        return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - fixed Telegram host
    return urllib.request.build_opener(_IPv4HTTPSHandler()).open(req, timeout=timeout)
