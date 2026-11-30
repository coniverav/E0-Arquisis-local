"""Compatibilidad para callers E3-047; el despacho ahora cubre ambas sagas."""
from __future__ import annotations

from .saga_callback_dispatch import claim_saga_callbacks, finish_saga_callback


def claim_buyer_callbacks(
    session, *, limit: int = 20, lease_seconds: int = 15, now=None,
) -> list[dict]:
    """Alias historico; puede devolver trabajo buyer o seller."""
    return claim_saga_callbacks(
        session, limit=limit, lease_seconds=lease_seconds, now=now,
    )


def finish_buyer_callback(
    session, *, token_id: int, claim_token: str,
    outcome: str, retry_seconds: int = 2, now=None,
) -> bool:
    """Alias historico del resultado con fencing generico."""
    return finish_saga_callback(
        session, token_id=token_id, claim_token=claim_token,
        outcome=outcome, retry_seconds=retry_seconds, now=now,
    )
