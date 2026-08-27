"""Merchant Agent: answers a buyer's ask with a quote it is allowed to give.

The agent is a thin, permissioned wrapper over `app.services.merchant`. All pricing
logic — the floor, the auto-accept band, the per-round concession — is deterministic
code in that service, so the agent has nothing to be talked out of.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.agents.base import Agent
from app.models.enums import AgentName
from app.schemas.quote import Quote, QuoteRequest
from app.services import merchant as merchant_service


class MerchantAgent(Agent):
    name = AgentName.MERCHANT_AGENT
    allowed_tools = frozenset({"product_detail", "merchant_quote"})

    def quote(self, session: Session, request: QuoteRequest) -> Quote:
        self.check_tool("merchant_quote")
        return merchant_service.build_quote(session, request)


merchant_agent = MerchantAgent()
