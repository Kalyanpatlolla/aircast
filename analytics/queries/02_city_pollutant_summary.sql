-- Avg / min / max per (city, pollutant) for today
SELECT
    city,
    parameter,
    ROUND(AVG(value), 3) AS avg_value,
    ROUND(MIN(value), 3) AS min_value,
    ROUND(MAX(value), 3) AS max_value,
    COUNT(*) AS readings
FROM raw_readings
WHERE dt = DATE_FORMAT(CURRENT_DATE, '%Y-%m-%d')
  AND parameter IN ('pm25', 'pm10', 'no2', 'o3')
GROUP BY city, parameter
ORDER BY city, parameter;
