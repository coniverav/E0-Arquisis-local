from datetime import datetime, timezone
import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import signal
import ssl

from observability import (
    ObservedIncomingMessage,
    record_consumer_connection,
    record_consumer_heartbeat,
    register_connector_application,
)
from outbox_relay import (
    broker_relay_enabled,
    broker_relay_forever,
    saga_relay_enabled,
    saga_relay_forever,
    saga_callback_relay_enabled,
    saga_callback_relay_forever,
)
from protocol.dispatch import dispatch_protocol_response
from protocol.handler import plan_protocol_response
from protocol.publisher import (
    build_city_user_id,
    publish_protocol_message,
)
from protocol.intake import DiscardMessage, decode_incoming_payload
from protocol.market import validate_market_feed
from protocol.outbound import (
    CITY_ROUTING_KEY,
    routing_key_for_directed_response,
    select_outbound_destination,
)
from protocol.routing import select_master_url

import aio_pika
import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("connector")

RABBITMQ_URL = os.environ["RABBITMQ_URL"]
RABBITMQ_QUEUE = os.environ["RABBITMQ_QUEUE"]
MASTER_URL = os.getenv("MASTER_URL", "http://master:8000/internal/messages",)
MASTER_ERROR_URL = os.getenv("MASTER_ERROR_URL", "http://master:8000/internal/protocol/errors",)
MASTER_AUDIT_URL = os.getenv("MASTER_AUDIT_URL", "http://master:8000/internal/audit/inbound",)
MASTER_MARKET_URL = f"{MASTER_AUDIT_URL.rstrip('/')}/market"
MASTER_MARKET_GAP_URL = f"{MASTER_AUDIT_URL.rstrip('/')}/market-gap"
MASTER_OUTBOUND_AUDIT_URL = os.getenv(
    "MASTER_OUTBOUND_AUDIT_URL",
    "http://master:8000/internal/audit/outbound",
)

MASTER_OUTBOUND_DISPATCH_URL = os.getenv(
    "MASTER_OUTBOUND_DISPATCH_URL",
    f"{MASTER_OUTBOUND_AUDIT_URL}/dispatch",
)

OUTBOUND_POLL_SECONDS = float(
    os.getenv(
        "OUTBOUND_POLL_SECONDS",
        "2",
    )
)

CONNECTOR_RETRY_SECONDS = float(os.getenv("CONNECTOR_RETRY_SECONDS", "5"))
HTTP_RETRY_SECONDS = float(os.getenv("HTTP_RETRY_SECONDS", "2"))
HTTP_TIMEOUT_SECONDS = float(os.getenv("HTTP_TIMEOUT_SECONDS", "10"))

CITY_ID = os.environ["CITY_ID"]
RABBITMQ_MARKET_QUEUE = os.getenv("RABBITMQ_MARKET_QUEUE", f"market.{CITY_ID}")
RABBITMQ_OUTBOUND_EXCHANGE = os.environ["RABBITMQ_OUTBOUND_EXCHANGE"]
RABBITMQ_MARKET_EXCHANGE = os.getenv("RABBITMQ_MARKET_EXCHANGE", "market")
RABBITMQ_CENTRAL_ROUTING_KEY = os.environ["RABBITMQ_CENTRAL_ROUTING_KEY"]

HEARTBEAT = Path("/tmp/energyshark_connector_heartbeat")


async def heartbeat() -> None:
    """Mantiene evidencia de que el proceso principal sigue vivo para HEALTHCHECK."""
    while True:
        HEARTBEAT.touch()
        await asyncio.sleep(10)


async def forward_to_master(
    client: httpx.AsyncClient,
    payload: dict,
    url: str = MASTER_URL,
) -> str:
    """Devuelve 'ack', 'drop' o 'retry' según la respuesta HTTP de master."""
    try:
        response = await client.post(url, json=payload)
    except httpx.HTTPError as exc:
        logger.warning("master no disponible: %s", exc)
        return "retry"

    if 200 <= response.status_code < 300:
        return "ack"

    # Un 4xx indica que el JSON recibido no cumple el contrato esperado.
    # Reencolarlo infinitamente solo bloquearía la cola.
    if 400 <= response.status_code < 500:
        logger.error(
            "master rechazó un evento (%s): %s",
            response.status_code,
            response.text[:500],
        )
        return "drop"

    logger.warning("master respondió %s; se reintentará", response.status_code)
    return "retry"

def audit_text(payload: dict | None, key: str) -> str | None:
    #La metadata inválida no debe impedir conservar el mensaje original.
    value = (payload or {}).get(key)
    return value if isinstance(value, str) else None


def authenticated_inbound_route(amqp_user_id: str | None) -> str | None:
    """Obtiene el destino de respuesta del user_id validado por el broker."""
    if amqp_user_id == "central" or (
        isinstance(amqp_user_id, str) and CITY_ROUTING_KEY.fullmatch(amqp_user_id)
    ):
        return routing_key_for_directed_response(
            amqp_user_id=amqp_user_id,
            central_routing_key=RABBITMQ_CENTRAL_ROUTING_KEY,
        )
    return None


#Construye la evidencia que se enviará al master para un mensaje descartado antes de entrar al procesamiento normal del protocolo.
def build_discard_audit_payload(
    body: bytes,
    exc: DiscardMessage,
) -> dict:
    parsed_payload = exc.payload

    return {
        "status": "DISCARDED",
        "msgId": (
            str(parsed_payload.get("msgId"))
            if parsed_payload is not None
            and parsed_payload.get("msgId") is not None
            else None
        ),
        "idpk": (
            str(parsed_payload.get("idpk"))
            if parsed_payload is not None
            and parsed_payload.get("idpk") is not None
            else None
        ),
        "type": audit_text(parsed_payload, "type"),
        "cycleId": audit_text(parsed_payload, "cycleId"),
        "sender": audit_text(parsed_payload, "sender"),
        "payload": parsed_payload,
        "rawPayload": body.decode(
            "utf-8",
            errors="replace",
        ),
        "reason": str(exc),
    }

#Construye la evidencia del mensaje original rechazado mediante un NACK del protocolo.
def build_nack_audit_payload(
    payload: dict,
    response: dict,
    amqp_user_id: str | None = None,
) -> dict:
    data = response.get("data", {})
    reason = data.get("message", "Mensaje rechazado por el protocolo")
    if response.get("reason") == "IDENTITY_MISMATCH":
        reason = f"{reason}; AMQP user_id={amqp_user_id!r}; cityId={payload.get('cityId')!r}"

    return {
        "status": "NACKED",
        "msgId": (
            str(payload.get("msgId"))
            if payload.get("msgId") is not None
            else None
        ),
        "idpk": (
            str(payload.get("idpk"))
            if payload.get("idpk") is not None
            else None
        ),
        "type": audit_text(payload, "type"),
        "cycleId": audit_text(payload, "cycleId"),
        "sender": audit_text(payload, "sender") or audit_text(payload, "cityId"),
        "payload": payload,
        "reasonCode": response.get("reason"),
        "reason": reason,
    }

def build_outbound_audit_payload(
    response: dict,
    routing_key: str,
    exchange_name: str | None = None,
) -> dict:
    data = response.get("data") or {}

    return {
        "msgId": str(response["msgId"]),
        "idpk": str(response["idpk"]),
        "type": response["type"],
        "cycleId": response.get("cycleId"),
        "targetMsgId": (
            str(data.get("target"))
            if data.get("target") is not None
            else None
        ),
        "routingKey": routing_key,
        "exchange": exchange_name or RABBITMQ_OUTBOUND_EXCHANGE,
        "payload": response,
    }


async def register_outbound_pending(
    client: httpx.AsyncClient,
    response: dict,
    routing_key: str,
    exchange_name: str | None = None,
) -> None:
    audit_payload = build_outbound_audit_payload(
        response,
        routing_key,
        exchange_name,
    )

    result = await forward_to_master(
        client,
        audit_payload,
        url=MASTER_OUTBOUND_AUDIT_URL,
    )

    if result != "ack":
        raise RuntimeError(
            "No fue posible persistir auditoría outbound PENDING"
        )


async def register_outbound_result(
    client: httpx.AsyncClient,
    msg_id: str,
    *,
    status: str,
    error: str | None = None,
) -> None:
    payload = {
        "status": status,
    }

    if error is not None:
        payload["error"] = error

    result = await forward_to_master(
        client,
        payload,
        url=(
            f"{MASTER_OUTBOUND_AUDIT_URL}/"
            f"{msg_id}/result"
        ),
    )

    if result != "ack":
        raise RuntimeError(
            f"No fue posible registrar resultado outbound {status}"
        )

async def complete_successful_message(
    handling,
    message,
    exchange,
    city_user_id: str,
    client: httpx.AsyncClient,
    routing_key: str | None = None,
) -> None:
    if handling.action == "ack":
        response = handling.response
        if not routing_key:
            raise ValueError("ACK dirigido sin routing key autenticada")

        await register_outbound_pending(
            client,
            response,
            routing_key,
        )

        try:
            await dispatch_protocol_response(
                result=handling,
                exchange=exchange,
                routing_key=routing_key,
                user_id=city_user_id,
            )
        except Exception as exc:
            try:
                await register_outbound_result(
                    client,
                    str(response["msgId"]),
                    status="FAILED",
                    error=str(exc),
                )
            finally:
                raise

        await register_outbound_result(
            client,
            str(response["msgId"]),
            status="PUBLISHED",
        )

    await message.ack()

async def publish_backend_outbox() -> None:
    """
    Consulta periódicamente mensajes salientes generados por
    el backend y los publica mediante el connector.
    """

    tls_context = ssl.create_default_context()
    city_user_id = build_city_user_id(CITY_ID)

    while True:
        try:
            connection = await aio_pika.connect(
                RABBITMQ_URL,
                ssl_context=tls_context,
                timeout=10,
                client_properties={
                    "connection_name": "energyshark-outbox-connector"
                },
            )

            async with connection:
                channel = await connection.channel()

                directed_exchange = await channel.get_exchange(
                    RABBITMQ_OUTBOUND_EXCHANGE,
                    ensure=False,
                )
                market_exchange = await channel.get_exchange(
                    RABBITMQ_MARKET_EXCHANGE,
                    ensure=False,
                )

                async with httpx.AsyncClient(
                    timeout=HTTP_TIMEOUT_SECONDS
                ) as client:

                    while True:
                        if connection.is_closed is True or channel.is_closed is True:
                            raise ConnectionError("Conexión o canal de outbox cerrado")

                        try:
                            response = await client.get(
                                MASTER_OUTBOUND_DISPATCH_URL
                            )
                            response.raise_for_status()

                            items = response.json().get(
                                "items",
                                [],
                            )

                        except httpx.HTTPError as exc:
                            logger.warning(
                                "No fue posible consultar outbox: %s",
                                exc,
                            )
                            await asyncio.sleep(
                                OUTBOUND_POLL_SECONDS
                            )
                            continue

                        for item in items:
                            payload = item["payload"]
                            msg_id = str(item["msgId"])
                            expires_at = item.get("expiresAt")
                            if expires_at and datetime.now(timezone.utc) >= datetime.fromisoformat(expires_at.replace("Z", "+00:00")):
                                continue

                            publishing = False
                            try:
                                exchange_name, routing_key = select_outbound_destination(
                                    item,
                                    city_id=CITY_ID,
                                    directed_exchange=RABBITMQ_OUTBOUND_EXCHANGE,
                                    market_exchange=RABBITMQ_MARKET_EXCHANGE,
                                    central_routing_key=RABBITMQ_CENTRAL_ROUTING_KEY,
                                )
                                if item["type"] in {"offer", "offer-updated", "offer-withdrawn", "request", "negotiation-report"}:
                                    quota = await client.post(
                                        f"{MASTER_OUTBOUND_AUDIT_URL}/{msg_id}/reserve-quota"
                                    )
                                    quota.raise_for_status()
                                    if not quota.json()["allowed"]:
                                        continue  # Outbox conserva intención y próximo instante.
                                publishing = True
                                await publish_protocol_message(
                                    exchange=(
                                        market_exchange if exchange_name == RABBITMQ_MARKET_EXCHANGE
                                        else directed_exchange
                                    ),
                                    routing_key=routing_key,
                                    payload=payload,
                                    user_id=city_user_id,
                                )

                            except Exception as exc:
                                broker_unavailable = publishing and (
                                    isinstance(exc, (
                                        TimeoutError,
                                        ConnectionError,
                                        aio_pika.exceptions.ChannelInvalidStateError,
                                        aio_pika.exceptions.ChannelClosed,
                                    ))
                                    or connection.is_closed is True
                                    or channel.is_closed is True
                                )
                                logger.warning(
                                    "Falló publicación outbound %s: %s",
                                    msg_id,
                                    exc,
                                )

                                try:
                                    await register_outbound_result(
                                        client,
                                        msg_id,
                                        status="FAILED",
                                        error=str(exc),
                                    )
                                except Exception:
                                    logger.exception(
                                        "No fue posible registrar FAILED "
                                        "para outbound %s",
                                        msg_id,
                                    )

                                if broker_unavailable:
                                    # Salir del lote: la siguiente conexión obtiene
                                    # canales y exchanges nuevos para el mismo outbox.
                                    raise

                                continue

                            try:
                                await register_outbound_result(
                                    client,
                                    msg_id,
                                    status="PUBLISHED",
                                )

                            except Exception:
                                logger.exception(
                                    "Mensaje %s publicado pero no fue "
                                    "posible registrar PUBLISHED",
                                    msg_id,
                                )

                        await asyncio.sleep(
                            OUTBOUND_POLL_SECONDS
                        )

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            logger.warning(
                "Publisher de outbox interrumpido (%s). "
                "Reintentando en %.1fs...",
                exc,
                CONNECTOR_RETRY_SECONDS,
            )

            await asyncio.sleep(
                CONNECTOR_RETRY_SECONDS
            )

async def consume_forever() -> None:
    # create_default_context() usa las CA públicas del sistema y MANTIENE la verificación TLS.
    tls_context = ssl.create_default_context()

    while True:
        try:
            record_consumer_connection("city", "connecting")
            logger.info("Conectando a RabbitMQ; cola=%s", RABBITMQ_QUEUE)
            # Usamos conexión normal + bucle de retry explícito. Así evitamos que una
            # reconexión robusta intente restaurar/declarar topología que este usuario
            # restringido no tiene permiso de modificar.
            connection = await aio_pika.connect(
                RABBITMQ_URL,
                ssl_context=tls_context,
                timeout=10,
                client_properties={"connection_name": "energyshark-observer-connector"},
            )

            async with connection:
                channel = await connection.channel()
                # Evita tomar demasiados eventos si master está temporalmente lento.
                await channel.set_qos(prefetch_count=20)

                # IMPORTANTE: ensure=False evita queue.declare (incluso passive).
                # Las credenciales observer solo pueden CONSUMIR la topología del servidor.
                queue = await channel.get_queue(RABBITMQ_QUEUE, ensure=False)

                #Se obtiene el exchange existente sin declarar topología nueva.
                exchange = await channel.get_exchange(
                    RABBITMQ_OUTBOUND_EXCHANGE,
                    ensure=False,
                )

                city_user_id = build_city_user_id(
                    CITY_ID
                )

                record_consumer_connection("city", "connected")
                logger.info("Conectado. Esperando eventos en %s", RABBITMQ_QUEUE)

                async with active_consumer_heartbeat("city"), \
                        httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
                    async with queue.iterator() as iterator:
                        async for message in iterator:
                            message = ObservedIncomingMessage(message, "city")
                            try:
                                payload = decode_incoming_payload(message.body)
                            except DiscardMessage as exc:
                                logger.error(
                                    "Mensaje descartado sin respuesta de protocolo: %s",
                                    exc,
                                )

                                audit_payload = build_discard_audit_payload(
                                    message.body,
                                    exc,
                                )

                                audit_result = await forward_to_master(
                                    client,
                                    audit_payload,
                                    url=MASTER_AUDIT_URL,
                                )

                                if audit_result == "ack":
                                    #La evidencia quedó persistida. El mensaje inválido puede eliminarse definitivamente de la cola.
                                    await message.reject(requeue=False)

                                elif audit_result == "retry":
                                    #Si master/DB no están disponibles, no perdemos la evidencia del descarte.
                                    await message.reject(requeue=True)
                                    await asyncio.sleep(
                                        HTTP_RETRY_SECONDS
                                    )

                                else:
                                    #Un error del estilo 400 desde el endpoint de auditoría indica un problema permanente con el registro enviado.
                                    logger.error(
                                        "master rechazó la auditoría del mensaje descartado"
                                    )
                                    await message.reject(requeue=False)

                                continue

                            #El mensaje sobrevivió al intake. Ahora se parsea y valida a nivel de protocolo.
                            handling = plan_protocol_response(
                                payload,
                                city_id=CITY_ID,
                                amqp_user_id=message.user_id,
                            )

                            response_routing_key = authenticated_inbound_route(message.user_id)

                            if handling.action in {"ack", "nack"} and response_routing_key is None:
                                audit = build_discard_audit_payload(message.body, DiscardMessage(
                                    f"Sin ruta AMQP autenticada para responder; user_id={message.user_id!r}",
                                    payload=payload,
                                ))
                                result = await forward_to_master(client, audit, url=MASTER_AUDIT_URL)
                                await message.reject(requeue=result != "ack")
                                if result != "ack":
                                    await asyncio.sleep(HTTP_RETRY_SECONDS)
                                continue

                            if handling.action == "discard":
                                audit = build_discard_audit_payload(message.body, DiscardMessage(
                                    handling.discard_reason or "Respuesta de protocolo inválida: se descarta para evitar bucles", payload=payload))
                                result = await forward_to_master(client, audit, url=MASTER_AUDIT_URL)
                                await message.reject(requeue=result != "ack")
                                if result != "ack":
                                    await asyncio.sleep(HTTP_RETRY_SECONDS)
                                continue

                            if handling.action == "nack":
                                audit_payload = build_nack_audit_payload(
                                    payload,
                                    handling.response,
                                    amqp_user_id=message.user_id,
                                )

                                audit_result = await forward_to_master(
                                    client,
                                    audit_payload,
                                    url=MASTER_AUDIT_URL,
                                )

                                if audit_result == "retry":
                                    #Si no pudimos persistir la evidencia, el mensaje vuelve a la cola.
                                    await message.reject(
                                        requeue=True
                                    )
                                    await asyncio.sleep(
                                        HTTP_RETRY_SECONDS
                                    )
                                    continue

                                if audit_result == "drop":
                                    #La auditoría fue rechazada de forma permanente.
                                    logger.error(
                                        "master rechazó la auditoría del NACK"
                                    )
                                    await message.reject(
                                        requeue=False
                                    )
                                    continue

                                await register_outbound_pending(
                                    client,
                                    handling.response,
                                    response_routing_key,
                                )

                                try:
                                    await dispatch_protocol_response(
                                        result=handling,
                                        exchange=exchange,
                                        routing_key=(
                                            response_routing_key
                                        ),
                                        user_id=city_user_id,
                                    )

                                except Exception as exc:
                                    try:
                                        await register_outbound_result(
                                            client,
                                            str(handling.response["msgId"]),
                                            status="FAILED",
                                            error=str(exc),
                                        )
                                    finally:
                                        raise

                                await register_outbound_result(
                                    client,
                                    str(handling.response["msgId"]),
                                    status="PUBLISHED",
                                )

                                # El rechazo inbound quedó auditado,
                                # el NACK outbound fue persistido y publicado.
                                await message.ack()
                                continue

                            master_url = select_master_url(
                                payload,
                                default_url=MASTER_URL,
                                error_url=MASTER_ERROR_URL,
                            )

                            result = await forward_to_master(
                                client,
                                payload,
                                url=master_url,
                            )

                            if result == "ack":
                                await complete_successful_message(
                                    handling=handling,
                                    message=message,
                                    exchange=exchange,
                                    city_user_id=city_user_id,
                                    client=client,
                                    routing_key=response_routing_key,
                                )

                            elif result == "drop":
                                await message.reject(requeue=False)

                            else:
                                #Si master/DB fallan, el evento vuelve a RabbitMQ.
                                await message.reject(requeue=True)
                                await asyncio.sleep(HTTP_RETRY_SECONDS)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # El proceso NO muere si RabbitMQ pierde conexión.
            record_consumer_connection("city", "retrying", type(exc).__name__)
            logger.warning(
                "Conexión/consumo city interrumpido (%s). Reintentando en %.1fs...",
                type(exc).__name__,
                CONNECTOR_RETRY_SECONDS,
            )
            await asyncio.sleep(CONNECTOR_RETRY_SECONDS)


async def process_market_message(message, client: httpx.AsyncClient) -> None:
    """Confirma al broker solo tras guardar el feed o auditar su descarte."""
    message = ObservedIncomingMessage(message, "market")
    try:
        payload = decode_incoming_payload(message.body)
        validate_market_feed(payload, amqp_user_id=message.user_id)
    except DiscardMessage as exc:
        logger.warning("Descartando mensaje de mercado inválido: %s", exc)
        audit = build_discard_audit_payload(message.body, exc)
        result = await forward_to_master(client, audit, url=MASTER_AUDIT_URL)
        if result == "ack":
            await message.reject(requeue=False)
        else:
            # Sin evidencia durable, no se elimina la entrega.
            await message.reject(requeue=True)
            await asyncio.sleep(HTTP_RETRY_SECONDS)
        return

    result = await forward_to_master(client, payload, url=MASTER_MARKET_URL)
    if result == "ack":
        await message.ack()
        return

    #También un 4xx del backend puede ser una incompatibilidad temporal de versiones. No descartar silenciosamente un evento válido del feed.
    logger.warning("No se pudo persistir el mensaje de mercado; reencolando")
    await message.reject(requeue=True)
    await asyncio.sleep(HTTP_RETRY_SECONDS)


async def consumer_heartbeat(consumer: str, interval_seconds: float = 60.0) -> None:
    """Se ejecuta solo mientras la conexión de ese consumidor está activa."""
    while True:
        record_consumer_heartbeat(consumer)
        await asyncio.sleep(interval_seconds)


@asynccontextmanager
async def active_consumer_heartbeat(consumer: str):
    """Mantiene y limpia el latido junto con la conexión AMQP activa."""
    task = asyncio.create_task(consumer_heartbeat(consumer))
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# Nombre conservado por compatibilidad con pruebas/imports anteriores.
async def market_consumer_heartbeat(interval_seconds: float = 60.0) -> None:
    await consumer_heartbeat("market", interval_seconds)


async def consume_market_forever() -> None:
    """Consume el feed en su propia conexión, aislado de la cola dirigida."""
    tls_context = ssl.create_default_context()

    while True:
        try:
            record_consumer_connection("market", "connecting")
            logger.info("Conectando a RabbitMQ; cola=%s", RABBITMQ_MARKET_QUEUE)
            connection = await aio_pika.connect(
                RABBITMQ_URL,
                ssl_context=tls_context,
                timeout=10,
                client_properties={"connection_name": "energyshark-market-connector"},
            )

            async with connection:
                channel = await connection.channel()
                await channel.set_qos(prefetch_count=20)
                #ensure=False no declara ni comprueba pasivamente topología.
                queue = await channel.get_queue(RABBITMQ_MARKET_QUEUE, ensure=False)
                record_consumer_connection("market", "connected")
                logger.info("Conectado. Esperando feed en %s", RABBITMQ_MARKET_QUEUE)

                heartbeat_task = asyncio.create_task(consumer_heartbeat("market"))
                try:
                    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
                        # La cola expira mensajes tras un ciclo y descarta los
                        # más antiguos al superar 5000. No hay replay oficial
                        # del feed: registrar riesgo antes de consumir de nuevo.
                        gap = await client.post(
                            MASTER_MARKET_GAP_URL,
                            json={"reason": "RECONNECTED"},
                        )
                        gap.raise_for_status()
                        async with queue.iterator() as iterator:
                            async for message in iterator:
                                await process_market_message(message, client)
                finally:
                    heartbeat_task.cancel()
                    await asyncio.gather(heartbeat_task, return_exceptions=True)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            record_consumer_connection("market", "retrying", type(exc).__name__)
            logger.warning(
                "Consumo de mercado interrumpido (%s). Reintentando en %.1fs...",
                type(exc).__name__,
                CONNECTOR_RETRY_SECONDS,
            )
            await asyncio.sleep(CONNECTOR_RETRY_SECONDS)


async def main() -> None:
    register_connector_application()
    loop = asyncio.get_running_loop()
    current_task = asyncio.current_task()
    installed_signals = []
    for signum in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(signum, current_task.cancel)
            installed_signals.append(signum)
        except (NotImplementedError, RuntimeError):
            pass

    heartbeat_task = asyncio.create_task(
        heartbeat()
    )
    consumer_task = asyncio.create_task(
        consume_forever()
    )
    market_task = asyncio.create_task(
        consume_market_forever()
    )
    if broker_relay_enabled():
        outbox_task = asyncio.create_task(broker_relay_forever(
            rabbitmq_url=RABBITMQ_URL,
            city_id=CITY_ID,
            directed_exchange_name=RABBITMQ_OUTBOUND_EXCHANGE,
            market_exchange_name=RABBITMQ_MARKET_EXCHANGE,
            central_routing_key=RABBITMQ_CENTRAL_ROUTING_KEY,
            http_timeout=HTTP_TIMEOUT_SECONDS,
            reconnect_seconds=CONNECTOR_RETRY_SECONDS,
        ))
    else:
        # Camino E2 vigente hasta realizar el cutover controlado de AD8.
        outbox_task = asyncio.create_task(publish_backend_outbox())

    tasks = [consumer_task, market_task, outbox_task]
    if saga_relay_enabled():
        tasks.append(asyncio.create_task(saga_relay_forever(
            http_timeout=HTTP_TIMEOUT_SECONDS,
            reconnect_seconds=CONNECTOR_RETRY_SECONDS,
        )))
    if saga_callback_relay_enabled():
        tasks.append(asyncio.create_task(saga_callback_relay_forever(
            http_timeout=HTTP_TIMEOUT_SECONDS,
            reconnect_seconds=CONNECTOR_RETRY_SECONDS,
        )))

    try:
        await asyncio.gather(*tasks)
    finally:
        heartbeat_task.cancel()
        for task in tasks:
            task.cancel()

        await asyncio.gather(heartbeat_task, *tasks, return_exceptions=True)
        for signum in installed_signals:
            loop.remove_signal_handler(signum)


if __name__ == "__main__":
    asyncio.run(main())
