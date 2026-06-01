-- Current PM2.5 readings across all cities, dirtiest first
SELECT
    city,
    value AS pm25_ugm3,
    units,
    measured_at_utc
FROM raw_readings
WHERE dt = DATE_FORMAT(CURRENT_DATE, '%Y-%m-%d')
  AND parameter = 'pm25'
ORDER BY value DESC;
