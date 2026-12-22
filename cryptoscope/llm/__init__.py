"""Cloud + local LLM routing for ZILLERS (see docs/LLM_ROUTER.md).

`get_router()` returns the process-wide `LLMRouter`. Local Ollama works with no keys at all; cloud providers are used
only when their API key is set. Every model answer still goes through the caller's own fail-closed parsing: a model
can veto or approve a trade the risk gates already allow, never size or create one.
"""
from cryptoscope.llm.router import LLMRouter, RouterError, extract_json, get_router  # noqa: F401
