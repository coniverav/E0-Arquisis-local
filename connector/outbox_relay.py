"""Relays AD8 para RabbitMQ y Step Functions, desactivados por defecto."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
import ssl
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4
from urllib.parse import urlsplit

import aio_pika
import httpx
from pamqp.commands import Basic

from protocol.outbound import select_outbound_destination
from protocol.publisher import build_amqp_message, build_city_user_id


logger = logging.getLogger("connector.outbox_relay")

CLAIM_URL = os.getenv(
    "MASTER_OUTBOX_RELAY_CLAIM_URL",
    "http://master:8000/internal/outbox-relay/claims",
)
RESULT_URL = os.getenv(
    "MASTER_OUTBOX_RELAY_RESULT_URL",
    "http://master:8000/internal/outbox-relay",
)
POLL_SECONDS = float(os.getenv("E3_OUTBOX_RELAY_POLL_SECONDS", "1"))
LEASE_SECONDS = int(os.getenv("E3_OUTBOX_RELAY_LEASE_SECONDS", "30"))
BATCH_SIZE = int(os.getenv("E3_OUTBOX_RELAY_BATCH_SIZE", "20"))
PUBLISH_TIMEOUT_SECONDS = float(os.getenv("E3_OUTBOX_PUBLISH_TIMEOUT_SECONDS", "10"))

CALLBACK_CLAIM_URL = os.getenv(
    "MASTER_SAGA_CALLBACK_CLAIM_URL", "http://master:8000/internal/saga-callbacks/claims"
)
CALLBACK_RESULT_URL = os.getenv(
    "MASTER_SAGA_CALLBACK_RESULT_URL", "http://master:8000/internal/saga-callbacks"
)

class SagaIdentityMismatch(RuntimeError):
    """El nombre existe en AWS, pero no corresponde a la intención local."""


def _enabled(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() in {"1", "true", "yes", "on"}


def broker_relay_enabled() -> bool:
    return _enabled("E3_BROKER_OUTBOX_RELAY_ENABLED")


def saga_relay_enabled() -> bool:
    return _enabled("E3_SAGA_OUTBOX_RELAY_ENABLED")


def saga_callback_relay_enabled() -> bool:
    """El flag historico buyer habilita ahora callbacks de ambas sagas."""
    return _enabled("E3_BUYER_CALLBACK_RELAY_ENABLED")


def buyer_callback_relay_enabled() -> bool:
    """Alias compatible con despliegues y tests anteriores."""
    return saga_callback_relay_enabled()


def _worker_id(kind: str) -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{kind.lower()}:{uuid4()}"


def _retry_seconds(item: dict[str, Any]) -> int:
    attempt = item.get("attemptCount", 1)
    attempt = attempt if isinstance(attempt, int) and attempt > 0 else 1
    return min(30, 2 ** min(attempt, 4))


def _aws_error_code(exc: Exception) -> str | None:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return None
    error = response.get("Error")
    return error.get("Code") if isinstance(error, dict) else None


def _safe_error(exc: Exception) -> str:
    return (_aws_error_code(exc) or type(exc).__name__)[:2000]


def _validate_master_origin(url: str) -> None:
    expected = urlsplit(os.getenv("MASTER_URL", "http://master:8000"))
    target = urlsplit(url)
    if (
        target.scheme not in {"http", "https"}
        or not target.hostname
        or target.username is not None or target.password is not None
        or target.fragment or target.query
        or (target.scheme, target.hostname, target.port)
        != (expected.scheme, expected.hostname, expected.port)
    ):
        raise ValueError("UNTRUSTED_MASTER_ORIGIN")


async def claim_items(
    client: httpx.AsyncClient,
    *,
    kind: Literal["BROKER", "STEP_FUNCTIONS"],
    worker_id: str,
) -> list[dict[str, Any]]:
    _validate_master_origin(CLAIM_URL)
    response = await client.post(CLAIM_URL, json={
        "workerId": worker_id,
        "deliveryKind": kind,
        "limit": BATCH_SIZE,
        "leaseSeconds": LEASE_SECONDS,
    })
    response.raise_for_status()
    items = response.json().get("items")
    if not isinstance(items, list) or any(
        not isinstance(item, dict) or item.get("deliveryKind") != kind
        for item in items
    ):
        raise ValueError("MASTER_RETURNED_INVALID_OUTBOX_CLAIMS")
    return items


async def finish_item(
    client: httpx.AsyncClient,
    item: dict[str, Any],
    *,
    outcome: Literal[
        "PUBLISHED", "STARTED", "FAILED", "EXECUTION_NOT_FOUND"
    ],
    error: str | None = None,
    execution_arn: str | None = None,
    execution_status: str | None = None,
) -> bool:
    body: dict[str, Any] = {
        "claimToken": item["claimToken"],
        "outcome": outcome,
    }
    if error is not None:
        body["error"] = error[:2000]
        body["retryAfterSeconds"] = _retry_seconds(item)
    if execution_arn is not None:
        body["executionArn"] = execution_arn
    if execution_status is not None:
        body["executionStatus"] = execution_status
    _validate_master_origin(RESULT_URL)
    response = await client.post(f"{RESULT_URL}/{item['id']}/result", json=body)
    if response.status_code == 409:
        return False
    response.raise_for_status()
    return True


async def publish_broker_item(
    item: dict[str, Any],
    *,
    directed_exchange,
    market_exchange,
    city_id: str,
    directed_exchange_name: str,
    market_exchange_name: str,
    central_routing_key: str,
) -> None:
    """Publica exactamente el envelope guardado y exige Basic.Ack."""

    timeout = PUBLISH_TIMEOUT_SECONDS
    for field in ("expiresAt", "leaseUntil"):
        value = item.get(field)
        if value is not None:
            deadline = datetime.fromisoformat(value.replace("Z", "+00:00"))
            remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                raise ValueError("OUTBOX_DISPATCH_DEADLINE_EXPIRED")
            timeout = min(timeout, remaining)
    exchange_name, routing_key = select_outbound_destination(
        item,
        city_id=city_id,
        directed_exchange=directed_exchange_name,
        market_exchange=market_exchange_name,
        central_routing_key=central_routing_key,
    )
    exchange = market_exchange if exchange_name == market_exchange_name else directed_exchange
    message = build_amqp_message(item["payload"], build_city_user_id(city_id))
    confirmation = await exchange.publish(
        message,
        routing_key=routing_key,
        mandatory=True,
        timeout=timeout,
    )
    if not isinstance(confirmation, Basic.Ack):
        raise RuntimeError("BROKER_PUBLISH_NOT_CONFIRMED")


def _base_machine_arn(value: str) -> str:
    match = re.fullmatch(
        r"(arn:aws(?:-[a-z]+)*:states:[a-z0-9-]+:[0-9]{12}:stateMachine:"
        r"[A-Za-z0-9_-]{1,80})(?::[A-Za-z0-9_-]{1,80})?", value,
    )
    if match is None:
        raise ValueError("INVALID_STATE_MACHINE_ARN")
    return match[1]


def _execution_arn(machine_arn: str, execution_name: str) -> str:
    base = _base_machine_arn(machine_arn)
    return base.replace(":stateMachine:", ":execution:") + f":{execution_name}"


def _validated_saga_intent(item: dict[str, Any]) -> tuple[str, str, str, dict]:
    machine_arn = item.get("stateMachineArn")
    name = item.get("executionName")
    serialized = item.get("executionInput")
    if (
        not isinstance(machine_arn, str)
        or not isinstance(name, str)
        or name != item.get("idpk")
        or not isinstance(serialized, str)
    ):
        raise ValueError("INVALID_SAGA_OUTBOX_INTENT")
    decoded = json.loads(serialized)
    if not isinstance(decoded, dict) or decoded.get("idpk") != name:
        raise ValueError("INVALID_SAGA_EXECUTION_INPUT")
    role = decoded.get("role")
    if role not in {"SELLER", "BUYER"}:
        raise ValueError("INVALID_SAGA_ROLE")
    configured = os.getenv(f"E3_{role}_STATE_MACHINE_ARN", "").strip()
    _base_machine_arn(machine_arn)
    if not configured or machine_arn != configured:
        raise SagaIdentityMismatch("SAGA_DESTINATION_NOT_ALLOWED")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
        raise ValueError("INVALID_SAGA_EXECUTION_NAME")
    if decoded.get("sagaExecutionId", name) != name:
        raise SagaIdentityMismatch("SAGA_EXECUTION_ID_MISMATCH")
    return machine_arn, name, serialized, decoded


def _saga_deadline(item: dict[str, Any]) -> datetime:
    value = item.get("sagaDeadlineAt")
    if not isinstance(value, str):
        raise ValueError("SAGA_DEADLINE_REQUIRED")
    try:
        deadline = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("SAGA_DEADLINE_INVALID") from exc
    if deadline.tzinfo is None or deadline.utcoffset() is None:
        raise ValueError("SAGA_DEADLINE_TIMEZONE_REQUIRED")
    return deadline.astimezone(timezone.utc)


def describe_saga_execution(
    item: dict[str, Any], *, stepfunctions=None,
) -> tuple[str, str] | None:
    """Busca la ejecución determinista sin iniciar una operación vencida."""

    machine_arn, name, serialized, _ = _validated_saga_intent(item)
    candidate = _execution_arn(machine_arn, name)
    client = stepfunctions or _stepfunctions_client()
    try:
        known = client.describe_execution(executionArn=candidate)
    except Exception as exc:
        if _aws_error_code(exc) == "ExecutionDoesNotExist":
            return None
        raise
    same_machine = (
        _base_machine_arn(str(known.get("stateMachineArn", "")))
        == _base_machine_arn(machine_arn)
    )
    if (
        known.get("name") != name
        or known.get("input") != serialized
        or not same_machine
    ):
        raise SagaIdentityMismatch("EXISTING_EXECUTION_WITH_DIFFERENT_INPUT")
    status = known.get("status")
    if status not in {"RUNNING", "SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"}:
        raise ValueError("INVALID_AWS_EXECUTION_STATUS")
    return candidate, status


def _stepfunctions_client():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "stepfunctions",
        config=Config(
            connect_timeout=3,
            read_timeout=5,
            retries={"mode": "standard", "max_attempts": 3},
        ),
    )


def start_execution_once(item: dict[str, Any], *, stepfunctions=None) -> str:
    """Inicia con nombre=idpk o corrobora el replay ya existente."""

    machine_arn, name, serialized, _ = _validated_saga_intent(item)
    if datetime.now(timezone.utc) >= _saga_deadline(item):
        raise ValueError("SAGA_START_DEADLINE_EXPIRED")
    candidate = _execution_arn(machine_arn, name)
    client = stepfunctions or _stepfunctions_client()
    try:
        result = client.start_execution(
            stateMachineArn=machine_arn,
            name=name,
            input=serialized,
        )
    except Exception as exc:
        if _aws_error_code(exc) != "ExecutionAlreadyExists":
            raise
        known = describe_saga_execution(item, stepfunctions=client)
        if known is None:
            raise SagaIdentityMismatch("EXECUTION_ALREADY_EXISTS_NOT_FOUND") from exc
        return known[0]

    execution_arn = result.get("executionArn")
    if execution_arn != candidate:
        raise SagaIdentityMismatch("START_EXECUTION_ARN_MISMATCH")
    return execution_arn


async def broker_relay_forever(
    *,
    rabbitmq_url: str,
    city_id: str,
    directed_exchange_name: str,
    market_exchange_name: str,
    central_routing_key: str,
    http_timeout: float,
    reconnect_seconds: float,
) -> None:
    worker_id = _worker_id("BROKER")
    tls_context = ssl.create_default_context()
    while True:
        try:
            connection = await aio_pika.connect(
                rabbitmq_url,
                ssl_context=tls_context,
                timeout=10,
                client_properties={"connection_name": "energyshark-ad8-broker-relay"},
            )
            async with connection:
                channel = await connection.channel(
                    publisher_confirms=True,
                    on_return_raises=True,
                )
                directed = await channel.get_exchange(directed_exchange_name, ensure=False)
                market = await channel.get_exchange(market_exchange_name, ensure=False)
                async with httpx.AsyncClient(timeout=http_timeout, trust_env=False, follow_redirects=False) as client:
                    while True:
                        items = await claim_items(client, kind="BROKER", worker_id=worker_id)
                        for item in items:
                            try:
                                await publish_broker_item(
                                    item,
                                    directed_exchange=directed,
                                    market_exchange=market,
                                    city_id=city_id,
                                    directed_exchange_name=directed_exchange_name,
                                    market_exchange_name=market_exchange_name,
                                    central_routing_key=central_routing_key,
                                )
                            except Exception as exc:
                                logger.warning("Relay Broker falló row=%s error=%s", item.get("id"), _safe_error(exc))
                                try:
                                    await finish_item(client, item, outcome="FAILED", error=_safe_error(exc))
                                except Exception:
                                    logger.exception("No se pudo persistir fallo del relay Broker row=%s", item.get("id"))
                                if connection.is_closed or channel.is_closed:
                                    raise
                            else:
                                try:
                                    await finish_item(client, item, outcome="PUBLISHED")
                                except Exception:
                                    # El lease recuperará y republicará el mismo
                                    # envelope: entrega al menos una vez.
                                    logger.exception("Confirm Broker sin persistir row=%s", item.get("id"))
                        await asyncio.sleep(POLL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Relay Broker desconectado (%s)", _safe_error(exc))
            await asyncio.sleep(reconnect_seconds)


async def saga_relay_forever(*, http_timeout: float, reconnect_seconds: float) -> None:
    worker_id = _worker_id("STEP_FUNCTIONS")
    stepfunctions = _stepfunctions_client()
    while True:
        try:
            async with httpx.AsyncClient(timeout=http_timeout, trust_env=False, follow_redirects=False) as client:
                while True:
                    items = await claim_items(client, kind="STEP_FUNCTIONS", worker_id=worker_id)
                    for item in items:
                        try:
                            if datetime.now(timezone.utc) >= _saga_deadline(item):
                                observed = await asyncio.to_thread(
                                    describe_saga_execution,
                                    item,
                                    stepfunctions=stepfunctions,
                                )
                                if observed is None:
                                    await finish_item(
                                        client, item,
                                        outcome="EXECUTION_NOT_FOUND",
                                    )
                                    continue
                                execution_arn, execution_status = observed
                            else:
                                execution_arn = await asyncio.to_thread(
                                    start_execution_once,
                                    item,
                                    stepfunctions=stepfunctions,
                                )
                                execution_status = None
                        except Exception as exc:
                            logger.warning("Relay saga falló row=%s error=%s", item.get("id"), _safe_error(exc))
                            try:
                                await finish_item(client, item, outcome="FAILED", error=_safe_error(exc))
                            except Exception:
                                logger.exception("No se pudo persistir fallo del relay saga row=%s", item.get("id"))
                        else:
                            try:
                                await finish_item(
                                    client,
                                    item,
                                    outcome="STARTED",
                                    execution_arn=execution_arn,
                                    execution_status=execution_status,
                                )
                            except Exception:
                                # Un nuevo claim repetirá StartExecution con el
                                # mismo nombre/input y corroborará la ejecución.
                                logger.exception("StartExecution sin persistir row=%s", item.get("id"))
                    await asyncio.sleep(POLL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Relay saga interrumpido (%s)", _safe_error(exc))
            await asyncio.sleep(reconnect_seconds)


async def claim_saga_callback_items(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    _validate_master_origin(CALLBACK_CLAIM_URL)
    response = await client.post(CALLBACK_CLAIM_URL, json={
        "limit": BATCH_SIZE, "leaseSeconds": 15,
    })
    response.raise_for_status()
    items = response.json().get("items")
    if not isinstance(items, list) or any(not isinstance(x, dict) for x in items):
        raise ValueError("MASTER_RETURNED_INVALID_CALLBACK_CLAIMS")
    return items


async def finish_saga_callback_item(
    client: httpx.AsyncClient, item: dict[str, Any], *,
    outcome: Literal["SUCCEEDED", "RETRY", "AMBIGUOUS"],
) -> bool:
    _validate_master_origin(CALLBACK_RESULT_URL)
    response = await client.post(f"{CALLBACK_RESULT_URL}/{item['id']}/result", json={
        "claimToken": item["claimToken"], "outcome": outcome, "retrySeconds": 2,
    })
    if response.status_code == 409:
        return False  # claim perdido: otro worker adquirió un lease nuevo
    response.raise_for_status()
    return True


def send_saga_callback_once(item: dict[str, Any], *, stepfunctions=None) -> None:
    """Envia solo un hecho Wallet persistido y estrictamente correlacionado."""
    role = item.get("role")
    wait_type = item.get("waitType")
    outcome = item.get("outcome")
    expected_event = {
        "PROPOSED": "swap-proposed",
        "SETTLED": "swap-settled",
        "REJECTED": "swap-rejected",
        "EXPIRED": "swap-expired",
        "CANCELLED": "swap-cancelled",
    }.get(outcome)
    if (not isinstance(item.get("sagaExecutionId"), str) or not item["sagaExecutionId"]
            or item.get("correlationIdpk") != item["sagaExecutionId"]
            or type(item.get("id")) is not int or item["id"] <= 0
            or not isinstance(item.get("taskToken"), str) or not item["taskToken"]
            or not isinstance(item.get("claimToken"), str) or not item["claimToken"]
            or not isinstance(item.get("swapId"), str) or not item["swapId"]
            or role not in {"BUYER", "SELLER"}
            or expected_event is None or item.get("eventType") != expected_event
            or wait_type not in {"PROPOSAL", "TERMINAL"}
            or (wait_type == "PROPOSAL" and (role != "SELLER" or outcome != "PROPOSED"))
            or (wait_type == "TERMINAL" and outcome == "PROPOSED")):
        raise ValueError("INVALID_SAGA_CALLBACK_ITEM")
    output_data = {"outcome": outcome, "swapId": item["swapId"]}
    if wait_type == "PROPOSAL":
        if not isinstance(item.get("expiresAt"), str) or not item["expiresAt"]:
            raise ValueError("INVALID_SAGA_CALLBACK_ITEM")
        output_data["expiresAt"] = item["expiresAt"]
    output = json.dumps(output_data, separators=(",", ":"))
    (stepfunctions or _stepfunctions_client()).send_task_success(
        taskToken=item["taskToken"], output=output,
    )


async def saga_callback_relay_forever(*, http_timeout: float,
                                      reconnect_seconds: float) -> None:
    """Relay opt-in en EC2, independiente de la transacción Wallet/ledger."""
    stepfunctions = _stepfunctions_client()
    while True:
        try:
            async with httpx.AsyncClient(timeout=http_timeout, trust_env=False, follow_redirects=False) as client:
                while True:
                    items = await claim_saga_callback_items(client)
                    for item in items:
                        try:
                            await asyncio.to_thread(send_saga_callback_once, item,
                                                    stepfunctions=stepfunctions)
                        except Exception as exc:
                            code = _aws_error_code(exc)
                            # TaskDoesNotExist no prueba éxito: podría ser token
                            # consumido O expirado. Queda para conciliación.
                            kind = ("AMBIGUOUS" if code in {
                                "TaskDoesNotExist", "TaskTimedOut", "InvalidToken"
                            } else "RETRY")
                            logger.warning("Callback saga sin confirmar id=%s error=%s",
                                           item.get("id"), _safe_error(exc))
                            try:
                                await finish_saga_callback_item(client, item, outcome=kind)
                            except Exception:
                                logger.exception("No se pudo registrar callback saga id=%s", item.get("id"))
                        else:
                            try:
                                await finish_saga_callback_item(client, item, outcome="SUCCEEDED")
                            except Exception:
                                # Lease permitirá detectar/reintentar; jamás
                                # marcar localmente AWS confirmado sin ACK.
                                logger.exception("Confirmación callback saga perdida id=%s", item.get("id"))
                    await asyncio.sleep(POLL_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Relay callback saga interrumpido (%s)", _safe_error(exc))
            await asyncio.sleep(reconnect_seconds)


async def claim_buyer_callback_items(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Alias de compatibilidad para el endpoint interno existente."""
    return await claim_saga_callback_items(client)


async def finish_buyer_callback_item(
    client: httpx.AsyncClient, item: dict[str, Any], *,
    outcome: Literal["SUCCEEDED", "RETRY", "AMBIGUOUS"],
) -> bool:
    return await finish_saga_callback_item(client, item, outcome=outcome)


def send_buyer_callback_once(item: dict[str, Any], *, stepfunctions=None) -> None:
    """Adaptador para callers buyer anteriores a la generalizacion."""
    enriched = {
        "role": "BUYER", "waitType": "TERMINAL",
        "correlationIdpk": item.get("sagaExecutionId"),
        "eventType": {
            "SETTLED": "swap-settled", "REJECTED": "swap-rejected",
            "EXPIRED": "swap-expired", "CANCELLED": "swap-cancelled",
        }.get(item.get("outcome")),
        **item,
    }
    try:
        send_saga_callback_once(enriched, stepfunctions=stepfunctions)
    except ValueError as exc:
        raise ValueError("INVALID_BUYER_CALLBACK_ITEM") from exc


async def buyer_callback_relay_forever(*, http_timeout: float,
                                       reconnect_seconds: float) -> None:
    """Alias historico; el worker actual procesa buyer y seller."""
    await saga_callback_relay_forever(
        http_timeout=http_timeout, reconnect_seconds=reconnect_seconds,
    )
