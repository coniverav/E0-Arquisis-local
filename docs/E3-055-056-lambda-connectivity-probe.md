# Validación temporal de conectividad de las sagas

Este procedimiento comprueba desde Lambda ambos secretos `AWSCURRENT`, una
transacción PostgreSQL explícitamente read-only con `SELECT 1`, `GET
/v1/balance` y el JWKS oficial. No ejecuta operaciones económicas ni cambia el
stack, las funciones existentes, IAM, migraciones o feature flags.

## Diseño y restricciones

`tools/e3_saga_connectivity_probe.py` crea una única Lambda ZIP temporal y la
elimina al terminar, incluso si el diagnóstico falla. Reutiliza de
`validate-buyer-token` su rol, subnet, security group, proxy, `NO_PROXY` y log
group. Los ARN provienen de
`~/.energyshark-deploy/evidence-3e72407/stack-outputs.json`; no consulta
CloudFormation ni lee valores de secretos fuera de Lambda.

El rol reutilizado ya puede leer exclusivamente los dos secretos y administrar
las ENI de la configuración VPC. Su permiso de CloudWatch Logs está limitado al
log group original, que también se reutiliza; no se crea ni elimina un log
group. El handler no escribe payloads en logs y su respuesta contiene sólo
booleanos, códigos HTTP, cantidad de claves JWKS, fase fallida y tipo de error.

Wallet queda limitada a `https://wallet.iic2173.org/v1/balance`, con
`X-Api-Key`; JWKS queda limitado a
`https://wallet.iic2173.org/.well-known/jwks.json`, sin API key. Las
redirecciones se rechazan para no reenviar la credencial. Los timeouts son de
4–8 segundos por conexión y 30 segundos para la Lambda.

## Prerrequisitos

- AWS CLI y Python 3 disponibles; `pip` necesita descargar dos wheels.
- Cuenta `521294961974`, región `us-east-2`.
- Identidad existente con `GetFunctionConfiguration`, `CreateFunction`,
  `InvokeFunction`, `GetFunction`, `ListTags`, `DeleteFunction` e
  `iam:PassRole` sobre el rol de `validate-buyer-token`.
- El archivo de outputs indicado y permisos locales 0600/0700 para evidencia.

`grupo10` puede no disponer de las operaciones directas sobre Lambda. Ante
`AccessDenied`, detenerse: no se debe ampliar su política. Ejecutar el mismo
comando desde CloudShell con la identidad administradora ya autorizada,
copiando allí el repositorio y el JSON de outputs mediante un canal privado.

## Ejecución

Desde la raíz del repositorio:

```bash
python3 -m unittest tools.tests.test_e3_saga_connectivity_probe -v
python3 tools/e3_saga_connectivity_probe.py run --profile grupo10
```

En CloudShell, omitir `--profile` y proporcionar las rutas si son distintas:

```bash
python3 tools/e3_saga_connectivity_probe.py run \
  --outputs "$HOME/.energyshark-deploy/evidence-3e72407/stack-outputs.json" \
  --evidence-dir "$HOME/.energyshark-deploy/evidence-3e72407"
```

El resultado correcto tiene `ok: true`, ambos secretos `AWSCURRENT`,
PostgreSQL read-only, Wallet/JWKS HTTP 200 y al menos una clave pública. Se
guarda con modo 0600 como `lambda-connectivity-<UTC>.json`, sin balances,
credenciales, DSN, JWT ni valores de los secretos.

## Limpieza y recuperación

`run` elimina automáticamente sólo
`EnergySharkProd-Sagas-ConnectivityProbe`, después de comprobar su descripción
y tags. Confirma la eliminación únicamente al recibir
`ResourceNotFoundException`; `AccessDenied` u otro error hacen fallar el script.
No elimina el rol, log group, security group, subnet ni ENI compartidas.

Si la terminal se interrumpe o la limpieza informa un error, repetir:

```bash
python3 tools/e3_saga_connectivity_probe.py cleanup --profile grupo10
```

O desde CloudShell con la identidad administradora:

```bash
python3 tools/e3_saga_connectivity_probe.py cleanup
```

Finalmente, comprobar en la salida la frase
`ResourceNotFoundException confirmado`. Los siete feature flags deben seguir
en `false` antes y después del diagnóstico.
