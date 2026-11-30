# Despliegue funcional E3 sobre el nodo E2

## Alcance y estado previo

Este procedimiento actualiza las imágenes y el esquema del nodo sin recrear
PostgreSQL, los proxies ni la infraestructura E2. El punto de partida observado
es `e2073directoffer`; el objetivo es `e3054ssealerts`. Los siete flags E3 deben
permanecer en `false` durante la migración y el primer arranque.

El Compose productivo entrega los flags de saga a API y scheduler; los flags de
relay a Connector; y los flags de reportes/ofertas a `master` y `master2`, que
son quienes atienden los claims. Todos usan `false` como valor predeterminado.

## Compatibilidad de las migraciones

Desde E2 se aplican nueve revisiones:

| Revisión | Cambio | Compatibilidad E2 |
|---|---|---|
| `e3026outboxclaims` | Columnas, índices y guard de inmutabilidad del outbox | Las filas antiguas reciben `BROKER`; el guard permite estado, intentos y leases, pero no reescribir identidad/envelope. |
| `e3016sagatokens` | Ejecuciones y task tokens | Tablas nuevas. |
| `e3030relayarn` | ARN confirmado en outbox | Columna nullable e índice parcial. |
| `e3mergesagarelay` | Unión de ramas Alembic | Sin DDL. |
| `e3047callbacks` | Lease de callbacks | Columnas nullable e índice. |
| `e3032ssefeed` | Feed, cursor y triggers sobre inbox/outbox/conciliación | No reprocesa filas antiguas; captura DML nuevo. |
| `e3033ssequeue` | Proyección SSE no bloqueante | Reemplaza el append al cursor por staging transaccional. |
| `e3034ssereplay` | Revocaciones de acceso | Tabla nueva. |
| `e3054ssealerts` | Alertas y transiciones de saga | Tabla, índice y trigger sobre la tabla E3 de sagas. |

La prueba aislada partió en `e2073directoffer`, conservó filas E2, llegó a
`e3054ssealerts` y permitió al código de `fbfddc72a26a` insertar y publicar
mensajes `BROKER`; el trigger SSE generó staging sin bloquear la operación.
Para evitar que `e3032ssefeed` sea visible antes de su reemplazo no bloqueante,
se detienen todos los escritores durante `upgrade head`.

No se autoriza rollback de esquema: `e3033ssequeue` y `e3054ssealerts` lo
bloquean, y otras revisiones rehúsan destruir datos SSE o intenciones de saga.
Además, `alembic check` detecta que las tablas SSE creadas con SQL y el índice
de claims no están representados en `SQLModel.metadata`. Esto no impide el
upgrade ni la operación por SQL explícito, pero debe corregirse antes de usar
autogenerate como gate o generar otra migración.

## Construcción y respaldo

Construir fuera de EC2 desde el commit aprobado, usando el tag de 12 caracteres
documentado en el README, publicar `api-$TAG` y `connector-$TAG`, y comprobar
ambos tags en ECR. En EC2, antes de cambiar `.env`:

```bash
cd /opt/energyshark
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup_dir="$HOME/energyshark-backups/$stamp"
mkdir -p "$backup_dir"
cp .env "$backup_dir/env.backup"
docker compose -f docker-compose.prod.yml config > "$backup_dir/compose.rendered.yml"
docker inspect master master2 connector cycle-scheduler > "$backup_dir/containers.json"
docker compose -f docker-compose.prod.yml exec -T db sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "$backup_dir/energyshark.dump"
pg_restore --list "$backup_dir/energyshark.dump" >/dev/null
sha256sum "$backup_dir/energyshark.dump" > "$backup_dir/energyshark.dump.sha256"
docker compose -f docker-compose.prod.yml exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select version_num from alembic_version"'
```

El respaldo contiene datos y debe permanecer fuera de Git, con acceso
restringido. Confirmar espacio en disco antes de generarlo.

## Migración y actualización

1. Dejar los siete flags en `false`, configurar los dos ARN `:live` y cambiar
   únicamente `IMAGE_TAG` al commit nuevo.
2. Descargar las imágenes antes de detener servicios.
3. Detener escritores E2, migrar con la imagen nueva y validar el head.
4. Arrancar API y scheduler; verificar salud y consultas de solo lectura.
5. Arrancar Connector al final y comprobar ambas colas, outbox y logs.

```bash
cd /opt/energyshark
docker compose -f docker-compose.prod.yml pull master master2 migrate cycle-scheduler connector
docker compose -f docker-compose.prod.yml stop connector cycle-scheduler master master2
docker compose -f docker-compose.prod.yml run --rm --no-deps migrate alembic upgrade head
docker compose -f docker-compose.prod.yml run --rm --no-deps migrate alembic current
docker compose -f docker-compose.prod.yml up -d --no-deps master master2 cycle-scheduler
docker compose -f docker-compose.prod.yml ps -a
curl -fsS http://127.0.0.1:8001/health
curl -fsS http://127.0.0.1:8002/health
docker compose -f docker-compose.prod.yml up -d --no-deps connector
docker compose -f docker-compose.prod.yml ps -a
docker compose -f docker-compose.prod.yml logs --since=10m master master2 cycle-scheduler connector
```

Verificar además que las imágenes resueltas contienen el tag nuevo, que
PostgreSQL conserva conteos representativos, que no hay errores de triggers y
que HAProxy/Squid continúan healthy. No ejecutar `docker compose up -d` sobre
todo el stack: podría recrear recursos E2 que no participan del corte.

## API y SSE

Las 29 rutas HTTP existentes permanecen detrás del API Gateway HTTP v2 y no
cambian con estas migraciones. `GET /events/stream` y `POST /events/search` no
forman parte de esa tabla: el streaming usa el virtual host Nginx dedicado de
`nginx/sse.conf.template`, porque la HTTP API actual no ofrece el modo de
streaming requerido. Antes de declarar SSE productivo se deben validar DNS,
certificado, scope `read:events`, CORS, heartbeat y reconexión con
`Last-Event-ID`. La API HTTP existente no debe modificarse durante este corte.

## Activación gradual

Después de observar E2 estable con el esquema E3:

1. Activar juntos `E3_BROKER_OUTBOX_RELAY_ENABLED`,
   `E3_CYCLE_REPORTS_OUTBOX_ENABLED` y `E3_OWN_OFFERS_OUTBOX_ENABLED`, recreando
   `master`, `master2` y `connector`. El modo del Connector es excluyente, y
   los filtros de Master evitan que dispatcher E2 y relay reclamen la misma fila.
2. Activar `E3_SAGA_OUTBOX_RELAY_ENABLED` y
   `E3_BUYER_CALLBACK_RELAY_ENABLED` en Connector (nombre histórico; procesa
   callbacks buyer y seller); sin roles activos no generan
   operaciones económicas.
3. Activar primero `E3_SELLER_SAGA_ENABLED`, observar una ejecución terminal y
   reservas; luego activar `E3_BUYER_SAGA_ENABLED`. Recrear API y scheduler al
   cambiar flags de rol.

En cada etapa comprobar claims vencidos, duplicados, reservas, ejecuciones
Standard, callbacks, ledger, Wallet y límites de cuota antes de avanzar.

## Rollback

Antes de activar sagas, se puede volver a las imágenes E2 conservando el esquema
E3: la prueba aislada validó health, inserción y publicación E2. Detener primero
los cuatro escritores, restaurar el `IMAGE_TAG` anterior y reiniciarlos en el
mismo orden. No ejecutar downgrade Alembic.

Después de crear filas `STEP_FUNCTIONS`, el rollback seguro es **forward**:
mantener la imagen E3 y apagar primero los flags de rol, luego callbacks/saga y
finalmente el corte del broker, esperando o recuperando leases con la lógica
actual. La imagen E2 no filtra `delivery_kind` y podría intentar publicar una
intención `SAGA_START` como AMQP. Restaurar el dump es una operación destructiva
de último recurso, con outage y aprobación explícita; nunca debe hacerse encima
de la base activa ni para resolver solamente un fallo de contenedor.
