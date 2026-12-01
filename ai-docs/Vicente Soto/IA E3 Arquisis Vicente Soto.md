# AI Log - Vicente Soto

# ADR7, ADR8 y post-mortems de AD4/AD6

### Prompt relevante

> "Me ayudas a hacer estas tarjetas? Estoy ahora en el contexto de Enunciado E3 Arquisis.pdf, ya definimos los ADRs nuevos que son estos. Hay que hacer los postmortems como los hicimos en la entrega pasada pero con los ADRs 4,5 y 6."

### Resumen de la respuesta y utilidad

Se revisaron el enunciado E3, los ADR de E2, sus revisiones retrospectivas, los post-mortems anteriores y la evidencia disponible del experimento de span y de concurrencia de bids. El enunciado aclaró que RDOC01 exige post-mortems de AD4 y AD6; AD5 continúa vigente, pero no requiere un post-mortem separado en E3.

Se documentó ADR7 proponiendo dos máquinas AWS Step Functions Standard, una por rol, manteniendo los consumidores RabbitMQ y la aplicación idempotente del ledger en EC2/PostgreSQL. El ADR distingue responsabilidades, uso de task tokens, ejecución identificada por `idpk`, política de reintentos, costo estimado y objetivos medibles. ADR8 define un outbox transaccional con relay por polling, `SELECT FOR UPDATE SKIP LOCKED`, publisher confirms y entrega al menos una vez. También separa mensajes incluidos y excluidos sin prometer exactamente una publicación física.

Los post-mortems contrastan las decisiones de E2 con evidencia real y local. AD4 registra el ensayo 80+80 KWH con separación cercana a 40 ms y limita sus conclusiones frente a Wallet Central; también distingue la pérdida de `reason` observada en rechazos de una doble reserva no demostrada. AD6 usa los ciclos del experimento de 20, 60 y 120 segundos, la ausencia de compras comparables y la capacidad económica negativa observada posteriormente, sin declarar un span ganador.

Después de una revisión de estilo, ambos post-mortems se ajustaron al formato previo: decisión y resultado, evidencia, tradeoff/divergencias y cierre. Los documentos quedaron en la PR Backend **#96**, sin código funcional, infraestructura ni secretos. Los commits de la rama separan ADR7, ADR8, AD4 y AD6; una corrección posterior simplificó los encabezados solicitados.

---

# Continuidad E1/E2, spec y milestones E3

### Prompt relevante

> "Ahora en teoría tengo que hacer esto, la primera tarjeta tengo la duda según enunciado, la segunda sí o sí, te puedo pasar la estructura de E0-Arquisis-local/docs/milestones/milestones_e2.md pero la información está en Planificación E3 Arquisis.pdf para que sepas la info. Esto hagámoslo en otra rama y hacemos otra PR."

### Resumen de la respuesta y utilidad

Se contrastó el enunciado con la planificación interna. La auditoría E3-001 no entrega puntos documentales por sí sola, pero es necesaria para demostrar G01/G02: la aplicación E1/E2 debe seguir funcionando en cloud con ambas colas, protocolo, ciclos, reportes, HTTPS, autenticación, APM y budgets que incorporen Lambda y Step Functions.

La revisión separó evidencia pública, respaldo de código y validación productiva pendiente. El 17 de noviembre de 2026 se hicieron comprobaciones públicas de solo lectura: `https://api.energyshark-g10.tech/health` respondió HTTP 200 con TLS válido, instancia `master` y acceso a PostgreSQL; el frontend público también respondió HTTP 200 por HTTPS. No se utilizaron credenciales ni se accedió a RabbitMQ, Wallet, Auth0, New Relic o AWS Billing, por lo que esos componentes no se declararon operativos solamente por aparecer en Compose o documentación.

La matriz de continuidad identifica riesgos de migración: pérdida de reportes, doble coordinación entre workers E2 y sagas E3, callback antes de persistir el token, outbox insuficiente para `StartExecution`, autenticación SSE, evidencia histórica desactualizada e infraestructura aún no reproducible. G01/G02 quedan como línea base identificada, no cerrados.

La spec E3 define objetivo, alcance, arquitectura, fronteras, supuestos, decisiones pendientes, cinco gates y criterios medibles para sagas, outbox, SSE, alertas, IaC y Prowler. `milestones_e3.md` resume las 98 tarjetas de la planificación en cinco fases, manteniendo las fechas como propuesta interna y no como plazo oficial del curso.

Los documentos quedaron en la PR Backend **#97**, con tres commits separados para auditoría, spec y milestones. La validación documental incluyó referencias locales y `git diff --check`; no se ejecutaron pruebas funcionales porque no se modificó código.

---

# Inventario AWS heredado de E2

### Prompt relevante

> "En el repositorio backend de EnergyShark, crea una nueva rama `docs/e3-010-inventario-aws` a partir de la versión más reciente de `develop`. En esa rama, crea `docs/E3-010-inventario-aws.md` con un resumen breve del inventario AWS de E2."

### Resumen de la respuesta y utilidad

Se preparó un inventario conciso de la infraestructura heredada: EC2 y EBS, ECR, API Gateway, S3, CloudFront, IAM, CloudWatch, Budgets y el estado todavía no desplegado de Step Functions y Lambda. El documento diferencia el inventario entregado de una verificación operativa actual y deja New Relic expresamente pendiente de comprobación.

También se registró la estimación preliminar de costos para E3 bajo el supuesto de 72 ciclos diarios y dos swaps por ciclo, junto con los elementos excluidos del cálculo. El volumen EBS sin cifrar y el acceso público a S3 quedaron identificados como posibles hallazgos para validar posteriormente con Prowler, sin presentar todavía una remediación.

El cambio quedó en la PR Backend **#99**, commit `f885f26`. Solo se añadió documentación; no se ejecutaron comandos AWS ni se modificó infraestructura.

---

# Baseline inicial de Prowler

### Prompt relevante

> "Documenta la tarjeta E3-011 en `docs/E3-011-prowler-baseline.md`, con un Markdown breve y conciso. Incluye el escaneo inicial realizado el 17/11/2026 con Prowler 5.50.0, los resultados, la evidencia generada y tres candidatos de remediación."

### Resumen de la respuesta y utilidad

Se documentó la línea base informada para Prowler 5.50.0: 671 checks ejecutados, 258 hallazgos fallidos y 177 aprobados, con 4 críticos, 33 altos, 116 medios y 105 bajos. La ubicación de los reportes CSV, HTML y JSON OCSF se dejó como referencia local, sin incorporar esos archivos al repositorio para evitar exponer identificadores o detalles sensibles de AWS.

El documento propone revisar el cifrado EBS predeterminado, MFA para el usuario IAM `grupo10` y el acceso público del bucket S3. Se aclaró que son candidatos y que todavía no se aplicaron correcciones. No se volvió a ejecutar Prowler ni se modificó infraestructura.

El cambio quedó en la PR Backend **#100**, commit `7b42c7c`, limitado a un Markdown de 33 líneas.

---

# Baseline local de pruebas E2

### Prompt relevante

> "Documenta E3-012 — Baseline de pruebas E2 en `docs/E3-012-baseline-tests.md`. El documento debe ser muy breve, con una tabla de resultados para contratos, frontend, backend y connector, además de los comandos esenciales y las condiciones de aislamiento."

### Resumen de la respuesta y utilidad

Se consolidó la evidencia local informada para los tres repositorios: Contracts 15/15, Frontend 30/30 con lint y build correctos, Backend 525/525 más 3 subtests y Connector 74/74 más 12 subtests. El total registrado es de 644 tests y 15 subtests aprobados. Se fijaron como referencias `bbd8eae` para Contracts, `e9b7424` para Frontend y `22e9edd` para el `develop` del Backend.

El documento incluye los comandos esenciales de reproducción y explica que el backend usó PostgreSQL temporal aislado, mientras las pruebas del Connector utilizaron RabbitMQ ficticio. También registra la advertencia no bloqueante de Vite y aclara que el resultado constituye evidencia local, no una validación de producción.

El cambio quedó en la PR Backend **#101**, commit `0bb6d10`. No se modificó código funcional ni se incluyeron credenciales.

---

# Estructura base de infraestructura como código

### Prompt relevante

> "Implementa E3-014 — Definir estructura IaC en `E0-Arquisis-local`. Usa AWS CDK con Python. Inicializa una estructura mínima en `infra/cdk/`, separando infraestructura existente, sagas (Step Functions/Lambda) y monitoreo."

### Resumen de la respuesta y utilidad

Se creó una aplicación AWS CDK v2 con Python y tres límites de stack independientes: infraestructura E2 existente, futuras sagas con Step Functions/Lambda y monitoreo. Los stacks quedaron deliberadamente vacíos para que esta base no cree, importe ni modifique recursos AWS antes de revisar el estado de CloudFormation y definir una estrategia segura de adopción.

La configuración admite `dev`, `staging` y `prod`, resuelve cuenta y región desde el entorno y activa protección contra eliminación en producción. No se incorporaron identificadores, credenciales ni secretos; la documentación establece que los valores futuros deben referenciar Secrets Manager o SSM Parameter Store. También se registró una estrategia incremental basada en tests, síntesis, `cdk diff`, revisión, importación explícita y aprobación manual para producción.

La validación se realizó en un entorno virtual temporal con `aws-cdk-lib` 2.277.0. Pasaron 2/2 pruebas y se sintetizaron tres plantillas sin recursos AWS. No se ejecutó `cdk deploy` ni se accedió a una cuenta AWS.

La implementación quedó en la PR Backend **#102**, commit `180d1e0`, limitada a `infra/cdk/`.

---

# Persistencia y diseño de sagas de compra y venta

### Prompt relevante

> "Implementa E3-015, E3-016, E3-017 y E3-018 según el enunciado E3 y AD7. Hay PRs pendientes: revisa las ramas existentes y crea una nueva rama desde la de E3-014, conservando su estructura CDK. Implementa persistencia durable y correlación de task tokens, la migración Alembic aditiva y las máquinas Standard del vendedor y comprador."

### Resumen de la respuesta y utilidad

Se comprobó que AD7 ya estaba documentado en la PR Backend #96, aunque todavía no era ancestro de la rama de E3-014. La rama de implementación se creó directamente sobre `feat/e3-014-cdk-base` y la PR dejó explícita su dependencia documental: AD7 debe integrarse antes, sin duplicar su commit ni mergear anticipadamente las PR pendientes.

Para la persistencia se añadieron ejecuciones de saga y task tokens correlacionables por `idpk`, `swapId`, rol, ARN de ejecución y timeout. El servicio conserva reintentos idempotentes, detecta correlaciones ambiguas o incompatibles, permite completar cada callback una sola vez y expira esperas sin inferir un resultado económico. El token se guarda porque Step Functions lo necesita para completar el callback, pero se protege mediante exclusión de serialización y un hash único para búsquedas y deduplicación.

La migración Alembic es aditiva: crea únicamente las tablas, restricciones e índices de sagas. Una prueba parte del último head de E2, inserta un swap sintético, migra a E3 y comprueba que el registro anterior se conserva. No se modificaron ni eliminaron tablas históricas de E2.

También se versionaron las definiciones ASL Standard para ambos roles. La saga seller reserva energía, propone el swap con callback, reconcilia resultados inciertos y compensa solamente cuando Wallet confirma rechazo, expiración o cancelación. La saga buyer valida el JWT, comprueba el plazo, acepta con una llave de idempotencia estable, espera callbacks y reconcilia timeouts. Ninguna definición transporta `swapToken`; las futuras Lambdas deberán recuperarlo desde PostgreSQL.

La suite completa de Master terminó con **530 tests y 3 subtests aprobados**. Las pruebas enfocadas de persistencia y migración aprobaron 5/5; CDK/ASL aprobó 11/11; `alembic upgrade head`, `alembic check` y `git diff --check` también resultaron correctos. La prueba de migración utilizó PostgreSQL temporal aislado. No se desplegaron recursos AWS ni se accedió a servicios productivos.

Los cambios quedaron en la PR Backend **#103**, apilada sobre la rama de E3-014 y no sobre `develop`. La creación efectiva de State Machines, Lambdas, permisos IAM y callbacks del Connector se dejó para las tareas posteriores, evitando presentar el diseño ASL como infraestructura ya desplegada.

---

# Infraestructura serverless e IAM de las sagas

### Prompt relevante

> "Implementa E3-019, E3-020 y E3-021 según el enunciado E3, AD7 y RNF02. Declara en CDK las dos máquinas Step Functions Standard, las Lambdas necesarias con configuración por ambiente y empaquetado reproducible, e IAM de mínimo privilegio. No despliegues AWS y abre una PR hacia la rama de E3-015–018."

### Resumen de la respuesta y utilidad

Se creó una rama apilada sobre E3-015–018 para reutilizar las definiciones ASL y la estructura CDK sin duplicar cambios de las PR pendientes. El stack de sagas ahora declara dos máquinas Step Functions Standard, una seller y otra buyer, con timeout total parametrizable, logs de nivel `ALL` sin incluir payloads, versiones CloudFormation y alias estable `live`.

Se declararon 13 Lambdas separadas por responsabilidad, usando Python 3.12 y un artefacto común sin dependencias externas cuyo hash determina el paquete CDK. Memoria, timeout y retención de logs se configuran por ambiente. Los handlers quedan deliberadamente en modo seguro: registran solamente identificadores de correlación y fallan explícitamente hasta que las tareas posteriores implementen Wallet y el orden token-antes-HTTP; no simulan lógica de negocio inexistente.

Los secretos se reciben como ARN mediante parámetros CloudFormation `NoEcho`. Cada Lambda tiene un rol propio y solo puede leer los secretos de base, Wallet o broker que necesita. Las máquinas solo pueden invocar sus funciones exactas. El rol e instance profile para EC2 limita `StartExecution` a los alias seller y buyer. Los únicos recursos comodín corresponden a `SendTaskSuccess/Failure` y a las APIs de entrega de CloudWatch Logs, que AWS no permite restringir por ARN.

La validación aprobó **18/18 pruebas** de CDK, ASL, configuración, IAM y protección del logging. También pasaron la compilación Python, `git diff --check` y `cdk synth EnergySharkDev-Sagas`. La síntesis se ejecutó localmente sin credenciales ni despliegue; solo se observó una advertencia no bloqueante porque la instalación local de `npx` disponible utiliza Node 20, ya fuera de soporte para la CLI actual.

La implementación quedó en la PR Backend **#104**, commit `824ae43`, dirigida a `feat/e3-015-018-saga-foundation`. No se ejecutó `cdk deploy`, no se modificó producción y la asociación efectiva del instance profile a EC2 continúa pendiente del despliegue IaC.

---

# Cliente Lambda Wallet y callbacks durables

### Prompt relevante

> "Implementa E3-022 y E3-023 de EnergyShark, respetando el enunciado E3 y AD7. Implementa el cliente Lambda para Wallet, usando X-Api-Key desde Secrets Manager, claves de idempotencia estables, manejo de 200/202, 429 con Retry-After, reintentos 5xx con backoff y límites de cuota. Implementa la persistencia durable y correlación del task token antes de invocar Wallet, contemplando la carrera en que el evento llega antes de la respuesta HTTP."

### Resumen de la respuesta y utilidad

Se revisó el `develop` actualizado y se comprobó que las dependencias de persistencia, migración, ASL, Lambdas e IAM habían quedado integradas entre ramas feature, pero todavía no estaban en `develop`. La nueva rama partió del head actual e incorporó esos commits una sola vez. La migración de task tokens se encadenó al head vigente del outbox unificado para evitar dos heads de Alembic.

El cliente Lambda obtiene la configuración Wallet mediante Secrets Manager y envía `X-Api-Key` sin registrarla. Cada escritura exige una `Idempotency-Key` recibida desde la operación y la conserva en timeouts, HTTP 429 y respuestas 5xx. Un HTTP 202 solo representa recepción; un HTTP 200 puede recuperar un estado ya conocido. Los errores 401, 404 y `IDEMPOTENCY_MISMATCH` se clasifican como permanentes. Los cupos de 120 escrituras y 300 lecturas por minuto se coordinan mediante la tabla PostgreSQL ya existente, incluida la propagación de `Retry-After` entre instancias.

Para los pasos con callback, la Lambda guarda y confirma el task token, la ejecución, el rol y las claves `idpk`/`swapId` antes de reservar cuota o abrir la conexión HTTP. Un replay de un token ya completado no vuelve a llamar a Wallet. La prueba de carrera usa una segunda sesión PostgreSQL para simular que el evento Wallet encuentra y completa el token mientras la respuesta HTTP todavía está pendiente.

El artefacto común de las Lambdas pasó a una imagen reproducible de Python 3.12 con `psycopg` fijado. La validación incluyó **632 pruebas y 3 subtests de Master**, **160 pruebas y 12 subtests de Connector**, **26 pruebas de CDK/Lambda** y **8 pruebas focalizadas** de migración, cuota, persistencia y carrera. También pasaron `alembic upgrade head`, `alembic check`, la síntesis CDK y `git diff --check`, usando PostgreSQL temporal aislado.

Los cambios quedaron en la PR Backend **#109**, con los commits `253688a` y `24f928c`. No se desplegó AWS ni se activaron sagas; el feature flag seller permanece desactivado por defecto. Antes del despliegue falta resolver la conectividad privada entre Lambda y PostgreSQL, alinear el input seller actual con el ASL e implementar el relay de callbacks posterior.

---

# Callback de Step Functions desde Connector

### Prompt relevante

> "Implementa E3-024 — Callback Step Functions desde Connector, respetando el enunciado E3, AD5 y AD7. Al recibir eventos Wallet, el Connector debe aplicar el evento al ledger exactamente una vez, localizar el task token por idpk o swapId y reanudar la ejecución mediante SendTaskSuccess o SendTaskFailure. Debe tolerar duplicados, eventos tardíos, desorden y fallas de callback sin corromper el ledger ni la saga."

### Resumen de la respuesta y utilidad

La implementación se realizó en una rama apilada sobre E3-022/023 para reutilizar la persistencia durable y el IAM ya declarados. Master conserva la responsabilidad económica: primero procesa el evento Wallet, confirma el ledger y la auditoría, y solo entonces resuelve el token pendiente. La correlación usa `idpk` como clave preferida y `swapId` como fallback, pero además exige que coincidan el rol seller/buyer y el tipo de espera proposal/terminal; una coincidencia ambigua no reanuda una ejecución al azar.

Connector conserva la respuesta JSON interna de Master sin romper los resultados históricos `ack`, `drop` y `retry`. Con el callback habilitado, entrega a Step Functions el resultado de negocio mediante `SendTaskSuccess`; también soporta `SendTaskFailure` para fallas técnicas. El resultado se registra durablemente en Master usando el hash del token antes de confirmar el mensaje a RabbitMQ. Una falla transitoria de AWS o del registro interno provoca redelivery; el replay vuelve a encontrar el token pendiente sin repetir el asiento del ledger. Los tokens vencidos o ya terminados no reabren la saga, y nunca se escriben tokens completos en logs.

El flujo quedó protegido por `E3_SAGA_CALLBACKS_ENABLED=false` tanto en Master/Master2 como en Connector. También se añadió la región AWS de ejecución y se mantuvo el uso del instance profile, sin credenciales estáticas. Con el flag apagado, la ruta E2 no ejecuta consultas ni callbacks adicionales.

La validación aprobó **637 pruebas y 3 subtests de Master**, **167 pruebas y 12 subtests de Connector**, **23 regresiones focalizadas** de ledger, replay y task tokens, y **6 pruebas de CDK/IAM**. También pasaron `alembic check`, ambos Docker Compose, `git diff --check` y la construcción local de la imagen Connector con `boto3`. Todo se ejecutó con PostgreSQL temporal aislado y servicios AWS simulados; no hubo despliegue ni conexión a producción.

Los cambios quedaron en la PR Backend **#111**, commit `5f49cd7`, dirigida a `feat/e3-015-023-wallet-lambda`. Antes de activar el flag falta desplegar las máquinas Standard, asociar el instance profile a EC2 y validar el callback real en AWS.

---

# Relays confiables de RabbitMQ y Step Functions

### Prompt relevante

> "Implementa E3-029, E3-030 y E3-031 de EnergyShark, respetando el enunciado E3 y AD8. Implementa el relay RabbitMQ con publisher confirms, el relay StartExecution con nombre basado en idpk y reutiliza claims, leases, fencing y SKIP LOCKED para varios relays. Separa BROKER y STEP_FUNCTIONS, agrega pruebas y mantén los feature flags apagados."

### Resumen de la respuesta y utilidad

La implementación partió del `origin/develop` actualizado, que ya contenía el outbox unificado y los claims concurrentes de E3-025/026. Se comprobó que la infraestructura de E3-019–021 todavía no formaba parte de `develop`; esto no impedía probar localmente los relays apagados, pero sí activarlos.

El relay Broker reclama únicamente filas `BROKER`, publica el envelope persistido con sus `msgId` e `idpk` originales y exige un publisher confirm `Basic.Ack` antes de marcarlo como `PUBLISHED`. Un NACK, canal cerrado o confirmación perdida deja la intención recuperable con backoff. El publicador E2 y el relay nuevo son alternativas excluyentes controladas por un flag para evitar doble despacho durante el cutover.

El relay de sagas reclama solo filas `STEP_FUNCTIONS` y llama `StartExecution` usando `execution_name = idpk` y el input serializado almacenado. Si AWS informa `ExecutionAlreadyExists`, deriva el ARN y usa `DescribeExecution` para adoptar únicamente una ejecución con la misma máquina, nombre e input. Master persiste el ARN confirmado y rechaza un ARN incompatible con la intención original.

Ambos relays reutilizan `SELECT FOR UPDATE SKIP LOCKED`, leases y claim tokens con fencing. Las pruebas verifican lotes disjuntos entre workers, recuperación de leases, callbacks tardíos rechazados, reintentos con identidades estables y separación estricta de destinos. Los flags `E3_BROKER_OUTBOX_RELAY_ENABLED` y `E3_SAGA_OUTBOX_RELAY_ENABLED` permanecen en `false`.

La validación aprobó **629 pruebas y 3 subtests de Master** y **167 pruebas y 12 subtests de Connector**. Después del endurecimiento final aprobaron además **34 pruebas focalizadas de Master** y **7 del Connector**. También pasaron `alembic upgrade head`, `alembic check`, una actualización desde el head previo conservando una fila sintética, ambos Docker Compose, la construcción/importación de la imagen Connector y `git diff --check`. No se accedió a AWS ni RabbitMQ reales.

Los cambios quedaron en la PR Backend **#112**, commit `12d2982`, dirigida a `develop`. Antes de activar los relays seguía pendiente integrar E3-019–021, conceder `states:DescribeExecution` con mínimo privilegio y ejecutar un cutover coordinado sin mantener simultáneamente el publicador E2 y el relay Broker.

---

# Preparación privada del despliegue de sagas

### Prompt relevante

> "Implementa la preparación técnica de E3-055 y E3-056. Prioriza la solución Lambda en VPC más proxies privados en la EC2 existente, sin NAT Gateway, RDS, nuevas EC2 ni exposición pública de PostgreSQL. Configura secretos, IAM, ARN y feature flags, y asegura que el despliegue objetivo sea exclusivamente EnergySharkProd-Sagas."

### Resumen de la respuesta y utilidad

Se preparó una arquitectura que reutiliza la EC2 y PostgreSQL existentes sin modificar los stacks de infraestructura E2. Las Lambdas se ubican en la VPC con un security group sin salida general. HAProxy ofrece un acceso TCP privado a PostgreSQL y Squid actúa como proxy HTTPS CONNECT con una allowlist limitada a Wallet/JWKS, Secrets Manager y Step Functions. Ambos puertos se enlazan a la IP privada configurada de EC2 y usan loopback como valor seguro por defecto.

El stack crea dos secretos retenidos, uno para PostgreSQL y otro para Wallet, con valores bootstrap no sensibles. Las credenciales reales se cargan después por un canal operativo fuera de Git y CloudFormation. Las Lambdas reciben solo los ARN y sus roles leen exclusivamente el secreto requerido. También se añadió concurrencia reservada para acotar conexiones hacia la EC2.

Para Connector se mantuvo IAM de mínimo privilegio mediante instance profile y credenciales temporales de IMDSv2, sin claves estáticas en Compose. Los ARN y flags seller/buyer se propagaron a Master, Master2, Scheduler y Connector según su responsabilidad, siempre desactivados por defecto.

El contexto `deploymentScope=sagas` evita construir `ExistingInfrastructure` y `Monitoring`; la síntesis produjo solo `EnergySharkProd-Sagas`, con 13 Lambdas, dos máquinas Standard, dos secretos, dos security groups y ningún NAT, RDS o EC2 nueva. La validación aprobó **159 pruebas de CDK/Lambda** y **29 pruebas de Connector**, además de Compose, los parsers reales de HAProxy y Squid, el escaneo de secretos y `git diff --check`.

La preparación quedó integrada mediante la PR Backend **#141**, commit `563085d`. No se ejecutaron bootstrap, deploy, cambios IAM ni activación de sagas. La asociación de security groups e instance profile, carga de secretos y prueba Lambda→proxies permanecen como pasos manuales del despliegue.

---

# Corrección regional del despliegue de sagas

### Prompt relevante

> "Crea una rama nueva desde origin/develop y corrige la configuración de E3-055/E3-056 para desplegar las sagas en us-east-2, donde está la EC2 productiva. Revisa Squid, variables de entorno, Compose, documentación y pruebas, manteniendo Wallet y JWKS en sus dominios oficiales."

### Resumen de la respuesta y utilidad

Se detectó que la preparación privada estaba alineada parcialmente con `us-east-1`, mientras la EC2 productiva se encuentra en `us-east-2`. Se actualizaron `AWS_REGION`, los fallbacks de Compose, los endpoints regionales permitidos por Squid y los comandos de síntesis y bootstrap. Wallet REST y JWKS conservaron sus dominios oficiales no regionales.

Se añadió una prueba que revisa conjuntamente `.env.example`, ambos Compose, la guía de despliegue y la configuración de Squid, fallando si esos archivos operativos vuelven a mezclar regiones. Las referencias a `us-east-1` para certificados ACM de CloudFront, evidencia histórica de Prowler y ARN sintéticos de otras pruebas se conservaron porque no configuran las sagas productivas.

La validación aprobó **160 pruebas de CDK/Lambda** y **29 pruebas de Connector**. Compose y el parser real de Squid fueron válidos, y `cdk synth` offline generó únicamente `EnergySharkProd-Sagas` en `us-east-2`. No se ejecutaron consultas, bootstrap ni despliegues AWS.

La corrección quedó integrada mediante la PR Backend **#142**, commit `f935509`. El `.env` productivo no fue modificado y debe actualizarse manualmente antes del despliegue.

---

# Permisos de red para Lambdas en VPC

### Prompt relevante

> "Actualiza `develop` y corrige los permisos VPC de E3-055/E3-056. Incorpora en los roles de las 13 Lambdas los permisos EC2 requeridos para administrar interfaces de red, tomando como referencia `AWSLambdaVPCAccessExecutionRole`. Prefiere una política inline, no amplíes Step Functions ni Connector y comprueba los permisos en el template sintetizado."

### Resumen de la respuesta y utilidad

La revisión confirmó que las 13 funciones estaban conectadas a la VPC, pero sus roles no incluían las acciones necesarias para crear y administrar ENI. Aunque el stack sintetizaba correctamente, las Lambdas habrían fallado al inicializar su red durante un despliegue real.

Se añadió a cada rol Lambda solamente el subconjunto EC2 requerido: creación, descripción y eliminación de interfaces, además de asignación y liberación de direcciones IP privadas. Estas acciones usan `Resource: "*"` porque AWS no permite acotarlas de forma útil durante el ciclo de creación de ENI. Los permisos de logs y secretos permanecieron separados, y no se modificaron los roles de Connector ni Step Functions.

La prueba inspecciona el template sintetizado y verifica que existen 13 funciones y 13 roles distintos, que todos contienen exactamente las seis acciones de ENI y que ningún rol ajeno las recibe. La suite CDK/Lambda aprobó **161 pruebas** y `cdk synth` offline generó solamente `EnergySharkProd-Sagas` en `us-east-2`.

La corrección quedó integrada mediante la PR Backend **#144**, commit `55d3939`. No se ejecutó bootstrap, deploy ni ninguna modificación sobre AWS o EC2.

---

# Políticas IAM para bootstrap y despliegue de sagas

### Prompt relevante

> "Prepara los documentos IAM reales necesarios para realizar el bootstrap y despliegue seguro de E3-055/E3-056. Genera políticas separadas para el operador de bootstrap, la ejecución de CloudFormation, la permissions boundary y el caller de despliegue. Verifica `iam:PassRole`, publicación ECR/S3, mínimo privilegio y documenta la creación desde consola y los comandos posteriores desde WSL, sin modificar AWS."

### Resumen de la respuesta y utilidad

Se revisaron el template de `EnergySharkProd-Sagas`, el bootstrap estándar de CDK y los assets producidos por la síntesis. El stack requiere publicación de la plantilla por S3 y de la imagen común de las Lambdas por ECR, por lo que ambos roles publisher son necesarios. También se confirmó que el despliegue crea 13 Lambdas, dos máquinas Standard, 16 roles, dos secretos y los security groups privados ya definidos.

Se generaron cuatro políticas administradas por el cliente: una autorización temporal para crear exclusivamente `CDKToolkit`, una política de ejecución CloudFormation limitada a los recursos de `EnergySharkProd-Sagas`, una permissions boundary para los roles del bootstrap y una política permanente que permite a `grupo10` asumir únicamente los roles deploy, file-publishing e image-publishing. No se utilizó `AdministratorAccess`; `iam:PassRole` quedó limitado por ARN y servicio destino, y `ExistingInfrastructure` y `Monitoring` quedaron fuera del alcance.

La guía explica el orden de creación desde la consola, el bootstrap en `us-east-2`, las comprobaciones posteriores, casos positivos y negativos para IAM Policy Simulator, `cdk diff`, deploy exclusivo y rollback. También registra las acciones que AWS obliga a declarar con `Resource: "*"` y el riesgo residual de `iam:PutRolePolicy`, cuyo contenido no puede restringirse mediante condiciones IAM.

Las pruebas focalizadas aprobaron **9/9** casos y la suite CDK/Lambda completa aprobó **170/170**. La síntesis offline produjo únicamente `EnergySharkProd-Sagas`; el escaneo de secretos y `git diff --check` también fueron correctos. Access Analyzer, Policy Simulator, bootstrap y deploy quedaron expresamente como validaciones manuales posteriores y no se realizaron llamadas a AWS.

Los documentos quedaron en la PR Backend **#145**, commit `831b4a8`, todavía dirigida a `develop` al momento de registrar esta entrada.

---

# Recuperación del egress inicial de security groups

### Prompt relevante

> "El segundo despliegue de EnergySharkProd-Sagas terminó en CREATE_FAILED utilizando --disable-rollback. CloudFormation no puede ejecutar RevokeSecurityGroupEgress sobre los dos security groups recién creados porque CfnExecution exige ResourceTag y las etiquetas todavía no existen. Corrige el permiso con el menor alcance posible, revisa CfnExecution y BootstrapBoundary, agrega ListStackResources, pruebas y un procedimiento seguro de recuperación mediante Retry."

### Resumen de la respuesta y utilidad

Se reprodujo la incompatibilidad entre el orden de aprovisionamiento de CloudFormation y la política IAM: EC2 crea cada security group con una regla de salida abierta, CloudFormation intenta revocarla y las etiquetas del recurso todavía no son observables. Por eso la condición `aws:ResourceTag` impedía completar la creación aunque la VPC y los grupos fueran los correctos.

La corrección separó únicamente `RevokeSecurityGroupEgress` del bloque de mutaciones etiquetadas. La transición inicial quedó limitada al ARN de security groups de la cuenta y región del proyecto, a la VPC productiva exacta y a solicitudes realizadas vía un servicio AWS. `AuthorizeSecurityGroupIngress/Egress`, `DeleteSecurityGroup` y las demás mutaciones conservaron las restricciones por tags. La permissions boundary ya permitía esa revocación dentro de la VPC y se añadió `cloudformation:ListStackResources` con alcance exclusivo sobre `EnergySharkProd-Sagas`.

La documentación oficial confirmó que CloudFormation no es compatible con exigir tags para crear security groups de esta forma y que un stack preservado en `CREATE_FAILED` puede continuar con **Retry** cuando la plantilla no necesita cambios y el problema fue únicamente de permisos. Por ello el procedimiento recomendado es publicar nuevas versiones predeterminadas de CfnExecution y BootstrapBoundary, revisar que no existan otros errores y usar Retry sin modificar manualmente los SG ni ejecutar otro deploy.

La validación aprobó **15/15 pruebas IAM focalizadas** y **176/176 pruebas CDK/Lambda**. También pasaron la síntesis offline exclusiva de `EnergySharkProd-Sagas` en `us-east-2` y `git diff --check`. Ambas policies permanecieron bajo el límite de tamaño IAM. No se realizaron cambios en AWS ni EC2.

El cambio quedó en la PR Backend **#149**, commit `c8b38e0`, dirigida a `develop` y pendiente de revisión al registrar esta entrada.

---

# Ciclo de vida IAM de security groups y recuperación del stack

### Prompt relevante

> "El stack `EnergySharkProd-Sagas` está en `UPDATE_FAILED`. `CreateSecurityGroup` y la revocación inicial de egress ya funcionan, pero ambos grupos fallaron en `CreateTags` y anteriormente `DeleteSecurityGroup` también falló sobre recursos todavía sin etiquetas. Audita integralmente CfnExecution y BootstrapBoundary, revisa los 27 recursos pendientes, conserva mínimo privilegio y prepara una recuperación que mantenga los 47 recursos ya creados."

### Resumen de la respuesta y utilidad

Se revisó el ciclo completo de los security groups y se separaron las autorizaciones de CfnExecution por fase. La creación continúa limitada a la VPC productiva; el etiquetado posterior admite lotes parciales únicamente con claves del proyecto o reservadas de AWS; la revocación inicial y eliminación de un grupo fallido requieren que todavía no exista la etiqueta del stack, la VPC exacta y `aws:ViaAWSService=true`; las mutaciones posteriores exigen `aws:cloudformation:stack-name=EnergySharkProd-Sagas`.

También se auditó la plantilla sintetizada completa. Se comprobaron las acciones requeridas para las 13 Lambdas, dos máquinas Standard, dos versions, dos aliases, cuatro reglas de security groups, tres políticas IAM pendientes y un instance profile. No se agregaron permisos especulativos y se mantuvieron `PassRole`, nombres y ARN restringidos al stack.

Las pruebas añadidas evaluaron condiciones antes y después del etiquetado, lotes parciales, VPC ajena y recursos pertenecientes a otro stack. La suite CDK/Lambda aprobó **178/178 pruebas** y la síntesis offline produjo **76 recursos**, sin referencias `Fn::GetAtt` inválidas. CfnExecution quedó en 6.133 de 6.144 caracteres y la boundary en 6.019.

La recuperación se documentó mediante un change set explícito que preservaba los 47 recursos completos y reemplazaba únicamente los dos grupos fallidos. El despliegue posterior confirmó que CloudFormation logró eliminar esos grupos sin intervención manual, pero reveló una segunda denegación proveniente específicamente de la permissions boundary. Por ello la conclusión inicial de que la boundary no requería cambios quedó corregida en el trabajo siguiente.

El cambio quedó integrado mediante la PR Backend **#150**, commit `68428a0`; el merge en `develop` fue `40c16aa`. No se ejecutaron despliegues ni modificaciones AWS desde el asistente.

---

# Corrección de permissions boundary para CreateTags posterior

### Prompt relevante

> "La PR #150 ya fue integrada y CfnExecution fue actualizada en AWS. El nuevo change set eliminó correctamente los security groups anteriores, pero los reemplazos volvieron a fallar en `ec2:CreateTags`: ahora el error indica que ninguna permissions boundary permite la acción. Identifica la condición exacta, corrige la boundary, evalúa la intersección efectiva para los 27 recursos pendientes y agrega pruebas que reproduzcan el etiquetado independiente sin tags previos."

### Resumen de la respuesta y utilidad

La comparación entre ambas políticas aisló la condición bloqueante de la boundary: `StringEqualsIfExists ec2:CreateAction=CreateSecurityGroup`. CfnExecution ya autorizaba el mismo recurso y VPC, mientras la boundary agregaba esa condición a una llamada `CreateTags` posterior. Se retiró únicamente esa condición de la boundary; CfnExecution quedó sin cambios y continúa aplicando las restricciones de claves, valores, VPC, etapa de aprovisionamiento, etiqueta reservada del stack y acceso reenviado.

Se amplió la prueba local de IAM para evaluar por separado CfnExecution, BootstrapBoundary y su intersección. La regresión reconstruye la boundary anterior y demuestra la denegación, luego comprueba lotes parciales de etiquetas del sistema y del proyecto sobre un SG aún sin tags. La matriz también recorre el ciclo de vida de los 27 recursos pendientes y verifica casos negativos para otras VPC, prefijos, stacks, etiquetas y servicios `PassRole`.

La revisión del template estándar de bootstrap confirmó que file publishing, image publishing, lookup y deploy no reciben acciones EC2. Como la boundary no concede permisos por sí sola, retirar la condición no entrega acceso nuevo a esos roles; solamente deja de bloquear a `cfn-exec`, cuya política de identidad conserva el mínimo privilegio.

La suite IAM focalizada aprobó **20/20 pruebas**, la suite CDK/Lambda completa **181/181** y `cdk synth EnergySharkProd-Sagas` volvió a generar **76 recursos** sin `Fn::GetAtt` inválidos. CfnExecution permaneció en 6.133 caracteres y BootstrapBoundary bajó a 5.953. También se documentó cómo usar `sts:DecodeAuthorizationMessage` para conocer el contexto exacto y cómo continuar mediante un nuevo change set sin eliminar manualmente los grupos fallidos.

La corrección quedó en la PR Backend **#151**, commit `80a42c3`, dirigida a `develop` y abierta al registrar esta entrada. No se modificó AWS, no se activaron feature flags y no se tocó infraestructura E2.

---

# Concurrencia Lambda opcional para las sagas

### Prompt relevante

> "El despliegue de EnergySharkProd-Sagas avanzó después de la PR #151, pero las 13 Lambdas fallaron porque ReservedConcurrentExecutions=2 totalizaba 26 reservas y la cuota regional era de diez. Adapta CDK para omitir la concurrencia reservada por defecto, conservarla como opción futura, revisar los reintentos ante throttling y mantener AD4, AD7, RNF02, G02 y G03 sin modificar IAM, security groups ni E2."

### Resumen de la respuesta y utilidad

La causa quedó acotada a la configuración CDK: los ambientes `dev`, `staging` y `prod` fijaban dos ejecuciones reservadas para cada una de las 13 funciones. Se eliminó ese valor predeterminado y la propiedad `ReservedConcurrentExecutions` ahora solo se sintetiza cuando `lambdaReservedConcurrency` se configura explícitamente con un entero positivo. El valor cero se rechaza porque bloquearía todas las invocaciones.

La revisión de las máquinas detectó además cuatro tareas seller que no manejaban `Lambda.TooManyRequestsException`: rechazo del bid, registro de la espera terminal y ambas finalizaciones. Se añadió el mismo retry corto y acotado utilizado por el resto del flujo. No cambiaron las claves de idempotencia, task tokens, límites Wallet, deadlines, logical IDs ni la cantidad de recursos.

La serialización de AD4 continúa dependiendo de transacciones y locks PostgreSQL, no de la reserva Lambda. Los reintentos conservan las identidades de operación y el cupo compartido de 120 escrituras Wallet por minuto. Las compensaciones, reconciliación y plazos de AD7 tampoco cambiaron; su cumplimiento temporal real sigue requiriendo medición después del despliegue. La concurrencia compartida introduce el riesgo de competir con otras funciones de la cuenta, por lo que se documentó observar throttling, ejecuciones concurrentes, duración de sagas y conexiones hacia PostgreSQL y los proxies.

La validación aprobó **185/185 pruebas CDK/Lambda** y **24/24 pruebas focalizadas** de infraestructura y ASL. La síntesis offline de `EnergySharkProd-Sagas` conservó **76 recursos**, **13 Lambdas** y ninguna propiedad de concurrencia reservada por defecto; también se verificó la configuración opcional positiva, el rechazo de cero, la estabilidad de logical IDs y `git diff --check`.

El cambio quedó integrado mediante la PR Backend **#152**, commit `f493f25` y merge `42ed028`. No se modificaron políticas IAM ni security groups, no se desplegó AWS y los feature flags permanecieron desactivados. La recuperación recomendada es continuar con un change set explícito que preserve los 53 recursos completos y reintente las 13 Lambdas fallidas y los diez recursos pendientes.

---

# Cierre del despliegue de sagas y corrección operativa de Squid

### Prompt relevante

> "Corrige el problema operativo detectado durante el despliegue real de E3-055/E3-056. El stack ya tiene 76 recursos, HAProxy funciona y Squid respeta la allowlist, pero su healthcheck depende de pebble, que no existe en la imagen, y registra errores de permisos en cache_log y del pinger ICMP. Valida la imagen fijada con las mismas restricciones de Compose, conserva read_only y no-new-privileges, abre una PR técnica y distingue lo observado en producción de lo preparado localmente."

### Resumen de la respuesta y utilidad

Antes de esta corrección se integró la PR Backend **#153**, commit `40d2f5a` y merge `3e72407`, que fijó los nombres físicos `EnergySharkProd-Sagas-Seller` y `EnergySharkProd-Sagas-Buyer`. Esto alineó las máquinas con los ARN permitidos por IAM sin cambiar logical IDs ni los otros 68 recursos ya creados. El despliegue real posterior terminó en `UPDATE_COMPLETE`: quedaron los **76/76 recursos**, termination protection activa, el instance profile y el security group de proxies asociados a EC2, y los siete feature flags todavía en `false`.

En producción se comprobó que IMDSv2 funciona desde EC2 y Connector, HAProxy permanece healthy y PostgreSQL responde mediante el puerto privado 15432. Squid permitió CONNECT hacia Wallet, Secrets Manager y Step Functions y rechazó `example.com`, por lo que la allowlist era correcta. Sin embargo, aparecía `unhealthy` porque la imagen no incluye `pebble`; además registraba un error al abrir `cache_log` en `stderr` y otro al iniciar el auxiliar ICMP. Los servicios E2 no fueron recreados ni interrumpidos.

El diagnóstico local usó el mismo digest productivo y reprodujo los errores con `read_only`, `no-new-privileges` y los `tmpfs` de Compose. Se comprobó que Squid opera como UID/GID 13, mientras los montajes temporales quedaban `root:root`. La solución ejecuta el proxy como `13:13`, asigna los tres `tmpfs` a ese usuario, reemplaza `pebble` por `squid -k check` más una apertura TCP local al puerto 3128 y desactiva el pinger ICMP, innecesario para un proxy exclusivamente CONNECT. No se añadieron privilegios ni dependencias externas al healthcheck.

La imagen exacta quedó `healthy`, sin advertencias de `cache_log` ni pinger, y consumió aproximadamente **13,2 MiB** en la prueba local. Wallet, Secrets Manager y Step Functions respondieron CONNECT 200; `example.com` continuó respondiendo 403. Aprobaron **187/187 pruebas CDK/Lambda**, la validación de Compose sin leer el `.env` privado y `git diff --check`.

La corrección quedó en la PR Backend **#154**, commit `d84bcec`, dirigida a `develop`. El asistente no recreó contenedores en EC2 ni modificó AWS: después del merge todavía corresponde actualizar el repositorio productivo, validar Compose y recrear únicamente `saga-https-proxy`, manteniendo todos los feature flags desactivados y verificando nuevamente salud, logs, allowlist y memoria en producción.

---

# Validación temporal de conectividad desde Lambda

### Prompt relevante

> "Implementa una Lambda temporal de diagnóstico para comprobar desde producción la lectura de ambos secretos, PostgreSQL mediante una transacción read-only con SELECT 1, Wallet GET /balance y JWKS. Reutiliza el rol, subnet, security group, proxy, log group y outputs existentes, no amplíes permisos ni modifiques el stack, guarda evidencia sanitizada y elimina la función confirmando ResourceNotFoundException."

### Resumen de la respuesta y utilidad

Después de integrar la PR **#154**, la corrección se aplicó en producción recreando únicamente `saga-https-proxy`. HAProxy y Squid quedaron `healthy`; la allowlist volvió a permitir Wallet, Secrets Manager y Step Functions y continuó bloqueando destinos no autorizados. También se cargaron los valores reales de ambos secretos en Secrets Manager, se verificó que `AWSCURRENT` apunta a las versiones correctas y se eliminaron los archivos temporales utilizados durante esa carga. Estas comprobaciones fueron realizadas operacionalmente en producción; no fueron simuladas por el asistente.

Para validar la ruta completa desde Lambda se descartó reutilizar directamente una de las 13 funciones: `validate-buyer-token` depende de datos E3 ya migrados para alcanzar JWKS, mientras las reconciliaciones pueden registrar cuota o requieren swaps reales. Se preparó en cambio un probe ZIP temporal que reutiliza la configuración de `validate-buyer-token` sin crear roles, security groups, log groups ni cambios CloudFormation.

El probe usa el archivo privado de outputs ya conservado y no consulta CloudFormation. Lee ambos secretos solicitando explícitamente `AWSCURRENT`, ejecuta `SELECT 1` dentro de una transacción PostgreSQL read-only, consulta solamente `GET /v1/balance` y el JWKS público, y rechaza redirecciones para no reenviar `X-Api-Key`. La respuesta conserva únicamente booleanos, códigos HTTP y cantidad de claves; no registra ni retorna secretos, DSN, API keys, JWT o balances.

El orquestador crea una sola Lambda temporal, reutiliza subnet, security group, proxy y el log group ya autorizado, guarda el resultado sanitizado con permisos 0600 y elimina exclusivamente esa función. La limpieza comprueba su descripción y tags y sólo se considera exitosa al recibir `ResourceNotFoundException`; `AccessDenied` permanece como error. Si `grupo10` no puede ejecutar operaciones directas de Lambda, el mismo procedimiento puede realizarse desde CloudShell con la identidad administradora existente, sin ampliar permisos.

La validación local inicial aprobó **7/7 pruebas nuevas** y **8/8 pruebas de conectividad privada**. El ZIP Python 3.12/x86_64 se construyó con `psycopg` y `psycopg-binary` **3.2.13**, y el escaneo focalizado no detectó secretos. La suite general de herramientas aprobó 43 de 44 casos; el único fallo fue ajeno al cambio y corresponde al `.env` privado y una copia local de `.venv` presentes en el workspace. La preparación quedó integrada mediante la PR Backend **#155**, commit `04846ad` y merge `79c0d0e`.

La prueba real mostró primero que `grupo10` no tenía `lambda:GetFunction`. Se utilizó CloudShell con la identidad administradora existente, sin modificar IAM. La primera Lambda alcanzó `postgres-read-only-select-one`, pero falló con `ModuleNotFoundError`: el ZIP no incluía `typing-extensions==4.16.0`, aunque esa dependencia sí estaba fijada en las Lambdas productivas. La función temporal fue eliminada y se confirmó `ResourceNotFoundException`.

Después de agregar la dependencia faltante, la segunda ejecución fue completamente exitosa: leyó ambos secretos `AWSCURRENT`, ejecutó `SELECT 1` dentro de la transacción read-only, obtuvo HTTP 200 y contrato válido para Wallet balance, y HTTP 200, contrato válido y una clave para JWKS. La segunda función también fue eliminada con confirmación `ResourceNotFoundException`. Las dos respuestas sanitizadas permanecen localmente como `lambda-connectivity-20261129T213225Z.json` y `lambda-connectivity-20261129T213505Z.json`; no se subieron al repositorio.

La corrección mínima quedó en la PR Backend **#156**, commit `d3f4d07`. La regresión exige ahora `psycopg`, `psycopg-binary` y `typing-extensions` en las mismas versiones de producción, y la construcción local confirmó que `typing_extensions.py` está dentro del ZIP. No se modificaron infraestructura, permisos, migraciones, lógica de negocio ni feature flags; los siete flags continúan en `false`.

---

# Preparación del despliegue funcional E3

### Prompt relevante

> "Parte desde `origin/develop` actualizado y prepara el despliegue funcional de E3. Corrige los flags de outbox que faltan en `docker-compose.prod.yml`, audita las nueve migraciones E3 y su compatibilidad con las imágenes E2, define respaldo, orden de actualización, activación gradual y rollback, y valida todo en PostgreSQL local aislado sin tocar AWS ni producción."

### Resumen de la respuesta y utilidad

La revisión confirmó que el Compose productivo no entregaba `E3_CYCLE_REPORTS_OUTBOX_ENABLED` ni `E3_OWN_OFFERS_OUTBOX_ENABLED` a `master` y `master2`, aunque ambas réplicas consultan esos flags al reclamar el outbox. Se agregaron con valor predeterminado `false` y una prueba compara los siete feature flags entre Compose local, productivo y `.env.example`, incluyendo los consumidores correctos. No se activó ninguna funcionalidad.

Se auditó la cadena de nueve migraciones desde `e2073directoffer` hasta `e3054ssealerts`. En un PostgreSQL temporal se creó primero el esquema E2, se insertó una intención real con el código exacto de `fbfddc72a26a`, se aplicó `upgrade head` y se volvió a ejecutar ese código E2 sobre el esquema E3. La fila se conservó como `BROKER`, pudo pasar de `PENDING` a `PUBLISHED`, una segunda fila E2 pudo insertarse, el trigger SSE generó staging y el healthcheck respondió 200. La base temporal se eliminó al terminar.

La auditoría distinguió dos tipos de rollback. Antes de activar sagas, las imágenes E2 pueden volver a operar sobre el esquema aditivo E3. Después de crear intenciones `STEP_FUNCTIONS`, el rollback debe ser hacia adelante, manteniendo la imagen E3 y apagando flags en orden, porque el backend E2 antiguo no filtra `delivery_kind`. No se debe ejecutar downgrade: varias migraciones lo bloquean explícitamente para no destruir outbox o historial SSE.

También se documentó que las 29 rutas HTTP existentes siguen detrás de API Gateway, mientras el SSE requiere el host Nginx dedicado porque la HTTP API v2 actual no ofrece el streaming utilizado por el feed. El procedimiento incluye respaldo lógico, detención de escritores, migración con la imagen nueva, arranque escalonado, validaciones y activación gradual de relays y roles. El README quedó alineado con los tags ECR de 12 caracteres usados operacionalmente.

Las pruebas focalizadas aprobaron **26/26**, Connector **198/198 más 12 subtests**, y CDK/Lambda **188/188**. La suite completa de Master aprobó **790 pruebas más 3 subtests**, pero dos fixtures de autenticación encontraron un deadlock al truncar después de la ejecución larga; repetidas aisladamente aprobaron **8/8**. Se registró además un drift preexistente de `alembic check`: las tablas SSE creadas mediante SQL y un índice de callbacks no figuran en `SQLModel.metadata`. `upgrade head` y `alembic current` sí funcionaron; la alineación de metadata quedó como corrección separada, sin ampliar esta PR.

El cambio quedó en la PR Backend **#157**, commit `543f8c7`, dirigida a `develop`. No se publicaron imágenes, no se ejecutaron migraciones productivas, no se modificó API Gateway ni infraestructura AWS y los siete feature flags permanecieron desactivados.

---

# Corrección de callbacks durables de Seller Saga

### Prompt relevante

> "Implementa la corrección de la regresión funcional detectada durante la auditoría de las pruebas integradas E3. El dispatcher durable actual selecciona exclusivamente ejecuciones BUYER y swaps ACCEPTOR, mientras Seller espera callbacks de propuesta y evento terminal. Generaliza la arquitectura vigente sin perder correlación, idempotencia, leases, fencing ni compatibilidad productiva; cubre eventos tempranos, duplicados y fuera de orden, y valida Seller y Buyer con PostgreSQL temporal y AWS/Wallet simulados."

### Resumen de la respuesta y utilidad

La revisión confirmó una regresión de integración. La máquina Seller registra dos esperas con task token: `ProposeSwapAndWait` para `swap-proposed` y `WaitForSellerTerminal` para la liquidación. Sin embargo, el relay durable integrado en `develop` reclamaba únicamente la combinación `BUYER`/`ACCEPTOR`/`TERMINAL`. La implementación genérica anterior no pertenecía a la historia actual, por lo que los eventos Seller persistían correctamente en ledger y reservas, pero no podían reanudar esas esperas en forma productiva y dependían del timeout y la reconciliación.

La solución generalizó el mecanismo Buyer existente en vez de restaurar código histórico. Master ahora reclama callbacks Seller y Buyer sólo después de observar un hecho Wallet durable. Seller `PROPOSAL` exige ejecución Seller, swap Proposer, idpk de ejecución, `swapId`, `expiresAt` y estado `PROPOSED` o posterior; Seller `TERMINAL` exige además un estado terminal persistido. Esto permite recuperar eventos que llegaron antes del token o fuera de orden sin volver a aplicar efectos económicos. Los leases, `FOR UPDATE SKIP LOCKED`, fencing por claim, backoff y estado `AMBIGUOUS` se conservaron.

Connector valida rol, ejecución, idpk, `swapId`, tipo de espera, tipo de evento y outcome antes de invocar `SendTaskSuccess`. El flag productivo conserva el nombre histórico `E3_BUYER_CALLBACK_RELAY_ENABLED`, pero el worker procesa ambos roles; no se añadió un octavo flag ni un permiso IAM nuevo. La ASL Seller agrega `correlationIdpk` al token terminal. Para ejecuciones ya iniciadas con la versión anterior existe un fallback acotado al mismo Seller, registro Proposer y `swapId`, sin aceptar correlaciones ambiguas.

Las pruebas nuevas cubren propuesta, terminal, HTTP 202 no terminal, eventos tempranos, duplicados, orden invertido, token antiguo, correlación inválida, expiración, recuperación de lease y fencing. Aprobaron **19/19 pruebas focalizadas Seller/Buyer**, **797/797 pruebas de Master más 3 subtests**, **204/204 pruebas de Connector más 12 subtests** y **189/189 pruebas CDK/Lambda**. La síntesis offline de `EnergySharkProd-Sagas` mantuvo **76 recursos**. La primera corrida extensa se descartó porque dos runners huérfanos compartieron la misma base temporal y produjeron deadlocks; después de eliminarlos, la repetición aislada fue completamente exitosa.

El cambio técnico quedó en la rama `fix/e3-seller-saga-callbacks`, commit local `ea20b96`. No se accedió a producción ni se ejecutaron operaciones Wallet, RabbitMQ o AWS. Para actualizar producción se requieren nuevas imágenes de Master y Connector y una nueva versión/alias de la máquina Seller; no se necesita migración, cambio IAM ni modificación de secretos. El hecho de que los siete flags estén activos en producción proviene del contexto operacional entregado y no fue verificado directamente por el asistente.

---

# IAM y reconciliación segura de inicios de saga vencidos

### Prompt relevante

> "Implementa las correcciones identificadas en tu auditoría de la PR #159. Trabaja directamente sobre la rama remota de esa PR. Utiliza exclusivamente los ARN base Seller y Buyer restringiendo el alias live; conserva el outbox RabbitMQ; impide iniciar ejecuciones fuera de plazo, consulta el ARN determinista con DescribeExecution y resuelve económicamente sólo cuando exista evidencia suficiente. Agrega regresiones Seller/Buyer, ejecuta las suites completas y actualiza la documentación."

### Resumen de la respuesta y utilidad

Se corrigió el permiso `StartExecution` en `SagasStack`: la política utiliza solamente los ARN base de las máquinas administradas y exige `states:StateMachineQualifier=live`, mientras Connector continúa invocando los alias `:live`. Se retiraron los cambios de `ExistingInfrastructureStack`, porque duplicaban permisos fuera del stack que administra el instance profile productivo.

La revisión confirmó que terminalizar por `attempt_count` era inseguro y además había introducido una regresión global para RabbitMQ. Se eliminó ese corte: las filas `BROKER` conservan entrega al menos una vez, ordenamiento, lease, envelope e identidad sin un máximo global de reintentos. `SAGA_START` tampoco termina por cantidad de intentos.

La vigencia de cada inicio ahora usa el plazo más estricto entre `SagaExecution.timeout_at`, `OutboundMessage.expires_at`, cierre comercial más 60 segundos y expiración del swap. Incluso un inicio con `expires_at` vencido se reclama exclusivamente para reconciliarlo; Connector nunca vuelve a llamar `StartExecution` fuera del plazo. En su lugar calcula el ARN determinista y ejecuta `DescribeExecution`.

Si AWS conoce la ejecución, Master recupera su ARN y estado sin reabrir una saga terminal. Un timeout, denegación o respuesta ambigua conserva la intención y cualquier reserva. Sólo dos respuestas `ExecutionDoesNotExist` separadas por un backoff durable permiten continuar, y aun entonces se exige que no exista task token, ARN ni evidencia de una llamada Wallet. La resolución Seller y Buyer es transaccional e idempotente: cierra saga, swap, bid y outbox; Seller libera el `HOLD` mediante el mecanismo de dominio existente, sin modificar `remaining` ni crear movimientos artificiales de ledger.

Las pruebas cubren más de veinte intentos RabbitMQ, filas históricas con `expires_at=NULL`, ejecución AWS existente tras perder la respuesta, respuestas ambiguas, fencing, Seller, Buyer, liberación segura de `HOLD`, ausencia de efectos económicos duplicados y compatibilidad con los callbacks Seller corregidos anteriormente. Aprobaron **805/805 pruebas de Master más 3 subtests**, **206/206 pruebas de Connector más 12 subtests** y **190/190 pruebas CDK/Lambda**. La síntesis aislada mantuvo **76 recursos**, 13 Lambdas sin concurrencia reservada y la condición IAM exacta para `live`; `git diff --check` también pasó.

La documentación productiva deja el relay `E3_SAGA_OUTBOX_RELAY_ENABLED` desactivado mientras se actualizan Connector, Master/Master2 e IAM mediante un change set exclusivo de `EnergySharkProd-Sagas`. Sólo después se reactiva el relay; las ocho intenciones observadas deben consultar `DescribeExecution` y no iniciar operaciones antiguas. No se codificaron IDs productivos ni se accedió a AWS, Wallet, RabbitMQ o la base de producción.

La PR Backend **#159** fue actualizada en la misma rama con el commit `099d532`. El AI log se mantuvo en su rama documental independiente.

---

# Alertas y runbooks de observabilidad E3

### Prompt relevante

> "En base a tu auditoría de observabilidad E3, implementa únicamente los cambios fundamentales para cumplir RNF01 y RDOC04. Reutiliza la instrumentación existente para latencia Wallet, consumidores City/Market, divergencia del ledger, sagas y Outbox; completa la correlación AWS, documenta la configuración manual de New Relic y crea cinco runbooks. Mantén una única PR técnica y documental, sin acceder a producción ni configurar servicios externos."

### Resumen de la respuesta y utilidad

Se completaron las señales mínimas reutilizando los componentes existentes. El cliente Wallet de las Lambdas ahora emite a CloudWatch logs JSON seguros con endpoint categorizado, latencia, resultado, intento e identificadores de correlación disponibles, sin registrar API keys, cuerpos ni IDs dentro de la ruta. El Connector añade un heartbeat periódico para City usando el mismo ciclo de vida que Market, de modo que New Relic pueda distinguir desconexión de ausencia de mensajes.

La conciliación Wallet publica `EnergySharkLedgerReconciliation` solamente después del commit y conserva sin cambios la clasificación económica existente. El Scheduler, como único emisor periódico, consulta en modo de solo lectura las sagas Seller/Buyer abiertas después del plazo y el Outbox despachable por `BROKER` y `STEP_FUNCTIONS`. Publica conteo y antigüedad, incluyendo cero para que una condición pueda recuperarse, y una falla del agente no interrumpe el procesamiento de negocio.

Se documentaron consultas NRQL compatibles con los eventos implementados, el cálculo pendiente de baselines reales, umbrales propuestos, objetivos de detección, integración CloudWatch/New Relic, workflow, pruebas controladas y evidencia necesaria. Un segundo documento contiene cinco runbooks operativos con significado, primer diagnóstico, acción segura, correlación, escalamiento y condición de resolución. La configuración externa sigue pendiente: la PR no crea condiciones, workflows ni destinos en New Relic y no afirma que RNF01 esté acreditado antes de probar las notificaciones.

La validación local aprobó **807 pruebas de Master más 3 subtests** sobre PostgreSQL temporal aislado, **207 pruebas de Connector más 12 subtests** y **191 pruebas CDK/Lambda**. Las pruebas focalizadas aprobaron 38 casos de Master, 11 de Connector y 26 de Lambda Wallet; la conciliación se repitió después del último aislamiento defensivo y aprobó 22 casos. La síntesis aislada generó únicamente `EnergySharkProd-Sagas` con los 75 recursos actuales de `develop`, sin modificar constructs ni logical IDs. El contenedor PostgreSQL temporal fue eliminado al finalizar.

El cambio quedó en la PR Backend **#161**, commit `281ddd5`. No se modificaron migraciones, IAM, protocolo, lógica económica ni garantías del Outbox. Para desplegarlo se deben reconstruir Connector, Cycle Scheduler y el asset de las Lambdas; luego corresponde configurar y probar manualmente las cinco alertas y su canal en New Relic.

---

# Recuperación de la conciliación Wallet y alerta de divergencia

### Prompt relevante

> "En producción `GET /statement` excede repetidamente el máximo de páginas, Wallet devuelve ocasionalmente HTTP 502, existen 15.630 reconciliaciones y no se reciben eventos `EnergySharkLedgerReconciliation`. Implementa una corrección urgente y acotada que evite el bloqueo indefinido, no aumente indiscriminadamente el límite, no persista evidencia parcial y emita telemetría segura de los intentos fallidos. Agrega pruebas, valida regresiones y prepara una PR hacia `develop` sin desplegar."

### Resumen de la respuesta y utilidad

La auditoría demostró que el bloqueo era determinista. La conciliación realiza un barrido completo al inicio y cada diez reportes; con **15.630** filas, `prior_reports % 10 == 0` exigía nuevamente un full scan. Al superar el presupuesto de 100 páginas o encontrar un 502 durante ese recorrido, la transacción no guardaba evidencia parcial, pero tampoco avanzaba el contador. Cada tick repetía entonces la misma decisión y nunca alcanzaba el commit ni la emisión de New Relic.

La corrección conserva el límite de 100 páginas y el comportamiento seguro de rollback. Cuando falla un barrido exhaustivo, el Scheduler recuerda el fallo y fuerza el siguiente intento por la ruta incremental existente, con solapamiento desde la cabeza del statement. El estado sólo se limpia después de una conciliación exitosa; por eso un nuevo 502 durante el fallback no reactiva prematuramente el full scan. Una vez recuperado el progreso, vuelve automáticamente la cadencia normal de revisiones exhaustivas.

Los intentos sin evidencia completa ahora publican `EnergySharkLedgerReconciliation` con `status=INCOMPLETE`, `isDivergent=false` y `evidenceSufficient=false`. Se distinguen límite de páginas, rate limit, errores HTTP transitorios, otros errores HTTP, problemas de red y respuestas inválidas mediante códigos de baja cardinalidad. No se incluyen cuerpos, excepciones Wallet, credenciales ni saldos. Los fallos del propio envío a New Relic se elevaron de `DEBUG` a `WARNING`, sin interrumpir el Scheduler.

Las regresiones reproducen el atasco por 100 páginas y el HTTP 502 durante un full scan. Verifican que el primer intento no persiste snapshot ni reconciliación parcial, que el tick siguiente avanza incrementalmente y que la telemetría incompleta nunca se clasifica como divergencia. Aprobaron **35/35 pruebas focalizadas**, **63/63 regresiones Wallet/Scheduler** y la suite completa de Master con **810/810 pruebas más 3 subtests**; quedó solamente el warning conocido de deprecación de Starlette. La base PostgreSQL temporal fue eliminada al terminar y `git diff --check` aprobó.

El cambio quedó en la PR Backend **#162**, commit `d88735d`. No incorpora migraciones ni modifica saldos, ledger, swaps, estrategia, registros históricos o infraestructura. Después del merge se requiere reconstruir la imagen API y recrear exclusivamente `cycle-scheduler`; el primer tick puede informar `INCOMPLETE` y el siguiente debe volver a incrementar `wallet_reconciliations` y emitir una conciliación normal. Como riesgo residual, reiniciar el Scheduler borra el fallback en memoria y provoca un nuevo intento exhaustivo seguro y acotado; los historiales mayores a 100 páginas seguirán generando intentos incompletos periódicos, pero ya no bloquearán indefinidamente el progreso incremental.
