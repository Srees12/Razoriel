"""Risk Agent: reads features, returns a score.

The agent is a permissioned entry point to `app.services.risk`; the scoring itself is
arithmetic over database values. It cannot approve a payment — a BLOCK is a fact the
policy engine and orchestrator act on, not something this agent executes.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.base import Agent
from app.models.enums import AgentName
from app.schemas.risk import RiskRequest, RiskResult
from app.services import risk as risk_service


class RiskAgent(Agent):
    name = AgentName.RISK_AGENT
    allowed_tools = frozenset({"risk_features", "policy_lookup"})

    def assess(self, session: Session, request: RiskRequest) -> RiskResult:
        self.check_tool("risk_features")
        return risk_service.assess(session, request)


risk_agent = RiskAgent()
