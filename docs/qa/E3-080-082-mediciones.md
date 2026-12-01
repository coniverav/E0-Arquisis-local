# E3-080–082 · Medición de AD7 y AD8

## E3-080 · Sagas frente a closesAt + 60 s

La lectura productiva del **1 de diciembre de 2026 a las 20:09 de Santiago** cubrió **2.241 ciclos** cuyo `market_closes_at + 60 s` había transcurrido. El denominador comprende los ciclos con `closesAt` del protocolo conocido y plazo transcurrido. Las 89 sagas medidas tenían esa marca y corresponden al rol Seller en 42 ciclos. [Consulta de solo lectura](../../tools/e3_080_081_ad7.sql) · [Traza productiva E3-058](../evidence/E3-058-E3-062-saga-productiva.md) · [Señales E3-066](../observability/E3-runbooks-alertas.md#sagas-atascadas-o-fallidas).

| Resultado local | Sagas | Comprobación y causa |
| --- | ---: | --- |
| `PENDING_START` después del plazo | **47** | En AWS, las 47 ejecuciones asociadas por ARN empezaron después del plazo y acabaron `FAILED` con `Seller.ReconciliationRequired`. PostgreSQL seguía sin cierre local pese a que el outbox registraba `STARTED`. |
| `TIMED_OUT` después del plazo | **39** | El outbox registró `SAGA_START_EXPIRED_NOT_STARTED`. Son intenciones vencidas cerradas tras dos observaciones de ausencia en AWS. El cierre local tardó entre 178,19 y 663,03 s desde la creación de la saga. El mayor atraso sobre el límite fue 46,85 s. |
| `SETTLED` en plazo | **3** | `DescribeExecution` confirmó `SUCCEEDED` en las tres y un fin anterior al límite. El cierre local tardó entre 31,76 y 45,02 s desde la creación de la saga. |

**AD7 incumple el objetivo de cierre.** Las dos primeras filas son grupos disjuntos. La consulta registra estado, causa observada, duración y atraso por `cycleId`. El cruce de AWS usó `startDate` y `stopDate` de `DescribeExecution` en `us-east-2` para los 50 ARN persistidos. La muestra productiva contiene solo Seller. [Reconciliación de inicios vencidos](../E3-saga-start-iam-y-corte-reintentos.md) · [ADR-007](../adr/ADR-007-sagas-orquestadas.md).

## E3-081 · Reservas y objetivos del ADR-007

| Objetivo | Meta | Valor productivo |
| --- | ---: | --- |
| Sagas abiertas después de `closesAt + 60 s` | 0 | **47** abiertas en PostgreSQL. Otras **39** llegaron a un estado terminal después del plazo. |
| Reservas locales en `HOLD` al cierre de mercado | 0 | **93 de 2.041**. De ellas, 40 se liberaron después del cierre y 53 seguían retenidas al consultar. |
| Inicios locales repetidos por `idpk` | 0 | **0**. Las 89 filas tenían 89 `idpk` distintos. |

Una reserva cuenta al cierre si ya existía en `market_closes_at` y seguía en `HOLD` o su término fue posterior. La consulta usa `released_at` para las liberadas y `swap_records.settled_at` para las comprometidas. Todas las reservas de esos dos estados creadas a tiempo tenían fecha de término. Entre las 53 reservas aún retenidas, 47 tenían la saga `PENDING_START` y seis carecían de saga local. La unicidad mide filas locales. [Consulta de reservas](../../tools/e3_080_081_ad7.sql).

<details>
<summary>Resultados y causa por cycleId</summary>

En la columna de inicio tardío, AWS terminó en `FAILED` con `Seller.ReconciliationRequired` y PostgreSQL permaneció en `PENDING_START`. En la columna de inicio vencido, AWS no encontró la ejecución en dos consultas y el cierre local fue `TIMED_OUT` después del plazo. Los casos de reserva sin saga asociada aparecen con sus cantidades en la última columna.

| cycleId | Inicio tardío y fallo AWS | Inicio vencido sin ejecución | Liquidadas en plazo | HOLD al cierre | HOLD en consulta | HOLD sin saga |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| cycle-249423 | 0 | 0 | 0 | 2 | 2 | 2 |
| cycle-249468 | 0 | 0 | 0 | 2 | 2 | 2 |
| cycle-251539 | 0 | 0 | 0 | 1 | 1 | 1 |
| cycle-251611 | 0 | 0 | 0 | 1 | 1 | 1 |
| cycle-251624 | 0 | 0 | 0 | 1 | 0 | 0 |
| cycle-251689 | 5 | 0 | 0 | 5 | 5 | 0 |
| cycle-251697 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251699 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251711 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251712 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251713 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251717 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251719 | 5 | 0 | 0 | 5 | 5 | 0 |
| cycle-251721 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251723 | 8 | 0 | 0 | 8 | 8 | 0 |
| cycle-251727 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251728 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251729 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251734 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251736 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251738 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251741 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251742 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251744 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251745 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251746 | 2 | 0 | 0 | 2 | 2 | 0 |
| cycle-251754 | 3 | 0 | 0 | 3 | 3 | 0 |
| cycle-251755 | 1 | 0 | 0 | 1 | 1 | 0 |
| cycle-251759 | 0 | 0 | 2 | 0 | 0 | 0 |
| cycle-251761 | 0 | 0 | 1 | 0 | 0 | 0 |
| cycle-251773 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251775 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251776 | 0 | 2 | 0 | 2 | 0 | 0 |
| cycle-251777 | 0 | 2 | 0 | 2 | 0 | 0 |
| cycle-251779 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251780 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251783 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251786 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251788 | 0 | 10 | 0 | 10 | 0 | 0 |
| cycle-251790 | 0 | 2 | 0 | 2 | 0 | 0 |
| cycle-251791 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251810 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251812 | 0 | 4 | 0 | 4 | 0 | 0 |
| cycle-251815 | 0 | 1 | 0 | 1 | 0 | 0 |
| cycle-251816 | 0 | 2 | 0 | 2 | 0 | 0 |
| cycle-251819 | 0 | 6 | 0 | 6 | 0 | 0 |
| cycle-251820 | 0 | 2 | 0 | 2 | 0 | 0 |
| **Total** | 47 | 39 | 3 | 93 | 53 | 6 |

</details>

### Reproducir las consultas AD7

La consulta devuelve cobertura, estados y tiempos por ciclo, reservas al cierre y a la fecha de lectura, y el conteo de duplicados. Cada ejecución abre una transacción `REPEATABLE READ READ ONLY`. Con una conexión PostgreSQL de lectura ya configurada:

```bash
psql -X --csv -q -f tools/e3_080_081_ad7.sql
```

Para correlacionar AWS se toma `execution_arn` en la última intención `SAGA_START` y, si falta, el registrado en `saga_executions`. Se compara `startDate` y `stopDate` de `DescribeExecution` con `market_closes_at + 60 s`. Los casos sin ARN conservan solo la evidencia de PostgreSQL. La corrida histórica de E3-080/E3-081 del 30 de noviembre contó ciclos mediante el cierre del scheduler. En esta medición el conjunto se restringe a ciclos con `closesAt` conocido y plazo transcurrido. [Corrida histórica](https://github.com/coniverav/E0-Arquisis-local/blob/011bb03634a192408f51a10fbdea0e4bcddbaee1/docs/E3-078-080-081-mediciones-ad7.md).

## E3-082 · Backlog y reportes de cierre

El indicador de E3-067 cuenta filas con `dispatch_required=true` en `PENDING`, `CLAIMED` o `FAILED` por destino. La antigüedad se mide desde el menor `created_at`. Con cero filas, la antigüedad es cero. [Instrumentación](../../master/app/services/operational_observability.py) · [Runbook E3-067](../observability/E3-runbooks-alertas.md#antigüedad-del-outbox) · [Inyección de fallos E3-079](E3-079-caida-post-commit-relay.md).

### Recuperación observada en producción

El 1 de diciembre de 2026 el Connector registró dos desconexiones del relay. En la primera, a las 19:42:08 de Santiago, las muestras adyacentes tenían backlog cero. En la segunda hubo una oferta pendiente del ciclo `cycle-251825`.

| Hito de la segunda desconexión | Hora de Santiago | Evidencia |
| --- | --- | --- |
| Desconexión del relay | 19:46:06,746 | El Connector registró `Relay Broker desconectado (ReadTimeout)`. |
| Backlog positivo | 19:46:08,169 | El scheduler registró `BROKER pendingCount=1 oldestAgeSeconds=0.14`. |
| Fin de la única intención pendiente observada | 19:46:16,275 | La fila outbox `26504` quedó `PUBLISHED`, con `completed_at` y `dispatch_required=false`. |
| Resultado confirmado por la API interna | 19:46:16,305 | El Connector recibió HTTP 200 al guardar el resultado de esa fila tras el publisher confirm. |
| Siguiente muestra periódica | 19:47:12,928 | `BROKER pendingCount=0 oldestAgeSeconds=0.0`. |

**El backlog observado se despachó en un máximo de 9,56 s** desde el aviso de desconexión hasta la confirmación de la única fila pendiente. El aviso precede al restablecimiento y da una cota superior para el plazo medido desde la recuperación. El log no da el instante exacto de reconexión. La muestra periódica confirma el cero posterior, y la marca de la fila ofrece la resolución necesaria para acotar el tiempo. La lectura de las 20:07 de Santiago volvió a observar ambas métricas en cero para `BROKER` y `STEP_FUNCTIONS`.

En la ventana de telemetría de 15:31 a 20:02 de Santiago se verificaron **16 publicaciones de `negotiation-report` de 13 ciclos** con `published_at < expires_at`, entre 0,30 y 8,78 s desde la creación de cada intento. Los 16 tenían estado de reporte `PUBLISHED` y el registro local no contiene errores de Central para sus `msgId`. La confirmación acredita la entrega a RabbitMQ. La aceptación de negocio en la Central requiere evidencia de su lado. Durante la desconexión observada no había reportes pendientes. La latencia de recuperación de `SAGA_START` queda sin medir en esa ventana.

Para verificar el incidente, se buscan el aviso y el resultado HTTP de la fila `26504` en los logs `--timestamps` de `connector`, y las muestras `EnergySharkOutboxHealth` adyacentes en `cycle-scheduler`. La fila se verifica en una sesión PostgreSQL de lectura con esta consulta:

```sql
SELECT cycle_id, message_type, status, created_at, published_at, completed_at,
       dispatch_required, completed_at - timestamptz '2026-12-01 22:46:06.746238+00' AS time_from_warning
FROM outbound_messages
WHERE id = 26504;
```

### Recuperación controlada de reportes

El ensayo usa PostgreSQL, Master, RabbitMQ y el relay reales de E3-079 en Docker aislado. Genera dos `negotiation-report` mediante el mismo servicio que usa el scheduler y los confirma en PostgreSQL con el relay detenido. La cola local ligada al routing key `central` recibe la publicación. Un reporte conserva su ventana y el otro vence antes de restaurar el relay.

Las dos corridas del 1 de diciembre terminaron con **0 filas pendientes y 0 s de antigüedad**. Los tiempos desde la orden de restaurar el relay fueron **14,94 s** en la primera corrida y **10,23 s** con la imagen ya construida. En esa segunda corrida había dos filas pendientes y una antigüedad inicial de 21,46 s. En ambas corridas solo el reporte vigente llegó a RabbitMQ, una vez y con su envelope original. En la segunda quedó `PUBLISHED` a las 20:13:33,232 de Santiago, antes de su `validUntil` a las 20:17:58,821. El reporte vencido quedó `EXPIRED` con `published_at` nulo. El resultado valida el límite de 60 s y la ventana de publicación para este fallo controlado. [Código del ensayo](../../tools/e3_082_report_recovery.py).

```bash
python3 tools/e3_082_report_recovery.py
```

La corrida local usó `--compose-override` para un ajuste de arranque de la imagen de RabbitMQ cuando el contenedor reportó un problema de permisos. El script usa un proyecto Compose desechable, mide la antigüedad desde PostgreSQL y comprueba la entrega consumiendo la cola de captura local.
