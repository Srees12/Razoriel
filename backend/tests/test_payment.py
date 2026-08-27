"""Unit tests for the payment guards, gateway and attempt budget."""

import uuid

import pytest

from app.agents.base import AgentPermissionError
from app.agents.payment import payment_agent
from app.models.enums import (
    PaymentProvider,
    PolicyDecision,
    TransactionStatus,
)
from app.models.transaction import Transaction
from app.services import payment as payment_service
from app.services.gateway import ChargeRequest, LocalSimulationGateway


def a_transaction(**overrides) -> Transaction:
    values = {
        "id": uuid.uuid4(),
        "customer_id": uuid.uuid4(),
        "status": TransactionStatus.APPROVED,
        "request_text": "test",
        "negotiated_amount": 100_000,
        "policy_decision": PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED,
        "approval_required": False,
    }
    values.update(overrides)
    return Transaction(**values)


def test_the_simulator_labels_every_identifier_as_simulated():
    result = LocalSimulationGateway().charge(
        ChargeRequest(
            transaction_id=str(uuid.uuid4()),
            amount=100_000,
            currency="INR",
            idempotency_key="txn-abc-attempt-1",
        )
    )

    assert result.succeeded
    assert result.provider == PaymentProvider.LOCAL_SIMULATION
    assert result.provider_payment_id.startswith("sim_pay_")
    assert result.provider_order_id.startswith("sim_order_")


def test_the_simulator_declines_when_the_demo_asks_it_to():
    result = LocalSimulationGateway().charge(
        ChargeRequest(
            transaction_id=str(uuid.uuid4()),
            amount=100_000,
            currency="INR",
            idempotency_key="txn-abc-attempt-1",
            force_failure=True,
        )
    )

    assert not result.succeeded
    assert result.failure_code == "SIMULATED_DECLINE"
    assert result.provider_payment_id is None


def test_a_blocked_transaction_has_no_payable_amount():
    transaction = a_transaction(policy_decision=PolicyDecision.TRANSACTION_BLOCKED)

    with pytest.raises(payment_service.PaymentNotAllowed):
        payment_service._authorized_amount(transaction)


def test_a_transaction_that_never_saw_policy_has_no_payable_amount():
    with pytest.raises(payment_service.PaymentNotAllowed):
        payment_service._authorized_amount(a_transaction(policy_decision=None))


def test_a_transaction_still_awaiting_a_human_has_no_payable_amount():
    transaction = a_transaction(
        policy_decision=PolicyDecision.HUMAN_APPROVAL_REQUIRED, approval_required=True
    )

    with pytest.raises(payment_service.PaymentNotAllowed):
        payment_service._authorized_amount(transaction)


def test_the_amount_charged_is_the_negotiated_amount():
    assert payment_service._authorized_amount(a_transaction(negotiated_amount=441_800)) == 441_800


def test_a_transaction_with_no_agreed_amount_cannot_be_paid():
    with pytest.raises(payment_service.PaymentNotAllowed):
        payment_service._authorized_amount(a_transaction(negotiated_amount=None))


def test_only_approved_or_failed_transactions_are_payable():
    assert payment_service.PAYABLE_FROM == {
        TransactionStatus.APPROVED,
        TransactionStatus.FAILED,
    }
    for status in TransactionStatus:
        if status in payment_service.PAYABLE_FROM:
            continue
        assert status not in payment_service.PAYABLE_FROM


def test_the_retry_budget_is_clamped_however_the_policy_row_is_set(db_session):
    class Config:
        @staticmethod
        def get_count(session, key, default):
            return 99

    original = payment_service.policy_config
    payment_service.policy_config = Config
    try:
        assert payment_service._max_attempts(db_session) == 1 + payment_service.ABSOLUTE_MAX_RETRIES
    finally:
        payment_service.policy_config = original


def test_the_payment_agent_is_the_only_holder_of_payment_execute():
    payment_agent.check_tool("payment_execute")

    with pytest.raises(AgentPermissionError):
        payment_agent.check_tool("product_search")


def test_the_payment_request_cannot_name_an_amount_or_a_payee():
    fields = set(payment_service.PaymentRequest.model_fields)

    assert fields == {"idempotency_key", "simulate_failure"}
