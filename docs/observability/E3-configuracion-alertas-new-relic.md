# Configuración manual de alertas E3

Esta guía prepara RNF01 sin asumir que New Relic ya está configurado. Los
umbrales marcados como baseline deben calcularse antes de activar la condición.
La creación de condiciones, workflow y canal se realiza manualmente y no queda
validada hasta conservar evidencia de una prueba controlada.

## Preparación

1. Verificar que APM recibe `EnergySharkWalletHttp`,
   `EnergySharkBrokerHeartbeat`, `EnergySharkBrokerDelivery`,
   `EnergySharkLedgerReconciliation`, `EnergySharkSagaHealth` y
   `EnergySharkOutboxHealth`.
2. Configurar la integración AWS de New Relic en `us-east-2` para las métricas
   de Lambda y Step Functions. Limitarla a la cuenta y recursos EnergyShark.
3. Enviar a New Relic los CloudWatch Log Groups de las Lambdas de Sagas. Los
   JSON con `event=wallet_http` son logs seguros; no habilitar payloads completos.
4. Comprobar las métricas disponibles antes de crear condiciones:

```sql
FROM Metric SELECT keyset() WHERE metricName LIKE 'aws.states.%' SINCE 1 hour ago
FROM Metric SELECT keyset() WHERE metricName LIKE 'aws.lambda.%' SINCE 1 hour ago
FROM Log SELECT count(*) WHERE event = 'wallet_http' FACET endpoint SINCE 1 hour ago
```

La sintaxis exacta de métricas AWS puede variar según el modo de integración.
Se debe elegir en Metric Explorer la métrica observada, no inventar su nombre.

## 1. Latencia Wallet

Baseline E2 del backend, separado por endpoint:

```sql
FROM EnergySharkWalletHttp SELECT percentile(latencyMs, 95)
WHERE outcome LIKE 'http_%' FACET endpoint
SINCE '<inicio E2>' UNTIL '<fin E2>'
```

Condición EC2:

```sql
FROM EnergySharkWalletHttp SELECT percentile(latencyMs, 95)
WHERE outcome LIKE 'http_%' FACET endpoint
```

Condición Lambda, una vez habilitado CloudWatch Logs forwarding:

```sql
FROM Log SELECT percentile(latencyMs, 95)
WHERE event = 'wallet_http' AND source = 'lambda' FACET endpoint
```

Umbral: `2 × p95_E2` durante 5 minutos, calculado por endpoint. Objetivo de
detección: 5 minutos. Si Lambda carece de baseline, observar al menos tres
ciclos y documentar el valor antes de activar la condición.

Prueba segura: usar un ambiente aislado con transporte Wallet simulado que
demore más que el umbral. No provocar swaps reales. Capturar condición,
incidente, notificación y cierre al volver la latencia bajo el umbral.

## 2. Lag de consumidores City y Market

Conectividad:

```sql
FROM EnergySharkBrokerConnection SELECT count(*)
WHERE state = 'retrying' FACET consumer
```

Presencia del consumidor:

```sql
FROM EnergySharkBrokerHeartbeat SELECT count(*) FACET consumer
```

Procesamiento de mensajes:

```sql
FROM EnergySharkBrokerDelivery SELECT count(*) FACET consumer
```

Crear condiciones facetadas por `consumer`: al menos un `retrying` en 3
minutos; pérdida de heartbeat durante 3 minutos; ausencia de delivery durante
21 minutos. El heartbeat distingue un Connector caído de una fuente silenciosa.
Objetivos: 3 minutos para desconexión y 21 minutos para un ciclo sin procesar.

Prueba segura: detener solo un consumidor en un entorno aislado y luego
restaurarlo; para la condición de delivery mantener heartbeat sin entregar
mensajes durante la ventana. No intervenir el broker productivo.

## 3. Divergencia ledger/Wallet

```sql
FROM EnergySharkLedgerReconciliation SELECT count(*)
WHERE status = 'DIVERGENT' AND evidenceSufficient = true FACET cycleId
```

Umbral: al menos un evento durante 2 minutos. No alertar por `MATCH`,
`EXPLAINED` ni `NO_LOCAL_BASELINE`. Objetivo de detección: 2 minutos.

Los intentos que no logran reunir evidencia completa se publican como
`status = 'INCOMPLETE'`, `isDivergent = false` y
`evidenceSufficient = false`. Deben observarse por separado, sin mezclarlos
con una divergencia contable:

```sql
FROM EnergySharkLedgerReconciliation SELECT count(*)
WHERE status = 'INCOMPLETE' FACET failureReason, fullScan
```

Un historial que no cabe en un tick avanza en chunks de hasta 25 páginas. Los
asientos confirmados se deduplican por `entryId` y el cursor siguiente queda
en `wallet_statement_sync_state`; no se crea snapshot ni reconciliación hasta
alcanzar el final y volver a comprobar la cabeza contra dos páginas conocidas.
El checkpoint sobrevive reinicios y un 429/502 reintenta el mismo chunk. Como
el cursor es opaco y no es una fuente de evidencia, un 400/404/422 lo descarta
y reinicia desde la cabeza conservando los asientos ya confirmados. La fila se
elimina atómicamente al guardar la conciliación completa.

Prueba segura: ejecutar la conciliación con Wallet fake y una diferencia local
en PostgreSQL temporal; luego ejecutar un caso `MATCH` para comprobar el cierre.

## 4. Sagas atascadas o fallidas

Estado local, separado por rol:

```sql
FROM EnergySharkSagaHealth SELECT latest(overdueExecutionsAfter60s)
FACET role
```

Umbral: valor mayor que cero durante 2 minutos. La tolerancia de 60 segundos ya
se aplica al medir. Objetivo de detección: hasta 2 minutos desde esa tolerancia.

Para fallos AWS crear otra condición dentro de la misma política usando la
métrica real `ExecutionsFailed`/`ExecutionsTimedOut` descubierta en Metric
Explorer, filtrada a las máquinas Seller y Buyer. Umbral: suma mayor que cero
en 1 minuto. Un fallo AWS no demuestra por sí solo pérdida económica.

Prueba segura: saga local vencida en PostgreSQL aislado y ejecución fallida de
una máquina de prueba; no fallar deliberadamente una saga económica productiva.

## 5. Antigüedad del Outbox

```sql
FROM EnergySharkOutboxHealth SELECT latest(oldestAgeSeconds)
FACET deliveryKind
```

```sql
FROM EnergySharkOutboxHealth SELECT latest(pendingCount)
FACET deliveryKind
```

Medición previa para justificar warning:

```sql
SELECT delivery_kind,
 percentile_cont(0.95) WITHIN GROUP
   (ORDER BY extract(epoch FROM completed_at-created_at)) AS p95_seconds,
 percentile_cont(0.99) WITHIN GROUP
   (ORDER BY extract(epoch FROM completed_at-created_at)) AS p99_seconds
FROM outbound_messages WHERE completed_at IS NOT NULL GROUP BY delivery_kind;
```

Usar como warning `max(30 s, 2 × p99 observado)` una vez medido. Condición
crítica: `oldestAgeSeconds > 60` durante 1 minuto, alineada con la recuperación
AD8. Objetivo de detección: 1 minuto. Evaluar `BROKER` y `STEP_FUNCTIONS` por
separado. Cero explícito permite cerrar el incidente.

Prueba segura: sembrar una fila despachable antigua en PostgreSQL temporal,
observar la apertura, completar el claim y comprobar recuperación a cero.

## Workflow, canal y evidencia

Crear una política `EnergyShark E3 - RNF01`, asociar las condiciones anteriores
y un workflow que envíe correo al equipo. Usar etiquetas de ciudad, ambiente y
severidad para evitar mezclar pruebas con producción. Usar primero la función
de prueba del destino y después una prueba controlada de cada condición.

Por alerta conservar: consulta y umbral, captura de la condición, timestamp del
evento, apertura del incidente, recepción del correo, tiempo de detección,
recuperación, cierre y enlace al runbook. No guardar API keys, task tokens,
payloads Wallet ni DSN en la evidencia.
