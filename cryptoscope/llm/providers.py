"""Cloud LLM providers ZILLERS can route to. All speak the OpenAI chat-completions protocol.

Limits are the free-tier figures known on 13 Dec 2026 (docs/LLM_ROUTER.md lists the sources). Providers change them
without notice, so every number can be overridden from the environment:

    ZILLERS_LLM_<NAME>_RPM / _RPD / _TPD     requests per minute / requests per UTC day / tokens per UTC day
    <NAME>_MODEL                             e.g. OPENROUTER_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free

A value of 0 for RPD or TPD means "no daily cap from ZILLERS" (the provider's own 429 still applies).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Provider:
    name: str
    label: str
    base_url: str            # chat completions are POSTed to base_url + "/chat/completions"
    key_env: str
    default_model: str
    rpm: int
    rpd: int
    tpd: int
    min_max_tokens: int = 256        # reasoning models spend tokens thinking before the JSON answer
    extra: Mapping[str, Any] = field(default_factory=dict)   # provider-specific request fields
    note: str = ""

    @property
    def model_env(self) -> str:
        return f"{self.name.upper()}_MODEL"

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or ""


PROVIDERS: Dict[str, Provider] = {p.name: p for p in (
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
             "nvidia/nemotron-3-ultra-550b-a55b:free", rpm=20, rpd=50, tpd=0, min_max_tokens=1024,
             extra={"reasoning": {"effort": "low", "exclude": True}},
             note=":free models: 20 req/min; 50 req/day, or 1000/day once $10 of credit was ever bought "
                  "(set ZILLERS_LLM_OPENROUTER_RPD=1000). The free NVIDIA endpoint logs prompts."),
    Provider("groq", "Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
             "openai/gpt-oss-120b", rpm=30, rpd=1000, tpd=200_000, min_max_tokens=1024,
             extra={"reasoning_effort": "low"},
             note="Per model: ~30 req/min, 1000 req/day, 8k tokens/min, 200k tokens/day (check console Limits)."),
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY",
             "gemini-flash-latest", rpm=10, rpd=250, tpd=0, min_max_tokens=1024,
             extra={"reasoning_effort": "low"},
             note="Free tier per project: ~10 req/min, ~250 req/day for Flash; resets midnight Pacific. "
                  "Free-tier prompts may be used by Google to improve products."),
    Provider("cerebras", "Cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY",
             "gpt-oss-120b", rpm=5, rpd=0, tpd=1_000_000, min_max_tokens=1024,
             extra={"reasoning_effort": "low"},
             note="Free trial: ~5 req/min, ~1M tokens/day; the open free tier may have become pay-as-you-go."),
    Provider("nvidia", "NVIDIA NIM (build.nvidia.com)", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY",
             "nvidia/nemotron-3-ultra-550b-a55b", rpm=40, rpd=0, tpd=0, min_max_tokens=1024,
             note="Trial access: ~40 req/min per model, no published daily cap; for development, not production."),
    Provider("mistral", "Mistral La Plateforme", "https://api.mistral.ai/v1", "MISTRAL_API_KEY",
             "mistral-medium-latest", rpm=60, rpd=0, tpd=0, min_max_tokens=256,
             note="Experiment plan: ~1 req/s, 500k tokens/min, 1B tokens/month per model; needs a phone number "
                  "and opting in to data training."),
)}

ALLOWED_HOSTS = frozenset(p.host for p in PROVIDERS.values())
DEFAULT_CLOUD_ORDER = ("openrouter", "groq", "gemini", "cerebras", "nvidia", "mistral")


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(float(os.environ.get(name, "").strip() or default)))
    except ValueError:
        return default


def limits(p: Provider) -> Tuple[int, int, int]:
    pre = f"ZILLERS_LLM_{p.name.upper()}_"
    return _int_env(pre + "RPM", p.rpm), _int_env(pre + "RPD", p.rpd), _int_env(pre + "TPD", p.tpd)


def model_for(p: Provider) -> str:
    return (os.environ.get(p.model_env) or "").strip() or p.default_model


_DOTENV_CACHE: Dict[str, Any] = {"mtime": None, "values": {}}


def _dotenv_values(path: Optional[Path] = None) -> Dict[str, str]:
    """Key names from .env, read on demand so a key added to .env works without restarting the dashboard (a
    restart stops the fleet). Values never leave this module except as the Authorization header of a request."""
    path = Path(os.environ.get("ZILLERS_LLM_DOTENV") or path or ROOT / ".env")
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _DOTENV_CACHE["mtime"] != (str(path), mtime):
        values: Dict[str, str] = {}
        wanted = {p.key_env for p in PROVIDERS.values()}
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            if k in wanted:
                values[k] = v.strip().strip("\"'")
        _DOTENV_CACHE.update(mtime=(str(path), mtime), values=values)
    return dict(_DOTENV_CACHE["values"])


def api_key(p: Provider) -> str:
    """The provider's key, or "". A variable present in the environment wins even when blank (tests blank them);
    only a variable that is absent is looked up in .env."""
    if p.key_env in os.environ:
        return os.environ[p.key_env].strip()
    return _dotenv_values().get(p.key_env, "").strip()


def configured(p: Provider) -> bool:
    return bool(api_key(p))
