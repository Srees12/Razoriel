"""Payment Agent.

The only agent holding `payment_execute`, and holding it buys very little: the tool is a
call into `app.services.payment`, which re-checks authorization itself. The agent cannot
name an amount, a payee, or a retry count, so compromising it does not compromise the
money — it just means someone can ask the service to do what policy already permitted.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.agents.base import Agent
from app.models.enums import AgentName
from app.schemas.payment import PaymentConfirmation, PaymentRequest, PaymentResult
from app.services import payment as payment_service


class PaymentAgent(Agent):
    name = AgentName.PAYMENT_AGENT
    allowed_tools = frozenset({"payment_execute", "payment_confirm"})

    def pay(
        self, session: Session, transaction_id: uuid.UUID, request: PaymentRequest
    ) -> PaymentResult:
        self.check_tool("payment_execute")
        return payment_service.pay(session, transaction_id, request)

    def confirm(
        self, session: Session, transaction_id: uuid.UUID, confirmation: PaymentConfirmation
    ) -> PaymentResult:
        """Settle a Razorpay Checkout callback. The proof is verified in the service."""
        self.check_tool("payment_confirm")
        return payment_service.confirm(session, transaction_id, confirmation)


payment_agent = PaymentAgent()
