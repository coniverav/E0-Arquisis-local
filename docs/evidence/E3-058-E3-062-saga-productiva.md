# Evidencia de saga Seller productiva

## Resumen

Se verificó en producción una ejecución completa de la saga Seller asociada al
ciclo `251761` y a la contraparte `TAL`. Tanto la saga local como el swap
terminaron en estado `SETTLED`. La ejecución de Step Functions finalizó en
`SUCCEEDED` después de 42,7 segundos, recuperándose mediante reconciliación
tras un timeout.

## Correlación de la operación

| Evidencia | Resultado |
|---|---|
| Saga local | Seller `#50`, `SETTLED` |
| Ciclo | `251761` |
| Contraparte | `TAL` |
| `idpk` | `cf334246-15dd-4b94-b5fc-69618d1840bd` |
| `swapId` | `f17e9f28-1c83-4a74-abce-9cc9d9eee265` |
| RabbitMQ | Mensaje `#138371`, `PROCESSED` |
| Outbox | Registro `#25990`, `STARTED`, un intento |
| Step Functions | `SUCCEEDED` en 42,7 segundos |
| Wallet | `GET` del swap: HTTP 200, `status=settled` |
| Swap local | `SETTLED` |
| Ledger | Entrada `#11164`, `SWAP_SETTLED` |

El `idpk` permite seguir la intención desde el mensaje procesado y el Outbox
hasta la ejecución de la saga. El `swapId` correlaciona el resultado de Wallet,
el swap local y el efecto económico confirmado en el ledger.

## Efecto económico observado

La entrada `SWAP_SETTLED` del ledger registró los efectos confirmados de la
venta:

- Presupuesto: **+65,56 CR**.
- Energía: **−6.556 kWh**.

Estos valores corresponden a una operación liquidada, respaldada por la
respuesta HTTP 200 de Wallet con el mismo swap en estado `settled`.

## Cumplimiento

- **E3-058:** existe evidencia de una saga Seller ejecutada en producción,
  terminada exitosamente y recuperada mediante reconciliación tras timeout.
- **E3-062:** la traza conserva correlación entre RabbitMQ, Outbox, saga,
  Wallet, swap local y ledger, con estados terminales consistentes.
- **G03:** la operación productiva demuestra continuidad entre la orquestación
  de Step Functions y la persistencia económica local, sin duplicación
  observada en la evidencia entregada.

Esta evidencia acredita exclusivamente el caso descrito y no generaliza el
resultado a otras ejecuciones o escenarios de falla.
