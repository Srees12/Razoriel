import uuid
from datetime import UTC, datetime

import pytest

from app.models.enums import EventStatus, PolicyDecision, TransactionStatus
from app.models.transaction import Transaction
from app.services import orchestrator


def a_transaction(status: TransactionStatus) -> Transaction:
    return Transaction(
        id=uuid.uuid4(),
        customer_id=uuid.uuid4(),
        status=status,
        request_text="test",
        approval_required=False,
        created_at=datetime.now(UTC),
        events=[],
    )


class FakeSession:
    def __init__(self):
        self.added = []

    def add(self, entity):
        self.added.append(entity)

    def flush(self):
        pass


def test_every_status_has_a_declared_transition_set():
    assert set(orchestrator.TRANSITIONS) == set(TransactionStatus)


def test_terminal_states_go_nowhere():
    for status in orchestrator.TERMINAL:
        assert orchestrator.TRANSITIONS[status] == frozenset()


def test_a_declared_transition_is_applied_and_audited():
    session = FakeSession()
    transaction = a_transaction(TransactionStatus.CREATED)

    orchestrator.transition(
        session,
        transaction,
        TransactionStatus.PARSING,
        event="intent_parsed",
        summary="Parsed.",
    )

    assert transaction.status is TransactionStatus.PARSING
    assert [entry.event for entry in session.added] == ["intent_parsed"]


def test_skipping_policy_validation_is_refused():
    transaction = a_transaction(TransactionStatus.NEGOTIATING)

    with pytest.raises(orchestrator.InvalidTransition):
        orchestrator.transition(
            FakeSession(),
            transaction,
            TransactionStatus.APPROVED,
            event="forced",
            summary="Attempt to approve without policy validation.",
        )
    assert transaction.status is TransactionStatus.NEGOTIATING


def test_a_blocked_transaction_cannot_be_revived():
    for target in TransactionStatus:
        with pytest.raises(orchestrator.InvalidTransition):
            orchestrator.transition(
                FakeSession(),
                a_transaction(TransactionStatus.BLOCKED),
                target,
                event="forced",
                summary="Attempt to revive a blocked transaction.",
            )


def test_approval_is_only_reachable_from_policy_validation_or_a_human():
    sources = {
        status
        for status, targets in orchestrator.TRANSITIONS.items()
        if TransactionStatus.APPROVED in targets
    }

    assert sources == {
        TransactionStatus.POLICY_VALIDATION,
        TransactionStatus.AWAITING_APPROVAL,
    }


def test_the_policy_verdict_maps_to_exactly_one_outcome():
    outcomes = {
        PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED: TransactionStatus.APPROVED,
        PolicyDecision.HUMAN_APPROVAL_REQUIRED: TransactionStatus.AWAITING_APPROVAL,
        PolicyDecision.TRANSACTION_BLOCKED: TransactionStatus.BLOCKED,
    }

    assert set(outcomes) == set(PolicyDecision)
    assert all(
        outcome in orchestrator.TRANSITIONS[TransactionStatus.POLICY_VALIDATION]
        for outcome in outcomes.values()
    )


def test_a_human_cannot_decide_a_transaction_that_was_not_escalated():
    session = FakeSession()
    transaction = a_transaction(TransactionStatus.BLOCKED)
    session.get = lambda *_: transaction

    with pytest.raises(orchestrator.InvalidTransition):
        orchestrator.transition(
            session,
            transaction,
            TransactionStatus.APPROVED,
            event="human_decision",
            summary="Approved by operator.",
        )


def test_a_stop_is_recorded_as_a_blocked_event():
    session = FakeSession()
    transaction = a_transaction(TransactionStatus.PARSING)

    orchestrator._stop(
        session, transaction, event="intent_unclear", summary="Too vague to act on."
    )

    assert transaction.status is TransactionStatus.REJECTED
    assert session.added[0].status is EventStatus.BLOCKED
