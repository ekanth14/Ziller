"""The paired phone: only its own fresh, unused, signed commands count, and only for start, stop and sign-in."""
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from cryptoscope.auth import phone
from cryptoscope.auth.phone import PhoneAuth, PhoneRefused
from cryptoscope.auth.store import AuthStore


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Pixel:
    """What the app does, in a few lines."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.spki = self.key.public_key().public_bytes(serialization.Encoding.DER,
                                                       serialization.PublicFormat.SubjectPublicKeyInfo)

    def sign(self, body, prefix=phone.SIGNED):
        raw = json.dumps(body).encode()
        return b64(raw), b64(self.key.sign(prefix + raw, ec.ECDSA(hashes.SHA256())))

    def scan(self, uri):
        q = parse_qs(urlsplit(uri).query)
        self.qr = {k: v[0] for k, v in q.items()}
        return self.sign({"v": 1, "a": "pair", "key": b64(self.spki), "name": "Pixel 9"})

    def number(self, reveal):
        assert b64(hashlib.sha256(unb64(reveal)).digest()[:16]) == self.qr["p"]    # the PC chose it before it saw the key
        return phone.pair_number(self.spki, unb64(reveal))

    def command(self, action, t, n="n1", **more):
        return self.sign({"v": 1, "a": action, "t": t, "n": n, **more})


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("INVITE_CODE", "i")
    store = AuthStore(tmp_path / "users.db")
    admin = store.create_user("admin@example.com", "correct horse battery 9", role="admin", invite_code="i")
    now = [1_000_000.0]
    return PhoneAuth(store, tmp_path / "phone_link.key", clock=lambda: now[0]), admin, now, store


def pair(auth, admin, pixel):
    offer = auth.offer(*pixel.scan(auth.begin_pairing(admin, "https://relay.example")["uri"]))
    assert auth.pairing()["number"] == pixel.number(offer["reveal"])
    return auth.confirm_pairing()


@pytest.fixture
def paired(world):
    auth, admin, now, store = world
    pixel = Pixel()
    pair(auth, admin, pixel)
    return auth, pixel, now, store, admin


# ----------------------------------------------------------------------------------------------------------- pairing
def test_both_screens_show_the_same_number_and_only_then_the_phone_counts(world):
    auth, admin, now, _ = world
    pixel = Pixel()
    begun = auth.begin_pairing(admin, "https://relay.example")
    assert auth.pairing() == {"number": None, "name": None, "expires_at": now[0] + 120}
    offer = auth.offer(*pixel.scan(begun["uri"]))
    assert len(auth.pairing()["number"]) == 6 and auth.pairing()["number"] == pixel.number(offer["reveal"])
    assert auth.paired() is None
    with pytest.raises(PhoneRefused):
        auth.accept(*pixel.command("start", now[0], m="PAPER"))                    # not confirmed on the PC yet
    assert auth.confirm_pairing()["name"] == "Pixel 9"
    assert auth.accept(*pixel.command("start", now[0], m="PAPER"))["a"] == "start" and auth.pairing() is None


def test_the_code_works_for_two_minutes_and_for_one_phone(world):
    auth, admin, now, _ = world
    first, second = Pixel(), Pixel()
    uri = auth.begin_pairing(admin, "https://relay.example")["uri"]
    auth.offer(*first.scan(uri))
    with pytest.raises(PhoneRefused, match="another phone"):
        auth.offer(*second.scan(uri))
    assert auth.pairing() is None                                                  # two phones answered: start again
    with pytest.raises(PhoneRefused):
        auth.confirm_pairing()
    uri = auth.begin_pairing(admin, "https://relay.example")["uri"]
    now[0] += 121
    with pytest.raises(PhoneRefused):
        auth.offer(*first.scan(uri))


def test_the_same_offer_twice_is_the_same_phone(world):
    auth, admin, _, _ = world
    pixel = Pixel()
    offer = pixel.scan(auth.begin_pairing(admin, "https://relay.example")["uri"])
    assert auth.offer(*offer) == auth.offer(*offer)                                # the relay may deliver a message twice


def test_a_phone_must_hold_the_key_it_offers(world):
    auth, admin, _, _ = world
    pixel, other = Pixel(), Pixel()
    pixel.scan(auth.begin_pairing(admin, "https://relay.example")["uri"])
    with pytest.raises(PhoneRefused):
        auth.offer(*other.sign({"v": 1, "a": "pair", "key": b64(pixel.spki), "name": "x"}))


def test_the_key_file_is_unreadable_and_the_accounts_never_hold_the_secret(world, tmp_path):
    auth, admin, _, _ = world
    pixel = Pixel()
    pair(auth, admin, pixel)
    secret, raw = pixel.qr["k"], (tmp_path / "phone_link.key").read_bytes()
    if phone.PROTECTED:                                                            # Windows encrypts it for this user
        assert secret.encode() not in raw and pixel.qr["c"].encode() not in raw
    assert secret.encode() not in (tmp_path / "users.db").read_bytes()
    links = phone.read_links(tmp_path / "phone_link.key")
    assert links["paired"]["secret"] == secret and links["pending"] is None


def test_a_new_phone_replaces_the_old_one_only_after_the_number_was_confirmed(paired):
    auth, old, now, _, admin = paired
    new = Pixel()
    offer = new.scan(auth.begin_pairing(admin, "https://relay.example")["uri"])
    auth.offer(*offer)
    assert auth.accept(*old.command("stop", now[0], n="a"))["a"] == "stop"
    auth.confirm_pairing()
    with pytest.raises(PhoneRefused):
        auth.accept(*old.command("stop", now[0], n="b"))
    assert auth.accept(*new.command("stop", now[0], n="c"))["a"] == "stop"


def test_removing_the_phone_blocks_it_at_once(paired, tmp_path):
    auth, pixel, now, _, _ = paired
    auth.remove()
    assert auth.paired() is None and phone.read_links(tmp_path / "phone_link.key")["paired"] is None
    with pytest.raises(PhoneRefused, match="not paired"):
        auth.accept(*pixel.command("stop", now[0]))


# ---------------------------------------------------------------------------------------------------------- commands
@pytest.mark.parametrize("change, why", [
    (dict(a="resume"), "cannot"), (dict(a="pair"), "cannot"), (dict(a="settings"), "cannot"), (dict(m="LIVE"), "mode"),
    (dict(m=None), "mode"), (dict(v=2), "version"), (dict(t=1_000_000.0 - 121), "old"), (dict(t=1_000_000.0 + 121), "old"),
    (dict(t="now"), "old"), (dict(t=float("nan")), "old"), (dict(n=""), "number"), (dict(n="x" * 65), "number"), (dict(n=5), "number")])
def test_what_the_phone_can_never_do(paired, change, why):
    auth, pixel, now, _, _ = paired
    body = {"v": 1, "a": "start", "m": "PAPER", "t": now[0], "n": "n1", **change}
    with pytest.raises(PhoneRefused, match=why):
        auth.accept(*pixel.sign(body))


def test_a_command_counts_once_even_after_a_restart(paired):
    auth, pixel, now, store, _ = paired
    cmd = pixel.command("start", now[0], m="TESTNET")
    assert auth.accept(*cmd)["m"] == "TESTNET"
    with pytest.raises(PhoneRefused, match="already"):
        auth.accept(*cmd)
    with pytest.raises(PhoneRefused, match="already"):
        PhoneAuth(store, auth.key_file, clock=lambda: now[0]).accept(*cmd)


def test_wrong_signatures_are_refused(paired):
    auth, pixel, now, _, _ = paired
    body, sig = pixel.command("start", now[0], m="PAPER")
    for bad in [(body, Pixel().command("start", now[0], m="PAPER")[1]), (pixel.command("start", now[0], m="TESTNET")[0], sig),
                (body, ""), (body, "!!"), ("", sig), (body + "A" * 4000, sig),
                pixel.sign({"v": 1, "a": "stop", "t": now[0], "n": "n2"}, prefix=b"")]:
        with pytest.raises(PhoneRefused):
            auth.accept(*bad)
    assert auth.accept(body, sig)["m"] == "PAPER"                                  # and none of them used up the real one


# ------------------------------------------------------------------------------------------------- signing in on the PC
def test_the_phone_signs_its_owner_in_once_and_only_in_the_browser_that_asked(paired):
    auth, pixel, now, _, admin = paired
    asked = auth.ask_signin()
    assert 10 <= asked["number"] <= 99 and auth.signin()["number"] == asked["number"]
    assert auth.collect_signin(asked["ticket"]) is None                            # not approved yet
    cmd = auth.accept(*pixel.command("signin", now[0], id=auth.signin()["id"], num=asked["number"]))
    auth.approve_signin(cmd)
    assert auth.collect_signin("something else") is None and auth.collect_signin(cmd["id"]) is None
    assert auth.collect_signin(asked["ticket"]) == admin
    assert auth.collect_signin(asked["ticket"]) is None


def test_a_sign_in_needs_the_right_request_and_number_in_time(paired):
    auth, pixel, now, _, _ = paired
    asked = auth.ask_signin()
    good = auth.signin()["id"]
    for i, (rid, num) in enumerate([(good, asked["number"] % 90 + 10 + (asked["number"] % 90 + 10 == asked["number"])), ("other", asked["number"])]):
        with pytest.raises(PhoneRefused):
            auth.approve_signin(auth.accept(*pixel.command("signin", now[0], n=f"s{i}", id=rid, num=num)))
    now[0] += 121
    assert auth.signin() is None
    with pytest.raises(PhoneRefused):
        auth.approve_signin(auth.accept(*pixel.command("signin", now[0], n="s9", id=good, num=asked["number"])))
    assert auth.collect_signin(asked["ticket"]) is None


def test_without_a_phone_nobody_can_ask(world):
    with pytest.raises(PhoneRefused, match="not paired"):
        world[0].ask_signin()


def test_if_the_owner_is_no_longer_admin_the_phone_is_worth_nothing(paired):
    import sqlite3
    auth, pixel, now, store, admin = paired
    with sqlite3.connect(store.db_path) as db:
        db.execute("UPDATE users SET role='user' WHERE id=?", (admin,))
    db.close()
    with pytest.raises(PhoneRefused):
        auth.accept(*pixel.command("start", now[0], m="PAPER"))

