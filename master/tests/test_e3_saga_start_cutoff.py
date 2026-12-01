"""Regresión: un SAGA_START vencido se reconcilia antes de compensar.

PostgreSQL real de pruebas; nunca llama AWS, Wallet ni RabbitMQ.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.config import CITY_ID
from app.database import engine
from app.main import app
from app.models import (
    Cycle,
    LedgerEntry,
    MarketBid,
    MarketOffer,
    OfferReservation,
    OutboundMessage,
    SagaExecution,
    SwapRecord,
)
from app.services.outbox_claims import claim_batch
from app.services.outbox_store import enqueue_broker
from app.services.seller_bid_acceptance import reserve_incoming_bid
from tests.test_e3044_buyer_saga_db import _incoming, _post

ARN = "arn:aws:states:us-east-2:123456789012:stateMachine:saga:live"


def _claim(kind: str = "STEP_FUNCTIONS") -> dict:
    response = TestClient(app).post("/internal/outbox-relay/claims", json={
        "workerId": "recovery-test",
        "deliveryKind": kind,
        "limit": 10,
        "leaseSeconds": 30,
    })
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 1
    return items[0]


def _result(item: dict, outcome: str, **extra):
    return TestClient(app).post(
        f"/internal/outbox-relay/{item['id']}/result",
        json={"claimToken": item["claimToken"], "outcome": outcome, **extra},
    )


def _make_reclaimable(row_id: int) -> None:
    with Session(engine) as session:
        row = session.get(OutboundMessage, row_id)
        row.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.add(row)
        session.commit()


def _seed_seller(monkeypatch, *, explicit_outbox_expiry: bool = False):
    monkeypatch.setenv("E3_SELLER_SAGA_ENABLED", "true")
    monkeypatch.setenv("E3_SELLER_STATE_MACHINE_ARN", ARN)
    now = datetime.now(timezone.utc)
    cycle_id = f"seller-expired-{uuid4()}"
    offer_id = f"{CITY_ID}-{cycle_id}"
    bid_idpk = str(uuid4())
    with Session(engine) as session:
        session.add(Cycle(
            cycle_id=cycle_id,
            created_at=now,
            market_opens_at=now - timedelta(minutes=1),
            market_last_offer_at=now + timedelta(minutes=3),
            market_last_bid_at=now + timedelta(minutes=2),
            market_closes_at=now + timedelta(minutes=4),
            status_payload={"market": {"minBid": 1}},
        ))
        session.add(MarketOffer(
            offer_id=offer_id,
            cycle_id=cycle_id,
            city_id=CITY_ID,
            is_local=True,
            initial_quantity=100,
            remaining_quantity=100,
            price_per_energy=Decimal("4.25"),
            status="ACTIVE",
            published_at=now,
            last_updated_at=now,
        ))
        session.add(MarketBid(
            idpk=bid_idpk,
            msg_id=str(uuid4()),
            cycle_id=cycle_id,
            direction="INCOMING",
            offer_id=offer_id,
            counterpart_city_id="COR",
            quantity=40,
            status="PENDING",
            created_at=now,
        ))
        session.flush()
        assert reserve_incoming_bid(
            session, bid_idpk=bid_idpk, now=now,
        )["status"] == "RESERVED"
        session.commit()

    past = datetime.now(timezone.utc) - timedelta(minutes=2)
    with Session(engine) as session:
        cycle = session.get(Cycle, cycle_id)
        cycle.market_closes_at = past - timedelta(seconds=60)
        saga = session.exec(
            select(SagaExecution).where(SagaExecution.idpk == bid_idpk)
        ).one()
        saga.timeout_at = past
        if explicit_outbox_expiry:
            row = session.exec(select(OutboundMessage).where(
                OutboundMessage.idpk == bid_idpk,
                OutboundMessage.message_type == "SAGA_START",
            )).one()
            row.expires_at = past
            session.add(row)
        session.add(cycle)
        session.add(saga)
        session.commit()
    return bid_idpk, offer_id


def _seed_buyer(monkeypatch):
    monkeypatch.setenv("E3_BUYER_SAGA_ENABLED", "true")
    monkeypatch.setenv("E3_BUYER_STATE_MACHINE_ARN", ARN)
    cycle_id, _, _, message = _incoming()
    _post(message)
    acceptance_idpk = message["idpk"]
    past = datetime.now(timezone.utc) - timedelta(minutes=2)
    with Session(engine) as session:
        cycle = session.get(Cycle, cycle_id)
        cycle.market_closes_at = past - timedelta(seconds=60)
        saga = session.exec(
            select(SagaExecution).where(SagaExecution.idpk == acceptance_idpk)
        ).one()
        saga.timeout_at = past
        swap = session.exec(
            select(SwapRecord).where(SwapRecord.idpk == acceptance_idpk)
        ).one()
        swap.expires_at = past
        session.add(cycle)
        session.add(saga)
        session.add(swap)
        session.commit()
    return acceptance_idpk


def _confirm_not_found_twice() -> tuple[dict, dict]:
    first = _claim()
    first_result = _result(first, "EXECUTION_NOT_FOUND")
    assert first_result.status_code == 200
    assert first_result.json()["status"] == "NOT_FOUND_RECHECK_REQUIRED"
    _make_reclaimable(first["id"])
    second = _claim()
    second_result = _result(second, "EXECUTION_NOT_FOUND")
    assert second_result.status_code == 200, second_result.text
    assert second_result.json()["status"] == "EXPIRED_NOT_STARTED"
    return first, second


def test_broker_is_still_claimable_after_more_than_twenty_attempts():
    now = datetime.now(timezone.utc)
    envelope = {
        "msgId": str(uuid4()), "idpk": str(uuid4()), "type": "offer",
        "timestamp": now.isoformat(), "cityId": CITY_ID,
        "cycleId": "broker-many-attempts",
        "data": {"offerId": "KLD-many", "quantity": 1,
                 "pricePerEnergy": 1},
    }
    with Session(engine) as session:
        row = enqueue_broker(
            session, envelope=envelope, exchange_name="market",
            routing_key=f"market.offer.{CITY_ID}", now=now,
        )
        row.attempt_count = 25
        session.add(row)
        session.commit()
    with Session(engine) as session:
        claims = claim_batch(
            session,
            worker_id="broker-many-attempts",
            kinds=("BROKER",),
            now=now + timedelta(seconds=1),
        )
        assert [item.idpk for item in claims] == [envelope["idpk"]]
        assert claims[0].attempt_count == 26


def test_attempt_count_never_terminalizes_a_live_saga(monkeypatch):
    idpk, _ = _seed_seller(monkeypatch)
    future = datetime.now(timezone.utc) + timedelta(minutes=5)
    with Session(engine) as session:
        saga = session.exec(
            select(SagaExecution).where(SagaExecution.idpk == idpk)
        ).one()
        saga.timeout_at = future
        cycle = session.get(Cycle, saga.cycle_id)
        cycle.market_closes_at = future - timedelta(seconds=60)
        row = session.exec(
            select(OutboundMessage).where(OutboundMessage.idpk == idpk)
        ).one()
        row.attempt_count = 200
        session.add(saga)
        session.add(cycle)
        session.add(row)
        session.commit()
    item = _claim()
    assert item["idpk"] == idpk


def test_seller_expiry_releases_hold_without_changing_remaining(monkeypatch):
    idpk, offer_id = _seed_seller(
        monkeypatch, explicit_outbox_expiry=True,
    )
    first, second = _confirm_not_found_twice()
    assert first["id"] == second["id"]
    with Session(engine) as session:
        row = session.get(OutboundMessage, first["id"])
        saga = session.exec(select(SagaExecution).where(
            SagaExecution.idpk == idpk)).one()
        swap = session.exec(select(SwapRecord).where(
            SwapRecord.idpk == idpk)).one()
        bid = session.exec(select(MarketBid).where(
            MarketBid.idpk == idpk)).one()
        hold = session.exec(select(OfferReservation).where(
            OfferReservation.bid_idpk == idpk)).one()
        offer = session.exec(select(MarketOffer).where(
            MarketOffer.offer_id == offer_id)).one()
        assert row.dispatch_required is False
        assert row.last_error == "SAGA_START_EXPIRED_NOT_STARTED"
        assert saga.status == "TIMED_OUT" and saga.execution_arn is None
        assert swap.status == "EXPIRED"
        assert swap.rejection_reason == "SAGA_EXECUTION_NEVER_STARTED"
        assert bid.status == "EXPIRED"
        assert hold.status == "RELEASED"
        assert offer.remaining_quantity == 100
        assert session.exec(select(LedgerEntry)).all() == []


def test_buyer_expiry_closes_intent_without_artificial_ledger(monkeypatch):
    idpk = _seed_buyer(monkeypatch)
    _confirm_not_found_twice()
    with Session(engine) as session:
        saga = session.exec(select(SagaExecution).where(
            SagaExecution.idpk == idpk)).one()
        swap = session.exec(select(SwapRecord).where(
            SwapRecord.idpk == idpk)).one()
        bid = session.exec(select(MarketBid).where(
            MarketBid.idpk == swap.source_bid_idpk)).one()
        assert saga.status == "TIMED_OUT"
        assert swap.status == "EXPIRED" and swap.accept_attempts == 0
        assert bid.status == "EXPIRED"
        assert session.exec(select(LedgerEntry)).all() == []


def test_ambiguous_aws_failure_keeps_seller_hold(monkeypatch):
    idpk, _ = _seed_seller(monkeypatch)
    item = _claim()
    response = _result(
        item, "FAILED", error="DescribeExecution timeout",
        retryAfterSeconds=5,
    )
    assert response.status_code == 200
    with Session(engine) as session:
        row = session.get(OutboundMessage, item["id"])
        hold = session.exec(select(OfferReservation).where(
            OfferReservation.bid_idpk == idpk)).one()
        saga = session.exec(select(SagaExecution).where(
            SagaExecution.idpk == idpk)).one()
        assert row.dispatch_required is True and row.status == "FAILED"
        assert hold.status == "HOLD"
        assert saga.status == "PENDING_START"


def test_existing_execution_after_lost_response_is_recovered(monkeypatch):
    idpk, _ = _seed_seller(monkeypatch)
    item = _claim()
    machine = item["stateMachineArn"].split(":live", 1)[0]
    execution_arn = machine.replace(":stateMachine:", ":execution:") + f":{idpk}"
    response = _result(
        item, "STARTED", executionArn=execution_arn,
        executionStatus="RUNNING",
    )
    assert response.status_code == 200, response.text
    with Session(engine) as session:
        saga = session.exec(select(SagaExecution).where(
            SagaExecution.idpk == idpk)).one()
        assert saga.execution_arn == execution_arn
        assert saga.status == "RUNNING"
    assert _result(item, "EXECUTION_NOT_FOUND").status_code == 409


def test_historical_null_expiry_uses_durable_saga_timeout(monkeypatch):
    idpk, _ = _seed_seller(monkeypatch)
    item = _claim()
    assert item["idpk"] == idpk
    assert item["expiresAt"] is None
    assert item["sagaDeadlineAt"] is not None


def test_second_not_found_with_wallet_attempt_is_not_safe(monkeypatch):
    idpk, _ = _seed_seller(monkeypatch)
    first = _claim()
    assert _result(first, "EXECUTION_NOT_FOUND").status_code == 200
    _make_reclaimable(first["id"])
    with Session(engine) as session:
        swap = session.exec(select(SwapRecord).where(
            SwapRecord.idpk == idpk)).one()
        swap.proposal_attempt_count = 1
        session.add(swap)
        session.commit()
    second = _claim()
    response = _result(second, "EXECUTION_NOT_FOUND")
    assert response.status_code == 200
    assert response.json()["status"] == "RECONCILIATION_PENDING"
    with Session(engine) as session:
        row = session.get(OutboundMessage, second["id"])
        hold = session.exec(select(OfferReservation).where(
            OfferReservation.bid_idpk == idpk)).one()
        assert hold.status == "HOLD"
        assert row.dispatch_required is True and row.status == "FAILED"
        assert row.last_error.startswith("SAGA_START_RECONCILIATION_PENDING:")
