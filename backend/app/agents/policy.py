"""Policy engine entry point.

It is deliberately not an LLM-facing agent: `allowed_tools` contains lookups only, and the
verdict is produced by `app.services.policy`. Other agents may read the verdict; none may
issue one.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.base import Agent
from app.models.enums import AgentName
from app.schemas.policy import PolicyEvaluation, PolicyRequest
from app.services import policy as policy_service


class PolicyEngine(Agent):
    name = AgentName.POLICY_ENGINE
    allowed_tools = frozenset({"policy_lookup", "risk_features"})

    def evaluate(self, session: Session, request: PolicyRequest) -> PolicyEvaluation:
        self.check_tool("policy_lookup")
        return policy_service.evaluate(session, request)


policy_engine = PolicyEngine()
