"""Release check: fill a fresh .env with a throwaway admin account, then sign in to the started dashboard.

  python packaging/smoke_test.py fill  <folder>/.env
  python packaging/smoke_test.py check <folder>/.env [--port 8900]
"""
from __future__ import annotations

import argparse
import json
import secrets
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def fill(env: Path) -> None:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name, value in (("ADMIN_EMAIL", "admin@example.com"), ("ADMIN_INITIAL_PASSWORD", secrets.token_urlsafe(18))):
        assert text.count(f"\n{name}=\n") == 1, name
        text = text.replace(f"\n{name}=\n", f"\n{name}={value}\n")
    env.write_text(text, encoding="utf-8")


def check(env: Path, port: int) -> None:
    settings = dict(line.split("=", 1) for line in env.read_text(encoding="utf-8").splitlines() if "=" in line)
    base = f"http://localhost:{port}"
    started = time.monotonic()
    while True:
        try:
            with urllib.request.urlopen(f"{base}/desk", timeout=5) as page:
                assert page.status == 200
            break
        except OSError:
            if time.monotonic() - started > 90:
                raise SystemExit(f"no answer on {base} after 90 seconds")
            time.sleep(1)
    waited = round(time.monotonic() - started)
    for path in ("/flow", "/flow.js"):
        with urllib.request.urlopen(base + path, timeout=30) as page:
            assert page.status == 200, path
    body = json.dumps({"email": settings["ADMIN_EMAIL"], "password": settings["ADMIN_INITIAL_PASSWORD"]}).encode()
    request = urllib.request.Request(f"{base}/api/auth/login", body, {"Content-Type": "application/json", "Origin": base})
    with urllib.request.urlopen(request, timeout=30) as answer:
        user = json.load(answer)["user"]
    assert user["role"] == "admin", user
    print(f"dashboard answered after {waited} s, the Flow page loads and the admin can sign in")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["fill", "check"])
    ap.add_argument("env", type=Path)
    ap.add_argument("--port", type=int, default=8900)
    args = ap.parse_args()
    fill(args.env) if args.step == "fill" else check(args.env, args.port)
