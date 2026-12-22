"""The Docker files and .env.example must match what the code does.

Found on 2026-12-22: the server ignored HOST and always listened on 127.0.0.1, so the published Docker port reached
nothing; the compose file asked for open sign-up without its override and never passed ADMIN_EMAIL, so it could not
start; it kept /app/data while the databases (and the emergency halt) are in /app/work; and .env.example offered risk
limits that no code reads.
"""
import re
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from cryptoscope.dashboard import __main__ as dashboard
from cryptoscope.security.config import validate_startup

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")


def _env_names():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    return [line.split("=", 1)[0].strip() for line in lines if "=" in line and not line.startswith("#")]


def _compose_environment(settings):
    """The `environment:` list of the app's service, with ${NAME:-default} and ${NAME:?message} filled in."""
    app = COMPOSE.split("\n  ollama:")[0]
    result = {}
    for name, value in re.findall(r"^\s+- ([A-Z_]+)=(.*)$", app, re.M):
        ref = re.fullmatch(r"\$\{([A-Z_]+)(?::([-?])(.*))?\}", value)
        if ref:
            value = settings.get(ref[1], "")
            if not value and ref[2] == "?":
                raise ValueError(f"{ref[1]} is required")
            value = value or (ref[3] if ref[2] == "-" else "")
        result[name] = value
    return result


@pytest.mark.parametrize("argv, host", [([], "127.0.0.1"), (["--host", "127.0.0.2"], "127.0.0.2")])
def test_server_listens_on_this_computer_unless_told_otherwise(monkeypatch, argv, host):
    monkeypatch.setenv("HOST", "0.0.0.0")  # some shells set HOST; it must never open the server to the network
    args = dashboard.argument_parser().parse_args([*argv, "--port", "0"])
    server = dashboard.make_server(args, BaseHTTPRequestHandler)
    try:
        assert server.server_address[0] == host
    finally:
        server.server_close()


def test_container_listens_beyond_itself_but_is_published_to_this_computer_only():
    assert re.search(r'ENTRYPOINT .*"--host", "0\.0\.0\.0"', DOCKERFILE)
    ports = re.findall(r'^\s+- "([\d.:]+:\d+)"$', COMPOSE, re.M)
    assert ports == ["127.0.0.1:8900:8900"]


def test_compose_defaults_pass_the_startup_checks():
    env = _compose_environment({"ADMIN_EMAIL": "admin@example.com", "ADMIN_INITIAL_PASSWORD": "x" * 16})
    validate_startup(environment=env)
    assert env["ADMIN_EMAIL"] == "admin@example.com"
    assert not env.get("INVITE_CODE"), "a default invite code in a public repository lets anyone sign up"


@pytest.mark.parametrize("missing", ["ADMIN_EMAIL", "ADMIN_INITIAL_PASSWORD"])
def test_compose_names_a_missing_admin_setting(missing):
    settings = {"ADMIN_EMAIL": "admin@example.com", "ADMIN_INITIAL_PASSWORD": "x" * 16}
    del settings[missing]
    with pytest.raises(ValueError, match=missing):
        _compose_environment(settings)


def test_compose_keeps_the_databases_and_the_emergency_halt():
    assert re.search(r"^\s+- \w+:/app/work$", COMPOSE, re.M)


def test_env_example_has_every_required_setting():
    assert {"ADMIN_EMAIL", "ADMIN_INITIAL_PASSWORD"} <= set(_env_names())


def test_every_setting_in_env_example_is_read_by_the_code():
    files = [p for d in ("cryptoscope", "core") for p in (ROOT / d).rglob("*.py") if "tests" not in p.parts]
    code = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files)
    # cryptoscope/llm builds these names from the provider or role: <NAME>_MODEL, ZILLERS_LLM_<NAME>_RPD, ..._ROUTE_<ROLE>
    built = re.compile(r"(OPENROUTER|GROQ|GEMINI|CEREBRAS|NVIDIA|MISTRAL)_MODEL|ZILLERS_LLM_[A-Z]+_RPD|ZILLERS_LLM_ROUTE_[A-Z]+")
    unread = [n for n in _env_names() if not built.fullmatch(n) and not re.search(rf"[\"']{n}[\"']", code)]
    assert unread == []


def test_image_contains_the_folders_the_dashboard_opens_at_start():
    copied = set(re.findall(r"^COPY (?:--\S+ )*([\w.]+) \./", DOCKERFILE, re.M))
    assert {"cryptoscope", "core", "config"} <= copied  # config/research.json is read before the server starts
