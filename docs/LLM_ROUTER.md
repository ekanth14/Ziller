# LLM router: free cloud models + local Ollama

`cryptoscope/llm/` puts free cloud LLMs and the local Ollama model behind one call, with per-provider request and
token budgets, cooldowns after errors, and fallback down the route. With no keys set nothing changes: the debate
runs on local Ollama exactly as before.

## What uses it

| Caller | Role | Default route |
|---|---|---|
| Fleet debate (`agents/consensus.deliberate_combined`, used by `DebateBot` and the START ALL self-test) | `debate` | every configured cloud provider in `ZILLERS_LLM_CLOUD_ORDER`, then local Ollama |
| Desk LLM panel (`desk/llm_panel.py`) | `panel` | local Ollama models; cloud members only when listed in `ZILLERS_LLM_PANEL_CLOUD` |
| Backtest replays (`backtesting/compact_debate.py`) | — | local only (replays must stay reproducible) |

## Safety (unchanged)

The router returns text. The debate still parses it with the same strict, fail-closed rules: complete JSON, an
integer conviction from 1 to 10, `risk_verdict` APPROVE, and the same direction as the proposed trade. Anything else
is a REJECT, and so is no answer within the deadline. A cloud model has exactly the authority the local model had: it
can veto a trade, or approve one the deterministic risk gates already allow. It never sizes, creates or forces a
trade. Analyst and THX-02/Laya vetoes still apply after it.

Keys:
- Keys are read from the environment, or from `.env` when the variable is absent, at call time. Adding a key to
  `.env` therefore works without restarting the dashboard.
- A key is sent only as the `Authorization` header of an HTTPS request to the provider's allow-listed host. It goes
  to a disposable worker process on stdin, never on its command line or in its environment.
- Keys are never stored, logged, or returned by `/api/system/metrics`, which shows only whether each key is set.
  Provider error bodies are dropped; only the HTTP status is kept.

Prompts contain only market numbers (prices, indicators, the proposed stop and target), no account data. Free tiers
may log prompts: the OpenRouter page for the free NVIDIA endpoint says so, and Gemini's free tier may use prompts to
improve its products.

## Providers (free tiers as of 13 Dec 2026)

| Provider | Key variable | Default model | Free limits used as budgets | Notes |
|---|---|---|---|---|
| OpenRouter | `OPENROUTER_API_KEY` | `nvidia/nemotron-3-ultra-550b-a55b:free` (NVIDIA Nemotron 3 Ultra, 550B MoE / 55B active, 1M context) | 20 req/min; 50 req/day (1000/day once $10 of credit was ever bought: set `ZILLERS_LLM_OPENROUTER_RPD=1000`) | Free endpoint is hosted by NVIDIA and logs prompts. Artificial Analysis Finance & Accounting index 24 (as shown on OpenRouter). Reasoning runs at low effort and is excluded from the answer. |
| Groq | `GROQ_API_KEY` | `openai/gpt-oss-120b` | ~30 req/min, 1000 req/day, 200k tokens/day | Fastest. Exact per-model limits are on the console's Limits page. |
| Google Gemini | `GEMINI_API_KEY` | `gemini-flash-latest` | ~10 req/min, ~250 req/day (per project; resets midnight Pacific) | Strong general and financial reasoning. Uses the OpenAI-compatible endpoint. |
| Cerebras | `CEREBRAS_API_KEY` | `gpt-oss-120b` | ~5 req/min, 1M tokens/day | The open free tier may have become a pay-as-you-go trial. |
| NVIDIA NIM | `NVIDIA_API_KEY` | `nvidia/nemotron-3-ultra-550b-a55b` | ~40 req/min, no published daily cap | Same Nemotron 3 Ultra, from build.nvidia.com. Trial use is for development, not production. |
| Mistral | `MISTRAL_API_KEY` | `mistral-medium-latest` | ~1 req/s, 1B tokens/month | The Experiment plan needs a phone number and an opt-in to data training. |

The numbers are third-party or docs figures and change often. Override any of them without code changes:

```
ZILLERS_LLM_<NAME>_RPM=…   ZILLERS_LLM_<NAME>_RPD=…   ZILLERS_LLM_<NAME>_TPD=…   (0 = no ZILLERS daily cap)
<NAME>_MODEL=…            e.g. GROQ_MODEL=llama-3.3-70b-versatile
ZILLERS_LLM_<NAME>_JSON_MODE=1   send response_format=json_object (only for providers/models that support it)
```

## Routing

- `ZILLERS_LLM_CLOUD_ORDER=openrouter,groq,gemini,cerebras,nvidia,mistral` (default): the order "cloud" expands to.
  Providers without a key are skipped without sending a request.
- `ZILLERS_LLM_ROUTE_<ROLE>=…` is a comma list of `cloud`, a provider name, or `ollama`/`local`. Examples:
  `ZILLERS_LLM_ROUTE_DEBATE=ollama` goes back to local only, and `ZILLERS_LLM_ROUTE_DEBATE=groq,gemini,ollama` uses
  just those providers.
- `ZILLERS_LLM_PANEL_CLOUD=groq,gemini` adds those providers to the desk panel. It is off by default because the panel
  asks on every new bar for every symbol viewed, which would use up the daily quota the debate needs.
- `ZILLERS_LLM_CLOUD_TIMEOUT_SEC=25` caps one cloud attempt. All steps share the caller's deadline
  (`DEBATE_TIMEOUT_SEC`, 35 s by default), so a slow cloud attempt leaves less time for the local fallback.

A provider is skipped, with no request sent, when:
- it has no key;
- it is cooling down: after a 429 (for `Retry-After`, or 60 s), after a 5xx or transport error (60 s), or after a
  401/403/402 (6 h);
- it would go over its requests-per-minute, requests-per-day or tokens-per-day budget.

An answer that is not JSON counts as a failure and the route moves to the next step.

## Usage and the System page

Counts are kept per UTC day in `work/runtime/llm_usage.json`, which the dashboard and the fleet process share. The
System page has an **LLM ROUTER** panel showing, per provider:
- whether its key is set;
- its model;
- requests today and in the last minute against its budgets;
- tokens today;
- errors and the last error;
- latency;
- its state: ready, cooling down, daily budget used, or no key.

The panel also shows the route for each role.

## Library choice

The router is built in-house (standard library only, no new packages) instead of using LiteLLM:

| Option | Fit |
|---|---|
| [LiteLLM Router](https://docs.litellm.ai/docs/routing) (BerriAI/litellm) | The most complete option: fallbacks, rpm/tpm per deployment, cooldowns. But it is a large dependency tree, cross-process usage tracking needs Redis, and its docs advise against usage-based routing in production for latency reasons. It was too heavy for this machine (RAM at ~98%). |
| [freelm](https://pypi.org/project/freelm/) | Pools the same six free providers, with key rotation and circuit breaking. It is young, and its author calls its limits heuristic. |
| [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi), [LLMux](https://shaik-shahansha.github.io/llmux) | Self-hosted OpenAI-compatible gateways, so another server process to run. |
| [LLMCycle](https://pypi.org/project/llmcycle/), [llm-fallback-router](https://github.com/MukundaKatta/llm-fallback-router), [llm_fallbacks](https://github.com/bodecloud/llm_fallbacks) | Small libraries for fallback and key rotation, with no daily token budgets. |

The in-house router does what was needed and nothing else:
- role routes;
- RPM/RPD/TPD budgets shared across processes through a file;
- cooldowns;
- the local Ollama fallback, through the existing deadline-bounded transport;
- no new attack surface: an HTTPS host allow-list and keys sent on stdin.

If you later want LiteLLM, the router's `transport` argument is the seam to swap.

## Tests

`tests/test_llm_router.py` runs offline, with a fake transport and no real keys. It covers:
- local-only behaviour with no keys;
- cloud-first routing;
- fallback after 429, timeout, bad JSON and transport errors;
- cooldowns;
- RPM/RPD/TPD budget exhaustion;
- the shared deadline;
- fail-closed debates;
- the HTTPS allow-list;
- the key travelling on stdin only;
- keys never appearing in logs, status, the ledger or errors.

Both conftests blank the cloud key variables and point the ledger at a temp file.
