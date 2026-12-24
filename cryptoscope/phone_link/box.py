"""Sealed messages: AES-256-GCM, one key per direction, made from the secret in the QR code (HKDF-SHA256).

Text on the wire: base64url( 1 | 12-byte nonce | ciphertext and tag ). The direction and the channel are part of the seal, so
a message cannot be sent back or moved to another channel. phone_app has the same code in Kotlin (Box.kt)."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional, Tuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from cryptoscope.auth.phone import PhoneRefused, b64, unb64

MAX_TEXT = 4000             # the message service takes 4,096 bytes


class Unreadable(Exception):
    """Not sealed by the other end."""


def keys(secret: bytes, channel: str) -> Tuple[bytes, bytes]:
    """(phone to PC, PC to phone)"""
    return tuple(HKDF(hashes.SHA256(), 32, salt=channel.encode(), info=b"zillers-phone 1 " + way).derive(secret)
                 for way in (b"up", b"down"))


def _about(way: str, channel: str) -> bytes:
    return f"zillers-phone 1|{way}|{channel}".encode()


def seal(key: bytes, way: str, channel: str, body: Dict[str, Any], nonce: Optional[bytes] = None) -> str:
    nonce = nonce or os.urandom(12)
    plain = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    return b64(b"\x01" + nonce + AESGCM(key).encrypt(nonce, plain, _about(way, channel)))


def unseal(key: bytes, way: str, channel: str, text: Any) -> Dict[str, Any]:
    try:
        raw = unb64(text, MAX_TEXT)
        if raw[:1] != b"\x01":
            raise Unreadable
        body = json.loads(AESGCM(key).decrypt(raw[1:13], raw[13:], _about(way, channel)))
    except (PhoneRefused, InvalidTag, ValueError):
        raise Unreadable from None
    if not isinstance(body, dict):
        raise Unreadable
    return body
