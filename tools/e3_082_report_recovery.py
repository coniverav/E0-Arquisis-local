#!/usr/bin/env python3
"""Recover reports through the real relay in the isolated E3-079 Compose project."""

import argparse
import json
import time
from pathlib import Path
from uuid import uuid4

import e3_079_outbox_crash as qa


SEED_REPORTS = """
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from sqlmodel import Session, select

from app.database import engine
from app.models import Cycle, OutboundMessage
from app.services.negotiation_report_dispatch import enqueue_due_negotiation_reports

now = datetime.now(timezone.utc)
windows = {'valid': timedelta(minutes=5), 'expiring': timedelta(seconds=15)}
cycle_ids = {label: f'e3082-{label}-{uuid4()}' for label in windows}
with Session(engine) as session:
    for label, window in windows.items():
        session.add(Cycle(
            cycle_id=cycle_ids[label], created_at=now, status_idpk=str(uuid4()),
            scheduler_state='REPORT_WINDOW', report_window_opens_at=now - timedelta(seconds=30),
            report_window_opened_at=now, valid_until=now + window,
            opening_budget_balance=Decimal('1000.00'), opening_energy_balance=Decimal('50.00'),
            budget_balance=Decimal('1000.00'), energy_balance=Decimal('50.00'),
        ))
    session.flush()
    count = enqueue_due_negotiation_reports(session, city_id='KLD', routing_key='central', now=now)
    if count != len(windows):
        raise RuntimeError(f'expected {len(windows)} report intentions, enqueued {count}')
    rows = {row.cycle_id: row.id for row in session.exec(select(OutboundMessage).where(
        OutboundMessage.cycle_id.in_(list(cycle_ids.values())),
        OutboundMessage.message_type == 'negotiation-report',
    ))}
    session.commit()
print(json.dumps({label: rows[cycle_id] for label, cycle_id in cycle_ids.items()}))
"""


def management_in_compose(method: str, path: str, body=None):
    """Run management requests from Master so the host port is irrelevant."""
    command = [
        "exec", "-T", "master", "curl", "--fail", "--silent", "--show-error",
        "--max-time", "5", "--user", f"{qa.USER}:{qa.USER}", "-X", method,
        f"http://rabbitmq:15672/api{path}",
    ]
    if body is not None:
        command.extend(["-H", "Content-Type: application/json", "--data-binary", "@-"])
    response = qa.compose(*command, stdin=json.dumps(body) if body is not None else None)
    return json.loads(response) if response.strip() else None


def broker_ready() -> bool:
    try:
        return bool(qa.management("GET", "/overview"))
    except RuntimeError:
        return False


def pending() -> dict:
    return json.loads(qa.sql("""
        SELECT json_build_object(
            'pendingCount', count(*),
            'oldestAgeSeconds', coalesce(round(extract(epoch FROM now() - min(created_at)), 2), 0)
        )
        FROM outbound_messages
        WHERE delivery_kind = 'BROKER' AND dispatch_required
          AND status IN ('PENDING', 'CLAIMED', 'FAILED');
    """))


def report_state(row_id: int) -> dict:
    return json.loads(qa.sql(f"""
        SELECT json_build_object('status', n.status, 'deadlinePassed', now() >= o.expires_at,
            'publishedInWindow', o.published_at < o.expires_at, 'publishedAt', o.published_at,
            'validUntil', o.expires_at, 'dispatchRequired', o.dispatch_required)
        FROM outbound_messages o JOIN negotiation_reports n USING (idpk)
        WHERE o.id = {row_id};
    """))


def run() -> int:
    qa.compose("up", "-d", "--build", "--wait", "db", "rabbitmq", "migrate", "master")
    qa.compose("build", "relay")
    if not qa.wait_for("RabbitMQ disponible", broker_ready, timeout=120):
        return 1
    qa.create_broker_identity()
    qa.declare_capture_topology()
    qa.management("POST", f"/bindings/%2F/e/energy.x/q/{qa.CAPTURE_QUEUE}", {"routing_key": "central"})

    print("== Dos reportes persistidos con el relay detenido")
    output = qa.compose("exec", "-T", "master", "python", "-", stdin=SEED_REPORTS)
    reports = json.loads(output.strip().splitlines()[-1])
    valid, expiring = reports["valid"], reports["expiring"]
    original = qa.row_state(valid)["payload"]
    qa.check("RabbitMQ aún no recibió reportes", qa.captured_count() == 0)
    if not qa.wait_for(
        "vence el segundo reporte con el relay detenido",
        lambda: report_state(expiring)["deadlinePassed"],
    ):
        return 1
    before = pending()
    print(f"antes de restaurar el relay: {json.dumps(before)}")
    qa.check(
        "dos intenciones pendientes y antigüedad positiva",
        before["pendingCount"] == 2 and before["oldestAgeSeconds"] > 0,
    )
    qa.check("la primera ventana sigue vigente", not report_state(valid)["deadlinePassed"])

    started = time.monotonic()
    qa.start_relay()
    if not qa.wait_for("backlog y antigüedad en cero", lambda: pending()["pendingCount"] == 0):
        return 1
    elapsed = time.monotonic() - started
    after = pending()
    print(f"desde la orden de restauración del relay: {elapsed:.2f} s; {json.dumps(after)}")
    qa.check(
        "backlog y antigüedad vuelven a cero en <= 60 s",
        elapsed <= 60 and after == {"pendingCount": 0, "oldestAgeSeconds": 0},
    )
    valid_state = report_state(valid)
    expired_state = report_state(expiring)
    print(f"reporte vigente: {json.dumps(valid_state)}")
    print(f"reporte vencido: {json.dumps(expired_state)}")
    qa.check(
        "reporte vigente confirmado antes de validUntil",
        valid_state["status"] == "PUBLISHED"
        and valid_state["publishedInWindow"] is True
        and not valid_state["dispatchRequired"],
    )
    qa.check(
        "reporte vencido queda EXPIRED sin publicación",
        expired_state["status"] == "EXPIRED"
        and expired_state["publishedAt"] is None
        and not expired_state["dispatchRequired"],
    )
    qa.check("RabbitMQ recibió exactamente el envelope vigente", qa.drain_capture() == [original])
    return int(bool(qa.FAILURES))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose-override", type=Path, help="ajuste de Docker local para el broker de prueba")
    args = parser.parse_args()
    qa.COMPOSE += ["-p", f"energyshark-e3082-{uuid4().hex[:8]}"]
    if args.compose_override:
        qa.COMPOSE += ["-f", str(args.compose_override.resolve(strict=True))]
    qa.management = management_in_compose
    try:
        return run()
    finally:
        qa.compose("down", "-v", "--remove-orphans")


if __name__ == "__main__":
    raise SystemExit(main())
