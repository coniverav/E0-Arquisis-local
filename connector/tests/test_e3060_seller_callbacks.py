"""Callbacks seller enviados al task token exacto con payload minimo."""
import json
from types import SimpleNamespace

import pytest

from outbox_relay import send_saga_callback_once


def _item(**changes):
    item = {
        "id": 7,
        "claimToken": "lease-seller",
        "taskToken": "opaque-seller-token",
        "sagaExecutionId": "seller-bid-idpk",
        "correlationIdpk": "seller-bid-idpk",
        "role": "SELLER",
        "waitType": "TERMINAL",
        "swapId": "seller-swap",
        "eventType": "swap-settled",
        "outcome": "SETTLED",
    }
    item.update(changes)
    return item


def test_seller_proposal_callback_contains_expiry_without_wallet_payload():
    calls = []
    item = _item(
        waitType="PROPOSAL", eventType="swap-proposed", outcome="PROPOSED",
        expiresAt="2026-11-30T12:00:00Z",
    )
    send_saga_callback_once(item, stepfunctions=SimpleNamespace(
        send_task_success=lambda **kwargs: calls.append(kwargs),
    ))
    assert calls[0]["taskToken"] == "opaque-seller-token"
    assert json.loads(calls[0]["output"]) == {
        "outcome": "PROPOSED",
        "swapId": "seller-swap",
        "expiresAt": "2026-11-30T12:00:00Z",
    }
    assert "claimToken" not in calls[0]["output"]
    assert "correlationIdpk" not in calls[0]["output"]


def test_seller_terminal_callback_uses_persisted_outcome():
    calls = []
    send_saga_callback_once(_item(), stepfunctions=SimpleNamespace(
        send_task_success=lambda **kwargs: calls.append(kwargs),
    ))
    assert json.loads(calls[0]["output"]) == {
        "outcome": "SETTLED", "swapId": "seller-swap",
    }


@pytest.mark.parametrize("change", [
    {"role": "BUYER", "waitType": "PROPOSAL", "outcome": "PROPOSED",
     "eventType": "swap-proposed", "expiresAt": "2026-11-30T12:00:00Z"},
    {"correlationIdpk": "another-operation"},
    {"eventType": "swap-rejected"},
    {"waitType": "PROPOSAL", "outcome": "PROPOSED",
     "eventType": "swap-proposed"},
])
def test_inconsistent_role_identity_event_or_proposal_is_rejected(change):
    client = SimpleNamespace(
        send_task_success=lambda **kwargs: pytest.fail("AWS no debe ser llamado"),
    )
    with pytest.raises(ValueError, match="INVALID_SAGA_CALLBACK_ITEM"):
        send_saga_callback_once(_item(**change), stepfunctions=client)
