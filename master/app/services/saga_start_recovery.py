"""Reconciliación durable de inicios Standard que vencieron sin ACK local.

El relay consulta AWS antes de decidir. Master solo libera estado económico
después de dos observaciones consecutivas ``ExecutionDoesNotExist`` y cuando
las filas locales prueban que ninguna operación Wallet fue intentada.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from ..models import (
    Cycle,
    MarketBid,
    MarketOffer,
    OfferReservation,
    OutboundMessage,
    SagaExecution,
    SagaTaskToken,
    SwapRecord,
)
from .saga_tokens import mark_saga_terminal
from .swap_timeouts import _expire_record


NOT_FOUND_EVIDENCE = "SAGA_EXECUTION_NOT_FOUND_AFTER_TIMEOUT"
NOT_STARTED_TERMINAL = "SAGA_START_EXPIRED_NOT_STARTED"
# Supera el peor tiempo normal del cliente Connector (3 intentos con
# connect/read timeout 3/5 s) antes de aceptar una segunda ausencia. Esto
# evita competir con un StartExecution antiguo cuyo lease expiró durante I/O.
NOT_FOUND_RECHECK_SECONDS = 30


class SagaStartResolutionUnsafe(RuntimeError):
    """La evidencia no permite liberar reservas ni cerrar la operación."""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("SAGA_START_DEADLINE_TIMEZONE_REQUIRED")
    return value.astimezone(timezone.utc)


def saga_start_deadline(
    session: Session, row: OutboundMessage,
) -> datetime:
    """Devuelve el plazo comercial más estricto de una intención.

    ``SagaExecution.timeout_at`` permite recuperar filas históricas cuyo
    ``OutboundMessage.expires_at`` quedó en NULL. El cierre + 60 segundos es
    el límite AD7; para Buyer también rige la expiración del swap/token.
    """

    if row.delivery_kind != "STEP_FUNCTIONS" or row.message_type != "SAGA_START":
        raise ValueError("SAGA_START_REQUIRED")
    saga = session.exec(
        select(SagaExecution).where(SagaExecution.idpk == row.idpk)
    ).one_or_none()
    if saga is None:
        raise ValueError("SAGA_EXECUTION_REQUIRED")
    deadlines = [_utc(saga.timeout_at)]
    if row.expires_at is not None:
        deadlines.append(_utc(row.expires_at))
    cycle = session.get(Cycle, saga.cycle_id) if saga.cycle_id else None
    if cycle is not None and cycle.market_closes_at is not None:
        deadlines.append(_utc(cycle.market_closes_at) + timedelta(seconds=60))
    swap = session.exec(
        select(SwapRecord).where(SwapRecord.idpk == saga.idpk)
    ).one_or_none()
    if swap is not None and swap.expires_at is not None:
        deadlines.append(_utc(swap.expires_at))
    return min(deadlines)


def _claim_is_current(row: OutboundMessage, claim_token: str, now: datetime) -> bool:
    return bool(
        row.dispatch_required
        and row.status == "CLAIMED"
        and claim_token
        and row.claim_token == claim_token
        and row.lease_until is not None
        and row.lease_until > now
    )


def resolve_expired_saga_start_not_found(
    session: Session,
    *,
    row_id: int,
    claim_token: str,
    now: datetime,
) -> bool:
    """Cierra una intención cuya ejecución AWS no existe, con fencing.

    La primera observación se persiste como ``NOT_FOUND_EVIDENCE`` mediante
    ``finish_claim``. Esta función exige esa evidencia previa y corresponde a
    una segunda consulta AWS, separada por el backoff durable del outbox.
    """

    moment = _utc(now)
    row = session.exec(
        select(OutboundMessage)
        .where(OutboundMessage.id == row_id)
        .with_for_update()
    ).one_or_none()
    if row is None or not _claim_is_current(row, claim_token, moment):
        return False
    if (
        row.delivery_kind != "STEP_FUNCTIONS"
        or row.message_type != "SAGA_START"
        or row.execution_arn is not None
        or row.last_error != NOT_FOUND_EVIDENCE
        or saga_start_deadline(session, row) > moment
    ):
        raise SagaStartResolutionUnsafe("SAGA_START_NOT_SAFE_TO_EXPIRE")

    saga = session.exec(
        select(SagaExecution)
        .where(SagaExecution.idpk == row.idpk)
        .with_for_update()
    ).one()
    if saga.execution_arn is not None or saga.status != "PENDING_START":
        raise SagaStartResolutionUnsafe("SAGA_START_ALREADY_OBSERVED")
    token_exists = session.exec(
        select(SagaTaskToken.id).where(
            SagaTaskToken.saga_execution_id == saga.id
        ).limit(1)
    ).first()
    if token_exists is not None:
        raise SagaStartResolutionUnsafe("SAGA_START_HAS_TASK_TOKEN")

    swap = session.exec(
        select(SwapRecord)
        .where(SwapRecord.idpk == saga.idpk)
        .with_for_update()
    ).one_or_none()
    if swap is None or swap.status != "SUBMITTED":
        raise SagaStartResolutionUnsafe("SAGA_START_SWAP_NOT_PRISTINE")

    if saga.role == "SELLER":
        reservation = session.exec(
            select(OfferReservation).where(
                OfferReservation.bid_idpk == saga.idpk
            )
        ).one_or_none()
        if reservation is None:
            raise SagaStartResolutionUnsafe("SELLER_HOLD_REQUIRED")
        # Respeta el orden de bloqueo de AD4 antes de mutar bid/reserva.
        session.exec(
            select(MarketOffer)
            .where(MarketOffer.offer_id == reservation.offer_id)
            .with_for_update()
        ).one()
        bid = session.exec(
            select(MarketBid)
            .where(MarketBid.idpk == saga.idpk)
            .with_for_update()
        ).one_or_none()
        reservation = session.exec(
            select(OfferReservation)
            .where(OfferReservation.bid_idpk == saga.idpk)
            .with_for_update()
        ).one()
        if (
            swap.role != "PROPOSER"
            or swap.swap_id is not None
            or swap.proposal_attempt_count != 0
            or swap.proposal_http_accepted_at is not None
            or swap.proposal_claim_token is not None
            or swap.proposal_lease_until is not None
            or bid is None
            or bid.direction != "INCOMING"
            or bid.status != "RESERVED"
            or reservation.status != "HOLD"
            or reservation.offer_id != swap.memo
        ):
            raise SagaStartResolutionUnsafe("SELLER_WALLET_ABSENCE_NOT_PROVEN")
    elif saga.role == "BUYER":
        bid = session.exec(
            select(MarketBid)
            .where(MarketBid.idpk == swap.source_bid_idpk)
            .with_for_update()
        ).one_or_none()
        reservation = session.exec(
            select(OfferReservation.id).where(
                OfferReservation.bid_idpk == saga.idpk,
                OfferReservation.status == "HOLD",
            )
        ).first()
        if (
            swap.role != "ACCEPTOR"
            or swap.accept_attempts != 0
            or swap.accept_attempted_at is not None
            or swap.accept_error is not None
            or bid is None
            or bid.direction != "OUTGOING"
            or bid.status != "ACCEPTED"
            or reservation is not None
        ):
            raise SagaStartResolutionUnsafe("BUYER_WALLET_ABSENCE_NOT_PROVEN")
    else:
        raise SagaStartResolutionUnsafe("SAGA_ROLE_UNSUPPORTED")

    if not _expire_record(
        session, record=swap, reason="SAGA_EXECUTION_NEVER_STARTED"
    ):
        raise SagaStartResolutionUnsafe("SAGA_START_SWAP_ALREADY_TERMINAL")
    mark_saga_terminal(session, saga, status="TIMED_OUT", now=moment)

    row.dispatch_required = False
    row.status = "FAILED"
    row.last_error = NOT_STARTED_TERMINAL
    row.completed_at = moment
    row.available_at = None
    row.lease_owner = None
    row.claim_token = None
    row.lease_until = None
    session.add(row)
    session.flush()
    return True
