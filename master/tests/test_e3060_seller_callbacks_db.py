"""Regresion: callbacks seller durables sin AWS, Wallet ni RabbitMQ reales."""
from datetime import timedelta
from uuid import uuid4

from sqlmodel import Session, select

from app.database import engine
from app.models import LedgerEntry, SagaExecution, SagaTaskToken, SwapRecord
from app.services.saga_callback_dispatch import (
    claim_saga_callbacks,
    finish_saga_callback,
)
from app.services.saga_tokens import register_task_token
from app.services.wallet_service import WalletService
from tests.test_e3041_seller_bid_accepted_db import seller_case, _wallet_event


def _register(case, wait_type, *, swap_id=None, correlation=True, seconds=120):
    now, _, _, bid, _ = case
    with Session(engine) as session:
        saga = session.exec(select(SagaExecution).where(
            SagaExecution.idpk == bid,
        )).one()
        token, created = register_task_token(
            session, saga,
            task_token=f"seller-{wait_type.lower()}-{uuid4()}",
            wait_type=wait_type,
            correlation_idpk=bid if correlation else None,
            swap_id=swap_id,
            timeout_at=now + timedelta(seconds=seconds),
            now=now,
        )
        assert created
        session.commit()
        return token.id


def _proposed(case):
    data, expires_at = _wallet_event(case)
    with Session(engine) as session:
        record = WalletService(client=object()).process_swap_event(
            session, event_type="swap-proposed", data=data,
        )
        assert record is not None
        session.commit()
    return data, expires_at


def _terminal(data, event_type="swap-settled"):
    with Session(engine) as session:
        record = WalletService(client=object()).process_swap_event(
            session, event_type=event_type,
            data={"swapId": data["swapId"], "idpk": str(uuid4())},
            rejection_reason=("INSUFFICIENT_ASSET"
                              if event_type == "swap-rejected" else None),
        )
        assert record is not None
        session.commit()


def _claim(case, **kwargs):
    with Session(engine) as session:
        rows = claim_saga_callbacks(session, now=case[0], **kwargs)
        session.commit()
        return rows


def _finish(case, item, outcome="SUCCEEDED", **kwargs):
    with Session(engine) as session:
        changed = finish_saga_callback(
            session, token_id=item["id"], claim_token=item["claimToken"],
            outcome=outcome, now=case[0], **kwargs,
        )
        session.commit()
        return changed


def test_seller_proposal_and_terminal_callbacks_follow_durable_wallet_facts(seller_case):
    case = seller_case
    proposal_id = _register(case, "PROPOSAL")
    assert _claim(case) == []  # HTTP 202/SUBMITTED no reanuda la saga.

    data, expires_at = _proposed(case)
    proposal = _claim(case)
    assert len(proposal) == 1
    proposal = proposal[0]
    assert proposal["id"] == proposal_id
    assert proposal["sagaExecutionId"] == case[3]
    assert proposal["correlationIdpk"] == case[3]
    assert proposal["role"] == "SELLER"
    assert proposal["waitType"] == "PROPOSAL"
    assert proposal["swapId"] == data["swapId"]
    assert proposal["eventType"] == "swap-proposed"
    assert proposal["outcome"] == "PROPOSED"
    assert proposal["expiresAt"] == expires_at.isoformat().replace("+00:00", "Z")
    assert _finish(case, proposal)

    terminal_id = _register(
        case, "TERMINAL", swap_id=data["swapId"], correlation=True,
    )
    assert _claim(case) == []
    _terminal(data)
    terminal = _claim(case)[0]
    assert terminal["id"] == terminal_id
    assert terminal["role"] == "SELLER"
    assert terminal["waitType"] == "TERMINAL"
    assert terminal["eventType"] == "swap-settled"
    assert terminal["outcome"] == "SETTLED"
    assert _finish(case, terminal)

    # Un replay del hecho Wallet no reabre el token ni duplica el ledger.
    _terminal(data)
    assert _claim(case) == []
    with Session(engine) as session:
        entries = session.exec(select(LedgerEntry).where(
            LedgerEntry.cycle_id == case[1],
            LedgerEntry.operation_type == "SWAP_SETTLED",
        )).all()
        assert len(entries) == 1


def test_early_and_out_of_order_seller_events_are_recovered(seller_case):
    case = seller_case
    data, _ = _proposed(case)
    _terminal(data, "swap-rejected")

    # El terminal llego antes de que AWS alcanzara siquiera la espera PROPOSAL.
    proposal_id = _register(case, "PROPOSAL")
    proposal = _claim(case)[0]
    assert proposal["id"] == proposal_id
    assert proposal["outcome"] == "PROPOSED"
    assert _finish(case, proposal)

    terminal_id = _register(
        case, "TERMINAL", swap_id=data["swapId"], correlation=True,
    )
    terminal = _claim(case)[0]
    assert terminal["id"] == terminal_id
    assert terminal["outcome"] == "REJECTED"
    assert terminal["eventType"] == "swap-rejected"


def test_deployed_terminal_token_without_idpk_uses_strict_seller_swap_fallback(seller_case):
    case = seller_case
    data, _ = _proposed(case)
    _terminal(data, "swap-expired")
    token_id = _register(
        case, "TERMINAL", swap_id=data["swapId"], correlation=False,
    )
    item = _claim(case)[0]
    assert item["id"] == token_id and item["outcome"] == "EXPIRED"

    # Un swapId distinto no puede aprovechar la compatibilidad transitoria.
    assert _finish(case, item)
    wrong_id = _register(
        case, "TERMINAL", swap_id="different-swap", correlation=False,
    )
    assert _claim(case) == []
    with Session(engine) as session:
        assert session.get(SagaTaskToken, wrong_id).status == "WAITING"


def test_seller_callback_lease_is_recoverable_and_stale_claim_is_fenced(seller_case):
    case = seller_case
    data, _ = _proposed(case)
    _register(case, "TERMINAL", swap_id=data["swapId"], correlation=True)
    _terminal(data, "swap-cancelled")

    first = _claim(case, lease_seconds=5)[0]
    later = case[0] + timedelta(seconds=6)
    with Session(engine) as session:
        recovered = claim_saga_callbacks(session, now=later, lease_seconds=5)[0]
        session.commit()
    assert recovered["id"] == first["id"]
    assert recovered["claimToken"] != first["claimToken"]
    assert not _finish(case, first)
    with Session(engine) as session:
        assert finish_saga_callback(
            session, token_id=recovered["id"],
            claim_token=recovered["claimToken"], outcome="SUCCEEDED", now=later,
        )
        session.commit()


def test_seller_wrong_idpk_or_expired_token_is_never_dispatched(seller_case):
    case = seller_case
    _proposed(case)
    token_id = _register(case, "PROPOSAL")
    with Session(engine) as session:
        token = session.get(SagaTaskToken, token_id)
        token.correlation_idpk = str(uuid4())
        session.add(token)
        session.commit()
    assert _claim(case) == []
    with Session(engine) as session:
        token = session.get(SagaTaskToken, token_id)
        token.correlation_idpk = case[3]
        token.timeout_at = case[0] - timedelta(seconds=1)
        session.add(token)
        session.commit()
    assert _claim(case) == []
