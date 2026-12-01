"""Heartbeat City/Market independiente de que existan mensajes."""
from unittest.mock import MagicMock, patch
import asyncio
import os

os.environ.setdefault("RABBITMQ_URL", "amqps://test:test@example.org/test")
os.environ.setdefault("RABBITMQ_QUEUE", "city.KLD.q")
os.environ.setdefault("CITY_ID", "KLD")
os.environ.setdefault("RABBITMQ_OUTBOUND_EXCHANGE", "energy.x")
os.environ.setdefault("RABBITMQ_CENTRAL_ROUTING_KEY", "central")

import observability
import connector


def test_both_heartbeats_emit_newrelic_event_without_message():
    agent = MagicMock()
    with patch.object(observability, "nr_agent", agent):
        for consumer in ("city", "market"):
            observability.record_consumer_heartbeat(consumer)
    assert [call.args for call in agent.record_custom_event.call_args_list] == [
        ("EnergySharkBrokerHeartbeat", {"consumer": "city"}),
        ("EnergySharkBrokerHeartbeat", {"consumer": "market"}),
    ]
    assert all(
        call.kwargs["application"] is agent.application.return_value
        for call in agent.record_custom_event.call_args_list
    )


def test_heartbeat_rejects_unknown_consumer():
    import pytest
    with pytest.raises(ValueError):
        observability.record_consumer_heartbeat("url-secret")


def test_city_periodic_heartbeat_runs_and_stops_with_connection_scope():
    async def scenario():
        emitted = asyncio.Event()
        with patch.object(
            connector, "record_consumer_heartbeat",
            side_effect=lambda consumer: emitted.set() if consumer == "city" else None,
        ):
            async with connector.active_consumer_heartbeat("city"):
                await asyncio.wait_for(emitted.wait(), timeout=1)
    asyncio.run(scenario())


def test_registers_background_application_when_monitoring_enabled(monkeypatch):
    monkeypatch.setenv("NEW_RELIC_MONITOR_MODE", "true")
    agent = MagicMock()
    with patch.object(observability, "nr_agent", agent):
        observability.register_connector_application()
    agent.register_application.assert_called_once_with(timeout=0.0)


def test_skips_registration_when_monitoring_disabled(monkeypatch):
    monkeypatch.setenv("NEW_RELIC_MONITOR_MODE", "false")
    agent = MagicMock()
    with patch.object(observability, "nr_agent", agent):
        observability.register_connector_application()
    agent.register_application.assert_not_called()


def test_registration_error_does_not_interrupt_connector(monkeypatch):
    monkeypatch.setenv("NEW_RELIC_MONITOR_MODE", "true")
    agent = MagicMock()
    agent.register_application.side_effect = RuntimeError("test")
    with patch.object(observability, "nr_agent", agent):
        observability.register_connector_application()
    agent.register_application.assert_called_once_with(timeout=0.0)
