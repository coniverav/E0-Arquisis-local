\set ON_ERROR_STOP on
\pset pager off

BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '20s';
SET LOCAL TIME ZONE 'UTC';

\echo === Cobertura de ciclos y sagas ===
SELECT now() AS snapshot_utc,
       count(*) FILTER (WHERE market_closes_at + interval '60 seconds' <= now()) AS cycles_past_limit,
       count(*) FILTER (WHERE market_closes_at + interval '60 seconds' <= now()
                          AND closed_at IS NULL) AS cycles_past_limit_without_scheduler_close,
       (SELECT count(*) FROM saga_executions s LEFT JOIN cycles c USING (cycle_id)
         WHERE c.market_closes_at IS NULL) AS sagas_without_protocol_close
FROM cycles;

\echo === E3-080 | Estado, causa persistida y duración por cycleId ===
WITH measured AS (
    SELECT c.cycle_id, s.role, s.status, s.created_at, s.terminal_at,
           c.market_closes_at + interval '60 seconds' AS deadline,
           o.status AS dispatch_status, o.last_error AS dispatch_error,
           coalesce(o.execution_arn, s.execution_arn) AS execution_arn
    FROM saga_executions s JOIN cycles c USING (cycle_id)
    LEFT JOIN LATERAL (
        SELECT status, last_error, execution_arn
        FROM outbound_messages
        WHERE delivery_kind = 'STEP_FUNCTIONS' AND message_type = 'SAGA_START' AND idpk = s.idpk
        ORDER BY id DESC
        LIMIT 1
    ) o ON true
    WHERE c.market_closes_at + interval '60 seconds' <= now()
), classified AS (
    SELECT *, CASE
               WHEN status NOT IN ('SETTLED','REJECTED','COMPENSATED','TIMED_OUT','FAILED')
                   THEN 'ABIERTA_FUERA_DE_PLAZO'
               WHEN terminal_at IS NULL THEN 'TERMINAL_SIN_FECHA'
               WHEN terminal_at > deadline THEN 'TERMINAL_TARDIA'
               ELSE 'TERMINAL_EN_PLAZO'
           END AS result,
           CASE
               WHEN status = 'PENDING_START' AND dispatch_status = 'STARTED' AND execution_arn IS NOT NULL
                   THEN 'Inicio confirmado en outbox sin cierre local'
               WHEN dispatch_error = 'SAGA_START_EXPIRED_NOT_STARTED'
                   THEN 'Inicio vencido: dos consultas AWS sin ejecución'
               WHEN dispatch_error = 'SAGA_EXECUTION_NOT_FOUND_AFTER_TIMEOUT'
                   THEN 'Inicio vencido: primera consulta AWS sin ejecución'
               WHEN status = 'PENDING_START' AND dispatch_status = 'FAILED'
                   THEN 'Fallo de despacho registrado en outbox'
               WHEN status = 'TIMED_OUT' THEN 'Timeout local registrado'
               WHEN status IN ('SETTLED','REJECTED','COMPENSATED','FAILED') AND terminal_at IS NOT NULL
                   THEN 'Resultado terminal registrado'
               ELSE 'Causa no demostrable con los registros consultados'
           END AS evidence
    FROM measured
)
SELECT CASE WHEN grouping(cycle_id) = 1 THEN 'TOTAL' ELSE cycle_id END AS "cycleId",
       role, status, result, evidence, count(*) AS sagas,
       round(min(extract(epoch FROM terminal_at - created_at)), 2) AS min_duration_s,
       round(max(extract(epoch FROM terminal_at - created_at)), 2) AS max_duration_s,
       round(max(extract(epoch FROM coalesce(terminal_at, now()) - deadline))
           FILTER (WHERE result IN ('ABIERTA_FUERA_DE_PLAZO','TERMINAL_TARDIA')), 2) AS max_delay_s
FROM classified
GROUP BY GROUPING SETS ((cycle_id, role, status, result, evidence), (role, status, result, evidence))
ORDER BY grouping(cycle_id) DESC, cycle_id, role, status, result, evidence;

\echo === E3-081 | Reservas locales al cierre y al momento de la consulta ===
WITH reservations AS (
    SELECT o.cycle_id, r.status, r.created_at, r.released_at, c.market_closes_at,
           CASE WHEN r.status = 'RELEASED' THEN r.released_at
                WHEN r.status = 'COMMITTED' THEN sw.settled_at END AS hold_end,
           s.idpk IS NOT NULL AS has_saga
    FROM offer_reservations r
    JOIN market_offers o ON o.offer_id = r.offer_id AND o.is_local
    JOIN cycles c ON c.cycle_id = o.cycle_id AND c.market_closes_at <= now()
    LEFT JOIN swap_records sw ON sw.idpk = r.bid_idpk AND sw.role = 'PROPOSER'
    LEFT JOIN saga_executions s ON s.idpk = r.bid_idpk
)
SELECT CASE WHEN grouping(cycle_id) = 1 THEN 'TOTAL' ELSE cycle_id END AS "cycleId",
       count(*) AS reservations,
       count(*) FILTER (WHERE created_at <= market_closes_at AND
           ((status = 'HOLD' AND released_at IS NULL) OR hold_end > market_closes_at)) AS hold_at_close,
       count(*) FILTER (WHERE created_at <= market_closes_at AND
           status IN ('RELEASED', 'COMMITTED') AND hold_end IS NULL) AS unknown_at_close,
       count(*) FILTER (WHERE status = 'HOLD' AND released_at IS NULL) AS hold_at_snapshot,
       count(*) FILTER (WHERE status = 'HOLD' AND released_at IS NULL AND NOT has_saga) AS hold_without_saga,
       count(*) FILTER (WHERE created_at <= market_closes_at AND status = 'RELEASED'
           AND released_at > market_closes_at) AS late_releases
FROM reservations
GROUP BY GROUPING SETS ((cycle_id), ())
HAVING grouping(cycle_id) = 1 OR count(*) FILTER (
    WHERE (created_at <= market_closes_at AND (hold_end > market_closes_at OR hold_end IS NULL))
       OR (status = 'HOLD' AND released_at IS NULL)) > 0
ORDER BY grouping(cycle_id) DESC, cycle_id;

\echo === E3-081 | Unicidad local de los inicios ===
SELECT count(*) AS saga_rows, count(DISTINCT idpk) AS distinct_idpks,
       count(*) - count(DISTINCT idpk) AS extra_rows_for_same_idpk
FROM saga_executions;

ROLLBACK;
