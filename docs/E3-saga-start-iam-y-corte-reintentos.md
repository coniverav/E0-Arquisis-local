# Sagas que no inician: permiso de alias y corte de reintentos

Diagnóstico y corrección del incidente del 2026-11-30: `StartExecution`
devolvía `AccessDenied`, las sagas no arrancaban y las intenciones se
reintentaban sin fin (una fila llegó a 4788 intentos).

## Síntoma

- `connector` registra `Relay saga falló ... error=AccessDeniedException`.
- CloudTrail: `states:StartExecution` denegado sobre
  `arn:aws:states:us-east-2:521294961974:stateMachine:EnergySharkProd-Sagas-Seller`.
- `outbound_messages` conserva filas `dispatch_required=true` con
  `attempt_count` creciendo 30 s por vuelta, incluso con el ciclo cerrado.

## Causa 1: el permiso solo cubría el alias

Estado observado en la cuenta:

- La EC2 `arquisis-g10` usa el perfil
  `EnergySharkProd-Sagas-ConnectorSagaInstanceProfile-*`, cuyo rol es
  `EnergySharkProd-Sagas-ConnectorSagaRole*`. No es un problema de perfil
  faltante: el rol correcto ya estaba adjunto.
- `.env` y las filas del outbox usan el ARN del alias
  (`...:stateMachine:EnergySharkProd-Sagas-Seller:live`), y el connector envía
  ese valor tal cual.
- La política permitía únicamente los dos alias:

  ```
  arn:...:stateMachine:EnergySharkProd-Sagas-Seller:live
  arn:...:stateMachine:EnergySharkProd-Sagas-Buyer:live
  ```

- `iam simulate-principal-policy` confirmaba `allowed` para el alias y
  `implicitDeny` para el ARN base. Aun así, la llamada fallaba nombrando el
  **ARN base**.

Conclusión: al iniciar con un ARN de alias, Step Functions autoriza la acción
contra el ARN base de la máquina. Acotar la política a los alias deja la
llamada en `AccessDenied` aunque el cliente envíe el alias.

## Causa 2: reintento sin corte

`claim_batch` (`master/app/services/outbox_claims.py`) reclamaba filas
`PENDING/FAILED/CLAIMED` sin tope de intentos. Con el backoff del relay
(`min(30, 2**min(attempt,4))`) un fallo permanente se reintentaba para siempre:
una fila acumuló 4788 intentos en dos días.

El corte por `closesAt` **no** aplica a `SAGA_START`: la intención debe
sobrevivir al cierre para que la saga recupere y compense el `HOLD`. Lo fija
`test_awaiting_closes_at_does_not_expire_start_intent` y el comentario de
`seller_saga_start.py`. Por eso el corte es por número de intentos.

## Cambios

1. `ConnectorSagaRole` permite `states:StartExecution` sobre el ARN base y sus
   versiones/alias (`...-Seller`, `...-Seller:*`, `...-Buyer`, `...-Buyer:*`).
2. `claim_batch` acepta `max_attempts` (por defecto 20) y descarta filas que lo
   alcanzaron. Con el backoff actual son ~8 minutos de fallo continuo; un relay
   detenido no consume intentos.
3. `expire_unstartable_saga_starts` cierra las intenciones que agotaron los
   intentos: `dispatch_required=false`, `status=FAILED`,
   `last_error=SAGA_START_ATTEMPTS_EXHAUSTED`, y la `SagaExecution` pasa a
   `TIMED_OUT`. Se ejecuta en `POST /internal/outbox-relay/claims` antes de
   reclamar y respeta cualquier lease vigente.
4. El cierre no libera `HOLD` ni escribe Wallet: la compensación sigue siendo
   del barrido de expiración y de la saga. La deuda queda visible en
   `saga_recovery_health.unresolvedTimedOutOrFailedSwaps`.

## Aplicado en producción (2026-11-30)

`aws iam put-role-policy` sobre
`EnergySharkProd-Sagas-ConnectorSagaRole*` con:

```json
{"Action": "states:StartExecution",
 "Resource": [
   "arn:aws:states:us-east-2:521294961974:stateMachine:EnergySharkProd-Sagas-Seller",
   "arn:aws:states:us-east-2:521294961974:stateMachine:EnergySharkProd-Sagas-Seller:*",
   "arn:aws:states:us-east-2:521294961974:stateMachine:EnergySharkProd-Sagas-Buyer",
   "arn:aws:states:us-east-2:521294961974:stateMachine:EnergySharkProd-Sagas-Buyer:*"],
 "Effect": "Allow"}
```

Resultado inmediato:

- 0 `AccessDenied` en el connector después de las 23:47 UTC.
- Las 47 intenciones pendientes pasaron a `STARTED`.
- 47 ejecuciones creadas en Step Functions.

Esa política es la misma que genera ahora `sagas.py`; el despliegue del stack
no la revierte.

## Efecto sobre el backlog

Las 47 ejecuciones del backlog terminaron en `FAILED` con
`Seller.ReconciliationRequired` ("Wallet no entregó evidencia suficiente para
liquidar o liberar"). Es esperado: son swaps de ciclos ya cerrados, sin
evidencia en Wallet. La saga arranca; la resolución económica es del carril de
sagas y de conciliación.

Dos deudas quedaron visibles:

- `saga_executions` sigue en `PENDING_START` para esas 47 filas aunque Step
  Functions las dio por `FAILED`. Falta sincronizar el estado local en el camino
  de reconciliación.
- Quedan 53 `OfferReservation` en `HOLD` sobre ciclos cerrados, 47 de ellas
  ligadas a esas ejecuciones.

## Despliegue del corte

```bash
cd /opt/energyshark
docker compose -f docker-compose.prod.yml pull master master2 migrate cycle-scheduler connector
docker compose -f docker-compose.prod.yml stop connector cycle-scheduler master master2
docker compose -f docker-compose.prod.yml run --rm --no-deps migrate alembic current
docker compose -f docker-compose.prod.yml up -d --no-deps master master2 cycle-scheduler
docker compose -f docker-compose.prod.yml up -d --no-deps connector
```

No hay migración nueva: solo cambia código de `master`.

## Verificación

```bash
aws iam get-role-policy --role-name <ConnectorSagaRole> \
  --policy-name ConnectorSagaRoleDefaultPolicyDF593B69

aws cloudtrail lookup-events \
  --lookup-attributes AttributeKey=EventName,AttributeValue=StartExecution \
  --start-time 2026-12-01 --query "Events[].CloudTrailEvent" | grep -c AccessDenied
```

```sql
SELECT status, count(*) FROM outbound_messages
WHERE delivery_kind = 'STEP_FUNCTIONS' GROUP BY status;

SELECT count(*) FROM saga_executions s
JOIN cycles c ON c.cycle_id = s.cycle_id
WHERE s.status IN ('PENDING_START','RUNNING','WAITING')
  AND c.market_closes_at <= now() - interval '60 seconds';
```

La segunda consulta es la que mide `tools/e3_080_saga_timing.py`. Mientras las
47 filas del backlog sigan en `PENDING_START`, la medición las cuenta como
abiertas: es deuda real, no un falso positivo del instrumento.

## Rollback

Restaurar la política anterior con los dos alias únicamente. El corte de
reintentos es independiente: revertir solo `master` devuelve el comportamiento
anterior. No se modifican buckets, secretos ni datos.

## Pendiente fuera de este cambio

- El host perdió `AmazonSSMManagedInstanceCore` al reemplazar el instance
  profile por el de sagas: `ssm describe-instance-information` devuelve vacío.
  Sin Session Manager, el acceso es solo por SSH con la llave `arquisisg10`.
  Si se recupera SSM, conviene un rol compuesto que conserve SSM, CloudWatch y
  `states:*`.
- Las 47 ejecuciones y los 53 `HOLD` necesitan conciliación explícita.
