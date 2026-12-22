"""Consensus and Multi-Agent Decision Synthesizer.

Aggregates adversarial Bull vs Bear debate and Tri-Perspective Risk debate into a unified
institutional conviction score (-100 to +100) and actionable execution directive.
"""
from typing import Any, Dict, List, Optional
from cryptoscope.agents.researchers.bull_researcher import BullResearcher
from cryptoscope.agents.researchers.bear_researcher import BearResearcher
from cryptoscope.agents.risk.tri_debate import run_tri_risk_debate
from cryptoscope.simulation.time_machine import simulate_trade_odds
from cryptoscope.providers.deadline_http import post_json_deadline


_RESOLVED_MODEL = None


DEFAULT_DEBATE_MODEL = "qwen3:8b"   # ~10 tok/s on this CPU (the old 12B gave ~1 tok/s)


def pick_debate_model(requested, installed_chat):
    """Choose the debate model from what Ollama actually has installed.

    1. the requested model (OLLAMA_DEBATE_MODEL or OLLAMA_MODEL, default qwen3:8b) if it is installed;
    2. otherwise an installed model of the same base name (qwen3:14b -> qwen3:8b);
    3. otherwise the first installed 'quant' chat model, then any installed chat model;
    4. the requested name when nothing is installed, so the call fails closed.

    .env asked for gemma4:12b, which is not installed here: every debate got HTTP 404 and every
    trade was vetoed. Using an installed model instead is safe because the debate still fails
    closed on any error and only ever vetoes or approves a trade the risk gates already allow.
    """
    requested = (requested or "").strip()
    names = list(installed_chat)
    if requested and requested in names:
        return requested
    if requested:
        base = requested.split(":", 1)[0].lower()
        same = [n for n in names if n.lower().startswith(base)]
        if same:
            return sorted(same, key=lambda n: ("quant" not in n, n))[0]
    preferred = [n for n in names if "quant" in n] + names
    if preferred:
        return preferred[0]
    return requested or DEFAULT_DEBATE_MODEL


def resolve_debate_model():
    """OLLAMA_DEBATE_MODEL > OLLAMA_MODEL > qwen3:8b, always checked against Ollama. Retired names (gemma4*,
    laya-*) mean qwen3:8b: .env still says OLLAMA_MODEL=gemma4:12b, and with Ollama down START ALL reported
    "Fleet debate model (gemma4:12b)" for a model this machine does not have."""
    global _RESOLVED_MODEL
    import os, json, logging, urllib.request
    from cryptoscope.providers.ollama_model import configured_chat_model
    requested = configured_chat_model(configured_chat_model(DEFAULT_DEBATE_MODEL), env="OLLAMA_DEBATE_MODEL")
    if _RESOLVED_MODEL and _RESOLVED_MODEL[0] == requested:
        return _RESOLVED_MODEL[1]
    host = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").strip().rstrip("/")
    if not host.startswith(("http://", "https://")):
        host = "http://" + host
    try:
        from cryptoscope.netprobe import local_down
        if local_down(host):
            raise ConnectionRefusedError(host)
        with urllib.request.urlopen(host + "/api/tags", timeout=3) as resp:
            tags = json.loads(resp.read()).get("models", [])
    except Exception:
        return requested or DEFAULT_DEBATE_MODEL   # Ollama down: nothing to verify against; the call fails closed
    chat = [m["name"] for m in tags
            if not any(x in str(m.get("details", {}).get("family", "")).lower() for x in ("bert", "embed"))]
    chosen = pick_debate_model(requested, chat)
    if requested and chosen != requested:
        logging.getLogger("cryptoscope.agents.consensus").warning(
            "Debate model %s is not installed in Ollama; using %s instead.", requested, chosen)
    if chosen in chat:
        _RESOLVED_MODEL = (requested, chosen)
    return chosen


class DeliberationConsensusEngine:
    """Orchestrates adversarial multi-agent debate and compiles institutional consensus."""

    def __init__(self):
        self.bull_agent = BullResearcher()
        self.bear_agent = BearResearcher()

    def deliberate_combined(
        self,
        symbol: str,
        direction: str,
        entry: float,
        stop: float,
        target: float,
        indicators: Optional[Dict[str, Any]] = None,
        model: Optional[str] = None,
        timeout_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Execute ONE combined multi-agent adversarial debate (Bull, Bear, Risk Moderator in one call).

        Strict fail-closed: If LLM call times out, encounters an error, or returns invalid JSON,
        verdict defaults to REJECT and action defaults to STAND_ASIDE.
        """
        import os, json, urllib.request, time, logging
        log = logging.getLogger("cryptoscope.agents.consensus")
        t0 = time.perf_counter()

        # Cloud providers first when a key is set (cryptoscope/llm/router.py), local Ollama after; an explicit
        # `model` means that local model only. The local model is resolved only if the route reaches it.
        local = {"model": model}
        deadline = timeout_sec or float(os.environ.get("DEBATE_TIMEOUT_SEC", "35.0"))
        host = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").strip().rstrip("/")
        if not host.startswith(("http://", "https://")):
            host = "http://" + host

        ind = indicators or {}
        context_str = ", ".join(f"{k}={v}" for k, v in ind.items() if not isinstance(v, (list, dict)))

        system_prompt = (
            "You are an institutional quantitative crypto debate committee. "
            "Deliberate the proposed trade from Bull, Bear, and Risk Moderator perspectives simultaneously. "
            "Respond STRICTLY in JSON format with exactly these keys: "
            "bull_thesis (string, max 8 words), "
            "bear_thesis (string, max 8 words), "
            "risk_verdict (string: APPROVE or VETO), "
            "conviction (integer 1 to 10), "
            "consensus_action (string: BUY, SELL, or STAND_ASIDE), "
            "reason (string, max 8 words). Keep every string short; no extra keys."
        )

        user_prompt = (
            f"PROPOSED TRADE:\n"
            f"Symbol: {symbol} | Direction: {direction} | Entry: {entry} | Stop: {stop} | Target: {target}\n"
            f"Context: {context_str}\n\n"
            f"JSON OUTPUT:"
        )

        def ask_local(remaining):
            local["model"] = local["model"] or resolve_debate_model()
            body = post_json_deadline(f'{host}/api/generate', dict(payload, model=local["model"]), remaining)
            if body.get('done') is not True or body.get('done_reason') != 'stop':
                raise ValueError('Model generation incomplete')
            return {"text": body.get("response", ""), "model": local["model"]}

        payload = {
            "model": model,
            "prompt": f"{system_prompt}\n\n{user_prompt}",
            "think": False,
            "format": "json",
            "stream": False,
            "keep_alive": "15m",
            "options": {
                "temperature": 0.0,
                "num_predict": 120,  # ~60-80 tokens of JSON; CPU Gemma 12B runs ~1 token/s
            }
        }

        from cryptoscope.llm import extract_json, get_router
        model_name = model or "router"
        try:
            # The caller's deadline is authoritative. A hidden 35 s cap made every CPU debate (70-100 s) time out.
            answer = get_router().complete("debate", system_prompt, user_prompt, deadline_sec=deadline,
                                           max_tokens=120, ollama=ask_local, route=["ollama"] if model else None)
            model_name = (answer["model"] if answer["provider"] == "ollama"
                          else f"{answer['provider']}:{answer['model']}")

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            parsed = extract_json(answer["text"]) if answer["provider"] != "ollama" else json.loads(answer["text"])

            required_keys = ["bull_thesis", "bear_thesis", "risk_verdict", "conviction", "consensus_action", "reason"]
            if not all(k in parsed for k in required_keys):
                raise ValueError(f"Incomplete JSON keys from model: {list(parsed.keys())}")

            conv = float(parsed["conviction"])
            import math
            if type(parsed['conviction']) is not int or not math.isfinite(conv) or not 1<=conv<=10:
                raise ValueError('Invalid model conviction')
            action = str(parsed["consensus_action"]).upper()
            risk_v = str(parsed["risk_verdict"]).upper()

            # Fail-closed validation
            if action not in {"BUY", "SELL", "STAND_ASIDE"}:
                action = "STAND_ASIDE"
            if risk_v not in {"APPROVE", "VETO"}:
                risk_v = "VETO"

            is_approved = (math.isfinite(conv) and 6<=conv<=10 and risk_v == "APPROVE" and action==direction)

            return {
                "symbol": symbol,
                "action": action if is_approved else "STAND_ASIDE",
                "verdict": "APPROVE" if is_approved else "REJECT",
                "risk_verdict": risk_v,
                "conviction_score": conv,
                "bull_thesis": parsed.get("bull_thesis", ""),
                "bear_thesis": parsed.get("bear_thesis", ""),
                "reason": parsed.get("reason", ""),
                "latency_ms": round(elapsed_ms, 2),
                "fallback_used": False,
                "model": model_name,
            }

        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if model_name == "router":
                model_name = local["model"] or model_name
            # RouterError text lists each provider's outcome (status codes / budget skips only, never a key)
            log.warning("Debate inference failed (%s: %s). Failing closed to STAND_ASIDE.",
                        type(exc).__name__, str(exc)[:300] if type(exc).__name__ == "RouterError" else "")
            return {
                "symbol": symbol,
                "action": "STAND_ASIDE",
                "verdict": "REJECT",
                "risk_verdict": "VETO",
                "conviction_score": 0.0,
                "bull_thesis": "Inference unavailable/timed out",
                "bear_thesis": "Inference unavailable",
                "reason": "Fail-closed inference fallback",
                "latency_ms": round(elapsed_ms, 2),
                "fallback_used": True,
                "model": model_name,
            }

    def deliberate(
        self,
        symbol: str,
        indicators: Dict[str, Any],
        candles: Optional[List[Dict[str, Any]]] = None,
        order_blocks: Optional[List[Dict[str, Any]]] = None,
        balance: float = 10000.0,
        provider: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Execute full adversarial debate and return consensus verdict."""
        # 1. Round 1: Bull presents thesis
        bull_round1 = self.bull_agent.formulate_thesis(
            symbol=symbol,
            indicators=indicators,
            order_blocks=order_blocks,
            provider=provider,
        )

        # 2. Round 2: Bear presents counter-thesis answering Bull
        bear_round1 = self.bear_agent.formulate_thesis(
            symbol=symbol,
            indicators=indicators,
            order_blocks=order_blocks,
            opponent_argument=bull_round1["thesis"],
            provider=provider,
        )

        # 3. Round 3: Bull rebuts Bear concerns
        bull_round2 = self.bull_agent.formulate_thesis(
            symbol=symbol,
            indicators=indicators,
            order_blocks=order_blocks,
            opponent_argument=bear_round1["thesis"],
            provider=provider,
        )

        close = float(indicators.get("close", 50000.0))
        atr14 = float(indicators.get("atr14", close * 0.02))

        # Setup parameters
        entry = close
        stop = entry - (1.5 * atr14)
        target = entry + (3.0 * atr14)  # 2.0R

        setup = {
            "symbol": symbol,
            "entry_price": entry,
            "stop_loss": stop,
            "take_profit": target,
            "risk_reward_ratio": 2.0,
        }

        # 4. Tri-Risk Governance Debate
        risk_debate = run_tri_risk_debate(setup, balance=balance)

        # 5. Monte Carlo Odds Verification
        sim_odds = simulate_trade_odds(
            symbol=symbol,
            entry=entry,
            stop=stop,
            target=target,
            candles=candles,
            replays=1000,
        )

        # 6. Calculate Institutional Conviction Score (-100 to +100)
        bull_conv = bull_round2.get("conviction", 0.6)
        bear_conv = bear_round1.get("conviction", 0.5)
        win_rate = sim_odds.get("empirical_win_rate", 0.5)

        # Directional Score components:
        # Technical indicators directional (-100 to +100)
        tech_score = float(indicators.get("directional_score", 0.0))

        # Multi-agent balance: (bull_conv - bear_conv) scaled to -50..+50
        agent_score = (bull_conv - bear_conv) * 100.0

        # Monte Carlo edge: (win_rate - 0.50) scaled to -50..+50
        sim_score = (win_rate - 0.50) * 100.0

        composite_conviction = (0.40 * tech_score) + (0.35 * agent_score) + (0.25 * sim_score)
        composite_conviction = max(-100.0, min(100.0, composite_conviction))

        # 7. Action Directive
        if composite_conviction >= 25.0 and sim_odds.get("verdict_code") in ["STRONG_FAVORABLE", "MODERATE_FAVORABLE"]:
            action = "BUY"
            verdict = "APPROVED (High-Conviction Long Alignment)"
        elif composite_conviction <= -25.0:
            action = "SELL"
            verdict = "APPROVED (High-Conviction Short Alignment)"
        else:
            action = "STAND_ASIDE"
            verdict = "STAND ASIDE (Conflicting Signals / Insufficient Edge)"

        return {
            "symbol": symbol,
            "action": action,
            "verdict": verdict,
            "conviction_score": round(composite_conviction, 2),
            "bull_thesis": bull_round2["thesis"],
            "bull_evidence": bull_round2["evidence"],
            "bear_thesis": bear_round1["thesis"],
            "bear_evidence": bear_round1["evidence"],
            "risk_debate": risk_debate,
            "simulation_odds": {
                "empirical_win_rate": sim_odds.get("empirical_win_rate"),
                "expected_r": sim_odds.get("expected_r"),
                "verdict": sim_odds.get("verdict"),
            },
            "trade_parameters": {
                "entry": round(entry, 4),
                "stop_loss": round(stop, 4),
                "take_profit": round(target, 4),
                "approved_risk_pct": risk_debate["approved_risk_pct"],
                "max_position_size": risk_debate["max_position_size"],
            },
        }
