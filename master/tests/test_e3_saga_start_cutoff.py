"""Corte de reintentos de SAGA_START cuando StartExecution falla siempre.

Integración PostgreSQL, igual que `test_e3026_outbox_db.py`: requiere
`DATABASE_URL` apuntando a `energyshark_test_*`.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlmodel import Session, select

from app.database import engine
from app.models import Cycle, OutboundMessage, SagaExecution
from app.services.outbox_claims import (
    claim_batch,
    expire_unstartable_saga_starts,
    finish_claim,
)
from app.services.outbox_store import enqueue_saga_start
from app.services.saga_tokens import get_or_create_saga_execution

T0 = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
ARN = "arn:aws:states:us-east-2:123456789012:stateMachine:energyshark-seller"


def _seed_saga(session, *, cycle_id: str | None = None, with_cycle: bool = False):
    """Intención + correlación local en el mismo commit, como el caller real."""

    idpk = str(uuid4())
    cycle_id = cycle_id or f"e3cutoff-{uuid4()}"
    if with_cycle:
        session.add(Cycle(cycle_id=cycle_id, created_at=T0,
                          market_closes_at=T0 + timedelta(minutes=5)))
        session.flush()
    get_or_create_saga_execution(
        session, idpk=idpk, role="SELLER", cycle_id=cycle_id,
        timeout_at=T0 + timedelta(minutes=6), now=T0,
    )
    row = enqueue_saga_start(
        session, idpk=idpk, role="SELLER", state_machine_arn=ARN,
        execution_input={"role": "SELLER", "idpk": idpk, "cycleId": cycle_id},
        cycle_id=cycle_id, now=T0,
    )
    session.commit()
    return row.id, idpk


def _fail_start(session, *, row_id: int, attempts: int, max_attempts: int):
    """Simula AccessDenied en StartExecution: reclama y confirma FAILED."""

    for number in range(attempts):
        moment = T0 + timedelta(seconds=number)
        claims = claim_batch(
            session, worker_id="step-relay", kinds=("STEP_FUNCTIONS",),
            max_attempts=max_attempts, now=moment,
        )
        assert [row.id for row in claims] == [row_id]
        assert finish_claim(
            session, row_id=row_id, claim_token=claims[0].claim_token,
            outcome="FAILED", error="AccessDeniedException", now=moment,
        )
        session.commit()


def test_attempt_cap_stops_claiming_a_saga_that_never_starts():
    with Session(engine) as session:
        row_id, _ = _seed_saga(session)
    with Session(engine) as session:
        _fail_start(session, row_id=row_id, attempts=3, max_attempts=3)
    with Session(engine) as session:
        assert claim_batch(
            session, worker_id="step-relay", kinds=("STEP_FUNCTIONS",),
            max_attempts=3, now=T0 + timedelta(minutes=1),
        ) == []
        session.rollback()


def test_exhausted_attempts_close_intent_and_saga_as_timed_out():
    with Session(engine) as session:
        row_id, idpk = _seed_saga(session)
    with Session(engine) as session:
        _fail_start(session, row_id=row_id, attempts=3, max_attempts=3)

    with Session(engine) as session:
        closed = expire_unstartable_saga_starts(
            session, max_attempts=3, now=T0 + timedelta(minutes=2),
        )
        assert closed == 1
        session.commit()

    with Session(engine) as session:
        row = session.get(OutboundMessage, row_id)
        assert row.dispatch_required is False
        assert row.status == "FAILED"
        assert row.last_error == "SAGA_START_ATTEMPTS_EXHAUSTED"
        saga = session.exec(
            select(SagaExecution).where(SagaExecution.idpk == idpk)
        ).one()
        assert saga.status == "TIMED_OUT"
        assert saga.terminal_at is not None
        # Idempotente: no hay nada más que cerrar.
        assert expire_unstartable_saga_starts(
            session, max_attempts=3, now=T0 + timedelta(minutes=3),
        ) == 0
        session.rollback()


def test_live_claim_is_never_closed_by_the_sweep():
    with Session(engine) as session:
        row_id, _ = _seed_saga(session)
    with Session(engine) as session:
        claims = claim_batch(
            session, worker_id="step-relay", kinds=("STEP_FUNCTIONS",),
            lease_seconds=60, now=T0,
        )
        assert [row.id for row in claims] == [row_id]
        session.commit()

    with Session(engine) as session:
        # attempt_count=1 >= 1, pero el lease sigue vigente: no se toca.
        assert expire_unstartable_saga_starts(
            session, max_attempts=1, now=T0 + timedelta(seconds=30),
        ) == 0
        session.commit()

    with Session(engine) as session:
        assert expire_unstartable_saga_starts(
            session, max_attempts=1, now=T0 + timedelta(seconds=61),
        ) == 1
        session.commit()


def test_saga_start_survives_closes_at_to_compensate_after_recovery():
    """Invariante vigente: el cierre del ciclo no expira la intención."""

    with Session(engine) as session:
        row_id, _ = _seed_saga(session, with_cycle=True)
    with Session(engine) as session:
        claims = claim_batch(
            session, worker_id="late-recovery", kinds=("STEP_FUNCTIONS",),
            now=T0 + timedelta(minutes=7),
        )
        assert [row.id for row in claims] == [row_id]
        session.rollback()
