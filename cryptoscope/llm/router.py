"""LLM router: local Ollama and free cloud providers behind one call, with per-provider request/token budgets.

    get_router().complete("debate", system, user, deadline_sec=35, ollama=call_local)

Routing is by role. `ZILLERS_LLM_ROUTE_<ROLE>` is a comma list of steps tried in order; "cloud" expands to every
configured cloud provider in `ZILLERS_LLM_CLOUD_ORDER`, "ollama" (or "local") is the caller's local model. Defaults:

    debate  -> cloud,ollama     cloud first when a key is set; with no keys this is exactly the old local debate
    other   -> ollama

A provider is skipped (no request sent) when it has no key, is cooling down after a 429/5xx, has had its key
rejected today, or would exceed its requests-per-minute, requests-per-day or tokens-per-day budget. Usage is counted
per UTC day in work/runtime/llm_usage.json, which the dashboard and the fleet process share, and shown on the System
page. Keys are read from the environment (or .env) at call time and never stored, logged or returned.

Safety: the router returns text. Callers parse it with their own strict, fail-closed rules (consensus.py rejects
anything but a complete, valid JSON verdict), so a cloud model has exactly the authority the local one had: it can
veto, or approve a trade the deterministic risk gates already allowed. It cannot size, create or force a trade.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from cryptoscope.llm import cloud_http
from cryptoscope.llm.providers import (DEFAULT_CLOUD_ORDER, PROVIDERS, ROOT, Provider, api_key, configured, limits,
                                       model_for)

log = logging.getLogger("cryptoscope.llm.router")

DEFAULT_ROUTES = {"debate": "cloud,ollama"}
LOCAL = ("ollama", "local")
MIN_ATTEMPT_SEC = 3.0          # do not start a cloud call with less time than this left
AUTH_COOLDOWN_SEC = 6 * 3600   # a rejected key (401/403) is not retried for 6 h
ERROR_COOLDOWN_SEC = 60.0      # 5xx / transport errors
RATE_COOLDOWN_SEC = 60.0       # 429 without Retry-After


class RouterError(RuntimeError):
    """Every step of the route failed or was skipped. `attempts` says why, per provider (no secrets)."""

    def __init__(self, role: str, attempts: List[Dict[str, Any]]):
        detail = "; ".join(f"{a['provider']}: {a['outcome']}" for a in attempts) or "empty route"
        super().__init__(f"no LLM answered for {role} ({detail})")
        self.role, self.attempts = role, attempts


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _usage_path() -> Path:
    return Path(os.environ.get("ZILLERS_LLM_USAGE_FILE") or ROOT / "work" / "runtime" / "llm_usage.json")


def extract_json(text: str) -> Dict[str, Any]:
    """The first JSON object in a model answer. Cloud models wrap JSON in ```json fences or <think> blocks; this
    strips those and returns the object, or raises ValueError. It never repairs or guesses missing fields."""
    t = re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S).strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I).strip()
    try:
        obj = json.loads(t)
    except ValueError:
        start = t.find("{")
        if start < 0:
            raise ValueError("no JSON object in model answer") from None
        obj, _ = json.JSONDecoder().raw_decode(t[start:])
    if not isinstance(obj, dict):
        raise ValueError("model answer is not a JSON object")
    return obj


class UsageLedger:
    """Per-provider counters for the current UTC day, persisted to one JSON file (atomic replace).

    The dashboard and the fleet are separate processes; each re-reads the file before an update, so their counts
    add up (two updates in the same millisecond can lose one count, which only makes the budget slightly generous
    while the provider's own 429 still protects the account)."""

    def __init__(self, path: Optional[Path] = None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path or _usage_path()

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: Dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    @staticmethod
    def _entry(data: Dict[str, Any], name: str, now: float) -> Dict[str, Any]:
        e = data.setdefault("providers", {}).setdefault(name, {})
        if e.get("day") != _today():
            keep = {"cooldown_until": e.get("cooldown_until", 0.0), "last_error": e.get("last_error"),
                    "last_error_at": e.get("last_error_at")}
            e.clear()
            e.update(day=_today(), requests=0, tokens_in=0, tokens_out=0, errors=0, skipped=0, **keep)
        e["recent"] = [t for t in e.get("recent", []) if now - t < 60.0]
        return e

    def snapshot(self, name: str) -> Dict[str, Any]:
        with self._lock:
            return dict(self._entry(self._load(), name, time.time()))

    def update(self, name: str, fn: Callable[[Dict[str, Any], float], None]) -> Dict[str, Any]:
        with self._lock:
            data, now = self._load(), time.time()
            e = self._entry(data, name, now)
            fn(e, now)
            self._save(data)
            return dict(e)


def _role_env(role: str) -> str:
    return "ZILLERS_LLM_ROUTE_" + re.sub(r"[^A-Z0-9]", "_", role.upper())


class LLMRouter:
    def __init__(self, ledger: Optional[UsageLedger] = None, transport: Optional[Callable[..., dict]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.ledger = ledger or UsageLedger()
        self.transport = transport or cloud_http.post_chat
        self.clock = clock

    # ------------------------------------------------------------------ routing
    @staticmethod
    def cloud_order() -> List[str]:
        raw = os.environ.get("ZILLERS_LLM_CLOUD_ORDER", "")
        names = [n.strip().lower() for n in raw.split(",") if n.strip()] or list(DEFAULT_CLOUD_ORDER)
        return [n for n in names if n in PROVIDERS]

    def route(self, role: str) -> List[str]:
        raw = os.environ.get(_role_env(role)) or DEFAULT_ROUTES.get(role, "ollama")
        steps: List[str] = []
        for step in (s.strip().lower() for s in raw.split(",") if s.strip()):
            names = self.cloud_order() if step == "cloud" else ["ollama"] if step in LOCAL else [step]
            steps += [n for n in names if (n == "ollama" or n in PROVIDERS) and n not in steps]
        return steps

    def _skip_reason(self, p: Provider, est_tokens: int) -> Optional[str]:
        if not configured(p):
            return "no API key"
        rpm, rpd, tpd = limits(p)
        e = self.ledger.snapshot(p.name)
        now = time.time()
        if e.get("cooldown_until", 0) > now:
            return f"cooling down {e['cooldown_until'] - now:.0f}s after {e.get('last_error') or 'an error'}"
        if rpm and len(e.get("recent", [])) >= rpm:
            return f"{rpm} requests/min budget used"
        if rpd and e.get("requests", 0) >= rpd:
            return f"{rpd} requests/day budget used"
        if tpd and e.get("tokens_in", 0) + e.get("tokens_out", 0) + est_tokens > tpd:
            return f"{tpd} tokens/day budget used"
        return None

    # ------------------------------------------------------------------ calls
    def _cloud(self, p: Provider, system: str, user: str, max_tokens: int, json_mode: bool, timeout: float,
               temperature: float) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model_for(p),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max(int(max_tokens), p.min_max_tokens),
            "stream": False,
        }
        payload.update(p.extra)
        if json_mode and os.environ.get(f"ZILLERS_LLM_{p.name.upper()}_JSON_MODE", "0") == "1":
            payload["response_format"] = {"type": "json_object"}
        self.ledger.update(p.name, lambda e, now: e["recent"].append(now))      # counts toward RPM before sending
        body = self.transport(p.base_url + "/chat/completions", api_key(p), payload, timeout)
        choice = (body.get("choices") or [{}])[0]
        text = ((choice.get("message") or {}).get("content") or "").strip()
        if not text:
            raise ValueError("empty answer")
        usage = body.get("usage") or {}
        return {"text": text, "model": body.get("model") or payload["model"],
                "tokens_in": int(usage.get("prompt_tokens") or 0), "tokens_out": int(usage.get("completion_tokens") or 0),
                "finish_reason": choice.get("finish_reason")}

    def _record_ok(self, name: str, res: Dict[str, Any], est_in: int) -> None:
        def fn(e, now):
            e["requests"] += 1
            e["tokens_in"] += res["tokens_in"] or est_in
            e["tokens_out"] += res["tokens_out"]
            e["last_ok_at"] = now
            e["last_latency_ms"] = res.get("latency_ms")
        self.ledger.update(name, fn)

    def _record_error(self, name: str, exc: BaseException) -> str:
        if isinstance(exc, cloud_http.CloudHTTPError):
            outcome = f"HTTP {exc.status}"
            if exc.status in (401, 403):
                cool = AUTH_COOLDOWN_SEC
                outcome += " (key rejected)"
            elif exc.status == 429:
                cool = exc.retry_after if exc.retry_after is not None else RATE_COOLDOWN_SEC
            elif exc.status == 402:
                cool = AUTH_COOLDOWN_SEC
                outcome += " (no credit)"
            else:
                cool = ERROR_COOLDOWN_SEC if exc.status >= 500 else 0.0
        elif isinstance(exc, TimeoutError):
            outcome, cool = "timeout", 0.0
        elif isinstance(exc, ValueError):
            outcome, cool = "bad answer", 0.0
        else:
            outcome, cool = "transport error", ERROR_COOLDOWN_SEC

        def fn(e, now):
            e["requests"] += 1          # a failed request still counts against the provider's quota
            e["errors"] += 1
            e["last_error"], e["last_error_at"] = outcome, now
            if cool:
                e["cooldown_until"] = max(e.get("cooldown_until", 0.0), now + min(cool, AUTH_COOLDOWN_SEC))
        self.ledger.update(name, fn)
        return outcome

    def complete(self, role: str, system: str, user: str, *, deadline_sec: float, max_tokens: int = 200,
                 json_mode: bool = True, temperature: float = 0.0,
                 ollama: Optional[Callable[[float], Dict[str, Any]]] = None,
                 route: Optional[List[str]] = None) -> Dict[str, Any]:
        """Ask the first provider on the role's route that answers within the deadline.

        `ollama(remaining_sec)` is the caller's local call; it returns {"text", "model"} or raises. Returns
        {"text", "provider", "model", "latency_ms", "attempts"}; raises RouterError when nothing answered."""
        t0 = self.clock()
        steps = route if route is not None else self.route(role)
        attempts: List[Dict[str, Any]] = []
        est_in = (len(system) + len(user)) // 4 + 16
        cloud_cap = float(os.environ.get("ZILLERS_LLM_CLOUD_TIMEOUT_SEC", "25"))
        called = False
        for name in steps:
            remaining = deadline_sec if not called else deadline_sec - (self.clock() - t0)
            if name == "ollama":
                if ollama is None:
                    attempts.append({"provider": "ollama", "outcome": "no local call for this role"})
                    continue
                if remaining <= 0.5:
                    attempts.append({"provider": "ollama", "outcome": "no time left"})
                    continue
                called, started = True, self.clock()
                try:
                    res = ollama(remaining)
                    return {"text": res["text"], "provider": "ollama", "model": res.get("model"),
                            "latency_ms": round((self.clock() - started) * 1000, 1), "attempts": attempts}
                except Exception as exc:  # noqa: BLE001 - the caller fails closed on RouterError
                    attempts.append({"provider": "ollama", "outcome": type(exc).__name__})
                    continue
            p = PROVIDERS[name]
            reason = self._skip_reason(p, est_in + max(max_tokens, p.min_max_tokens))
            if reason is None and remaining < MIN_ATTEMPT_SEC:
                reason = "no time left"
            if reason:
                if reason != "no API key":
                    self.ledger.update(name, lambda e, now: e.__setitem__("skipped", e.get("skipped", 0) + 1))
                attempts.append({"provider": name, "outcome": "skipped: " + reason})
                continue
            called, started = True, self.clock()
            try:
                res = self._cloud(p, system, user, max_tokens, json_mode, min(remaining, cloud_cap), temperature)
                res["latency_ms"] = round((self.clock() - started) * 1000, 1)
                if json_mode:
                    extract_json(res["text"])           # unparseable JSON counts as a failure; try the next step
                self._record_ok(name, res, est_in)
                return {"text": res["text"], "provider": name, "model": res["model"],
                        "latency_ms": res["latency_ms"], "attempts": attempts}
            except Exception as exc:  # noqa: BLE001
                outcome = self._record_error(name, exc)
                log.warning("LLM %s via %s failed: %s; trying the next step", role, name, outcome)
                attempts.append({"provider": name, "outcome": outcome})
        raise RouterError(role, attempts)

    def ask_provider(self, name: str, system: str, user: str, *, deadline_sec: float, max_tokens: int = 200,
                     role: str = "panel") -> Dict[str, Any]:
        """One named cloud provider, same budgets and accounting (used by the LLM panel's cloud members)."""
        return self.complete(role, system, user, deadline_sec=deadline_sec, max_tokens=max_tokens, route=[name])

    # ------------------------------------------------------------------ status
    def status(self) -> Dict[str, Any]:
        """For the System page and /api/system/metrics. Key presence only, never values."""
        out = []
        now = time.time()
        for name in self.cloud_order() + [n for n in PROVIDERS if n not in self.cloud_order()]:
            p = PROVIDERS[name]
            rpm, rpd, tpd = limits(p)
            e = self.ledger.snapshot(name)
            cool = max(0.0, float(e.get("cooldown_until") or 0) - now)
            out.append({
                "provider": name, "label": p.label, "key_env": p.key_env, "configured": configured(p),
                "model": model_for(p), "limits": {"rpm": rpm, "rpd": rpd, "tpd": tpd},
                "today": {k: e.get(k, 0) for k in ("requests", "tokens_in", "tokens_out", "errors", "skipped")},
                "last_minute": len(e.get("recent", [])), "cooldown_s": round(cool), "last_error": e.get("last_error"),
                "last_latency_ms": e.get("last_latency_ms"), "in_order": name in self.cloud_order(), "note": p.note,
            })
        roles = sorted(set(DEFAULT_ROUTES) | {"panel"} | {
            k[len("ZILLERS_LLM_ROUTE_"):].lower() for k in os.environ if k.startswith("ZILLERS_LLM_ROUTE_")})
        return {"providers": out, "routes": {r: self.route(r) for r in roles},
                "panel_cloud": panel_cloud_providers(), "day": _today(),
                "configured": sum(1 for p in out if p["configured"])}


def panel_cloud_providers() -> List[str]:
    """Cloud members of the desk's LLM panel (ZILLERS_LLM_PANEL_CLOUD=groq,gemini). Off by default: the panel asks
    on every new bar for every symbol viewed, which would spend the free daily quotas the debate needs."""
    names = [n.strip().lower() for n in os.environ.get("ZILLERS_LLM_PANEL_CLOUD", "").split(",") if n.strip()]
    return [n for n in names if n in PROVIDERS and configured(PROVIDERS[n])]


_ROUTER: Optional[LLMRouter] = None
_ROUTER_LOCK = threading.Lock()


def get_router() -> LLMRouter:
    global _ROUTER
    with _ROUTER_LOCK:
        if _ROUTER is None:
            _ROUTER = LLMRouter()
        return _ROUTER
