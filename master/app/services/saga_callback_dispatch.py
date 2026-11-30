"""Despacho durable de callbacks Wallet para sagas buyer y seller.

El consumidor E2 sigue siendo el unico escritor del ledger y de las reservas.
Este servicio solo reclama task tokens cuando el hecho Wallet correspondiente
ya esta persistido en ``SwapRecord``. AWS y el commit pertenecen al relay y al
caller, respectivamente.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import and_, or_
from sqlmodel import Session, select

from ..models import SagaExecution, SagaTaskToken, SwapRecord

TERMINAL_OUTCOMES = frozenset({"SETTLED", "REJECTED", "EXPIRED", "CANCELLED"})
_EVENT_BY_OUTCOME = {
    "SETTLED": "swap-settled",
    "REJECTED": "swap-rejected",
    "EXPIRED": "swap-expired",
    "CANCELLED": "swap-cancelled",
}


def _now(value: datetime | None) -> datetime:
    moment = value or datetime.now(timezone.utc)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("SAGA_CALLBACK_NOW_TIMEZONE_REQUIRED")
    return moment.astimezone(timezone.utc)


def _instant(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def claim_saga_callbacks(
    session: Session, *, limit: int = 20, lease_seconds: int = 15,
    now: datetime | None = None,
) -> list[dict]:
    """Reclama callbacks correlacionados usando SKIP LOCKED y lease recuperable.

    El join por ``SagaExecution.idpk == SwapRecord.idpk`` fija la operacion
    economica. Buyer conserva su correlacion estricta previa. Seller admite
    ``correlation_idpk`` nulo solamente en esperas TERMINAL creadas por la ASL
    desplegada antes de esta correccion; aun exige rol, ejecucion y swapId.
    """
    if not 1 <= limit <= 100 or not 1 <= lease_seconds <= 60:
        raise ValueError("SAGA_CALLBACK_CLAIM_LIMIT_INVALID")
    moment = _now(now)

    buyer_terminal = and_(
        SagaExecution.role == "BUYER",
        SwapRecord.role == "ACCEPTOR",
        SwapRecord.status.in_(TERMINAL_OUTCOMES),
        SwapRecord.swap_id == SagaExecution.swap_id,
        SagaTaskToken.swap_id == SwapRecord.swap_id,
        SagaTaskToken.correlation_idpk == SagaExecution.idpk,
        SagaTaskToken.wait_type == "TERMINAL",
    )
    seller_proposal = and_(
        SagaExecution.role == "SELLER",
        SwapRecord.role == "PROPOSER",
        SwapRecord.status.in_({"PROPOSED", *TERMINAL_OUTCOMES}),
        SwapRecord.swap_id.is_not(None),
        SwapRecord.expires_at.is_not(None),
        SagaTaskToken.correlation_idpk == SagaExecution.idpk,
        SagaTaskToken.wait_type == "PROPOSAL",
        or_(SagaTaskToken.swap_id.is_(None),
            SagaTaskToken.swap_id == SwapRecord.swap_id),
    )
    seller_terminal = and_(
        SagaExecution.role == "SELLER",
        SwapRecord.role == "PROPOSER",
        SwapRecord.status.in_(TERMINAL_OUTCOMES),
        SagaTaskToken.swap_id == SwapRecord.swap_id,
        SagaTaskToken.wait_type == "TERMINAL",
        or_(SagaTaskToken.correlation_idpk == SagaExecution.idpk,
            SagaTaskToken.correlation_idpk.is_(None)),
    )

    rows = session.exec(
        select(SagaTaskToken, SagaExecution, SwapRecord)
        .join(SagaExecution, SagaExecution.id == SagaTaskToken.saga_execution_id)
        .join(SwapRecord, SwapRecord.idpk == SagaExecution.idpk)
        .where(
            SagaExecution.status == "WAITING",
            SagaTaskToken.timeout_at > moment,
            or_(buyer_terminal, seller_proposal, seller_terminal),
            or_(
                and_(SagaTaskToken.status == "WAITING",
                     or_(SagaTaskToken.claim_until.is_(None),
                         SagaTaskToken.claim_until <= moment)),
                and_(SagaTaskToken.status == "DISPATCHING",
                     SagaTaskToken.claim_until <= moment),
            ),
        )
        .order_by(SagaTaskToken.id)
        .limit(limit)
        .with_for_update(of=SagaTaskToken, skip_locked=True)
    ).all()

    result: list[dict] = []
    for token, execution, swap in rows:
        claim = str(uuid4())
        token.status = "DISPATCHING"
        token.claim_token = claim
        token.claim_until = moment + timedelta(seconds=lease_seconds)
        session.add(token)

        proposal = token.wait_type == "PROPOSAL"
        outcome = "PROPOSED" if proposal else swap.status
        item = {
            "id": token.id,
            "claimToken": claim,
            "taskToken": token.task_token,
            "sagaExecutionId": execution.idpk,
            "correlationIdpk": execution.idpk,
            "role": execution.role,
            "waitType": token.wait_type,
            "swapId": swap.swap_id,
            "eventType": "swap-proposed" if proposal else _EVENT_BY_OUTCOME[outcome],
            "outcome": outcome,
        }
        if proposal:
            # seller_proposal exige expires_at no nulo.
            item["expiresAt"] = _instant(swap.expires_at)  # type: ignore[arg-type]
        result.append(item)
    session.flush()
    return result


def finish_saga_callback(
    session: Session, *, token_id: int, claim_token: str,
    outcome: str, retry_seconds: int = 2, now: datetime | None = None,
) -> bool:
    """Aplica el resultado con fencing; solo ACK AWS produce SUCCEEDED."""
    if outcome not in {"SUCCEEDED", "RETRY", "AMBIGUOUS"}:
        raise ValueError("SAGA_CALLBACK_RESULT_UNKNOWN")
    if not isinstance(claim_token, str) or not claim_token:
        raise ValueError("SAGA_CALLBACK_CLAIM_REQUIRED")
    if not 1 <= retry_seconds <= 60:
        raise ValueError("SAGA_CALLBACK_RETRY_INVALID")
    moment = _now(now)
    token = session.exec(
        select(SagaTaskToken).where(SagaTaskToken.id == token_id).with_for_update()
    ).one_or_none()
    if token is None or token.status != "DISPATCHING" or token.claim_token != claim_token:
        return False
    token.claim_token = None
    if outcome == "SUCCEEDED":
        token.status = "SUCCEEDED"
        token.claim_until = None
        token.completed_at = moment
    elif outcome == "RETRY":
        token.status = "WAITING"
        token.claim_until = moment + timedelta(seconds=retry_seconds)
    else:
        # AWS puede haber consumido el token; no inventar exito ni reintentar.
        token.status = "AMBIGUOUS"
        token.claim_until = None
        token.completed_at = moment
    session.add(token)
    session.flush()
    return True
