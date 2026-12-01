# Historial de uso de IA — Constanza Vera

**Arquitectura de Sistemas · Entrega E3 · EnergyShark, Grupo 10**

En E3 teníamos que mantener funcionando el nodo de las entregas anteriores mientras incorporábamos sagas en AWS Step Functions, un outbox para recuperar publicaciones y un panel de eventos en vivo. Usé Codex para implementar tarjetas, revisar cómo se conectaban los cambios entre Backend, Frontend y Contracts y comprobar qué funcionaba con pruebas locales. En cada consulta indiqué qué comportamiento necesitaba y qué debía probarse. Durante el trabajo también pedí ayuda para resolver dependencias entre repositorios y aclarar qué verificaciones quedaban pendientes en AWS.

El historial sigue el orden de mis consultas entre el 25 y el 27 de noviembre de 2026. Los prompts están abreviados a partir de las conversaciones.

## 25 de noviembre

### E3-034 — Retomar el feed después de un corte

Empecé por la reanudación del stream de Server-Sent Events (SSE). Necesitaba que el navegador pudiera reconectarse y seguir desde el último evento procesado, aun si se habían publicado otros mientras estuvo desconectado.

> Implementa el replay con `Last-Event-ID`. Asigna el cursor después del commit y prueba orden, rollback y permisos.
>
> Documenta el comportamiento en OpenAPI y adapta React para recuperar el cursor por cuenta y evitar eventos duplicados.

Codex añadió un proyector que asigna los IDs públicos después de confirmar los cambios en PostgreSQL, aunque en ese momento no haya clientes conectados. Cuando el trabajo del cliente se bloqueó, le pedí identificar qué dependencias faltaban por integrar en Backend y Contracts. Después se pudo completar la reconexión en React. En las suites locales de regresión pasaron 113 pruebas de backend, 15 de Contracts y 48 de frontend. [Diseño del replay](../../../docs/design/E3-034-SSE-replay.md)

### E3-049 — Reintentos de Wallet sin repetir una escritura

El problema era qué hacer cuando Wallet podía haber aceptado una operación, pero la respuesta se perdía. Había que mantener la identidad de la operación y respetar una cuota común aunque se ejecutaran varias Lambdas en paralelo.

> Respeta `Retry-After` y el límite de 120 escrituras por minuto. Reutiliza la clave de idempotencia ante un timeout y trata el 422 como terminal.

Con apoyo de Codex incorporé reintentos con espera progresiva y una cuota compartida en PostgreSQL. Las pruebas con Wallet simulado cubrieron la pérdida de respuesta después de una escritura aceptada. En la prueba de concurrencia, 120 de 160 solicitudes obtuvieron cupo. Las suites enfocadas de Lambda e integración pasaron y la revisión general de CDK quedó pendiente en esa sesión porque faltaba `aws_cdk`.

### E3-050 — Recuperar reportes de cierre pendientes

Después trabajé en los reportes de cierre. Si el proceso se caía después de guardar el reporte y antes de enviarlo, el relay debía poder recuperar la publicación respetando la ventana del ciclo.

> Guarda el reporte y su intención de envío en una sola transacción. Prueba que el relay lo recupere si el proceso cae después del commit.

Codex reutilizó el outbox y probó la recuperación con PostgreSQL aislado y RabbitMQ simulado. También dejó el cambio de publicador desactivado por defecto para poder coordinarlo entre réplicas. En esa sesión quedó pendiente medir con un broker real si el backlog volvía a cero en 60 segundos. La ventana de la Central seguía determinando si el reporte recuperado podía llegar a tiempo.

## 26 de noviembre

### E3-051 — Publicar cambios de ofertas desde el outbox

Apliqué el mismo mecanismo a las ofertas propias. Me interesaba que un cambio de precio, saldo o retiro quedara guardado junto con su mensaje, y que una puja concurrente no dejara un saldo inconsistente.

> Envía las ofertas, actualizaciones y retiros por el mismo relay. Conserva `msgId`, `idpk`, el orden y el saldo disponible en PostgreSQL.
>
> ¿Por qué se bloqueó esta tarjeta en Frontend y cómo la desbloqueo?

La segunda consulta me ayudó a entender cómo se repartía el trabajo. Backend persiste las ofertas y publica en RabbitMQ, y Frontend consume los datos para mostrarlos. En Backend, con apoyo de Codex, se preparó el cambio reversible de publicador y se probaron recuperación, retiros y pujas concurrentes. Pasaron 190 pruebas de backend y 29 de Connector.

### E3-052 — Mostrar actividad en vivo en React

Con el replay disponible, pedí llevar el feed al panel de operación. Quería que se pudiera seguir una negociación en vivo y reconocer cuándo había llegado la confirmación de liquidación.

> Crea un panel SSE sin polling para ver mercado, Wallet, sagas y alertas. Distingue recepción, aceptación y liquidación confirmada.

El panel **Actividad en vivo** quedó con filtros, estado de conexión y una suscripción por cuenta activa. La reanudación usa el último cursor procesado y el panel muestra la liquidación al recibir `swap-settled`. Pasaron 23 pruebas específicas, además de lint y compilación.

### E3-055 y E3-056 — Preparar las sagas en AWS y revisar permisos

Luego trabajé en la infraestructura de las sagas de compra y venta y en el acceso del Connector desde EC2. Primero pedí definir los recursos y validar la plantilla. Después consulté por el alcance de las pruebas y por los pasos que tendría que ejecutar en AWS.

> Define en CDK las máquinas Step Functions, sus Lambdas y roles. Limita al Connector a las sagas del nodo.
>
> ¿Qué pruebas pasaron y qué tengo que verificar manualmente en AWS?

Codex ayudó a preparar CDK, revisar los permisos de ejecución y documentar los pasos manuales. En E3-055 pasaron 149 pruebas de IaC, ASL y Lambda con mocks. Para E3-056 pasaron 151 pruebas de ese grupo y 112 de Connector. La guía registró cómo verificar el rol efectivo con STS, simular la política IAM y asociar el perfil de EC2 conservando los permisos operativos del host. Esas comprobaciones en AWS quedaron pendientes en esa sesión. [Guía de IaC](../../../docs/E3-055-step-functions-iac.md) · [Guía de permisos de EC2](../../../docs/E3-056-ec2-stepfunctions-iam.md)

### E3-053 — Comprobar que la ruta HTTPS entrega eventos en vivo

Retomé el panel para resolver cómo llegaría el stream al navegador desde el entorno desplegado. Había que coordinar la ruta del backend, OpenAPI y la autenticación en React.

> Prepara una ruta HTTPS para SSE. Comprueba que la conexión entrega eventos a medida que ocurren y prueba CORS, autenticación y reconexión.
>
> Actualiza OpenAPI y React para usar el origen SSE configurado, con el JWT en `Authorization` y reanudación por `Last-Event-ID`.

Codex revisó la HTTP API existente y preparó una ruta dedicada en Nginx con buffering desactivado. En la prueba HTTPS local, `curl -iN` recibió un primer evento antes de que se insertara el segundo. Ambos llegaron por la misma conexión. También se comprobó el cierre al expirar el JWT y el preflight CORS. La prueba desde el navegador con la SPA desplegada quedó pendiente en esa sesión. [Diseño y evidencia local de la ruta SSE](../../../docs/design/E3-053-sse-streaming-route.md)

### E3-054 — Incorporar sagas y alertas al feed

Empecé esta tarjeta en Backend y la continué el 27 de noviembre en Contracts y Frontend. Quería que el operador pudiera seguir una saga o investigar una alerta a partir del ciclo o swap, con los mismos permisos y el mismo cursor del feed.

> Publica transiciones de saga y alertas respaldadas por datos. Actualiza OpenAPI y el panel para buscar por `cycleId`, `swapId` o `idpk` sin exponer valores sensibles.

Codex ayudó a agregar las transiciones y alertas al feed y a conectar la búsqueda autenticada al panel. Las pruebas cubrieron orden, reconexión, deduplicación y permisos. Tres familias de alertas se probaron con datos de PostgreSQL. Para Wallet lenta y consumidor atrasado se usaron respuestas simuladas de New Relic y quedó pendiente comprobarlas con incidencias reales. [Diseño de sagas y alertas en SSE](../../../docs/design/E3-054-sse-sagas-alertas.md)

## 27 de noviembre

### E3-057 — Ensayar un despliegue y su reversión

Pedí un ensayo para cambiar gradualmente de publicador y poder volver a las imágenes anteriores sin perder reportes ni revertir el esquema de la base.

> Prepara un despliegue gradual de los relays con un solo publicador activo por destino. Ensaya backup, migración y rollback en un entorno aislado.

Al revisar Compose, Codex detectó que los flags usados en local para ofertas y reportes faltaban en la configuración de producción de ese momento. El ensayo con Docker, PostgreSQL y RabbitMQ de prueba confirmó que se podía restaurar un backup de E2, conservar los mensajes pendientes al migrar y volver a las imágenes anteriores con la misma base y el mismo consumidor. En ese ejercicio local se publicaron tres reportes dentro de su ventana.
