# ADR-007: Sagas orquestadas para swaps

## Contexto y escenario de calidad

El protocolo v3, los mensajes del mercado y la Wallet se mantienen en la E3. Lo que cambia es la coordinación interna de un swap: en E2 quedó repartida entre el consumidor, servicios del backend y el scheduler. Ese diseño conservaba reservas e identificadores, pero una operación podía quedar esperando eventos externos o reintentos en varios componentes sin un historial único de su avance.

El escenario que orienta esta decisión tiene seis partes:

- **Fuente:** una contraparte y la Wallet.
- **Estímulo:** un `swap-proposed` llega tarde, la contraparte no acepta o no llega el evento de liquidación.
- **Ambiente:** mercado abierto, con la latencia normal de Wallet y dos réplicas de backend.
- **Artefacto:** coordinación de swaps de comprador y vendedor, más el consumidor que recibe eventos.
- **Respuesta esperada:** cada swap termina como liquidado, rechazado o compensado; no deja una reserva local retenida y una reentrega no inicia otra operación.
- **Medida:** no quedan ejecuciones abiertas 60 segundos después de `closesAt`, ni reservas locales retenidas al cierre. Además, se medirán por ciclo el tiempo desde el inicio hasta el estado terminal y el número de compensaciones por timeout.

## Alternativas evaluadas

1. **Mantener la coreografía de E2.** Los consumidores, el scheduler y los servicios actuales continúan intercambiando estados y ejecutando los reintentos.
   - Conserva la infraestructura actual y evita incorporar un servicio nuevo.
   - Sin embargo, deja la coordinación temporal repartida y no entrega un historial único de una operación ni una espera durable de eventos externos.

2. **Una sola máquina de estados para ambos roles.** Una ejecución recibe el rol y bifurca entre vendedor y comprador.
   - Centraliza pasos comunes y reduce el número inicial de definiciones.
   - Mezcla dos flujos cuyas reservas, credenciales, compensaciones y condiciones de término son diferentes. El historial incluiría ramas irrelevantes y cambios de un rol podrían afectar al otro.

3. **Dos máquinas AWS Step Functions Standard, una por rol.** Cada máquina usa tareas Lambda, espera callbacks con task token y aplica reintentos y compensaciones propios.
   - Separa responsabilidades, facilita el diagnóstico y permite terminar o compensar cada rol de manera explícita.
   - Obliga a mantener dos definiciones y a persistir la correlación entre operación local, ejecución y task token.

4. **Dos máquinas por rol, trasladando también el ledger a Lambda.** Las funciones ejecutarían las escrituras económicas y los consumidores quedarían sólo como transporte.
   - Haría visibles más pasos dentro de las máquinas de estado.
   - Duplicaría o reemplazaría garantías de PostgreSQL ya implementadas, aumentaría las condiciones de carrera entre Lambda y el consumidor y exigiría nuevas decisiones de conectividad y permisos a la base.

## Decisión

Se adoptarán **dos máquinas de estados AWS Step Functions Standard**, una para swaps donde KLD vende y otra para swaps donde compra. Standard es necesario para conservar historial visible y esperar callbacks con task token; el nombre de ejecución será el `idpk` que inicia la operación: el del `bid` para el vendedor y el de `bid-accepted` para el comprador.

Antes de llamar a Wallet, la saga deberá guardar durablemente el identificador de la operación, el ARN de ejecución y, cuando entre a una espera, el task token y su clave de correlación. Una reentrega con el mismo `idpk` consultará ese registro y reutilizará la misma ejecución; no generará otra reserva, otra llave de idempotencia ni otro swap. `StartExecution` de Standard es idempotente mientras la ejecución está activa cuando recibe el mismo nombre e input; una ejecución ya cerrada requiere tratar `ExecutionAlreadyExists` como parte del estado local, no como una orden de iniciar otra operación.

La saga de vendedor cubrirá: reservar localmente, proponer el swap con la llave persistida, esperar `swap-proposed` o `swap-rejected`, publicar `bid-accepted`, esperar el término, reconciliar por `swapId` si falta un evento, cancelar cuando corresponda y compensar liberando la reserva y actualizando la oferta. La de comprador verificará `swapToken`, plazo y activos, aceptará con su llave persistida, esperará el hecho terminal y reconciliará ante una espera vencida. HTTP `202` sólo confirma recepción de la solicitud: no confirma liquidación.

## Fronteras de responsabilidad

La orquestación temporal, los reintentos HTTP, las esperas, los timeouts y las compensaciones viven en Step Functions y Lambda. El consumidor de EC2 mantiene la suscripción a RabbitMQ, validación de identidad, deduplicación de mensajes y aplicación idempotente de los eventos de Wallet. El ledger y sus efectos económicos permanecen en PostgreSQL y son actualizados por el camino actual del consumidor; la estrategia comercial de AD6 sigue decidiendo qué comprar o vender fuera de la saga.

El consumidor reanudará una ejecución mediante `SendTaskSuccess` o `SendTaskFailure` sólo después de persistir el hecho económico y localizar el token correspondiente. Los eventos que no tengan la clave ideal se correlacionarán por `swapId`, sin adivinar una relación. Un token vencido o una ejecución ya terminal se registrará como tal y no reabrirá una operación.

## Objetivos y costo a validar

Los siguientes son objetivos de aceptación para medir durante E3, no resultados ya obtenidos:

| Objetivo | Meta inicial | Evidencia esperada |
| --- | --- | --- |
| Ejecuciones abiertas después de `closesAt + 60 s` | 0 por ciclo | Historial de Step Functions y consulta de sagas locales |
| Reservas `HOLD` asociadas a saga terminal o vencida | 0 por ciclo | Consulta de reservas y resultado de compensación |
| Inicio duplicado por reentrega del mismo `idpk` | 0 ejecuciones adicionales | Registro local + ARN/nombre de ejecución |

El costo se estimará y alertará usando transiciones reales. Como referencia, la tarifa publicada para un workflow Standard en US East (N. Virginia) es USD 0,000025 por transición, después de 4.000 transiciones mensuales gratuitas. Una proyección de **4.320 swaps/mes** (dos por cada uno de 72 ciclos diarios), con **10 transiciones** en la ruta normal, da 43.200 transiciones/mes; descontado el nivel gratuito, serían aproximadamente USD 0,98/mes para Step Functions con esa tarifa de referencia. No incluye reintentos, Lambda, logs, transferencia ni el precio específico de la región desplegada. Antes de producción se reemplazará la proyección por transiciones y duración reales de CloudWatch/Pricing Calculator y se configurará una alerta de presupuesto para Step Functions y Lambda.

## Resultados productivos de AD7 · E3-084

E3-080 y E3-081 revisaron 2.773 ciclos cerrados el 30 de noviembre de 2026. Las 47 sagas medidas eran Seller en `PENDING_START` fuera de plazo. Había 53 reservas `HOLD` retenidas, 47 ligadas a esas sagas y 6 sin saga local asociada. PostgreSQL registró cero `idpk` repetidos. El informe de esa corrida registró las 47 ejecuciones como `FAILED` en AWS con `Seller.ReconciliationRequired`, después del incidente de permisos de `StartExecution`. Un `FAILED` en AWS deja pendiente la reconciliación económica cuando la saga local sigue abierta y retiene su reserva. [Medición E3-080/E3-081](https://github.com/coniverav/E0-Arquisis-local/blob/011bb03634a192408f51a10fbdea0e4bcddbaee1/docs/E3-078-080-081-mediciones-ad7.md) · [Incidente y reconciliación de inicios vencidos](../E3-saga-start-iam-y-corte-reintentos.md).

La consulta de seguimiento del 1 de diciembre de 2026 a las 19:40 de Santiago revisó 2.833 ciclos cerrados y 89 sagas Seller. Usó `cycles.closed_at` para seleccionar los ciclos y `cycles.market_closes_at` como `closesAt` del protocolo. Todas las sagas de la muestra tenían esa marca de cierre.

| Objetivo | Meta | Resultado del 1 de diciembre |
| --- | ---: | --- |
| Sagas locales abiertas después de `closesAt + 60 s` | 0 | **47** `PENDING_START`. Otras **39** quedaron terminales después del plazo. |
| Reservas `HOLD` sin liberar en ciclos cerrados | 0 | **53**, incluidas 6 sin saga local. |
| Inicios duplicados por `idpk` | 0 | **0** filas locales duplicadas. La comprobación se limita a la unicidad de las filas en PostgreSQL. |

| Estado local | Casos | Desde `created_at` hasta `terminal_at` | Resultado de la reserva |
| --- | ---: | --- | --- |
| `SETTLED` | 3 | 31,76–45,02 s. Los tres terminaron dentro del plazo del ciclo. | 3 `COMMITTED` |
| `TIMED_OUT` | 39 | 178,19–663,03 s. Los 39 terminaron después del plazo del ciclo. | 39 `RELEASED` |
| `PENDING_START` | 47 | Sin `terminal_at`. | 47 `HOLD` |

La medición E3-080/E3-081 posterior verificó que las 47 ejecuciones fallidas en AWS comenzaron después de `closesAt + 60 s`. Los 39 `TIMED_OUT` locales corresponden a intenciones vencidas cuya ejecución AWS no se encontró en dos consultas. Al reconstruir el instante del cierre del mercado hubo **93 reservas `HOLD`**. De ellas, 40 se liberaron tarde y 53 seguían retenidas al consultar. [Resultados por ciclo E3-080/E3-081](../qa/E3-080-082-mediciones.md#e3-080--sagas-frente-a-closesat--60-s).

La consulta `DescribeExecution` se cruzó con los ARN registrados en `outbound_messages` para las 50 intenciones `STARTED` de la muestra. Las 3 sagas locales `SETTLED` coinciden con `SUCCEEDED` en AWS y las 47 `PENDING_START` siguen asociadas a `FAILED` con `Seller.ReconciliationRequired`. El cruce confirma que esas 47 quedaron terminales en AWS y seguían abiertas en el registro local.

La operación Seller del ciclo `251761` enlaza el mensaje RabbitMQ, el inicio `STARTED` en outbox, el swap `SETTLED` en Wallet y el asiento `SWAP_SETTLED` del ledger. `DescribeExecution` confirmó **42,706 s** entre el inicio y el fin en AWS. La traza registra reconciliación tras un timeout. Ese tiempo se mide desde el inicio en AWS, mientras que la tabla mide desde la creación de la fila local. La muestra de seguimiento solo contiene Seller. [Traza productiva E3-058/E3-062](../evidence/E3-058-E3-062-saga-productiva.md).

## Tarifa Standard y límites

El catálogo de AWS para Ohio (`us-east-2`, versión `20261125150130`) publica **USD 0,000025 por transición Standard** y **4.000 transiciones gratuitas al mes** compartidas entre máquinas. Las rutas normales de liquidación por callback de Seller y Buyer tienen **9 estados facturables por ejecución** en las definiciones ASL. Con el volumen del supuesto original de 4.320 ejecuciones mensuales, la proyección es de 38.880 transiciones, **USD 0,97 sin franquicia** o **USD 0,87 con la franquicia completa**. Los reintentos y pasos adicionales de conciliación o compensación pueden incrementar el total. Lambda, logs y transferencia se cobran por separado. El rol consultado permitió `DescribeExecution` y devolvió `AccessDenied` para el historial, CloudWatch y Cost Explorer, por lo que quedan sin verificar las transiciones facturadas, el costo real y la configuración del presupuesto. [Catálogo regional de AWS](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonStates/current/us-east-2/index.json) · [Precios de Step Functions](https://aws.amazon.com/step-functions/pricing/) · [Definiciones ASL](../../infra/cdk/energyshark_infra/asl/).

- **Plazos del sistema.** CDK fija 1.800 s por máquina en la configuración `prod`. Las dos esperas de callback de Seller y la espera de aceptación de Buyer se configuran en 30 s. El corte de `StartExecution` usa el plazo aplicable más estricto, incluido `closesAt + 60 s`, y las intenciones vencidas pasan a reconciliación. Los timeouts de tareas y de máquina siguen siendo independientes de la meta de cierre de AD7. [Configuración CDK](../../infra/cdk/cdk.json) · [Reglas de corte y conciliación](../E3-saga-start-iam-y-corte-reintentos.md).
- **Cuotas Standard.** AWS documenta 256 KiB de entrada o salida por tarea, estado o ejecución, hasta 25.000 eventos por historial y retención predeterminada de 90 días tras el cierre. `StartExecution` conserva la semántica de identidad por nombre e input descrita en la decisión, con restricción de reutilización del nombre durante 90 días. [Cuotas de Step Functions](https://docs.aws.amazon.com/step-functions/latest/dg/service-quotas.html) · [API StartExecution](https://docs.aws.amazon.com/step-functions/latest/apireference/API_StartExecution.html).

## Consecuencias y tradeoffs

La decisión privilegia recuperación, trazabilidad y compensación explícita sobre una solución más simple. Introduce recursos, permisos, costos por transición y una tabla de correlación adicional. Las Lambdas pueden ejecutarse más de una vez, por lo que cada tarea debe conservar la misma identidad económica e `Idempotency-Key`. También requiere límites explícitos en cada espera: los callbacks con task token no tienen un timeout útil por defecto para este caso.

Mantener dos registros de estado exige reconciliarlos. El historial de AWS permite diagnosticar una espera o un fallo, mientras PostgreSQL determina si la reserva se consumió o se liberó. Ante un resultado incierto de Wallet, conservar el `HOLD` protege de una liberación prematura y puede prolongar la retención de energía después del cierre. En la muestra se liberaron 39 reservas tras cierres tardíos y quedaron 47 `HOLD` con ejecuciones ya fallidas en AWS.

No se modifica la autoridad de la Wallet ni el ledger local. El resultado económico seguirá viniendo de los eventos y la conciliación; Step Functions coordina el proceso, no transforma un `202` en una liquidación.

## Referencias

- [AWS Step Functions: StartExecution](https://docs.aws.amazon.com/step-functions/latest/apireference/API_StartExecution.html).
- [AWS Step Functions: callback con task token](https://docs.aws.amazon.com/step-functions/latest/dg/connect-to-resource.html).
- [AWS Step Functions Pricing](https://aws.amazon.com/step-functions/pricing/).
