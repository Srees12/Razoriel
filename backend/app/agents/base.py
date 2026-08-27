"""Shared agent plumbing.

Every agent in Razoriel has the same shape: a fixed identity, a declared set of tools
it is allowed to touch, structured input, structured output, and an audit event for
each decision. Agents never call payment APIs, never execute SQL they compose
themselves, and never widen their own permissions.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy.orm import Session

from app.models.enums import AgentName, EventStatus
from app.models.transaction import AgentEvent

# Tool names an agent may declare. Anything outside this vocabulary is a bug, not a
# capability: there is no "run SQL", "run shell", or "call arbitrary URL" tool.
KNOWN_TOOLS = frozenset(
    {
        "product_search",
        "product_detail",
        "category_list",
        "merchant_quote",
        "policy_lookup",
        "risk_features",
        "payment_execute",
        "payment_confirm",
    }
)

MAX_SUMMARY_CHARS = 400


class AgentPermissionError(RuntimeError):
    """Raised when an agent attempts to use a tool it did not declare."""


class Agent:
    name: AgentName
    allowed_tools: frozenset[str] = frozenset()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        unknown = set(cls.allowed_tools) - KNOWN_TOOLS
        if unknown:
            raise ValueError(f"{cls.__name__} declares unknown tools: {sorted(unknown)}")

    def check_tool(self, tool: str) -> None:
        if tool not in self.allowed_tools:
            raise AgentPermissionError(f"{self.name} may not use the tool {tool!r}.")


def record_event(
    session: Session,
    *,
    transaction_id: uuid.UUID,
    agent: AgentName,
    event: str,
    summary: str,
    status: EventStatus = EventStatus.SUCCESS,
    payload: dict[str, Any] | None = None,
    latency_ms: int | None = None,
) -> AgentEvent:
    """Append an audit entry.

    `summary` is a short human-readable decision line and `payload` holds the structured
    values behind it. Neither ever carries raw model reasoning or credentials.
    """
    entry = AgentEvent(
        transaction_id=transaction_id,
        agent=agent,
        event=event,
        summary=summary[:MAX_SUMMARY_CHARS],
        status=status,
        payload=payload or {},
        latency_ms=latency_ms,
    )
    session.add(entry)
    return entry


class timed:
    """Context manager yielding elapsed milliseconds, for audit latency."""

    def __init__(self) -> None:
        self.elapsed_ms = 0

    def __enter__(self) -> timed:
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc: object) -> None:
        self.elapsed_ms = int((time.perf_counter() - self._start) * 1000)


def declared_tools(tools: Iterable[str]) -> frozenset[str]:
    return frozenset(tools)
