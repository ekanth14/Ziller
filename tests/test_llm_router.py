"""Cloud + local LLM router (cryptoscope/llm). Offline: every cloud call goes to a fake transport, no keys are real."""
import json
import logging
from unittest.mock import patch

import pytest

from cryptoscope.llm import cloud_http, router as router_mod
from cryptoscope.llm.cloud_http import CloudHTTPError
from cryptoscope.llm.providers import PROVIDERS, api_key
from cryptoscope.llm.router import LLMRouter, RouterError, extract_json

SECRET = "sk-or-v1-TESTSECRET-0123456789abcdef"
VERDICT = {"bull_thesis": "trend up", "bear_thesis": "tight stop", "risk_verdict": "APPROVE", "conviction": 8,
           "consensus_action": "BUY", "reason": "aligned"}
OLLAMA_OK = {"done": True, "done_reason": "stop", "response": json.dumps(VERDICT)}


class FakeTransport:
    """Answers per provider: a dict body, or an exception instance to raise."""

    def __init__(self, **by_provider):
        self.by_provider, self.calls = by_provider, []

    def __call__(self, url, key, payload, timeout):
        name = next(n for n, p in PROVIDERS.items() if url.startswith(p.base_url))
        self.calls.append({"provider": name, "url": url, "key": key, "payload": payload, "timeout": timeout})
        ans = self.by_provider.get(name, CloudHTTPError(503))
        if isinstance(ans, BaseException):
            raise ans
        return ans


def body(text, model="m", tin=50, tout=20):
    return {"model": model, "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": tin, "completion_tokens": tout}}


def ollama_ok(remaining):
    return {"text": json.dumps(VERDICT), "model": "qwen3:8b"}


def test_no_keys_means_local_only_and_no_cloud_request():
    fake = FakeTransport()
    r = LLMRouter(transport=fake)
    out = r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)
    assert out["provider"] == "ollama" and out["model"] == "qwen3:8b"
    assert fake.calls == []
    assert all(a["outcome"] == "skipped: no API key" for a in out["attempts"])
    assert r.route("debate")[-1] == "ollama" and r.route("panel") == ["ollama"]


def test_debate_without_keys_is_the_old_local_debate():
    from cryptoscope.agents.consensus import DeliberationConsensusEngine
    with patch("cryptoscope.agents.consensus.post_json_deadline", return_value=OLLAMA_OK) as call:
        res = DeliberationConsensusEngine().deliberate_combined("ADAUSDT", "BUY", 1.0, 0.98, 1.04, model="m", timeout_sec=90)
    assert call.call_args.args[2] == 90 and call.call_args.args[1]["model"] == "m"
    assert res["verdict"] == "APPROVE" and res["model"] == "m" and not res["fallback_used"]


def test_cloud_first_when_a_key_is_set(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    fake = FakeTransport(openrouter=body(json.dumps(VERDICT), model="nvidia/nemotron-3-ultra-550b-a55b:free"))
    r = LLMRouter(transport=fake)
    local = []
    out = r.complete("debate", "s", "u", deadline_sec=30, ollama=lambda rem: local.append(rem))
    assert out["provider"] == "openrouter" and local == []
    call = fake.calls[0]
    assert call["key"] == SECRET and call["payload"]["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert call["payload"]["max_tokens"] >= 1024 and call["payload"]["reasoning"]["exclude"] is True
    today = next(p for p in r.status()["providers"] if p["provider"] == "openrouter")["today"]
    assert today["requests"] == 1 and today["tokens_in"] == 50 and today["tokens_out"] == 20


def test_rate_limited_provider_falls_back_and_cools_down(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    fake = FakeTransport(openrouter=CloudHTTPError(429, retry_after=120), groq=body(json.dumps(VERDICT)))
    r = LLMRouter(transport=fake)
    out = r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)
    assert out["provider"] == "groq"
    assert out["attempts"][0] == {"provider": "openrouter", "outcome": "HTTP 429"}
    # the next debate does not even try OpenRouter while it cools down
    out2 = r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)
    assert out2["provider"] == "groq" and out2["attempts"][0]["outcome"].startswith("skipped: cooling down")
    assert [c["provider"] for c in fake.calls] == ["openrouter", "groq", "groq"]
    st = next(p for p in r.status()["providers"] if p["provider"] == "openrouter")
    assert 100 <= st["cooldown_s"] <= 120 and st["last_error"] == "HTTP 429"


def test_every_cloud_failure_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    fake = FakeTransport(openrouter=TimeoutError(), gemini=body("Sure! I think you should buy."))   # no JSON
    out = LLMRouter(transport=fake).complete("debate", "s", "u", deadline_sec=60, ollama=ollama_ok)
    assert out["provider"] == "ollama"
    assert [a["outcome"] for a in out["attempts"] if not a["outcome"].startswith("skipped")] == ["timeout", "bad answer"]


def test_nothing_answers_raises_router_error(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")

    def dead(rem):
        raise ConnectionRefusedError()
    with pytest.raises(RouterError) as err:
        LLMRouter(transport=FakeTransport(groq=OSError())).complete("debate", "s", "u", deadline_sec=30, ollama=dead)
    assert "groq: transport error" in str(err.value) and "ollama: ConnectionRefusedError" in str(err.value)


def test_daily_request_budget_exhaustion(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    monkeypatch.setenv("ZILLERS_LLM_GROQ_RPD", "2")
    fake = FakeTransport(groq=body(json.dumps(VERDICT)))
    r = LLMRouter(transport=fake)
    for _ in range(2):
        assert r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)["provider"] == "groq"
    out = r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)
    assert out["provider"] == "ollama"
    assert {"provider": "groq", "outcome": "skipped: 2 requests/day budget used"} in out["attempts"]
    assert len(fake.calls) == 2


def test_token_and_minute_budgets(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    monkeypatch.setenv("ZILLERS_LLM_GROQ_TPD", "2000")
    fake = FakeTransport(groq=body(json.dumps(VERDICT), tin=900, tout=100))
    r = LLMRouter(transport=fake)
    assert r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)["provider"] == "groq"
    out = r.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)   # 1000 used + ~1040 estimated > 2000
    assert out["provider"] == "ollama" and "tokens/day budget used" in json.dumps(out["attempts"])

    monkeypatch.setenv("CEREBRAS_API_KEY", "csk-test")
    monkeypatch.setenv("ZILLERS_LLM_CEREBRAS_RPM", "1")
    monkeypatch.setenv("ZILLERS_LLM_CLOUD_ORDER", "cerebras")
    fake2 = FakeTransport(cerebras=body(json.dumps(VERDICT)))
    r2 = LLMRouter(transport=fake2)
    assert r2.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)["provider"] == "cerebras"
    out = r2.complete("debate", "s", "u", deadline_sec=30, ollama=ollama_ok)
    assert out["provider"] == "ollama" and "1 requests/min budget used" in json.dumps(out["attempts"])


def test_role_routes_and_explicit_route(monkeypatch):
    monkeypatch.setenv("ZILLERS_LLM_ROUTE_DEBATE", "ollama")
    monkeypatch.setenv("ZILLERS_LLM_ROUTE_RESEARCH", "gemini,groq,local")
    monkeypatch.setenv("ZILLERS_LLM_CLOUD_ORDER", "groq,nonsense,gemini")
    r = LLMRouter(transport=FakeTransport())
    assert r.route("debate") == ["ollama"]
    assert r.route("research") == ["gemini", "groq", "ollama"]
    monkeypatch.delenv("ZILLERS_LLM_ROUTE_DEBATE")
    assert r.route("debate") == ["groq", "gemini", "ollama"]


def test_deadline_is_shared_across_steps(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    monkeypatch.setenv("ZILLERS_LLM_CLOUD_ORDER", "groq")
    now = [0.0]

    class Slow(FakeTransport):
        def __call__(self, url, key, payload, timeout):
            now[0] += 28.5
            raise TimeoutError()
    seen = []
    r = LLMRouter(transport=Slow(), clock=lambda: now[0])
    r.complete("debate", "s", "u", deadline_sec=35, ollama=lambda rem: seen.append(rem) or {"text": "{}", "model": "q"})
    assert seen and abs(seen[0] - 6.5) < 1e-6          # local gets what the cloud attempt left, not a fresh 35 s


def test_key_rejected_is_not_retried_and_never_leaks(monkeypatch, caplog):
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    fake = FakeTransport(openrouter=CloudHTTPError(401))
    r = LLMRouter(transport=fake)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(RouterError) as err:
        r.complete("debate", "s", "u", deadline_sec=30, ollama=None)
    with pytest.raises(RouterError):
        r.complete("debate", "s", "u", deadline_sec=30, ollama=None)
    assert len(fake.calls) == 1                         # 6 h cooldown after a rejected key
    status = r.status()
    blob = json.dumps(status) + str(err.value) + caplog.text + r.ledger.path.read_text(encoding="utf-8")
    assert SECRET not in blob and "TESTSECRET" not in blob
    st = next(p for p in status["providers"] if p["provider"] == "openrouter")
    assert st["configured"] is True and st["key_env"] == "OPENROUTER_API_KEY" and "key rejected" in st["last_error"]


def test_consensus_parses_fenced_cloud_json_and_fails_closed(monkeypatch):
    from cryptoscope.agents.consensus import DeliberationConsensusEngine
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    fenced = "<think>hmm</think>\n```json\n" + json.dumps(VERDICT) + "\n```"
    monkeypatch.setattr(router_mod, "_ROUTER", LLMRouter(transport=FakeTransport(openrouter=body(fenced, model="nv"))))
    with patch("cryptoscope.agents.consensus.post_json_deadline") as local:
        res = DeliberationConsensusEngine().deliberate_combined("BTCUSDT", "BUY", 100, 95, 110, timeout_sec=30)
    assert local.call_count == 0
    assert res["verdict"] == "APPROVE" and res["model"] == "openrouter:nv" and not res["fallback_used"]

    # a cloud model that approves the opposite direction is still rejected by the same strict rules
    monkeypatch.setattr(router_mod, "_ROUTER", LLMRouter(transport=FakeTransport(
        openrouter=body(json.dumps({**VERDICT, "consensus_action": "SELL"})))))
    res = DeliberationConsensusEngine().deliberate_combined("BTCUSDT", "BUY", 100, 95, 110, timeout_sec=30)
    assert res["verdict"] == "REJECT" and res["action"] == "STAND_ASIDE"

    # cloud and local both down: fail closed
    monkeypatch.setattr(router_mod, "_ROUTER", LLMRouter(transport=FakeTransport(openrouter=CloudHTTPError(500))))
    with patch("cryptoscope.agents.consensus.post_json_deadline", side_effect=TimeoutError()), \
            patch("cryptoscope.agents.consensus.resolve_debate_model", return_value="qwen3:8b"):
        res = DeliberationConsensusEngine().deliberate_combined("BTCUSDT", "BUY", 100, 95, 110, timeout_sec=30)
    assert res["verdict"] == "REJECT" and res["fallback_used"] is True and res["model"] == "qwen3:8b"


def test_extract_json():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": {"b": 2}} done') == {"a": {"b": 2}}
    for bad in ("no json here", "[1, 2]", ""):
        with pytest.raises(ValueError):
            extract_json(bad)


def test_keys_from_dotenv_only_when_env_var_absent(monkeypatch, tmp_path):
    env = tmp_path / "keys.env"
    env.write_text("# comment\nGROQ_API_KEY='gsk-from-file'\nexport MISTRAL_API_KEY=m-file\nOTHER=x\n", encoding="utf-8")
    monkeypatch.setenv("ZILLERS_LLM_DOTENV", str(env))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    assert api_key(PROVIDERS["groq"]) == "gsk-from-file" and api_key(PROVIDERS["mistral"]) == "m-file"
    monkeypatch.setenv("GROQ_API_KEY", "")                     # present but blank (as in tests): no fallback
    assert api_key(PROVIDERS["groq"]) == ""


def test_cloud_transport_allow_list_and_key_on_stdin():
    for bad in ("http://openrouter.ai/api/v1/chat/completions", "https://evil.example/v1/chat/completions",
                "https://openrouter.ai/api/v1/chat/completions?x=1", "https://openrouter.ai/api/v1/models"):
        with pytest.raises(ValueError):
            cloud_http.check_url(bad)
    url = PROVIDERS["groq"].base_url + "/chat/completions"
    cloud_http.check_url(url)
    for bad in (0, -1, float("nan"), cloud_http.MAX_DEADLINE_SEC + 1):
        with pytest.raises(ValueError):
            cloud_http.post_chat(url, SECRET, {}, bad)
    with pytest.raises(ValueError):
        cloud_http.post_chat(url, "", {}, 5)

    seen = {}

    class FakeProc:
        returncode = 0

        def __init__(self, args, **kw):
            seen["args"], seen["env"] = args, kw["env"]

        def communicate(self, data=None, timeout=None):
            seen["stdin"] = data
            return json.dumps({"kind": "http", "status": 429, "retry_after": 7}).encode(), b""

        def poll(self):
            return 0
    with patch("cryptoscope.llm.cloud_http.subprocess.Popen", FakeProc):
        with pytest.raises(CloudHTTPError) as err:
            cloud_http.post_chat(url, SECRET, {"model": "x"}, 5)
    assert err.value.status == 429 and err.value.retry_after == 7 and SECRET not in str(err.value)
    assert SECRET not in json.dumps(seen["args"]) and SECRET not in json.dumps(seen["env"])
    assert SECRET in seen["stdin"].decode()


def test_panel_does_not_cache_ollama_being_down(monkeypatch):
    """START ALL starts Ollama, then lists models: a lookup that failed before Ollama was up must not stick."""
    import io
    from cryptoscope.desk import llm_panel as lp
    tags = {"models": [{"name": "qwen3:8b", "details": {"family": "qwen3", "parameter_size": "8.2B"}},
                       {"name": "nomic-embed-text:latest", "details": {"family": "nomic-bert", "parameter_size": "137M"}}]}
    up = [False]

    def fake_urlopen(req, timeout=None):
        if not up[0]:
            raise ConnectionRefusedError()
        return io.BytesIO(json.dumps(tags).encode())
    monkeypatch.setattr(lp, "urlopen", fake_urlopen)
    panel = lp.LLMPanel(host="http://127.0.0.1:11434")
    assert panel.local_models() == []
    up[0] = True
    assert panel.local_models() == ["qwen3:8b"]


def test_panel_cloud_members_are_opt_in(monkeypatch):
    from cryptoscope.desk.llm_panel import LLMPanel
    panel = LLMPanel(models=["qwen3:8b"])
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    assert panel.models() == ["qwen3:8b"]                      # key alone does not add panel members
    monkeypatch.setenv("ZILLERS_LLM_PANEL_CLOUD", "groq,gemini")
    assert panel.models() == ["qwen3:8b", "cloud:groq"]        # gemini has no key: left out
    assert panel.local_models() == ["qwen3:8b"]
    answer = body('{"action":"BUY","confidence":0.7,"reason":"momentum"}')
    monkeypatch.setattr(router_mod, "_ROUTER", LLMRouter(transport=FakeTransport(groq=answer)))
    res = panel._ask("cloud:groq", "facts")
    assert res["status"] == "ready" and res["action"] == "BUY" and res["model"] == "cloud:groq"
