# EnergyShark - Entrega 2 ⚡🦈

El contexto compartido y los contratos v3.0.2 del grupo están en [`Arquisis-G10-Contracts/agents.md`](https://github.com/VicenteIgnacioSotoGonzalez/Arquisis-G10-Contracts/blob/develop/agents.md). `master/tests/contracts/v3` conserva sólo el subconjunto de schemas necesario para pruebas locales sin red; no participa en producción.

## Arquitectura y despliegue

La Entrega 1 separa la aplicación frontend de la API backend. El frontend se distribuye mediante Amazon S3 y CloudFront, la API se publica mediante API Gateway, que se integra con el backend desplegado en EC2.

**Distribución del frontend:**

```text
Usuario
  ↓
https://app.energyshark-g10.tech
  ↓
Amazon CloudFront
  ↓
Amazon S3 (build de la SPA React)
```

**Consumo de la API:**

```text
SPA React
  ├── Auth0 (login y obtención de JWT cuando corresponde)
  ↓
https://api.energyshark-g10.tech
  ↓
AWS API Gateway (CORS y JWT Authorizer en rutas protegidas)
  ↓
Nginx (proxy inverso en EC2)
  ↓
Docker Compose
  ├── master / master2 (FastAPI)
  ├── cycle-scheduler
  ├── connector ↔ RabbitMQ externo
  ├── migrate
  └── db (PostgreSQL)
```

Las imágenes propias utilizadas en producción son construidas fuera de EC2, publicadas en Amazon ECR y posteriormente descargadas por la instancia mediante `docker-compose.prod.yml`.

La observabilidad se realiza con New Relic:

```text
master / master2
   ↓
New Relic APM
EC2 + Docker
   ↓
New Relic Infrastructure
```

---

## Servicios principales

| Servicio | Responsabilidad |

|---|---|

| `db` | PostgreSQL compartido por las instancias del backend. |

| `migrate` | Ejecuta `alembic upgrade head` antes de iniciar la API. |

| `master` | Primera instancia de FastAPI. |

| `master2` | Segunda instancia de FastAPI. |

| `cycle-scheduler` | Worker encargado del procesamiento temporal de ciclos. |

| `connector` | Consume RabbitMQ y comunica los mensajes con el backend. |

| `newrelic-infra` | Monitorea la infraestructura EC2 y los contenedores Docker. |

---

## Variables de entorno

El repositorio incluye un archivo `.env.example` que documenta las variables necesarias para ejecutar la aplicación.

Para crear la configuración local:

```bash
cp .env.example .env
```

Luego se deben completar en `.env` los valores correspondientes al ambiente local.

El archivo `.env` puede contener credenciales y configuración privada, por lo que no debe versionarse. El archivo `.env.example` sí se mantiene en el repositorio y debe contener únicamente nombres de variables, valores públicos de referencia o placeholders.

Entre las variables productivas se encuentran:

```text
POSTGRES_DB
POSTGRES_USER
POSTGRES_PASSWORD
DATABASE_URL
RABBITMQ_URL
RABBITMQ_QUEUE
RABBITMQ_OUTBOUND_EXCHANGE
RABBITMQ_CENTRAL_ROUTING_KEY
RABBITMQ_MARKET_QUEUE
RABBITMQ_MARKET_EXCHANGE
CITY_ID
WALLET_BASE_URL
WALLET_JWKS_URL
WALLET_API_KEY
AUTH_JWKS_URL
AUTH_AUDIENCE
AUTH_ISSUER
CORS_ALLOWED_ORIGINS
ECR_REPOSITORY
IMAGE_TAG
NEW_RELIC_LICENSE_KEY
NEW_RELIC_APP_NAME
NEW_RELIC_MONITOR_MODE
NEW_RELIC_LOG
NEW_RELIC_INFRA_DISPLAY_NAME
```

### Topología e identidad asignadas a KLD

| Uso | Valor asignado / variable |
| --- | --- |
| Ciudad | `KLD` (King's Landing), `CITY_ID`. |
| Broker | `broker.iic2173.org:5671`, AMQPS/TLS, virtual host `energy`; usuario `city.KLD`. `RABBITMQ_URL` incluye la contraseña privada como parte de la URL. |
| Cola dirigida | `city.KLD.q`, variable heredada `RABBITMQ_QUEUE`. Recibe mensajes de central, wallet y otras ciudades. |
| Cola de mercado | `market.KLD`, nueva `RABBITMQ_MARKET_QUEUE`. Recibe ofertas y `market-closed`; el feed no lleva ACK de **protocolo**. |
| Mensajes dirigidos | Exchange `energy.x`, `RABBITMQ_OUTBOUND_EXCHANGE`; routing propio `city.KLD`, routing a central `central` (`RABBITMQ_CENTRAL_ROUTING_KEY`) y a otra ciudad `city.{CODE}`. |
| Ofertas | Exchange `market`, `RABBITMQ_MARKET_EXCHANGE`; única routing key de publicación permitida `market.offer.KLD`. La implementación futura deberá derivarla de `CITY_ID`; no hay variable adicional en el ejemplo. |
| Identidad de publicación | La propiedad **AMQP** `user_id` debe ser `city.KLD`, igual al usuario autenticado y coherente con `cityId: "KLD"` del cuerpo. No es nombre de cola ni campo JSON. |
| Wallet REST y JWKS | En AWS, `WALLET_BASE_URL=https://wallet.iic2173.org/v1` apunta a los endpoints REST y `WALLET_JWKS_URL=https://wallet.iic2173.org/.well-known/jwks.json` a las llaves de firma fuera de `/v1`. `.env.example` conserva un host de mock para desarrollo. `WALLET_API_KEY` es privada y solo llega al backend como `X-Api-Key`; nunca al frontend ni a `VITE_*`. |

## Ejecución local

EnergyShark se encuentra dividido en dos repositorios independientes:

- Backend: `E0-Arquisis-local`
- Frontend: `Arquisis-G10-Frontend`

Para ejecutar la aplicación completa en ambiente local se deben levantar ambos repositorios.

### Requisitos previos

Se requiere contar con:

- Git
- Docker
- Docker Compose
- Node.js
- npm
- Configuración y credenciales requeridas para RabbitMQ
- Configuración de Auth0 utilizada por el proyecto

La instalación de las herramientas principales puede comprobarse mediante:

```bash
git --version
docker --version
docker compose version
node --version
npm --version
```

### Backend

Desde la raíz del repositorio backend:

```bash
cd ~/E0-Arquisis-local
```

Crear el archivo de configuración local a partir del ejemplo versionado:

```bash
cp .env.example .env
```

Luego se deben completar en `.env` los valores requeridos para el ambiente local.

El archivo `.env` no debe agregarse al repositorio.

Para levantar los servicios:

```bash
docker compose down --remove-orphans
docker compose up -d --build
docker compose ps -a
```

El ambiente local utiliza `docker-compose.yml`, que construye las imágenes directamente desde el código fuente.

Los principales servicios son:

```text
db
migrate
master
master2
cycle-scheduler
connector
```

Para comprobar que el backend esté disponible:

```bash
curl http://localhost:8001/health
```

La respuesta esperada es similar a:

```json
{
  "status": "ok",
  "instance": "master"
}
```

También se puede comprobar la API consultando los ciclos:

```bash
curl http://localhost:8001/cycles
```

Para revisar los logs de los principales servicios:

```bash
docker compose logs -f master
```

```bash
docker compose logs -f connector
```

```bash
docker compose logs -f cycle-scheduler
```

### Frontend

En una segunda terminal, ingresar al repositorio frontend:

```bash
cd ~/Arquisis-G10-Frontend
```

Crear la configuración local a partir del archivo de ejemplo:

```bash
cp .env.example .env
```

Para desarrollo local, la URL de la API debe apuntar al backend local:

```env
VITE_API_URL=http://localhost:8001
```

Las demás variables requeridas por el frontend deben completarse siguiendo `.env.example`.

Las variables `VITE_*` quedan incorporadas al bundle generado por Vite, por lo que no deben utilizarse para almacenar secretos.

Instalar las dependencias:

```bash
npm ci
```

Levantar el frontend:

```bash
npm run dev -- --port 5173 --strictPort
```

La SPA queda disponible en:

```text
http://localhost:5173
```

El origen `http://localhost:5173` debe encontrarse permitido por la configuración CORS del backend y por la configuración de Auth0 utilizada para desarrollo local.

### Verificación de la aplicación completa

Con backend y frontend ejecutándose:

1. Abrir `http://localhost:5173`.
2. Iniciar sesión mediante Auth0 cuando corresponda.
3. Verificar que el historial de ciclos cargue información desde la API.
4. Abrir el detalle de un ciclo y revisar su ledger.
5. Acceder a la vista de conectividad.
6. Revisar las negociaciones voluntarias.
7. Revisar la vista de anomalías.

El frontend local consume la API disponible en:

```text
http://localhost:8001
```

Las herramientas de desarrollo del navegador, especialmente la pestaña `Network`, pueden utilizarse para comprobar las solicitudes realizadas a la API.

### Detener el ambiente local

Para detener el frontend:

```text
Ctrl+C
```

Para detener los servicios del backend:

```bash
cd ~/E0-Arquisis-local
docker compose down
```

---


## Pruebas

Para ejecutar la suite completa:

```bash
cd ~/E0-Arquisis-local
docker compose down --remove-orphans
docker compose up -d --build
docker compose ps -a
docker compose exec master python -m pytest -v
```

También se puede ejecutar la suite utilizando un contenedor efímero:

```bash
docker compose build master
docker compose run --rm master pytest -q
```

La suite actual contiene 128 pruebas.

Para ejecutar un archivo de pruebas específico:

```bash
docker compose exec master \\
python -m pytest tests/test_xxxxxxxxxxxxxxx.py -v
```

---

## Docker Compose de producción
El repositorio mantiene dos configuraciones separadas:

```text
docker-compose.yml
→ desarrollo/local
→ utiliza build:
docker-compose.prod.yml
→ producción
→ utiliza imágenes publicadas en ECR
```

El compose productivo no construye el backend dentro de EC2.

**Importante:** en la EC2 utilizar siempre `docker compose -f docker-compose.prod.yml ...`. Ejecutar `docker compose up -d` sin `-f` toma el compose local y puede recrear contenedores productivos con imágenes o comandos incorrectos. El compose productivo es autónomo; no debe combinarse con el compose local salvo que se rediseñe explícitamente como override.

`master`, `master2`, `migrate` y `cycle-scheduler` utilizan:

```text
${ECR_REPOSITORY}:api-${IMAGE_TAG}
```

Mientras que `connector` utiliza:

```text
${ECR_REPOSITORY}:connector-${IMAGE_TAG}
```

PostgreSQL utiliza directamente:

```text
postgres:16-alpine
```

Para validar la configuración sin levantar servicios:

```bash
docker compose -f docker-compose.prod.yml config
```

Para listar las imágenes resueltas:

```bash
docker compose -f docker-compose.prod.yml config --images
```

---

## Amazon ECR

Región utilizada:

```text
us-east-2
```

Repositorio ECR:

```text
521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend
```

Se utilizan tags asociados al commit desplegado:

```text
api-<sha>
connector-<sha>
```

Ejemplo:

```text
api-d903317
connector-d903317
```

### Autenticación en ECR
```bash
aws ecr get-login-password --region us-east-2 \\
  | docker login \\
    --username AWS \\
    --password-stdin \\
    521294961974.dkr.ecr.us-east-2.amazonaws.com
```

### Build de las imágenes
```bash
TAG=$(git rev-parse --short=12 HEAD)
docker build \\
  --platform linux/amd64 \\
  -t 521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend:api-$TAG \\
  ./master
```

```bash
docker build \\
  --platform linux/amd64 \\
  -t 521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend:connector-$TAG \\
  ./connector
```

### Push a ECR
```bash
docker push \\
  521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend:api-$TAG
```

```bash
docker push \\
  521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend:connector-$TAG
```

Para comprobar las imágenes:

```bash
aws ecr describe-images \\
  --repository-name energyshark-backend \\
  --region us-east-2 \\
  --output json
```

---

## Despliegue en EC2

La aplicación productiva se ejecuta en una instancia EC2 en `us-east-2`.

IP pública utilizada actualmente:

```text
3.142.27.156
```

El repositorio se encuentra en:

```text
/opt/energyshark
```

El `.env` productivo se encuentra únicamente en la instancia y no está versionado.

### Actualizar el código
```bash
cd /opt/energyshark
git checkout develop
git pull --ff-only origin develop
```

### Seleccionar versión
En `.env`:

```text
ECR_REPOSITORY=521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend
IMAGE_TAG=<sha>
```

### Descargar imágenes
```bash
docker compose -f docker-compose.prod.yml pull
```

### Levantar el stack
```bash
docker compose -f docker-compose.prod.yml up -d
```

### Revisar estado
```bash
docker compose -f docker-compose.prod.yml ps -a
```

Para verificar qué imagen está utilizando una instancia:

```bash
docker inspect master --format '{{.Config.Image}}'
```

Debe mostrar una imagen proveniente de ECR, por ejemplo:

```text
521294961974.dkr.ecr.us-east-2.amazonaws.com/energyshark-backend:api-<sha>
```

---

## API pública

La API productiva está disponible mediante:

```text
https://api.energyshark-g10.tech
```

La API se encuentra detrás de AWS API Gateway.

API Gateway:

```text
API ID: ayv7o6rl9l
Región: us-east-2
Stage: $default
```

Las rutas públicas expuestas son:

```text
GET /health
GET /cycles
GET /cycles/{cycle_id}
GET /connectivity
GET /audit/anomalies
```

Las rutas de negociaciones requieren autenticación:

```text
GET  /negotiations
GET  /negotiations/{negotiation_id}
POST /negotiations
```

No se exponen mediante API Gateway las rutas internas del backend.

Para comprobar la API:

```bash
curl -i https://api.energyshark-g10.tech/health
```

```bash
curl -i https://api.energyshark-g10.tech/cycles
```

---

## Auth0

La autenticación utiliza Auth0 con tokens JWT y llaves públicas JWKS. API Gateway utiliza un JWT Authorizer para proteger las operaciones de negociaciones.

```text
Issuer:   https://dev-rz37e3yw6i3fn2bn.us.auth0.com/
Audience: https://arquisis-e1-api/
JWKS:     https://dev-rz37e3yw6i3fn2bn.us.auth0.com/.well-known/jwks.json
```

Las solicitudes autenticadas envían:

```http
Authorization: Bearer <access_token>
```

**Nuevo origen del frontend:** `https://app.energyshark-g10.tech`.

---

## CORS

API Gateway administra CORS para la API pública. Los orígenes que deben permanecer configurados son:

```text
https://energyshark-g10.tech
https://d9yjiq237jfab.cloudfront.net
https://app.energyshark-g10.tech
```

Configuración utilizada:

| Parámetro | Valor |
|---|---|
| Allowed methods | `GET`, `POST`, `OPTIONS` |
| Allowed headers | `authorization`, `content-type` |
| Allow credentials | `No` |
| Max age | `300` segundos |

Una forma de verificar el preflight es:

```bash
curl -i -X OPTIONS 'https://api.energyshark-g10.tech/negotiations' \
  -H 'Origin: https://app.energyshark-g10.tech' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: authorization,content-type'
```

Se espera que la respuesta incluya el encabezado `access-control-allow-origin` correspondiente al nuevo dominio y los métodos/cabeceras autorizados. El preflight se había observado con código `204` desde el origen anterior.

---

## Frontend desplegado

El frontend se mantiene en un repositorio independiente. El build estático se almacena en S3 y se entrega mediante CloudFront con HTTPS.

**URL pública personalizada:** https://app.energyshark-g10.tech

**URL original de CloudFront (conservada):** https://d9yjiq237jfab.cloudfront.net

| Recurso | Configuración |
|---|---|
| Bucket S3 | `energyshark-g10-frontend` |
| Distribución CloudFront | `EFUBNHG9ZB6SV` |
| Dominio CloudFront | `d9yjiq237jfab.cloudfront.net` |
| Alias de frontend | `app.energyshark-g10.tech` |
| API pública consumida | `https://api.energyshark-g10.tech` |

El bucket funciona como origen privado de CloudFront; no se requiere habilitar S3 Static Website Hosting público. Se mantienen el objeto raíz `index.html` y el comportamiento SPA que sirve `index.html` para rutas no encontradas.

### Dominio propio y certificado HTTPS

El dominio `energyshark-g10.tech` se administra en get.tech. Para el frontend:

1. Se solicitó en AWS Certificate Manager (ACM), región **`us-east-1` (Norte de Virginia)**, un certificado público para `app.energyshark-g10.tech`.
2. Se agregó el CNAME de validación DNS generado por ACM y el certificado pasó a estado **Issued**.
3. Se agregó `app.energyshark-g10.tech` como *Alternate domain name (CNAME)* en la distribución CloudFront existente y se seleccionó ese certificado.
4. Se creó en el proveedor DNS el CNAME `app` → `d9yjiq237jfab.cloudfront.net`.
5. Se comprobó la resolución DNS y la carga de la SPA mediante HTTPS desde el nuevo dominio.

El CNAME de validación de ACM debe conservarse para las renovaciones automáticas del certificado. El dominio alternativo apunta a la **misma distribución CloudFront**, sin crear un segundo bucket ni desplegar una segunda SPA.

### Integración con API Gateway y Auth0

Cambiar el dominio desde el que se sirve la SPA cambia el encabezado `Origin` del navegador. Por eso se añadió `https://app.energyshark-g10.tech` a los orígenes CORS de API Gateway. También se debe autorizar el nuevo origen en los tres campos de configuración SPA de Auth0 indicados en la sección anterior.

El frontend sigue llamando a `https://api.energyshark-g10.tech`. No se modifica la URL de la API, el authorizer, el backend, ECR ni EC2.

---

## New Relic APM

Las instancias HTTP `master` y `master2` están instrumentadas mediante el agente Python de New Relic.

En producción Uvicorn se inicia mediante:

```text
newrelic-admin run-program uvicorn
```

La configuración se entrega mediante variables de entorno:

```text
NEW_RELIC_LICENSE_KEY
NEW_RELIC_APP_NAME
NEW_RELIC_MONITOR_MODE
NEW_RELIC_LOG
```

La license key real no se versiona.

La aplicación aparece en New Relic como:

```text
EnergyShark Backend
```

En New Relic APM se pueden comprobar transacciones como:

```text
app.main:health
app.routers.cycles:list_cycles
app.routers.connectivity:get_connectivity
```

Esto permite verificar que requests reales están siendo recibidas y monitoreadas por APM.

---

## New Relic Infrastructure

El monitoreo de infraestructura se ejecuta como un servicio adicional de Docker Compose:

```text
newrelic-infra
```

Imagen:

```text
newrelic/infrastructure:latest
```

El agente observa el host EC2 y los contenedores Docker.

Para comprobar que está ejecutándose:

```bash
docker compose -f docker-compose.prod.yml ps newrelic-infra
```

Para revisar sus logs:

```bash
docker logs newrelic-infra --tail 100
```

Una inicialización correcta incluye mensajes similares a:

```text
New Relic infrastructure agent is running.
docker sampler enabled
connect got id
```

En New Relic Infrastructure el host aparece como:

```text
EnergyShark EC2
```

y reporta, entre otras métricas:

```text
CPU
memoria
almacenamiento
utilización de disco
contenedores Docker
```

## Cambios E1 v2 — 2026-10-07

El presupuesto se arrastra entre ciclos mediante asientos trazables, sin trasladar energía. Negociaciones y pagos conservan la correlación entre reintentos. Los reportes requieren apertura central y periodo de cierre; admiten correcciones, esperan hasta opensAt y no se reenvían después de vencer. Publicación y ACK no acreditan aceptación central.

Aplicar `alembic upgrade head` antes del código nuevo (`f210v2reports`). El downgrade se bloquea si perdería correcciones. Probar el arrastre sobre una copia histórica: usa validUntil, conserva asientos y rechaza fechas ambiguas. No modifica reportes históricos ni descuenta penalty nuevamente.

`.env.example` usa la cola observada `city.KLD.q`. El usuario AMQP sigue siendo `city.KLD`; cola e identidad son propiedades distintas. `distance-table` admite sender central, cityId ausente/null y cycleId opcional, conforme a la evidencia productiva informada.

### E2-061 · Panel y alertas wallet/broker

La definición de New Relic y las instrucciones de publicación se encuentran en
[`docs/observability/E2-061-alertas-panel-wallet-broker.md`](docs/observability/E2-061-alertas-panel-wallet-broker.md).
El comando `python tools/newrelic_e2061.py --account-id NUMERO` genera un
**dry-run sin red**. Las alertas y el dashboard sólo se crean en la cuenta con
`--apply` y una user API key válida.
