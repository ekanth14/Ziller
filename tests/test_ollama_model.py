"""Gemma 4 retired for Qwen3 8B, and START ALL starts Ollama when it is not running (5 Dec 2026)."""
import io
import json

import pytest

from cryptoscope.providers import ollama_model as om


def test_retired_names_map_to_qwen_and_others_are_kept(monkeypatch):
    for name in ("gemma4:12b", "gemma4-quant:12b", "GEMMA4:12b", "laya-crypto", "laya-quant:latest", "laya"):
        assert om.chat_model(name) == "qwen3:8b", name
    assert om.chat_model("qwen3:14b") == "qwen3:14b"
    assert om.chat_model("", fallback="x:1b") == "x:1b"
    monkeypatch.setenv("OLLAMA_MODEL", "gemma4:12b")                 # the .env value on the owner's machine
    assert om.configured_chat_model() == "qwen3:8b"
    monkeypatch.delenv("OLLAMA_MODEL")
    assert om.configured_chat_model("cfg:1b") == "cfg:1b"


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_debate_model_is_qwen_even_with_gemma_in_env_and_ollama_down(monkeypatch):
    """The START ALL failure: Ollama down, so nothing to check against, and the label said gemma4:12b."""
    from cryptoscope.agents import consensus

    def down(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr("urllib.request.urlopen", down)
    monkeypatch.setattr(consensus, "_RESOLVED_MODEL", None)
    monkeypatch.delenv("OLLAMA_DEBATE_MODEL", raising=False)
    monkeypatch.setenv("OLLAMA_MODEL", "gemma4:12b")
    assert consensus.resolve_debate_model() == "qwen3:8b"
    monkeypatch.setenv("OLLAMA_DEBATE_MODEL", "gemma4:12b")
    assert consensus.resolve_debate_model() == "qwen3:8b"

    tags = {"models": [{"name": "nomic-embed-text:latest", "details": {"family": "nomic-bert"}},
                       {"name": "qwen3:8b", "details": {"family": "qwen3"}},
                       {"name": "laya:latest", "details": {"family": "modern-bert"}}]}   # what this machine has
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Resp(json.dumps(tags).encode()))
    monkeypatch.setattr(consensus, "_RESOLVED_MODEL", None)
    assert consensus.resolve_debate_model() == "qwen3:8b"


def test_laya_provider_and_autotrader_ask_for_qwen(monkeypatch):
    from cryptoscope.providers.laya import LayaProvider
    monkeypatch.setenv("OLLAMA_MODEL", "gemma4:12b")
    cfg = {"model": "gemma4:12b", "ollama_url": "http://127.0.0.1:11434", "model_timeout_seconds": 10,
           "model_max_output_tokens": 100, "model_thinking": False}
    assert LayaProvider(cfg).model == "qwen3:8b"
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:14b")
    assert LayaProvider(cfg).model == "qwen3:14b"


def test_start_ollama_only_for_this_machine_and_only_when_down(monkeypatch):
    launched = []
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: launched.append((cmd, kw)))
    # another machine: never launched
    assert om.start_ollama("http://10.0.0.5:11434", launch=lambda: ["ollama", "serve"], answers=lambda h: False) is False
    # already up: nothing to do
    assert om.start_ollama("http://127.0.0.1:11434", launch=lambda: ["ollama", "serve"], answers=lambda h: True) is False
    assert launched == []

    state = {"n": 0}

    def answers(_h):
        state["n"] += 1
        return state["n"] > 2                                             # down, then up after the launch
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "should-not-leak")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "should-not-leak")
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert om.start_ollama("http://127.0.0.1:11434", launch=lambda: ["ollama", "serve"], answers=answers) is True
    (cmd, kw), = launched
    assert cmd == ["ollama", "serve"] and kw["env"]["OLLAMA_HOST"] == "127.0.0.1:11434"
    assert "TELEGRAM_BOT_TOKEN" not in kw["env"] and "BINANCE_LIVE_API_SECRET" not in kw["env"]


def test_start_ollama_reports_missing_install_and_no_answer(monkeypatch):
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **kw: None)
    with pytest.raises(RuntimeError, match="not installed"):
        om.start_ollama("http://127.0.0.1:11434", launch=lambda: [], answers=lambda h: False)
    with pytest.raises(RuntimeError, match="did not answer"):
        om.start_ollama("http://127.0.0.1:11434", wait_s=0, launch=lambda: ["ollama", "serve"], answers=lambda h: False)


def test_start_all_ollama_check_uses_the_starter(monkeypatch):
    from cryptoscope.desk.startup import build_default_checks

    class Panel:
        host = "http://127.0.0.1:11434"

        def models(self):
            return ["qwen3:8b"]
    seen = []
    monkeypatch.setattr("cryptoscope.agents.consensus.resolve_debate_model", lambda: "qwen3:8b")
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Resp(b'{"version": "0.40.19"}'))
    checks = {c.key: c for c in build_default_checks(
        "PAPER", kill_switch=None, risk_governor=None, fleet=None, autopilot=None, scanner=None, paper_bots=None,
        llm_panel=Panel(), laya_evaluator=None, klines=None, telegram_status=lambda: {},
        start_ollama=lambda host: seen.append(host) or True)}
    status, msg = checks["ollama"].fn()
    assert seen == ["http://127.0.0.1:11434"]
    assert status == "ok" and "qwen3:8b" in msg and "started by START ALL" in msg
    assert checks["debate"].label == "Fleet debate model (qwen3:8b)"
