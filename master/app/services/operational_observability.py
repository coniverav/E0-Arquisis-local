"""Señales RNF01 periódicas desde el Scheduler existente.

Las consultas son de solo lectura y no exponen payloads ni identificadores.
Una falla del agente nunca detiene el procesamiento de negocio.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlmodel import Session, select

from ..database import engine
from ..models import Cycle, OutboundMessage, SagaExecution
from .saga_recovery_health import ACTIVE_SAGA, recovery_health

logger = logging.getLogger("energyshark.operational.observability")

try:
    import newrelic.agent as nr_agent
except ImportError:  # pruebas y desarrollo sin el agente
    nr_agent = None

_last_tick_monotonic: float | None = None
_DISPATCHABLE = ("PENDING", "CLAIMED", "FAILED")


def _emit(event_type: str, attrs: dict) -> None:
    logger.info(
        "%s %s", event_type,
        " ".join(f"{key}={value}" for key, value in attrs.items()),
    )
    if nr_agent is not None:
        try:
            nr_agent.record_custom_event(
                event_type, attrs, application=nr_agent.application(),
            )
        except Exception:
            logger.debug("No fue posible enviar %s a New Relic", event_type)


def collect_and_emit(session: Session, *, now: datetime | None = None) -> dict:
    """Emite cero explícito para permitir cerrar las alertas recuperadas."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    overall = recovery_health(session, now=moment, sample_size=0)
    overdue_by_role = dict(session.exec(
        select(SagaExecution.role, func.count(SagaExecution.id))
        .join(Cycle, Cycle.cycle_id == SagaExecution.cycle_id)
        .where(
            Cycle.market_closes_at.is_not(None),
            Cycle.market_closes_at <= moment - timedelta(seconds=60),
            SagaExecution.status.in_(ACTIVE_SAGA),
        )
        .group_by(SagaExecution.role)
    ).all())
    for role in ("SELLER", "BUYER"):
        _emit("EnergySharkSagaHealth", {
            "role": role,
            "overdueExecutionsAfter60s": int(overdue_by_role.get(role, 0)),
            "heldReservationsAfterClose": overall["heldReservationsAfterClose"],
            "unresolvedTimedOutOrFailedSwaps": overall["unresolvedTimedOutOrFailedSwaps"],
        })

    rows = session.exec(
        select(
            OutboundMessage.delivery_kind,
            func.count(OutboundMessage.id),
            func.min(OutboundMessage.created_at),
        )
        .where(
            OutboundMessage.dispatch_required.is_(True),
            OutboundMessage.status.in_(_DISPATCHABLE),
        )
        .group_by(OutboundMessage.delivery_kind)
    ).all()
    pending = {kind: (count, oldest) for kind, count, oldest in rows}
    outbox = {}
    for kind in ("BROKER", "STEP_FUNCTIONS"):
        count, oldest = pending.get(kind, (0, None))
        if oldest is not None:
            if oldest.tzinfo is None:
                oldest = oldest.replace(tzinfo=timezone.utc)
            age = max(0.0, (moment - oldest).total_seconds())
        else:
            age = 0.0
        attrs = {
            "deliveryKind": kind,
            "pendingCount": int(count),
            "oldestAgeSeconds": round(age, 2),
        }
        _emit("EnergySharkOutboxHealth", attrs)
        outbox[kind] = attrs
    return {
        "saga": overall,
        "overdueByRole": {
            role: int(overdue_by_role.get(role, 0))
            for role in ("SELLER", "BUYER")
        },
        "outbox": outbox,
    }


def record_scheduler_health_tick(*, interval_seconds: float = 60.0) -> None:
    """Muestrea como máximo una vez por minuto y falla en modo seguro."""
    global _last_tick_monotonic
    tick = time.monotonic()
    if (_last_tick_monotonic is not None
            and tick - _last_tick_monotonic < interval_seconds):
        return
    _last_tick_monotonic = tick
    try:
        with Session(engine) as session:
            collect_and_emit(session)
    except Exception:
        logger.exception("No fue posible emitir métricas operacionales")
