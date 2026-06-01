-- All readings ingested in the last 15 minutes
SELECT
    city,
    parameter,
    value,
    units,
    measured_at_utc,
    ingested_at_utc
FROM raw_readings
WHERE dt = DATE_FORMAT(CURRENT_DATE, '%Y-%m-%d')
  AND from_iso8601_timestamp(ingested_at_utc) > CURRENT_TIMESTAMP - INTERVAL '15' MINUTE
ORDER BY ingested_at_utc DESC
LIMIT 20;
