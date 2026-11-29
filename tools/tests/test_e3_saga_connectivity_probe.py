from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


probe = _module(
    "e3_saga_connectivity_probe",
    ROOT / "tools" / "e3_saga_connectivity_probe.py",
)
handler = _module(
    "e3_connectivity_lambda",
    ROOT / "tools" / "e3_connectivity_probe" / "lambda_function.py",
)


class HandlerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.environment = patch.dict(
            "os.environ",
            {
                "DATABASE_SECRET_ARN": "arn:database",
                "WALLET_SECRET_ARN": "arn:wallet",
            },
            clear=False,
        )
        self.environment.start()

    def tearDown(self) -> None:
        self.environment.stop()

    def test_success_is_read_only_and_returns_only_sanitized_checks(self) -> None:
        database = {"DATABASE_URL": "postgresql://user:secret@10.0.0.1/db"}
        wallet = {
            "baseUrl": "https://wallet.iic2173.org/v1",
            "jwksUrl": "https://wallet.iic2173.org/.well-known/jwks.json",
            "apiKey": "private-api-key",
        }
        requests = []

        def get_json(url, *, headers):
            requests.append((url, headers))
            if url.endswith("/balance"):
                return 200, {
                    "cityId": "KLD",
                    "assets": {
                        "CR": {"available": -10.5, "held": 0, "creditLine": 100},
                        "KWH": {"available": 0, "held": 0},
                    },
                    "asOf": "2026-11-29T12:00:00Z",
                    "lastSettledCycle": None,
                    "balanceAtLastClose": None,
                }
            return 200, {
                "keys": [{
                    "kty": "EC", "crv": "P-256", "alg": "ES256",
                    "kid": "wallet-key", "x": "x", "y": "y",
                }]
            }

        with (
            patch.object(handler, "_read_secret", side_effect=[database, wallet]) as read,
            patch.object(handler, "_postgres_select_one") as select_one,
            patch.object(handler, "_get_json", side_effect=get_json),
        ):
            result = handler.lambda_handler({}, object())

        self.assertTrue(result["ok"])
        self.assertEqual(read.call_args_list[0].args, ("arn:database",))
        self.assertEqual(read.call_args_list[1].args, ("arn:wallet",))
        select_one.assert_called_once_with(database)
        self.assertEqual(requests[0][0], "https://wallet.iic2173.org/v1/balance")
        self.assertEqual(requests[0][1]["X-Api-Key"], "private-api-key")
        self.assertNotIn("X-Api-Key", requests[1][1])
        serialized = json.dumps(result)
        for sensitive in ("private-api-key", "secret", "KLD", "postgresql"):
            self.assertNotIn(sensitive, serialized)

    def test_failure_never_returns_exception_message_or_secret(self) -> None:
        with patch.object(
            handler,
            "_read_secret",
            side_effect=RuntimeError("private-api-key and full DSN"),
        ):
            result = handler.lambda_handler({}, object())
        self.assertEqual(
            result,
            {
                "ok": False,
                "failedPhase": "database-secret-awscurrent",
                "errorType": "RuntimeError",
            },
        )

    def test_postgres_probe_explicitly_uses_read_only_transaction(self) -> None:
        queries = []
        rows = iter([("on",), (1,)])

        class Context:
            def __init__(self, value):
                self.value = value

            def __enter__(self):
                return self.value

            def __exit__(self, *args):
                return False

        class Cursor:
            def execute(self, query):
                queries.append(query)

            def fetchone(self):
                return next(rows)

        class Connection:
            def transaction(self):
                return Context(object())

            def cursor(self):
                return Context(Cursor())

        fake_psycopg = types.SimpleNamespace(
            connect=lambda dsn, connect_timeout: Context(Connection())
        )
        with patch.dict(sys.modules, {"psycopg": fake_psycopg}):
            handler._postgres_select_one({"DATABASE_URL": "postgresql://local"})
        self.assertEqual(
            queries,
            [
                "SET TRANSACTION READ ONLY",
                "SET LOCAL statement_timeout = '5s'",
                "SHOW transaction_read_only",
                "SELECT 1",
            ],
        )

    def test_wallet_urls_are_exact_and_redirects_are_rejected(self) -> None:
        self.assertEqual(
            handler._validated_wallet_urls({
                "baseUrl": "https://wallet.iic2173.org/v1",
                "jwksUrl": "https://wallet.iic2173.org/.well-known/jwks.json",
            }),
            (
                "https://wallet.iic2173.org/v1/balance",
                "https://wallet.iic2173.org/.well-known/jwks.json",
            ),
        )
        with self.assertRaises(ValueError):
            handler._validated_wallet_urls({
                "baseUrl": "https://evil.example/v1",
                "jwksUrl": "https://wallet.iic2173.org/.well-known/jwks.json",
            })
        with self.assertRaises(handler.HTTPError):
            handler._RejectRedirects().redirect_request(
                types.SimpleNamespace(full_url="https://wallet.iic2173.org/v1/balance"),
                None,
                302,
                "Found",
                {},
                "https://evil.example/steal",
            )


class OrchestrationTest(unittest.TestCase):
    def test_psycopg_runtime_dependencies_match_the_production_lambda(self) -> None:
        self.assertEqual(
            probe._dependency_pins(),
            [
                "psycopg==3.2.13",
                "psycopg-binary==3.2.13",
                "typing-extensions==4.16.0",
            ],
        )

    def test_outputs_are_used_without_cloudformation_queries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stack-outputs.json"
            path.write_text(json.dumps([
                {
                    "OutputKey": "ValidateBuyerTokenFunctionArn",
                    "OutputValue": (
                        "arn:aws:lambda:us-east-2:521294961974:"
                        "function:EnergySharkProd-Sagas-ValidateBuyer"
                    ),
                },
                {
                    "OutputKey": "DatabaseSecretArn",
                    "OutputValue": (
                        "arn:aws:secretsmanager:us-east-2:521294961974:"
                        "secret:EnergySharkProd-Sagas-Database"
                    ),
                },
                {
                    "OutputKey": "WalletSecretArn",
                    "OutputValue": (
                        "arn:aws:secretsmanager:us-east-2:521294961974:"
                        "secret:EnergySharkProd-Sagas-Wallet"
                    ),
                },
            ]))
            outputs = probe._load_outputs(path)
        self.assertEqual(len(outputs), 3)
        source = Path(probe.__file__).read_text(encoding="utf-8")
        self.assertNotIn("describe-stack-resources", source)
        self.assertNotIn("describe-stacks", source)

    def test_access_denied_is_not_treated_as_successful_cleanup(self) -> None:
        error = probe.CommandError(
            ["aws", "lambda", "get-function"],
            "AccessDeniedException: denied",
            254,
        )
        self.assertFalse(probe._is_not_found(error))
        not_found = probe.CommandError(
            ["aws", "lambda", "get-function"],
            "ResourceNotFoundException: Function not found",
            254,
        )
        self.assertTrue(probe._is_not_found(not_found))


if __name__ == "__main__":
    unittest.main()
