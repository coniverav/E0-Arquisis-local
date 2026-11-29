#!/usr/bin/env python3
"""Crea, invoca y elimina una Lambda temporal de conectividad E3."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ACCOUNT_ID = "521294961974"
REGION = "us-east-2"
FUNCTION_NAME = "EnergySharkProd-Sagas-ConnectivityProbe"
DESCRIPTION = "TEMPORARY: EnergyShark private connectivity diagnostic"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROBE_SOURCE = PROJECT_ROOT / "tools" / "e3_connectivity_probe"
DEFAULT_OUTPUTS = (
    Path.home()
    / ".energyshark-deploy"
    / "evidence-3e72407"
    / "stack-outputs.json"
)


class CommandError(RuntimeError):
    def __init__(self, command: list[str], stderr: str, returncode: int) -> None:
        super().__init__(f"Command failed ({returncode}): {' '.join(command)}\n{stderr}")
        self.command = command
        self.stderr = stderr
        self.returncode = returncode


class AwsCli:
    def __init__(self, *, profile: str | None) -> None:
        self.profile = profile

    def command(self, *arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = ["aws", *arguments, "--region", REGION, "--no-cli-pager"]
        if self.profile:
            command.extend(["--profile", self.profile])
        result = subprocess.run(command, text=True, capture_output=True, check=False)
        if check and result.returncode != 0:
            raise CommandError(command, result.stderr.strip(), result.returncode)
        return result

    def json(self, *arguments: str) -> Any:
        result = self.command(*arguments, "--output", "json")
        return json.loads(result.stdout)


def _load_outputs(path: Path) -> dict[str, str]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError("stack-outputs.json debe contener la lista de Outputs")
    outputs: dict[str, str] = {}
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Output inválido")
        key, output = item.get("OutputKey"), item.get("OutputValue")
        if isinstance(key, str) and isinstance(output, str):
            outputs[key] = output
    required = {
        "ValidateBuyerTokenFunctionArn",
        "DatabaseSecretArn",
        "WalletSecretArn",
    }
    missing = sorted(required - outputs.keys())
    if missing:
        raise ValueError(f"Faltan outputs requeridos: {', '.join(missing)}")
    return outputs


def _validate_arn(value: str, *, service: str) -> None:
    prefix = f"arn:aws:{service}:{REGION}:{ACCOUNT_ID}:"
    if not value.startswith(prefix):
        raise ValueError(f"ARN de {service} fuera de cuenta o región esperada")


def _runtime_configuration(
    outputs: dict[str, str], source: dict[str, Any]
) -> tuple[str, dict[str, Any], dict[str, Any], str]:
    source_arn = outputs["ValidateBuyerTokenFunctionArn"]
    _validate_arn(source_arn, service="lambda")
    for key in ("DatabaseSecretArn", "WalletSecretArn"):
        _validate_arn(outputs[key], service="secretsmanager")

    environment = source.get("Environment", {}).get("Variables", {})
    if environment.get("DATABASE_SECRET_ARN") != outputs["DatabaseSecretArn"]:
        raise ValueError("DatabaseSecretArn no coincide con validate-buyer-token")
    if environment.get("WALLET_SECRET_ARN") != outputs["WalletSecretArn"]:
        raise ValueError("WalletSecretArn no coincide con validate-buyer-token")

    role = source.get("Role")
    vpc = source.get("VpcConfig", {})
    logging = source.get("LoggingConfig", {})
    proxy = environment.get("HTTPS_PROXY")
    no_proxy = environment.get("NO_PROXY")
    log_group = logging.get("LogGroup")
    if not isinstance(role, str) or not role.startswith(f"arn:aws:iam::{ACCOUNT_ID}:role/"):
        raise ValueError("Rol de ejecución inesperado")
    if not vpc.get("SubnetIds") or not vpc.get("SecurityGroupIds"):
        raise ValueError("La Lambda origen no tiene VPC completa")
    if not isinstance(proxy, str) or not proxy.startswith("http://"):
        raise ValueError("HTTPS_PROXY no está configurado en la Lambda origen")
    if not isinstance(no_proxy, str) or not no_proxy:
        raise ValueError("NO_PROXY no está configurado en la Lambda origen")
    if not isinstance(log_group, str) or not log_group:
        raise ValueError("La Lambda origen no expone su log group restringido")

    vpc_config = {
        "SubnetIds": vpc["SubnetIds"],
        "SecurityGroupIds": vpc["SecurityGroupIds"],
    }
    probe_environment = {
        "Variables": {
            "DATABASE_SECRET_ARN": outputs["DatabaseSecretArn"],
            "WALLET_SECRET_ARN": outputs["WalletSecretArn"],
            "HTTPS_PROXY": proxy,
            "NO_PROXY": no_proxy,
        }
    }
    return role, vpc_config, probe_environment, log_group


def _dependency_pins() -> list[str]:
    probe = [
        line.strip()
        for line in (PROBE_SOURCE / "requirements.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    production = {
        line.strip()
        for line in (
            PROJECT_ROOT
            / "infra"
            / "cdk"
            / "lambda_src"
            / "saga_task"
            / "requirements.txt"
        ).read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    if not probe or any(requirement not in production for requirement in probe):
        raise ValueError("Las dependencias del probe no coinciden con las Lambdas productivas")
    return probe


def _build_zip(directory: Path) -> Path:
    requirements = _dependency_pins()
    package = directory / "package"
    package.mkdir()
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--quiet",
        "--only-binary=:all:",
        "--platform",
        "manylinux2014_x86_64",
        "--implementation",
        "cp",
        "--python-version",
        "3.12",
        "--target",
        str(package),
        *requirements,
    ]
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise CommandError(command, result.stderr.strip(), result.returncode)
    shutil.copy2(PROBE_SOURCE / "lambda_function.py", package / "lambda_function.py")

    archive = directory / "connectivity-probe.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(package.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                bundle.write(path, path.relative_to(package))
    return archive


def _is_not_found(error: CommandError) -> bool:
    return "ResourceNotFoundException" in error.stderr


def _get_function(aws: AwsCli) -> dict[str, Any] | None:
    try:
        return aws.json("lambda", "get-function", "--function-name", FUNCTION_NAME)
    except CommandError as error:
        if _is_not_found(error):
            return None
        raise


def _assert_probe_identity(aws: AwsCli, function: dict[str, Any]) -> None:
    configuration = function.get("Configuration", {})
    arn = configuration.get("FunctionArn")
    if configuration.get("Description") != DESCRIPTION or not isinstance(arn, str):
        raise RuntimeError("La función existente no corresponde al probe; no se eliminará")
    tags = aws.json("lambda", "list-tags", "--resource", arn).get("Tags", {})
    if tags.get("Purpose") != "ConnectivityProbe" or tags.get("Project") != "EnergyShark":
        raise RuntimeError("Los tags no identifican al probe; no se eliminará")


def cleanup(aws: AwsCli) -> None:
    function = _get_function(aws)
    if function is None:
        print("ResourceNotFoundException confirmado: la Lambda temporal no existe")
        return
    _assert_probe_identity(aws, function)
    aws.command("lambda", "delete-function", "--function-name", FUNCTION_NAME)
    for _ in range(30):
        try:
            function = _get_function(aws)
        except CommandError:
            # AccessDenied u otro error nunca equivale a eliminación.
            raise
        if function is None:
            print("ResourceNotFoundException confirmado: Lambda temporal eliminada")
            return
        time.sleep(2)
    raise RuntimeError("La Lambda temporal continúa visible después de 60 segundos")


def _validate_result(value: Any) -> None:
    if not isinstance(value, dict) or value.get("ok") is not True:
        phase = value.get("failedPhase") if isinstance(value, dict) else "unknown"
        error_type = value.get("errorType") if isinstance(value, dict) else "unknown"
        raise RuntimeError(f"El diagnóstico falló en {phase} ({error_type})")
    checks = value.get("checks")
    expected_true = (
        "databaseSecretAwscurrent",
        "walletSecretAwscurrent",
        "postgresReadOnlySelectOne",
        "walletBalanceContract",
        "jwksContract",
    )
    if not isinstance(checks, dict) or any(checks.get(key) is not True for key in expected_true):
        raise RuntimeError("Resultado incompleto del diagnóstico")
    if checks.get("walletBalanceHttp") != 200 or checks.get("jwksHttp") != 200:
        raise RuntimeError("Wallet o JWKS no respondieron HTTP 200")
    if not isinstance(checks.get("jwksKeyCount"), int) or checks["jwksKeyCount"] < 1:
        raise RuntimeError("JWKS no contiene claves")


def run(aws: AwsCli, *, outputs_path: Path, evidence_directory: Path) -> Path:
    identity = aws.json("sts", "get-caller-identity")
    if identity.get("Account") != ACCOUNT_ID:
        raise RuntimeError("La sesión AWS no pertenece a la cuenta productiva esperada")
    if _get_function(aws) is not None:
        raise RuntimeError("Ya existe una Lambda con el nombre del probe; ejecutar cleanup primero")

    outputs = _load_outputs(outputs_path)
    source_arn = outputs["ValidateBuyerTokenFunctionArn"]
    source = aws.json(
        "lambda", "get-function-configuration", "--function-name", source_arn
    )
    role, vpc, environment, log_group = _runtime_configuration(outputs, source)

    evidence_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(evidence_directory, 0o700)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    evidence = evidence_directory / f"lambda-connectivity-{timestamp}.json"
    created = False
    failure: BaseException | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="energyshark-connectivity-") as temporary:
            archive = _build_zip(Path(temporary))
            aws.command(
                "lambda",
                "create-function",
                "--function-name",
                FUNCTION_NAME,
                "--description",
                DESCRIPTION,
                "--runtime",
                "python3.12",
                "--architectures",
                "x86_64",
                "--handler",
                "lambda_function.lambda_handler",
                "--role",
                role,
                "--zip-file",
                f"fileb://{archive}",
                "--timeout",
                "30",
                "--memory-size",
                "256",
                "--vpc-config",
                json.dumps(vpc, separators=(",", ":")),
                "--environment",
                json.dumps(environment, separators=(",", ":")),
                "--logging-config",
                json.dumps(
                    {"LogFormat": "JSON", "LogGroup": log_group},
                    separators=(",", ":"),
                ),
                "--tags",
                "Project=EnergyShark,Environment=prod,Purpose=ConnectivityProbe",
            )
            created = True
            aws.command("lambda", "wait", "function-active-v2", "--function-name", FUNCTION_NAME)
            metadata = aws.command(
                "lambda",
                "invoke",
                "--function-name",
                FUNCTION_NAME,
                "--invocation-type",
                "RequestResponse",
                "--cli-binary-format",
                "raw-in-base64-out",
                "--payload",
                "{}",
                str(evidence),
            )
            os.chmod(evidence, 0o600)
            invocation = json.loads(metadata.stdout)
            if invocation.get("StatusCode") != 200 or invocation.get("FunctionError"):
                raise RuntimeError("Lambda Invoke no completó correctamente")
            result = json.loads(evidence.read_text(encoding="utf-8"))
            _validate_result(result)
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
            print(f"Evidencia sanitizada: {evidence}")
    except BaseException as error:  # limpiar también ante Ctrl-C o fallo de red
        failure = error
    finally:
        if created:
            try:
                cleanup(aws)
            except BaseException as cleanup_error:
                if failure is None:
                    failure = cleanup_error
                else:
                    print(f"ERROR adicional durante cleanup: {cleanup_error}", file=sys.stderr)
    if failure is not None:
        raise failure
    return evidence


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "cleanup"))
    parser.add_argument(
        "--profile",
        default=os.environ.get("AWS_PROFILE"),
        help="Perfil AWS existente; omitir en CloudShell con identidad administradora",
    )
    parser.add_argument(
        "--outputs",
        type=Path,
        default=DEFAULT_OUTPUTS,
        help="stack-outputs.json ya guardado localmente",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=DEFAULT_OUTPUTS.parent,
        help="Directorio privado para el resultado sanitizado",
    )
    return parser


def main() -> int:
    arguments = _parser().parse_args()
    if shutil.which("aws") is None:
        raise RuntimeError("AWS CLI no está disponible")
    aws = AwsCli(profile=arguments.profile)
    if arguments.action == "cleanup":
        cleanup(aws)
    else:
        run(
            aws,
            outputs_path=arguments.outputs.expanduser(),
            evidence_directory=arguments.evidence_dir.expanduser(),
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (CommandError, OSError, ValueError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
