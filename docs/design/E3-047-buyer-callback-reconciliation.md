# Callbacks durables de sagas tras hechos Wallet persistidos

El único escritor de efectos económicos sigue siendo `WalletService.process_swap_event` del Master E2. Ni Lambda ni el relay escriben el ledger, reservas o `remaining`.

1. `swap-settled`, `swap-rejected`, `swap-expired` y `swap-cancelled` ingresan por EC2/Connector, se deduplican y se aplican al `SwapRecord`/ledger mediante Master, con commit antes del callback.
2. `POST /internal/saga-callbacks/claims` selecciona el task token correlacionado por ejecución, rol, `idpk`, `swapId`, tipo de espera y estado Wallet **persistido**. El predicado sirve también si el evento llegó antes del registro del token. Usa `FOR UPDATE SKIP LOCKED` y lease recuperable.
   - Buyer sólo admite `BUYER` + `ACCEPTOR` + espera `TERMINAL`.
   - Seller admite `SELLER` + `PROPOSER`: `PROPOSAL` sólo después de observar `swap-proposed` con `swapId` y `expiresAt`; `TERMINAL`, sólo para un estado terminal durable.
   - Las ejecuciones Seller iniciadas con la ASL anterior, cuyo token terminal no incluía `correlationIdpk`, conservan una compatibilidad acotada: deben coincidir ejecución Seller, registro Proposer y `swapId`. La ASL nueva incluye las cuatro claves.
3. El relay independiente de Connector ejecuta `SendTaskSuccess` con el task token original y un resultado mínimo (`outcome`, `swapId`). Nunca publica esos tokens ni JWT en logs.
4. Sólo después de un ACK AWS, `POST /internal/saga-callbacks/{id}/result` cambia a `SUCCEEDED` con fencing del claim. Un error transitorio vuelve a `WAITING` con backoff. Un `TaskDoesNotExist`, `TaskTimedOut` o `InvalidToken` da `AMBIGUOUS`: no se finge éxito y requiere reconciliación operativa.
5. El cierre `finalize-saga BUYER` sólo acepta `SETTLED` tras observar `SwapRecord.SETTLED`, o `REJECTED` tras un hecho Wallet terminal. `INVALID_SWAP_TOKEN` / `DEADLINE_EXPIRED` pueden generar rechazo local sólo si nunca se intentó HTTP. `TIMED_OUT` no implica estado económico final.

Por compatibilidad productiva, `E3_BUYER_CALLBACK_RELAY_ENABLED` conserva su nombre pero habilita el relay durable de **ambos roles**. Sigue en `false` por defecto. El endpoint de claims pertenece a la misma **red interna** que el outbox relay y no debe exponerse al público.

## Límites y continuidad

- La entrega física de un callback sigue siendo al menos una vez. Una caída posterior a `SendTaskSuccess` y anterior al ACK local puede producir una respuesta `TaskDoesNotExist`, registrada como `AMBIGUOUS`, nunca como éxito inventado.
- Un `swap-settled` tardío después de un rechazo o timeout puede modificar el ledger E2. No revierte por sí solo una ejecución AWS ya cerrada; se registra como desviación para conciliación en E3-048.
- La Lambda `reconcile-buyer-swap` por GET Wallet sigue siendo de solo lectura; no se concluye `SETTLED` sin un efecto de ledger local. Las pruebas integrales AWS y el tratamiento del estado incierto siguen pendientes.
- Ningún registro `SAGA_START` ni flujo E2 anterior modifica su comportamiento con el flag del relay desactivado.
- No se requiere migración ni permiso IAM adicional: Connector ya posee `states:SendTaskSuccess` mediante task token. La actualización productiva requiere nuevas imágenes de Master y Connector; desplegar la nueva definición Seller crea una versión de Step Functions para ejecuciones futuras, mientras el fallback anterior cubre tokens terminales ya registrados.
