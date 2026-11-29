"""Red privada E3-055/056 sin efectuar conexiones externas."""

from __future__ import annotations

import os
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import boto3


CDK_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = CDK_ROOT.parents[1]
LAMBDA_SOURCE = CDK_ROOT / "lambda_src" / "saga_task"
sys.path.insert(0, str(LAMBDA_SOURCE))

import buyer_validation  # noqa: E402
import wallet_client  # noqa: E402


PROXY_URL = "http://10.0.1.25:3128"


class ProxyAwareClientsTest(unittest.TestCase):
    def proxy_environment(self):
        return patch.dict(
            os.environ,
            {
                "HTTPS_PROXY": PROXY_URL,
                "https_proxy": PROXY_URL,
                "NO_PROXY": "169.254.169.254,10.0.1.25",
                "AWS_ACCESS_KEY_ID": "unit-test-access-key",
                "AWS_SECRET_ACCESS_KEY": "unit-test-secret-key",
                "AWS_SESSION_TOKEN": "unit-test-session-token",
                "AWS_EC2_METADATA_DISABLED": "true",
                "AWS_DEFAULT_REGION": "us-east-2",
            },
            clear=False,
        )

    def test_boto3_secrets_manager_and_stepfunctions_use_https_proxy(self) -> None:
        with self.proxy_environment():
            for service in ("secretsmanager", "stepfunctions"):
                client = boto3.client(service, region_name="us-east-2")
                proxies = client._endpoint.http_session._proxy_config._proxies
                self.assertEqual(proxies.get("https"), PROXY_URL)

    def test_wallet_and_jwks_use_proxy_aware_stdlib_urlopen(self) -> None:
        with self.proxy_environment():
            handler = urllib.request.ProxyHandler()
            self.assertEqual(handler.proxies.get("https"), PROXY_URL)
            self.assertIs(wallet_client.urlopen, urllib.request.urlopen)
            self.assertIs(buyer_validation.urlopen, urllib.request.urlopen)


class PrivateProxyConfigurationTest(unittest.TestCase):
    def test_e3_runtime_region_is_consistently_us_east_2(self) -> None:
        paths = (
            ".env.example",
            "docker-compose.yml",
            "docker-compose.prod.yml",
            "docs/E3-055-step-functions-iac.md",
            "infra/proxy/squid-sagas.conf",
        )
        content = {
            path: (REPOSITORY_ROOT / path).read_text(encoding="utf-8")
            for path in paths
        }
        for path, text in content.items():
            self.assertNotIn("us-east-1", text, path)
        self.assertIn("AWS_REGION=us-east-2", content[".env.example"])
        for path in ("docker-compose.yml", "docker-compose.prod.yml"):
            self.assertIn(
                "AWS_DEFAULT_REGION: ${AWS_REGION:-us-east-2}",
                content[path],
            )
        self.assertIn(
            "secretsmanager.us-east-2.amazonaws.com",
            content["infra/proxy/squid-sagas.conf"],
        )
        self.assertIn(
            "states.us-east-2.amazonaws.com",
            content["infra/proxy/squid-sagas.conf"],
        )

    def test_squid_is_connect_only_and_has_an_exact_allowlist(self) -> None:
        config = (
            REPOSITORY_ROOT / "infra" / "proxy" / "squid-sagas.conf"
        ).read_text(encoding="utf-8")
        for destination in (
            "wallet.iic2173.org",
            "secretsmanager.us-east-2.amazonaws.com",
            "states.us-east-2.amazonaws.com",
        ):
            self.assertIn(f"dstdomain {destination}", config)
        self.assertIn("acl CONNECT method CONNECT", config)
        self.assertIn("acl TLS_port port 443", config)
        self.assertIn("http_access deny !CONNECT", config)
        self.assertIn("http_access deny !TLS_port", config)
        self.assertIn("http_access deny all", config)
        self.assertNotIn("http_access allow all", config)
        self.assertIn("access_log none", config)
        self.assertIn("cache_log /dev/stderr", config)
        self.assertIn("pinger_enable off", config)

    def test_squid_runtime_uses_available_local_health_tools(self) -> None:
        compose_path = REPOSITORY_ROOT / "docker-compose.prod.yml"
        compose = compose_path.read_text(encoding="utf-8")
        proxy = compose.split("  saga-https-proxy:", 1)[1].split(
            "\n  migrate:",
            1,
        )[0]

        self.assertIn('user: "13:13"', proxy)
        self.assertIn("read_only: true", proxy)
        self.assertIn("no-new-privileges:true", proxy)
        for mount in (
            "/run:uid=13,gid=13,mode=0750",
            "/var/log/squid:uid=13,gid=13,mode=0750",
            "/var/spool/squid:uid=13,gid=13,mode=0750",
        ):
            self.assertIn(mount, proxy)
        self.assertIn("- CMD", proxy)
        self.assertIn("- /usr/bin/bash", proxy)
        self.assertIn("/usr/sbin/squid -k check", proxy)
        self.assertIn("/dev/tcp/127.0.0.1/3128", proxy)
        self.assertNotIn("pebble", proxy)
        for external in ("wallet", "amazonaws", "curl", "wget"):
            self.assertNotIn(external, proxy.split("healthcheck:", 1)[1])

    def test_compose_binds_proxies_to_configured_private_ip(self) -> None:
        compose = (REPOSITORY_ROOT / "docker-compose.prod.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            '"${E3_EC2_PRIVATE_IP:-127.0.0.1}:${E3_POSTGRES_PROXY_PORT:-15432}:15432"',
            compose,
        )
        self.assertIn(
            '"${E3_EC2_PRIVATE_IP:-127.0.0.1}:${E3_HTTPS_PROXY_PORT:-3128}:3128"',
            compose,
        )
        self.assertNotIn('"0.0.0.0:15432:15432"', compose)
        self.assertNotIn('"0.0.0.0:3128:3128"', compose)
        self.assertIn('"127.0.0.1:5433:5432"', compose)

    def test_saga_flags_default_off_in_master_replicas_and_scheduler(self) -> None:
        for name in ("docker-compose.yml", "docker-compose.prod.yml"):
            compose = (REPOSITORY_ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(
                compose.count(
                    "E3_SELLER_SAGA_ENABLED: ${E3_SELLER_SAGA_ENABLED:-false}"
                ),
                3,
            )
            self.assertEqual(
                compose.count(
                    "E3_BUYER_SAGA_ENABLED: ${E3_BUYER_SAGA_ENABLED:-false}"
                ),
                3,
            )

    def test_all_e3_feature_flags_match_between_local_and_production_compose(self) -> None:
        composes = {
            name: (REPOSITORY_ROOT / name).read_text(encoding="utf-8")
            for name in ("docker-compose.yml", "docker-compose.prod.yml")
        }

        def service_environment(compose: str, service: str) -> str:
            lines = compose.splitlines()
            start = lines.index(f"  {service}:") + 1
            block = []
            for line in lines[start:]:
                if line.startswith("  ") and not line.startswith("    "):
                    break
                block.append(line)
            return "\n".join(block)

        consumers = {
            "master": {
                "E3_SELLER_SAGA_ENABLED",
                "E3_BUYER_SAGA_ENABLED",
                "E3_CYCLE_REPORTS_OUTBOX_ENABLED",
                "E3_OWN_OFFERS_OUTBOX_ENABLED",
            },
            "master2": {
                "E3_SELLER_SAGA_ENABLED",
                "E3_BUYER_SAGA_ENABLED",
                "E3_CYCLE_REPORTS_OUTBOX_ENABLED",
                "E3_OWN_OFFERS_OUTBOX_ENABLED",
            },
            "cycle-scheduler": {
                "E3_SELLER_SAGA_ENABLED",
                "E3_BUYER_SAGA_ENABLED",
            },
            "connector": {
                "E3_BROKER_OUTBOX_RELAY_ENABLED",
                "E3_SAGA_OUTBOX_RELAY_ENABLED",
                "E3_BUYER_CALLBACK_RELAY_ENABLED",
            },
        }
        all_flags = set().union(*consumers.values())
        example = (REPOSITORY_ROOT / ".env.example").read_text(encoding="utf-8")

        for flag in all_flags:
            self.assertIn(f"{flag}=false", example)

        for service, expected in consumers.items():
            local = service_environment(composes["docker-compose.yml"], service)
            production = service_environment(
                composes["docker-compose.prod.yml"], service
            )
            for flag in all_flags:
                declaration = f"{flag}: ${{{flag}:-false}}"
                self.assertEqual(declaration in local, flag in expected)
                self.assertEqual(declaration in production, flag in expected)

    def test_connector_uses_instance_profile_without_static_keys(self) -> None:
        for name in ("docker-compose.yml", "docker-compose.prod.yml"):
            compose = (REPOSITORY_ROOT / name).read_text(encoding="utf-8")
            connector = compose.split("  connector:", 1)[1]
            self.assertIn("AWS_EC2_METADATA_SERVICE_ENDPOINT_MODE: IPv4", connector)
            self.assertIn("NO_PROXY: ${NO_PROXY:-169.254.169.254}", connector)
            self.assertNotIn("AWS_ACCESS_KEY_ID:", connector)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY:", connector)


if __name__ == "__main__":
    unittest.main()
