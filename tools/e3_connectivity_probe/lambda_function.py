"""Diagnóstico temporal y sin escrituras para la conectividad de sagas E3."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Mapping
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)


OFFICIAL_WALLET_HOST = "wallet.iic2173.org"


class _RejectRedirects(HTTPRedirectHandler):
    """Impide reenviar X-Api-Key aunque Wallet responda con una redirección."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise HTTPError(req.full_url, code, "Redirect refused", headers, fp)


def _read_secret(arn: str) -> dict[str, Any]:
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "secretsmanager",
        region_name=os.environ.get("AWS_REGION", "us-east-2"),
        config=Config(
            connect_timeout=4,
            read_timeout=6,
            retries={"max_attempts": 2, "mode": "standard"},
        ),
    )
    response = client.get_secret_value(SecretId=arn, VersionStage="AWSCURRENT")
    if "AWSCURRENT" not in response.get("VersionStages", []):
        raise RuntimeError("SECRET_NOT_AWSCURRENT")
    raw = response.get("SecretString")
    if not isinstance(raw, str):
        raise RuntimeError("SECRET_STRING_MISSING")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise RuntimeError("SECRET_NOT_OBJECT")
    return value


def _database_dsn(secret: Mapping[str, Any]) -> str:
    direct = secret.get("DATABASE_URL") or secret.get("url")
    if isinstance(direct, str) and direct:
        return direct.replace("postgresql+psycopg://", "postgresql://", 1)

    required = ("host", "username", "password", "dbname")
    if not all(isinstance(secret.get(key), str) and secret[key] for key in required):
        raise ValueError("DATABASE_SECRET_INCOMPLETE")
    port = int(secret.get("port", 5432))
    return (
        f"postgresql://{quote(secret['username'])}:{quote(secret['password'])}"
        f"@{secret['host']}:{port}/{quote(secret['dbname'])}"
    )


def _postgres_select_one(secret: Mapping[str, Any]) -> None:
    import psycopg

    with psycopg.connect(_database_dsn(secret), connect_timeout=6) as connection:
        with connection.transaction():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute("SHOW transaction_read_only")
                if cursor.fetchone() != ("on",):
                    raise RuntimeError("TRANSACTION_NOT_READ_ONLY")
                cursor.execute("SELECT 1")
                if cursor.fetchone() != (1,):
                    raise RuntimeError("SELECT_ONE_UNEXPECTED_RESULT")


def _validated_wallet_urls(secret: Mapping[str, Any]) -> tuple[str, str]:
    base_url = secret.get("baseUrl") or secret.get("WALLET_BASE_URL")
    if not isinstance(base_url, str):
        raise ValueError("WALLET_BASE_URL_MISSING")
    base_url = base_url.rstrip("/")
    parsed = urlsplit(base_url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != OFFICIAL_WALLET_HOST
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path != "/v1"
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("WALLET_BASE_URL_NOT_OFFICIAL")

    jwks_url = (
        secret.get("jwksUrl")
        or secret.get("WALLET_JWKS_URL")
        or f"https://{OFFICIAL_WALLET_HOST}/.well-known/jwks.json"
    )
    if not isinstance(jwks_url, str):
        raise ValueError("JWKS_URL_MISSING")
    parsed_jwks = urlsplit(jwks_url)
    if (
        parsed_jwks.scheme != "https"
        or parsed_jwks.hostname != OFFICIAL_WALLET_HOST
        or parsed_jwks.username is not None
        or parsed_jwks.password is not None
        or parsed_jwks.path != "/.well-known/jwks.json"
        or parsed_jwks.query
        or parsed_jwks.fragment
    ):
        raise ValueError("JWKS_URL_NOT_OFFICIAL")
    return f"{base_url}/balance", jwks_url


def _get_json(url: str, *, headers: Mapping[str, str]) -> tuple[int, Any]:
    request = Request(url, headers=dict(headers), method="GET")
    opener = build_opener(ProxyHandler(), _RejectRedirects())
    with opener.open(request, timeout=8) as response:
        payload = response.read(1_048_577)
        if len(payload) > 1_048_576:
            raise RuntimeError("HTTP_RESPONSE_TOO_LARGE")
        return response.status, json.loads(payload.decode("utf-8"))


def _validate_balance(value: Any) -> None:
    if not isinstance(value, dict):
        raise RuntimeError("BALANCE_NOT_OBJECT")
    if set(value) != {
        "cityId", "assets", "asOf", "lastSettledCycle", "balanceAtLastClose"
    }:
        raise RuntimeError("BALANCE_CONTRACT_MISMATCH")
    assets = value.get("assets")
    if (
        not isinstance(value.get("cityId"), str)
        or re.fullmatch(r"[A-Z0-9]{3}", value["cityId"]) is None
        or not isinstance(value.get("asOf"), str) or not value["asOf"]
        or not isinstance(assets, dict)
        or set(assets) != {"CR", "KWH"}
        or not isinstance(assets.get("CR"), dict)
        or not isinstance(assets.get("KWH"), dict)
    ):
        raise RuntimeError("BALANCE_CONTRACT_MISMATCH")
    cr, kwh = assets["CR"], assets["KWH"]
    def is_number(item: Any) -> bool:
        return isinstance(item, (int, float)) and not isinstance(item, bool)

    if (
        set(cr) != {"available", "held", "creditLine"}
        or not all(is_number(cr.get(field)) for field in cr)
        or cr["held"] < 0 or cr["creditLine"] < 0
        or set(kwh) != {"available", "held"}
        or not all(type(kwh.get(field)) is int and kwh[field] >= 0 for field in kwh)
    ):
        raise RuntimeError("BALANCE_CONTRACT_MISMATCH")
    settled = value["lastSettledCycle"]
    if settled is not None and (not isinstance(settled, str) or not settled):
        raise RuntimeError("BALANCE_CONTRACT_MISMATCH")
    at_close = value["balanceAtLastClose"]
    if at_close is not None and (
        not isinstance(at_close, dict)
        or set(at_close) != {"CR"}
        or not is_number(at_close.get("CR"))
    ):
        raise RuntimeError("BALANCE_CONTRACT_MISMATCH")


def _validate_jwks(value: Any) -> int:
    keys = value.get("keys") if isinstance(value, dict) else None
    if not isinstance(keys, list) or not keys:
        raise RuntimeError("JWKS_CONTRACT_MISMATCH")
    for key in keys:
        if not isinstance(key, dict) or any(
            not isinstance(key.get(field), str) or not key[field]
            for field in ("kty", "crv", "alg", "kid", "x", "y")
        ):
            raise RuntimeError("JWKS_CONTRACT_MISMATCH")
        if key["kty"] != "EC" or key["crv"] != "P-256" or key["alg"] != "ES256":
            raise RuntimeError("JWKS_ALGORITHM_MISMATCH")
    return len(keys)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Retorna sólo checks y tipos de error; nunca datos económicos o secretos."""

    del event, context
    phase = "configuration"
    try:
        database_arn = os.environ["DATABASE_SECRET_ARN"]
        wallet_arn = os.environ["WALLET_SECRET_ARN"]

        phase = "database-secret-awscurrent"
        database_secret = _read_secret(database_arn)
        phase = "wallet-secret-awscurrent"
        wallet_secret = _read_secret(wallet_arn)

        phase = "postgres-read-only-select-one"
        _postgres_select_one(database_secret)

        phase = "wallet-configuration"
        balance_url, jwks_url = _validated_wallet_urls(wallet_secret)
        api_key = wallet_secret.get("apiKey") or wallet_secret.get("WALLET_API_KEY")
        if not isinstance(api_key, str) or not api_key:
            raise ValueError("WALLET_API_KEY_MISSING")

        phase = "wallet-balance"
        balance_status, balance = _get_json(
            balance_url,
            headers={"Accept": "application/json", "X-Api-Key": api_key},
        )
        if balance_status != 200:
            raise RuntimeError("BALANCE_HTTP_NOT_200")
        _validate_balance(balance)

        phase = "wallet-jwks"
        jwks_status, jwks = _get_json(
            jwks_url,
            headers={"Accept": "application/json"},
        )
        if jwks_status != 200:
            raise RuntimeError("JWKS_HTTP_NOT_200")
        key_count = _validate_jwks(jwks)

        return {
            "ok": True,
            "checks": {
                "databaseSecretAwscurrent": True,
                "walletSecretAwscurrent": True,
                "postgresReadOnlySelectOne": True,
                "walletBalanceHttp": balance_status,
                "walletBalanceContract": True,
                "jwksHttp": jwks_status,
                "jwksContract": True,
                "jwksKeyCount": key_count,
            },
        }
    except Exception as error:  # El mensaje puede contener datos remotos: no retornarlo.
        return {
            "ok": False,
            "failedPhase": phase,
            "errorType": type(error).__name__,
        }
