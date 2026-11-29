# Despliegue de sagas en AWS

El despliegue objetivo es exclusivamente `EnergySharkProd-Sagas`. No se deben
desplegar `ExistingInfrastructure` ni `Monitoring`: PostgreSQL, EC2 y los
servicios E2 existentes permanecen intactos. Los feature flags de seller y
buyer parten desactivados.

## Red privada

Las Lambdas se conectan a la VPC y subred de la EC2 existente mediante un
security group propio. Este grupo solo puede abrir conexiones hacia el security
group dedicado de los proxies en los puertos:

- `15432`: HAProxy TCP hacia `db:5432` en la red privada de Docker.
- `3128`: Squid CONNECT con destinos limitados a Wallet, Secrets Manager y
  Step Functions en `us-east-2`.

Los puertos se publican únicamente en la IP privada de EC2 indicada por
`E3_EC2_PRIVATE_IP`. Su valor seguro por defecto es `127.0.0.1`, por lo que una
configuración incompleta no los expone. PostgreSQL conserva su binding actual
en `127.0.0.1:5433`.

## Secretos

CDK crea `EnergySharkProd-Sagas-Database` y
`EnergySharkProd-Sagas-Wallet` con valores iniciales no sensibles y política
`RETAIN`. El prefijo cambia con el ambiente. Los valores reales se cargan
después por un canal operativo fuera de Git, Compose, logs y CloudFormation. No
se entregan secretos mediante parámetros de stack. Las Lambdas reciben
solamente los ARN y tienen permiso de lectura sobre esos dos recursos.

El secreto de base acepta `DATABASE_URL` apuntando a `<ip-privada>:15432`. El
de Wallet acepta `baseUrl`, `apiKey`, `jwksUrl` e `issuer`; `baseUrl` conserva
`/v1` y JWKS permanece en la raíz oficial. Los JSON reales se preparan en una
ruta privada fuera del repositorio y se cargan con `put-secret-value` usando los
ARN de los outputs, sin escribir su contenido en la línea de comandos.

## Operación del proxy HTTPS

En el primer arranque productivo, Squid permitió únicamente Wallet, Secrets
Manager y Step Functions y rechazó otros destinos, pero quedó `unhealthy`: la
imagen fijada no contiene `pebble`. También aparecieron advertencias al abrir
`cache_log` y al iniciar el auxiliar ICMP. Los `tmpfs` de Compose reemplazaban
los directorios de la imagen por montajes `root:root`, aunque Squid opera como
UID/GID 13.

El servicio se ejecuta explícitamente como `13:13` y sus tres `tmpfs` conservan
esa propiedad. El healthcheck valida la configuración con `squid -k check` y
abre el puerto local 3128 mediante `/dev/tcp`; no depende de Internet ni de
herramientas ausentes. `pinger_enable off` evita solicitar `NET_RAW`, innecesario
para el proxy CONNECT. Se mantienen `read_only`, `no-new-privileges`, la
allowlist cerrada y el log operacional en `stderr`.

La corrección se reprodujo con el digest productivo y las mismas restricciones:
el contenedor quedó healthy, los tres destinos autorizados respondieron CONNECT
200, `example.com` respondió 403 y el consumo observado fue cercano a 14 MiB.
Estos son resultados locales; la salud y el consumo deben volver a medirse en
EC2 después de recrear exclusivamente `saga-https-proxy`.

## Validación local

```bash
cd infra/cdk
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r lambda_src/saga_task/requirements.txt
npm install --prefix .venv/cli --no-audit --no-fund aws-cdk@2.1149.0
JSII_RUNTIME_PACKAGE_CACHE_ROOT=/tmp/jsii-cache \
  .venv/bin/python -m unittest discover -s tests -v

CDK_DEFAULT_ACCOUNT=111122223333 CDK_DEFAULT_REGION=us-east-2 \
AWS_DEFAULT_REGION=us-east-2 AWS_EC2_METADATA_DISABLED=true \
JSII_RUNTIME_PACKAGE_CACHE_ROOT=/tmp/jsii-cache \
  .venv/cli/node_modules/.bin/cdk synth EnergySharkProd-Sagas \
  -c environment=prod -c deploymentScope=sagas --exclusively --no-lookups \
  --quiet --app '.venv/bin/python app.py' -o /tmp/e3-sagas
```

Antes de un despliegue autorizado hay que ejecutar `cdk bootstrap` si la cuenta
no tiene `CDKToolkit`, cargar ambos secretos, instalar los proxies y comprobar
conectividad desde una Lambda de prueba. El despliegue debe nombrar únicamente
`EnergySharkProd-Sagas`, usar `-c environment=prod --exclusively` y proporcionar
`-c deploymentScope=sagas`, además de proporcionar los parámetros de VPC,
subred e IP privada. Después se asocia a EC2 el security group identificado por
el output `SagaProxySecurityGroupId`; no se modifica el grupo existente.

## Orden manual futuro

1. Verificar cuenta/región y ejecutar `cdk bootstrap aws://<cuenta>/us-east-2`.
2. Sintetizar y revisar el diff solo con `environment=prod` y
   `deploymentScope=sagas`.
3. Desplegar únicamente `EnergySharkProd-Sagas` con los parámetros
   `ExistingVpcId`, `ExistingSubnetId` y `ApplicationPrivateIp`.
4. Cargar los dos secretos retenidos y asociar a EC2 el SG de proxies y el
   instance profile, preservando cualquier permiso operativo existente.
5. Definir `E3_EC2_PRIVATE_IP`, levantar solo ambos proxies y validar rutas.
6. Copiar los ARN seller/buyer a Compose, todavía con ambos flags en `false`.
7. Ejecutar una prueba controlada antes de habilitar seller y buyer por separado.

## Rollback

Mantener ambos flags en `false` durante instalación y validación. Ante un fallo,
desactivarlos, detener los proxies y retirar la asociación IAM nueva. No se
elimina el stack mientras existan ejecuciones y no se recrea ni restaura la base
de datos. Los secretos retenidos sobreviven a un eventual retiro del stack.

### Recuperación del primer despliegue fallido

Un stack en `ROLLBACK_COMPLETE` solo admite eliminación. Antes de reintentar:

1. Publicar como versiones predeterminadas las policies corregidas
   `EnergySharkSagasCfnExecution-us-east-2` y
   `EnergySharkCdkBootstrapBoundary-us-east-2`.
2. Guardar eventos, recursos y los 15 nombres físicos de log groups como
   evidencia. `DELETE_SKIPPED` confirma la retención.
3. Verificar por nombre exacto que los dos secretos no existan. Si alguno
   existe, no eliminarlo: revisar su valor y adoptar/importar el recurso antes
   de otro despliegue.
4. Desactivar temporalmente termination protection y eliminar únicamente el
   stack fallido. La boundary permite `DeleteStack` solo para
   `EnergySharkProd-Sagas`.
5. Confirmar `DELETE_COMPLETE`; los log groups retenidos quedarán huérfanos y
   no deben borrarse hasta conservar su evidencia y completar un despliegue
   nuevo exitoso.
6. Repetir synth/diff y desplegar con la VPC
   `vpc-0e7ee77fd065bea62`. Mantener los feature flags apagados.

Los secretos con `DELETE_SKIPPED` pero sin identificador físico no prueban que
exista un recurso administrable. Si la consulta por los dos nombres exactos no
encuentra secretos, no requieren limpieza. Cualquier borrado de log groups
retenidos es una acción manual posterior, usando la lista exacta del intento
fallido.

## Concurrencia de las Lambdas

Las 13 funciones omiten por defecto `ReservedConcurrentExecutions` y comparten
la concurrencia regional. Esto evita reservar 26 ejecuciones en cuentas con
cuota reducida. No se configura cero, porque ese valor bloquearía todas las
invocaciones. Si una cuota futura lo permite, se puede definir un entero
positivo `lambdaReservedConcurrency` en el ambiente correspondiente de
`cdk.json`; antes hay que comprobar la capacidad no reservada de la cuenta.

La concurrencia reservada no era la garantía de serialización: la aceptación,
idempotencia, task tokens y cupos Wallet se coordinan de forma transaccional en
PostgreSQL. Todos los estados que invocan Lambda reintentan
`Lambda.TooManyRequestsException` con backoff acotado; las llamadas Wallet
mantienen su misma clave de idempotencia, el límite compartido de 120 escrituras
por minuto y los deadlines persistidos. Con concurrencia compartida queda el
riesgo operacional de que otras funciones de la cuenta consuman el cupo, por lo
que deben observarse `Throttles`, `ConcurrentExecutions`, duración de sagas y
conexiones a PostgreSQL. Con la cuota actual de diez, la presión máxima efectiva
sobre los proxies y EC2 es menor que las 26 reservas intentadas, pero debe
medirse durante la prueba controlada.

Referencias: [concurrencia reservada de
Lambda](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html)
y [manejo de errores de Step
Functions](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html).

### Recuperación del despliegue preservado en UPDATE_FAILED

No borrar el stack ni editar o eliminar manualmente los dos security groups.
Primero se publica una nueva versión predeterminada de
`EnergySharkCdkBootstrapBoundary-us-east-2`; CfnExecution ya fue actualizado y
autorizó empíricamente el `CreateTags` actual. Verificar que el rol `cfn-exec`
conserva ambas políticas, que los dos SG siguen vacíos y sin tags, y guardar
Events como evidencia.

En una ventana autorizada, la política se actualiza creando una versión
administrada nueva; no se reemplaza ni se separa del rol:

```bash
aws iam create-policy-version \
  --policy-arn arn:aws:iam::521294961974:policy/EnergySharkCdkBootstrapBoundary-us-east-2 \
  --policy-document file://infra/cdk/iam/EnergySharkCdkBootstrapBoundary-us-east-2.json \
  --set-as-default
```

Si ya existen cinco versiones, listar y eliminar primero únicamente una versión
antigua que no sea la predeterminada. No publicar otra versión de CfnExecution:
sus condiciones actuales son las que deben seguir restringiendo la intersección.

En este despliegue **Retry no es la vía recomendada**: ya produjo un error
interno sobre un `Fn::GetAtt` inexistente aunque la plantilla local y la
registrada fueran equivalentes. Usar el change set explícito que CloudFormation
aceptó, con la misma plantilla y parámetros. Antes de ejecutarlo, confirmar que
solo propone 27 `Add` y dos `Modify` con reemplazo para los SG, sin eliminar ni
reemplazar los 47 recursos `CREATE_COMPLETE`.

```bash
aws cloudformation describe-change-set --region us-east-2 \
  --stack-name EnergySharkProd-Sagas --change-set-name <change-set>
aws cloudformation execute-change-set --region us-east-2 \
  --stack-name EnergySharkProd-Sagas --change-set-name <change-set> \
  --disable-rollback
```

CloudFormation conoce los identificadores físicos de los grupos y la política
actualizada permite `DeleteSecurityGroup` durante la fase sin tags. Por tanto,
puede crear los reemplazos y retirar directamente
`sg-077a7ab67cff12560` y `sg-022c1f3241faac14e`; no se requiere borrado manual.
La recuperación anterior ya comprobó que CloudFormation puede eliminar grupos
fallidos sin tags con estos permisos.
Si el change set cambia, si aparece una dependencia inesperada o si la
eliminación falla, detenerse y revisar Events antes de intervenir recursos.
Mantener `--disable-rollback`, los feature flags apagados y la termination
protection activa mientras se completa esta recuperación.

### Recuperación tras el fallo de cuota Lambda

Si el stack conserva 53 recursos `CREATE_COMPLETE`, 13 funciones
`CREATE_FAILED` y diez recursos pendientes, no hay que borrar el stack ni los
recursos completos. Después de integrar esta plantilla, sintetizarla y crear un
change set explícito sobre el stack existente con los mismos parámetros. Antes
de ejecutarlo, comprobar que mantiene los 76 recursos, que las 13 funciones no
incluyen `ReservedConcurrentExecutions` y que no reemplaza los security groups,
secretos, roles ni log groups ya creados. CloudFormation debe reintentar la
creación de las funciones fallidas y continuar con los diez recursos
dependientes; no se requiere borrar Lambdas manualmente si no existe un
identificador físico administrable.

Mantener termination protection, `--disable-rollback` y los feature flags en
`false`. Si el change set propone eliminar o reemplazar alguno de los 53
recursos completos, no ejecutarlo. Guardar Events y revisar la causa antes de
otra intervención. Tras completar, validar métricas de throttling, conectividad
privada, deadlines y ausencia de reservas locales vencidas antes de habilitar
cada rol por separado.

### Recuperación tras el fallo de creación de las máquinas

Las máquinas usan nombres deterministas por ambiente. En producción son
`EnergySharkProd-Sagas-Seller` y `EnergySharkProd-Sagas-Buyer`, compatibles con
el prefijo ya autorizado en CfnExecution y BootstrapBoundary. AWS autoriza la
publicación de versiones y gestión de aliases sobre el ARN de la máquina base;
sus ARN calificados agregan `:N` o `:live`. No se requiere actualizar IAM.

Si el stack conserva 68 recursos `CREATE_COMPLETE`, dos máquinas
`CREATE_FAILED` y seis recursos pendientes, crear otro change set explícito con
la plantilla y parámetros actuales. La comparación contra `42ed028` debe
mostrar los mismos 76 logical IDs y cambios únicamente en `StateMachineName` de
`SellerStateMachine` y `BuyerStateMachine`. No ejecutar el change set si
reemplaza cualquiera de los 68 recursos completos.

CloudFormation puede crear directamente las dos máquinas fallidas con los
nombres corregidos y continuar con sus versiones, aliases, la política de
Connector y el instance profile pendientes. No borrar recursos manualmente.
Mantener termination protection, `--disable-rollback` y los feature flags en
`false`; después comprobar ambos aliases `live`, el instance profile y el
historial de ejecución antes de habilitar un rol en forma controlada.

`StateMachineName` requiere reemplazo si cambia en el futuro. Por eso la
convención debe permanecer estable; cualquier modificación que obligue a
reemplazar una máquina con el mismo nombre requerirá un plan explícito y no debe
resolverse mediante una eliminación improvisada.

Referencias: [recurso CloudFormation de Step
Functions](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-stepfunctions-statemachine.html)
y [autorización de versiones y
aliases](https://docs.aws.amazon.com/step-functions/latest/dg/auth-version-alias.html).

Referencia general: [opciones de fallo de
CloudFormation](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/stack-failure-options.html).
