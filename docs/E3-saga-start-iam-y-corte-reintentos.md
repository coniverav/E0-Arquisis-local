# Recuperación segura de inicios de saga

## Incidente y causa

El Connector recibió `AccessDeniedException` al iniciar las máquinas Seller y
Buyer mediante sus alias `:live`. AWS evalúa `StartExecution` sobre el ARN base
de la máquina aunque la solicitud use un ARN calificado. Autorizar solamente
el ARN del alias no era suficiente.

Además, ocho intenciones productivas quedaron en `PENDING_START`/`FAILED`, sin
`execution_arn`, después de que sus ciclos terminaran. Reintentar esas filas al
corregir IAM podía iniciar operaciones comerciales fuera de plazo. El número
de intentos no demuestra si AWS creó una ejecución ni si Wallet recibió una
operación, por lo que no es una condición segura de terminalización.

## Autorización de `StartExecution`

`ConnectorSagaRole` autoriza exclusivamente los ARN base administrados por el
stack Seller y Buyer, con esta condición:

```json
{
  "StringEquals": {
    "states:StateMachineQualifier": "live"
  }
}
```

El Connector conserva los ARN `:live` en su configuración y en cada intención.
La condición rechaza la máquina no calificada, versiones y otros alias. Los
permisos no se duplican en `ExistingInfrastructureStack`.

Referencia: [AWS Step Functions: IAM para versiones y aliases](https://docs.aws.amazon.com/step-functions/latest/dg/auth-version-alias.html).

## Reconciliación de intenciones vencidas

La vigencia se calcula con el plazo más estricto disponible entre:

- `SagaExecution.timeout_at`;
- `OutboundMessage.expires_at`, cuando existe;
- `Cycle.market_closes_at + 60 segundos`;
- `SwapRecord.expires_at`, cuando corresponde.

Así se cubren filas históricas cuyo `expires_at` del outbox es `NULL`. Antes del
plazo, el relay mantiene el comportamiento idempotente normal: inicia con
`name=idpk` o recupera `ExecutionAlreadyExists` verificando máquina, nombre e
input. Después del plazo nunca llama `StartExecution`; calcula el ARN
determinista y usa `DescribeExecution`.

- Si AWS devuelve una ejecución, su ARN y estado se recuperan en PostgreSQL.
- Un timeout, `AccessDenied` u otra respuesta ambigua conserva la intención y
  cualquier `HOLD` para reintentar con el mismo `idpk`.
- `ExecutionDoesNotExist` se registra como evidencia y se comprueba nuevamente
  después de un backoff durable. Una sola observación no libera nada.
- Dos ausencias consecutivas permiten cerrar solamente si el estado local
  prueba que ninguna llamada Wallet comenzó.

La resolución segura exige una saga `PENDING_START`, ningún task token ni ARN,
un `SwapRecord(SUBMITTED)` y contadores/metadatos Wallet sin intentos. Seller
debe conservar `MarketBid(RESERVED)` y `OfferReservation(HOLD)` coherentes;
Buyer debe conservar su bid `ACCEPTED` y no tener reserva Seller. La transición
atómica deja saga `TIMED_OUT`, swap y bid `EXPIRED`, y libera el `HOLD` Seller
mediante el mecanismo de dominio existente. No modifica `remaining` ni crea
asientos de ledger.

## Continuidad del outbox

No existe un límite global por `attempt_count`. Los mensajes `BROKER` siguen
siendo reclamables después de cualquier cantidad de intentos y conservan su
envelope, ordenamiento, lease y publisher confirm. `SAGA_START` tampoco se
terminaliza por cantidad de intentos: solo por plazo, evidencia repetida de
ausencia en AWS y ausencia demostrable de operación Wallet.

## Orden de actualización productiva

1. Respaldar PostgreSQL y guardar el estado de las ocho intenciones, reservas,
   swaps y ejecuciones, sin modificarlas manualmente.
2. Mantener `E3_SAGA_OUTBOX_RELAY_ENABLED=false` y recrear únicamente Connector
   con el nuevo código. Confirmar que no ocurren llamadas `StartExecution`.
3. Actualizar Master y Master2 con los endpoints de reconciliación; verificar
   healthchecks y que E2 continúa operativo.
4. Preparar y revisar un change set exclusivo de `EnergySharkProd-Sagas` para
   actualizar la política del rol. No desplegar `ExistingInfrastructure`.
5. Aplicar el change set y validar que la política contiene los dos ARN base y
   `states:StateMachineQualifier=live`.
6. Activar `E3_SAGA_OUTBOX_RELAY_ENABLED=true` y recrear solo Connector.
7. Observar cada intención vencida: debe ejecutar `DescribeExecution`, nunca
   `StartExecution`. Las ausencias seguras requieren dos observaciones; las
   respuestas ambiguas deben conservar el `HOLD` y quedar visibles para
   intervención.
8. Verificar outbox, `saga_executions`, swaps, bids, reservas, ledger y logs.

Los IDs productivos no se codifican en la aplicación. Un rollback vuelve a
desactivar el relay antes de restaurar imágenes; no revierte compensaciones ya
confirmadas ni modifica datos manualmente.
