"""Live dependency probe: one tiny call to the router model on every keep-warm run.

At about 17 turns a day, real traffic is too thin to catch a dead Azure key or
endpoint fast, and the keep-warm ping returns before the agent runs, so on its own it
proves nothing. The 22 to 24 Nov 2026 Azure 401 outage went 29 hours unnoticed.
This probe makes a real call with the live key and deployment every 4 minutes.
"""

from __future__ import annotations

from time import perf_counter

from integrations import LLMManager

from . import telemetry
from .router import MODEL_NAME


PROBE_MAX_TOKENS = 16  # small, but enough that reasoning models still return a response


def probe_llm() -> bool:
    """Call the router model once and print one `schemes.probe` record. Never raises."""
    started = perf_counter()
    attributes = {
        "schemes.probe.name": "llm",
        "gen_ai.provider.name": telemetry.PROVIDER_NAME,
        "gen_ai.request.model": MODEL_NAME,
    }
    try:
        llm_loader = LLMManager(MODEL_NAME)
        llm_loader.modify_llm(max_tokens=PROBE_MAX_TOKENS)
        llm_loader.get_llm().invoke("Reply with OK.")
        ok = True
    except Exception as err:
        ok = False
        attributes["error.type"] = telemetry.error_type(err)
    attributes["schemes.probe.outcome"] = "ok" if ok else "error"
    attributes["schemes.probe.duration_ms"] = round((perf_counter() - started) * 1000)
    telemetry.emit("probe llm", attributes, "INFO" if ok else "ERROR")
    return ok
