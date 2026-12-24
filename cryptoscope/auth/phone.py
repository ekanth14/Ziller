"""The paired phone: which one it is, what it may do, and whether a command really came from it.

The phone's signing key never leaves its security chip and needs a fingerprint for every signature; this PC only knows the
public half. A command counts when that key signed it, it is at most two minutes old, and it was never used before. A phone
can start, stop and sign its owner in. It can never use LIVE, resume after a halt, change settings or pair another phone.

Pairing: the QR code carries a channel name, a secret for encrypting, and the hash of a random number the PC has already
picked. The phone answers with its public key. Only then does the PC reveal the random number, and both screens show six
digits made from the key and that number. Somebody who photographed the code cannot make their own key show the same digits.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlencode, urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from cryptoscope.auth.store import AuthStore

SIGNED = b"zillers-phone 1\n"           # in front of everything the phone signs: its key is good for nothing else
VALID_S = 120.0                         # commands, QR codes and sign-in requests
ACTIONS, MODES = {"start", "stop", "signin"}, {"PAPER", "TESTNET"}
MAX_BYTES = 1024
PROTECTED = os.name == "nt"             # Windows encrypts the key file for this Windows user


class PhoneRefused(Exception):
    """Why a phone's message does not count. The text is shown on the phone or on the PC."""


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: Any, limit: int = MAX_BYTES) -> bytes:
    if not isinstance(text, str) or not text or len(text) > limit * 4 // 3 + 4:
        raise PhoneRefused("Unreadable message")
    try:
        return base64.b64decode(text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        raise PhoneRefused("Unreadable message") from None


def pair_number(key: bytes, reveal: bytes) -> str:
    """The six digits both screens show while pairing."""
    return f"{int.from_bytes(hashlib.sha256(b'zillers-pair' + key + reveal).digest()[:8], 'big') % 1_000_000:06d}"


# ------------------------------------------------------------------------------- the file the phone link program reads
def _windows_crypt(raw: bytes, name: str) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]
    source, out = ctypes.create_string_buffer(raw, len(raw)), Blob()
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    if not call(ctypes.byref(Blob(len(raw), ctypes.addressof(source))), None, None, None, None, 1, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(out.data)


def write_links(path: Path, links: Dict[str, Any]) -> None:
    raw = json.dumps(links).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(path.name + ".new")
    fresh.touch(mode=0o600)
    fresh.write_bytes(_windows_crypt(raw, "CryptProtectData") if PROTECTED else raw)
    os.replace(fresh, path)


def read_links(path: Path) -> Dict[str, Any]:
    """{"paired": link or None, "pending": link or None}; a link is relay, channel, secret, key and expires_at."""
    empty = {"paired": None, "pending": None}
    try:
        raw = Path(path).read_bytes()
        return {**empty, **json.loads(_windows_crypt(raw, "CryptUnprotectData") if PROTECTED else raw)}
    except (OSError, ValueError):
        return empty


# --------------------------------------------------------------------------------------------------- checking messages
def _public_key(der: bytes) -> ec.EllipticCurvePublicKey:
    try:
        key = serialization.load_der_public_key(der)
    except Exception:
        key = None
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise PhoneRefused("Unreadable key")
    return key


def signed_body(payload: Any, signature: Any, key: bytes) -> Dict[str, Any]:
    """What the phone signed, once the signature is proven to be from `key`."""
    raw = unb64(payload)
    try:
        _public_key(key).verify(unb64(signature), SIGNED + raw, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise PhoneRefused("Wrong signature") from None
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise PhoneRefused("Unreadable message")
    if body.get("v") != 1:
        raise PhoneRefused("Unknown version of the app. Update it")
    return body


def check_command(payload: Any, signature: Any, key: bytes, now: float) -> Dict[str, Any]:
    """A command the phone may give, signed by `key` and fresh. Whether it was used before is for the caller to check."""
    body = signed_body(payload, signature, key)
    if body.get("a") not in ACTIONS:
        raise PhoneRefused("The phone cannot do that")
    if body["a"] == "start" and body.get("m") not in MODES:
        raise PhoneRefused("The phone cannot start that mode")
    t = body.get("t")
    if not isinstance(t, (int, float)) or not math.isfinite(t) or abs(now - t) > VALID_S:
        raise PhoneRefused("The command is too old. Try again")
    if not isinstance(body.get("n"), str) or not re.fullmatch(r"[\w-]{1,64}", body["n"], re.ASCII):
        raise PhoneRefused("The command has no valid number")
    return body


class PhoneAuth:
    def __init__(self, store: AuthStore, key_file: Path, clock: Callable[[], float] = time.time):
        self.store, self.key_file, self.clock = store, Path(key_file), clock
        self._lock = threading.RLock()
        self._pending: Optional[Dict[str, Any]] = None
        self._signin: Optional[Dict[str, Any]] = None
        self._db("""CREATE TABLE IF NOT EXISTS phones (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                    name TEXT NOT NULL, public_key TEXT NOT NULL, created_at REAL NOT NULL, last_used_at REAL, removed_at REAL)""")
        self._db("CREATE TABLE IF NOT EXISTS phone_commands (number TEXT PRIMARY KEY, used_at REAL NOT NULL)")

    def _db(self, *steps: Any) -> Any:
        """Run (sql, args) steps in one transaction; rows of the last one."""
        conn = self.store._get_connection()
        try:
            with conn:
                rows = []
                for step in steps:
                    sql, args = (step, ()) if isinstance(step, str) else step
                    rows = conn.execute(sql, args).fetchall()
                return rows
        finally:
            conn.close()

    # ------------------------------------------------------------------------------------------------- pairing
    def paired(self) -> Optional[Dict[str, Any]]:
        rows = self._db("SELECT p.* FROM phones p JOIN users u ON u.id = p.user_id "
                        "WHERE p.removed_at IS NULL AND u.role = 'admin' ORDER BY p.id DESC LIMIT 1")
        return dict(rows[0]) if rows else None

    def begin_pairing(self, user_id: int, relay: str) -> Dict[str, Any]:
        """A new QR code. The caller has checked the admin password."""
        parts = urlsplit(relay)
        if parts.scheme != "https" and parts.hostname not in {"127.0.0.1", "localhost"}:
            raise PhoneRefused("ZILLERS_PHONE_RELAY in .env must be an https address")
        with self._lock:
            reveal, expires = secrets.token_bytes(16), self.clock() + VALID_S
            link = {"relay": relay.rstrip("/"), "channel": "z" + secrets.token_urlsafe(18), "secret": b64(secrets.token_bytes(32)),
                    "key": None, "expires_at": expires}
            self._pending = {"user_id": user_id, "link": link, "reveal": reveal, "name": None, "expires_at": expires}
            write_links(self.key_file, {**read_links(self.key_file), "pending": link})
        code = {"r": link["relay"], "c": link["channel"], "k": link["secret"], "p": b64(hashlib.sha256(reveal).digest()[:16])}
        return {"uri": "zillers://pair?" + urlencode(code), "expires_at": expires}

    def _open_pairing(self) -> Dict[str, Any]:
        if self._pending and self.clock() > self._pending["expires_at"]:
            self.cancel_pairing()
        if not self._pending:
            raise PhoneRefused("The code has expired. Show a new one on the PC")
        return self._pending

    def offer(self, payload: Any, signature: Any) -> Dict[str, str]:
        """The phone's answer to the QR code. Returns the random number the phone needs for the six digits."""
        with self._lock:
            pending = self._open_pairing()
            try:
                claim = json.loads(unb64(payload))
                key = unb64(claim["key"])
            except (ValueError, KeyError, TypeError):
                raise PhoneRefused("Unreadable message") from None
            body = signed_body(payload, signature, key)
            if body.get("a") != "pair":
                raise PhoneRefused("Unreadable message")
            if pending["link"]["key"] not in (None, b64(key)):
                self.cancel_pairing()
                raise PhoneRefused("another phone answered the same code. Show a new one on the PC")
            if pending["link"]["key"] is None:
                pending["link"]["key"] = b64(key)
                pending["name"] = re.sub(r"[^\w .()-]", "", str(body.get("name") or ""))[:40].strip() or "Phone"
                pending["expires_at"] = self.clock() + VALID_S
            return {"reveal": b64(pending["reveal"])}

    def pairing(self) -> Optional[Dict[str, Any]]:
        """What the System page shows while a phone is being paired."""
        with self._lock:
            try:
                pending = self._open_pairing()
            except PhoneRefused:
                return None
            key = pending["link"]["key"]
            return {"number": pair_number(unb64(key), pending["reveal"]) if key else None, "name": pending["name"],
                    "expires_at": pending["expires_at"]}

    def confirm_pairing(self) -> Dict[str, Any]:
        """The admin saw the same six digits on both screens."""
        with self._lock:
            pending = self._open_pairing()
            if not pending["link"]["key"]:
                raise PhoneRefused("No phone has answered yet")
            now = self.clock()
            self._db(("UPDATE phones SET removed_at = ? WHERE removed_at IS NULL", (now,)),
                     ("INSERT INTO phones (user_id, name, public_key, created_at) VALUES (?, ?, ?, ?)",
                      (pending["user_id"], pending["name"], pending["link"]["key"], now)))
            write_links(self.key_file, {"paired": {**pending["link"], "expires_at": None}, "pending": None})
            self._pending = self._signin = None
            return self.paired()

    def cancel_pairing(self) -> None:
        with self._lock:
            self._pending = None
            write_links(self.key_file, {**read_links(self.key_file), "pending": None})

    def remove(self) -> None:
        with self._lock:
            self._db(("UPDATE phones SET removed_at = ? WHERE removed_at IS NULL", (self.clock(),)))
            self._signin = None
            write_links(self.key_file, {**read_links(self.key_file), "paired": None})

    # ------------------------------------------------------------------------------------------------ commands
    def accept(self, payload: Any, signature: Any) -> Dict[str, Any]:
        """The command, if it counts; it is used up from now on."""
        with self._lock:
            phone = self.paired()
            if not phone:
                raise PhoneRefused("This phone is not paired with this PC")
            now = self.clock()
            body = check_command(payload, signature, unb64(phone["public_key"]), now)
            try:
                self._db(("DELETE FROM phone_commands WHERE used_at < ?", (now - 86400,)),
                         ("INSERT INTO phone_commands VALUES (?, ?)", (body["n"], now)),
                         ("INSERT INTO auth_events (ts, event, user_id) VALUES (?, ?, ?)",
                          (now, "phone_" + "_".join(filter(None, [body["a"], str(body.get("m") or "").lower()])), phone["user_id"])),
                         ("UPDATE phones SET last_used_at = ? WHERE id = ?", (now, phone["id"])))
            except sqlite3.IntegrityError:
                raise PhoneRefused("This command was already used") from None
            return {**body, "user_id": phone["user_id"], "phone": phone["name"]}

    # ------------------------------------------------------------------------------------ signing in on the PC
    def ask_signin(self) -> Dict[str, Any]:
        """A browser on this PC asks. Only that browser gets the ticket; the phone and the PC show the two digits."""
        with self._lock:
            if not self.paired():
                raise PhoneRefused("A phone is not paired yet. Sign in with your password and pair it on the System page")
            ticket, number = secrets.token_urlsafe(32), secrets.randbelow(90) + 10
            self._signin = {"id": secrets.token_urlsafe(12), "ticket": hashlib.sha256(ticket.encode()).digest(), "number": number,
                            "expires_at": self.clock() + VALID_S, "user_id": None}
            return {"ticket": ticket, "number": number, "expires_at": self._signin["expires_at"]}

    def signin(self) -> Optional[Dict[str, Any]]:
        """The request the phone should show, if one is waiting."""
        with self._lock:
            s = self._signin
            if not s or s["user_id"] is not None or self.clock() > s["expires_at"]:
                return None
            return {"id": s["id"], "number": s["number"], "expires_at": s["expires_at"]}

    def approve_signin(self, command: Dict[str, Any]) -> None:
        with self._lock:
            s = self.signin()
            if not s or command.get("id") != s["id"] or command.get("num") != s["number"]:
                raise PhoneRefused("The sign-in request is gone. Ask again on the PC")
            self._signin["user_id"] = command["user_id"]

    def asked(self, ticket: Any) -> bool:
        """Whether the browser with this ticket still has an open request."""
        with self._lock:
            s = self._signin
            return bool(s and self.clock() <= s["expires_at"]
                        and hmac.compare_digest(hashlib.sha256(str(ticket).encode()).digest(), s["ticket"]))

    def collect_signin(self, ticket: Any) -> Optional[int]:
        """The user to sign in, once, for the browser that asked."""
        with self._lock:
            s = self._signin
            if not self.asked(ticket) or s["user_id"] is None:
                return None
            self._signin = None
            return s["user_id"]
