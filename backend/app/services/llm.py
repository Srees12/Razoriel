"""LLM access, deliberately narrow.

Razoriel treats the LLM as a *proposer of structured fields*, never as an actor. This
module is the only place a model would be called from, and it exposes one thing: a
best-effort attempt to fill in a schema. When no provider is configured it returns
`None` and callers fall back to deterministic parsing — Razoriel never presents rule
based output as model output, or the other way round.
"""

from __future__ import annotations

import logging

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Text handed to a model is truncated; a model never sees credentials, policy limits,
# merchant price floors, or any other value it could leak or be talked into changing.
MAX_PROMPT_CHARS = 500


class LLMUnavailable(RuntimeError):
    pass


def is_configured() -> bool:
    return get_settings().llm_configured


def propose_intent_fields(text: str) -> dict[str, object] | None:
    """Ask a model to propose intent fields.

    Returns `None` when no provider is configured, which is the current default: the
    Buyer Agent then uses its deterministic parser and labels the result `rule_based`.
    Provider calls land in a later phase; until then this never fabricates a response.
    """
    if not is_configured():
        return None
    logger.info("LLM provider configured but no client is implemented yet; using rules.")
    return None
