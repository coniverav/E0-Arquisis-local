# Runbooks de observabilidad E3

Estos runbooks satisfacen RDOC04. Los umbrales son propuestas hasta completar
la configuración y las pruebas indicadas en la guía de New Relic.

## Latencia Wallet

- **Condición:** p95 por endpoint mayor que `2 × p95_E2` durante 5 minutos.
- **Significado:** Wallet o su ruta privada responde más lento que el baseline.
- **Mirar:** evento `EnergySharkWalletHttp`, logs `event=wallet_http`, endpoint,
  resultado, 429/5xx y `Retry-After`.
- **Primera acción:** confirmar si afecta lecturas, escrituras o solo una Lambda;
  no repetir manualmente POST ni cambiar `Idempotency-Key`.
- **Correlación:** `cycleId`, `swapId`, `idpk` o `sagaExecutionId`; consultar la
  fila `SagaExecution` para obtener `executionArn` y abrir Execution History.
- **Escalar:** Wallet/infraestructura si persiste dos ventanas o hay 5xx/429.
- **Resuelta:** p95 bajo el umbral y sin crecimiento de sagas u Outbox.

## Lag City/Market

- **Condición:** `retrying` o sin heartbeat por 3 minutos; sin delivery por 21
  minutos, facetado por consumidor.
- **Significado:** Connector desconectado o conectado sin procesar un ciclo.
- **Mirar:** `EnergySharkBrokerConnection`, `Heartbeat`, `Delivery`, logs del
  Connector y estado de `city.KLD.q`/`market.KLD`.
- **Primera acción:** distinguir pérdida de conexión de silencio del origen;
  revisar requeue y Master antes de reiniciar.
- **Correlación:** consumidor, `msgId`, `idpk`, tipo y `cycleId`.
- **Escalar:** broker/curso si ambos consumidores están conectados pero no hay
  entregas esperadas; plataforma si solo falla el Connector.
- **Resuelta:** heartbeat restaurado y delivery reciente sin requeue creciente.

## Divergencia ledger/Wallet

- **Condición:** al menos un `DIVERGENT` con `evidenceSufficient=true` en 2 min.
- **Significado:** existe delta que statement y hechos locales no explican.
- **Mirar:** `wallet_reconciliations`, snapshots, statement, ledger y ciclo.
- **Primera acción:** preservar datos y volver a conciliar; no corregir saldos,
  inventar asientos ni liberar reservas manualmente.
- **Correlación:** `cycleId`, swaps y entry IDs consignados en la explicación
  privada del registro; no copiar payloads a tickets públicos.
- **Escalar:** responsable Wallet/ledger si una segunda conciliación sigue
  `DIVERGENT` o existe impacto económico.
- **Resuelta:** conciliación posterior `MATCH` o `EXPLAINED` con evidencia.

## Sagas atascadas o fallidas

- **Condición:** saga local abierta después de `closesAt+60 s`, o una ejecución
  Seller/Buyer `Failed`/`TimedOut` en AWS.
- **Significado:** la coordinación excedió AD7 o Step Functions terminó en error.
- **Mirar:** `EnergySharkSagaHealth`, SagaExecution, reservas, Outbox y Execution
  History. Un fallo AWS no prueba por sí solo pérdida económica.
- **Primera acción:** correlacionar estado local y AWS; conservar HOLD cuando el
  resultado Wallet sea incierto y usar la recuperación idempotente existente.
- **Correlación:** `cycleId`, `swapId`, `idpk`, `sagaExecutionId`, `executionArn`.
- **Escalar:** aplicación si difieren AWS/local; Wallet si falta el evento final.
- **Resuelta:** ejecución terminal coherente, callback resuelto y sin HOLD vencido.

## Antigüedad del Outbox

- **Condición:** warning `max(30 s, 2 × p99 observado)`; crítico mayor que 60 s
  durante 1 minuto, por `BROKER` o `STEP_FUNCTIONS`.
- **Significado:** la intención durable no completa el despacho dentro del SLO.
- **Mirar:** `EnergySharkOutboxHealth`, estado, lease, intento, disponibilidad y
  logs del relay; considerar solo filas `dispatch_required` despachables.
- **Primera acción:** revisar broker/AWS y leases; no reenviar creando un nuevo
  `msgId`, `idpk` o nombre de ejecución.
- **Correlación:** fila Outbox → `cycleId`, `swapId`, `idpk`, `executionArn`.
- **Escalar:** broker o AWS según `deliveryKind`; aplicación ante leases atascados.
- **Resuelta:** `pendingCount=0` y `oldestAgeSeconds=0`, sin efectos duplicados.
