"""Negotiation Agent: runs the bounded haggling loop between buyer and merchant.

It coordinates; it does not price. The buyer's ceiling comes from the request, the
merchant's floor stays inside the merchant service, and the round limit comes from the
`policies` table. The agent cannot pay for whatever it agrees to.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.base import Agent
from app.models.enums import AgentName
from app.schemas.negotiation import NegotiationRequest, NegotiationResult
from app.services import negotiation as negotiation_service


class NegotiationAgent(Agent):
    name = AgentName.NEGOTIATION_AGENT
    allowed_tools = frozenset({"product_detail", "merchant_quote", "policy_lookup"})

    def run(self, session: Session, request: NegotiationRequest) -> NegotiationResult:
        self.check_tool("merchant_quote")
        self.check_tool("policy_lookup")
        return negotiation_service.negotiate(session, request)


negotiation_agent = NegotiationAgent()
