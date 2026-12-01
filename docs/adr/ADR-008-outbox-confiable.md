# ADR-008: Outbox transaccional y relay confiable

## Contexto y escenario de calidad

Un cambio de negocio en PostgreSQL y una publicación RabbitMQ o un inicio de Step Functions son operaciones sobre sistemas distintos. No existe una transacción única que confirme ambas. E2 persiste mensajes salientes y el connector los publica, pero E3 exige que la intención completa de los mensajes críticos y del inicio de una saga quede en la misma transacción que el cambio que la origina, y que un relay independiente pueda recuperarla.

- **Fuente:** caída del backend o desconexión del broker.
- **Estímulo:** el fallo ocurre entre el `commit` local y la publicación, en un mercado abierto o durante el cierre del ciclo.
- **Ambiente:** una o más réplicas del relay activas.
- **Artefacto:** fila outbox y relay de publicación/inicio de saga.
- **Respuesta esperada:** se transmite exactamente el mensaje almacenado, con el mismo `idpk` y `msgId`; no se pierde ni se inventa una intención y los reintentos son deduplicables por el destinatario.
- **Medida:** cero cambios de estado sin su fila outbox; tras recuperar el servicio, la edad de la fila pendiente más antigua vuelve a cero en un máximo de 60 segundos. Si la recuperación ocurre antes de `validUntil`, el `negotiation-report` debe alcanzar su ventana.

## Alternativas evaluadas

1. **Publicar directamente después del commit.**
   - Es simple y tiene baja latencia en condiciones normales.
   - Una caída entre ambos pasos pierde la publicación, aun cuando el cambio local quedó confirmado.

2. **Outbox transaccional con relay por polling.**
   - Persiste el estado y la intención juntos, permite recuperación tras reinicio y coordina varios relays con bloqueos de filas.
   - Añade consultas periódicas y entrega al menos una vez, por lo que los destinatarios deben deduplicar.

3. **Outbox con `LISTEN/NOTIFY` más polling de respaldo.**
   - Puede reducir la latencia cuando hay actividad.
   - La notificación no es una cola durable y suma conexiones y modos de reconexión sin reemplazar el polling requerido.

4. **Captura de cambios (CDC) sobre PostgreSQL.**
   - Escala como flujo de eventos y reduce consultas de sondeo.
   - Incorpora infraestructura, offsets, retención de WAL y recuperación adicional. No evita por sí misma duplicados y excede el volumen esperado del nodo.

## Decisión

Se implementará una **outbox transaccional en PostgreSQL con relay independiente por polling controlado**. Toda transición de negocio incluida en el alcance escribirá, en la misma transacción, la fila de estado y una fila outbox con el envelope o la solicitud de `StartExecution` completa. Esa fila conservará destino, tipo, `idpk`, `msgId`, correlaciones (`cycleId`, `swapId` cuando existan), payload, `validUntil`, intentos, lease y resultado de publicación.

El relay reclamará lotes con `SELECT FOR UPDATE SKIP LOCKED`, mantendrá un lease recuperable y ejecutará el envío fuera de la transacción que reclama la fila. Sólo marcará una fila como completada después de un publisher confirm de RabbitMQ o de una respuesta válida de `StartExecution`. Si falla entre la aceptación remota y la actualización local, reintentará el mismo registro con las mismas identidades: la garantía es **al menos una vez**, no exactamente una publicación física.

## Mensajes incluidos y excluidos

| Incluidos en el outbox | Motivo |
| --- | --- |
| `negotiation-report` | Su ausencia al cierre tiene costo económico y debe corresponder al estado confirmado del ciclo. |
| `offer`, `offer-updated`, `offer-withdrawn` | La oferta visible debe reflejar la reserva, liberación o modificación persistida. |
| `bid`, `bid-accepted`, `bid-rejected` originados por una decisión local | Son decisiones comerciales que deben sobrevivir a una caída posterior al cambio local. |
| Inicio de saga de comprador o vendedor | La reserva/bid y el intento de `StartExecution` deben recuperarse juntos. |

| Excluidos inicialmente | Justificación |
| --- | --- |
| ACK/NACK de protocolo y confirmación de entrega AMQP | Son respuestas de transporte generadas por el connector, no una transición económica local. Se mantienen sus reglas actuales de reentrega y auditoría. |
| Logs, métricas y heartbeats | No representan un compromiso comercial y no deben bloquear el relay. |
| Publicaciones hechas desde una tarea Lambda ya persistida en una ejecución Standard | Step Functions aporta ejecución durable y reintento de la tarea. La tarea igualmente debe conservar sus identificadores; cualquier excepción deberá documentarse. |

Esta separación no autoriza a publicar directamente una decisión económica nueva desde un componente distinto al relay. Si aparece otro mensaje que refleja un cambio de negocio, se agregará al alcance del outbox antes de usarse en producción.

## Operación y garantías

El relay tendrá métricas de filas pendientes, edad de la más antigua, publicaciones exitosas/fallidas, reintentos y leases vencidos. El feed administrativo podrá usar la outbox como registro ordenado de lo que el nodo decidió emitir. Un runbook deberá indicar cómo verificar una fila por `idpk`, `msgId`, `cycleId` o `swapId`, cuándo esperar la recuperación automática y cuándo escalar.

El diseño conserva los identificadores originales. Una reentrega podrá volver a alcanzar RabbitMQ o Step Functions, pero los consumidores y el nombre de ejecución deduplicarán la operación. No se prometen orden global entre mensajes independientes; para mensajes de una misma entidad el relay deberá respetar una secuencia persistida o bloquear el despacho concurrente de esa clave.

### Alcance y confirmaciones del relay

- **RabbitMQ.** El alcance de negocio incluye `negotiation-report`, `offer`, `offer-updated`, `offer-withdrawn`, `bid`, `bid-accepted` y `bid-rejected` originados localmente. El relay trabaja sobre `outbound_messages` y conserva el envelope persistido. Reclama con `SKIP LOCKED`, registra el lease y publica fuera de esa transacción con `publisher_confirms=True` y `mandatory=True`. Solo un `Basic.Ack` permite enviar el resultado `PUBLISHED`, y PostgreSQL solo acepta el resultado de un claim vigente. El confirm acredita aceptación por el broker. La aceptación de un `negotiation-report` por la Central se verifica por el protocolo. [Relay RabbitMQ](../../connector/outbox_relay.py) · [Claims y confirmación](../../master/app/services/outbox_claims.py).
- **Ventana del reporte.** La fila conserva su `expires_at`, derivado de `validUntil`. El relay exige una ventana abierta y acota el envío por la vigencia de la fila y del lease. Una recuperación posterior al vencimiento no autoriza publicar el reporte vencido. Las revisiones de una oferta o de un reporte se reclaman en orden para el ciclo. [Implementación y cutover E3-050](../design/E3-025-026-outbox-implementacion.md#reportes-de-cierre-e3-050).
- **Step Functions.** `SAGA_START` usa como nombre el `idpk` iniciador y reutiliza el ARN de máquina y el input JSON persistidos. El relay registra `STARTED` tras confirmar `StartExecution` o recuperar `ExecutionAlreadyExists` con la misma identidad e input. Si vence el plazo, consulta el ARN determinista para reconciliar la intención. `STARTED` confirma el despacho del inicio y el ADR-007 documenta la verificación del resultado de la saga. [Corte de reintentos](../E3-saga-start-iam-y-corte-reintentos.md) · [ADR-007](ADR-007-sagas-orquestadas.md).

### Duplicaciones y límites de la garantía

Si el broker acepta la publicación y el resultado local se pierde, el siguiente claim puede entregar otra copia con el mismo `msgId`, `idpk` y envelope. El lease permite retomar el trabajo y el token impide que un relay anterior confirme después de perder el claim. Los receptores deduplican por la identidad de la operación. `attempt_count` cuenta reclamaciones y un valor mayor que uno por sí solo no indica cuántas copias recibió el destinatario. Las pruebas de Connector simulan un confirm perdido y comprueban que el envío reintenta con el mismo payload. E3-036 comprueba que PostgreSQL reclama la misma fila tras vencer el lease y rechaza la confirmación anterior. [Pruebas de Connector](../../connector/tests/test_e3029_e3030_relays.py) · [Pruebas de fallos E3-036](../../master/tests/test_e3036_outbox_faults.py).

## Evidencia de recuperación · E3-085

La medición empieza al restaurar el relay o el broker y termina cuando el backlog y la edad pendiente vuelven a cero. Para cada destino, la métrica cuenta filas con `dispatch_required=true` en `PENDING`, `CLAIMED` o `FAILED`, y calcula la edad desde el `created_at` más antiguo. Cuando ya no quedan filas pendientes, ambas métricas valen cero. [Instrumentación](../../master/app/services/operational_observability.py) · [Runbook de antigüedad](../observability/E3-runbooks-alertas.md#antigüedad-del-outbox).

### Recuperación en el entorno aislado

E3-079 registró cuatro corridas aisladas con PostgreSQL y RabbitMQ. En cada escenario había una intención pendiente y se observó una entrega por intención, con los identificadores conservados y backlog final en cero. Los máximos fueron 3,3 s al arrancar el relay tras el commit, 17,4 s desde la orden de levantar RabbitMQ (incluye su arranque) y 4,1 s en el escenario de lease vencido. El alcance de esa prueba es el relay RabbitMQ con mensajes `offer`. [Evidencia y reproducción E3-079](../qa/E3-079-caida-post-commit-relay.md).

La repetición local del 1 de diciembre de 2026 confirmó una sola entrega por intención y `pendingCount=0` y `oldestAgeSeconds=0` al final de los tres escenarios. Registró **11,6 s** desde la orden de arrancar el relay después del commit, **73,7 s** desde la orden de levantar RabbitMQ hasta la publicación y **0,6 s** en el escenario de lease vencido desde el inicio del sondeo posterior al arranque del segundo relay. El intervalo que incluye el arranque del broker superó los 60 s.

La corrida adicional midió desde `started TCP listener` en el puerto AMQP 5672 hasta `published_at` en PostgreSQL. RabbitMQ restableció el listener a las **19:50:33,739** y la fila pasó a `PUBLISHED` a las **19:50:41,305** (hora de Santiago), con un intervalo de **7,57 s desde la restauración**. Se verificó el envelope original completo en RabbitMQ, una entrega y ambas métricas en cero. Desde la orden de arranque fueron **62,40 s**. Las repeticiones usaron el entorno de E3-079 con un ajuste temporal de arranque de la imagen RabbitMQ y consultaron su API de administración desde la red de Compose.

### Telemetría de producción

El 1 de diciembre de 2026, entre las 15:31 y las 19:40 de Santiago, el scheduler productivo emitió 239 muestras por destino. Hubo **3 muestras `BROKER` con pendientes** (una fila en cada una, antigüedad máxima de 7,48 s) y **41 muestras `STEP_FUNCTIONS` con pendientes**. Ambos destinos terminaron la ventana con `pendingCount=0` y `oldestAgeSeconds=0`. En la misma ventana revisada, 15 filas `negotiation-report` quedaron `PUBLISHED` antes de su `expires_at`, entre 0,30 y 8,78 s desde la creación de cada fila. La edad de una fila y su tiempo de publicación son mediciones distintas del tiempo transcurrido desde restaurar el servicio.

**Resultado de E3-082.** Una desconexión posterior del relay dejó una oferta pendiente en RabbitMQ. La confirmación de esa única fila a los **9,56 s** del aviso de desconexión da una cota para la recuperación productiva observada. En el ensayo aislado, el relay recuperó un reporte vigente antes de `validUntil`, venció un segundo reporte sin publicarlo y dejó backlog y antigüedad en cero. La latencia de recuperación productiva de `SAGA_START` sigue sin medirse. [Medición E3-082](../qa/E3-080-082-mediciones.md#e3-082--backlog-y-reportes-de-cierre).

## Consecuencias y tradeoffs

Se intercambia inmediatez por recuperación verificable. Habrá una latencia acotada por el intervalo de polling y trabajo adicional sobre PostgreSQL, pero no se pierde una decisión por una caída entre sistemas. La alternativa de notificación puede reevaluarse con métricas reales si el polling resulta insuficiente; CDC no forma parte de esta entrega.

La validación de E3 debe cortar backend y broker después de un commit, demostrar que el relay recupera las filas sin cambiar sus identificadores y comprobar que el atraso vuelve a cero dentro de 60 segundos.

## Referencias

- [AWS Prescriptive Guidance: Transactional outbox pattern](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html).
- [PostgreSQL: locking clause (`SELECT ... FOR UPDATE SKIP LOCKED`)](https://www.postgresql.org/docs/16/sql-select.html).
