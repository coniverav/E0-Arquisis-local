# Sagas que no inician: permiso del instance role y corte de reintentos

Diagnóstico y corrección del incidente reportado el 2026-11-30: el despliegue
en AWS quedó aplicado, pero `StartExecution` fallaba y las sagas no arrancaban.
Ocho intenciones quedaron reintentando después del cierre de su ciclo.

## Síntoma

- Los logs del connector muestran `AccessDeniedException` al llamar
  `states:StartExecution` (`connector/outbox_relay.py`).
- `saga_executions` conserva filas en `PENDING_START` con
  `outbound_messages.attempt_count` creciendo cada 30 s.
- Las filas siguen en `dispatch_required=true` aunque su ciclo ya cerró.

## Causa 1: el rol con permisos de saga nunca se adjunta a la EC2

`infra/cdk/energyshark_infra/stacks/sagas.py` crea `ConnectorSagaRole` y
`ConnectorSagaInstanceProfile` con `states:StartExecution`,
`states:DescribeExecution` y `states:SendTaskSuccess`. Ese perfil **no se
asocia a ninguna instancia**: la EC2 del host la define
`ExistingInfrastructureStack` con `ApplicationInstanceRole`, que solo tenía
SSM, CloudWatch, `ec2:Describe*` y S3.

Una instancia EC2 admite un único instance profile, así que el perfil del stack
de sagas no se puede "sumar" al del host. La única forma de que el connector
obtenga las credenciales con `states:*` es que esas sentencias vivan en el rol
que la instancia ya usa. `docs/E3-056-ec2-stepfunctions-iam.md` dejaba este paso
como trabajo manual del host; esta corrección lo resuelve en la plantilla.

Detalle adicional: el permiso anterior se limitaba a los ARN de alias. Si
`E3_SELLER_STATE_MACHINE_ARN` o `E3_BUYER_STATE_MACHINE_ARN` apuntan al ARN
base de la máquina, el alias no cubre la llamada. El permiso nuevo usa el
prefijo `:stateMachine:<stackPrefix>-Sagas-*`, que cubre el ARN base y el
versionado.

## Causa 2: reintento sin corte

`claim_batch` (`master/app/services/outbox_claims.py`) reclamaba filas
`PENDING/FAILED/CLAIMED` sin tope de intentos y sin condición de cierre. Con el
backoff del relay (`min(30, 2**min(attempt,4))`) un fallo permanente se
reintentaba indefinidamente.

El corte por `closesAt` **no** es válido para `SAGA_START`: la intención debe
sobrevivir al cierre para que la saga recupere y compense el `HOLD`. Así lo fija
`test_awaiting_closes_at_does_not_expire_start_intent` y el comentario de
`seller_saga_start.py`. Por eso el corte es por número de intentos y no por
tiempo.

## Cambios

1. `ExistingInfrastructureStack` agrega al `ApplicationInstanceRole`:
   - `states:StartExecution` sobre `arn:...:stateMachine:<stackPrefix>-Sagas-*`
   - `states:DescribeExecution` sobre `arn:...:execution:<stackPrefix>-Sagas-*`
   - `states:SendTaskSuccess` sobre `*` (AWS no admite acotarlo por ARN)
2. `claim_batch` acepta `max_attempts` (por defecto 20) y descarta filas que lo
   alcanzaron. Con el backoff actual son ~8 minutos de fallo continuo; una
   recuperación tardía con el relay detenido no consume intentos.
3. `expire_unstartable_saga_starts` cierra las intenciones que agotaron los
   intentos: `dispatch_required=false`, `status=FAILED`,
   `last_error=SAGA_START_ATTEMPTS_EXHAUSTED` y la `SagaExecution` pasa a
   `TIMED_OUT`. Se ejecuta en `POST /internal/outbox-relay/claims` antes de
   reclamar, y respeta cualquier lease vigente.
4. El cierre no libera `HOLD` ni escribe Wallet: la compensación sigue siendo
   del barrido de expiración y de la saga. La deuda no desaparece, queda
   visible en `saga_recovery_health.unresolvedTimedOutOrFailedSwaps`.

## Despliegue

1. Aplicar el cambio del rol:

   ```bash
   cdk deploy EnergySharkDev-ExistingInfrastructure
   ```

   La actualización de política IAM no reinicia la instancia; las credenciales
   del instance profile tardan segundos en reflejarla.

2. Desplegar `master` con el corte de reintentos.

3. Antes de reactivar los relays, revisar las filas ya agotadas. Las que
   quedaron bajo el tope arrancan normalmente cuando el permiso está corregido
   y la saga compensa su `HOLD`. Las que ya lo alcanzaron las cierra el barrido
   en el siguiente ciclo de `claims`; no hace falta `UPDATE` manual.

## Verificación

Permisos efectivos del rol (lectura):

```bash
aws iam list-role-policies --role-name <ApplicationInstanceRole>
aws iam get-role-policy --role-name <ApplicationInstanceRole> \
  --policy-name <ApplicationInstanceRoleDefaultPolicy...>
```

`states:StartExecution` debe aparecer con recurso
`...:stateMachine:<stackPrefix>-Sagas-*`.

CloudTrail, últimos dos días:

```bash
aws cloudtrail lookup-events \
  --lookup-attributes AttributeKey=EventName,AttributeValue=StartExecution \
  --start-time 2026-11-28 \
  --query "Events[].CloudTrailEvent" | grep -c AccessDenied
```

Cero después del despliegue. Además:

```sql
-- Sin intenciones perpetuas
SELECT status, count(*) FROM outbound_messages
WHERE delivery_kind = 'STEP_FUNCTIONS' AND dispatch_required
GROUP BY status;

-- Sin sagas PENDING_START después del cierre
SELECT count(*) FROM saga_executions s
JOIN cycles c ON c.cycle_id = s.cycle_id
WHERE s.status IN ('PENDING_START','RUNNING','WAITING')
  AND c.market_closes_at <= now() - interval '60 seconds';
```

La segunda consulta es la misma que mide `tools/e3_080_saga_timing.py`; con el
permiso corregido debe dar cero para los ciclos posteriores al despliegue.

## Rollback

Revertir el commit del rol y volver a desplegar `ExistingInfrastructure`. El
corte de reintentos es independiente: si se revierte solo `master`, el relay
vuelve al comportamiento anterior. No se modifican buckets, secretos ni datos.

## Evidencia pendiente

- La ejecución real contra AWS requiere credenciales vigentes; no se incluye
  salida de `aws` en este documento para no inventar resultados.
- Las pruebas de integración se corrieron contra PostgreSQL local de pruebas
  (`energyshark_test_*`): `63 passed` en las suites de outbox/relay y
  `4 passed` en `tests/test_e3_saga_start_cutoff.py`.
- `cdk synth` de `EnergySharkDev-ExistingInfrastructure` renderiza las tres
  sentencias con ARN `...:stateMachine:EnergySharkDev-Sagas-*` y
  `...:execution:EnergySharkDev-Sagas-*`.
