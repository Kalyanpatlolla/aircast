-- Average pollutant levels in Cincinnati today, all parameters
SELECT
    parameter,
    units,
    ROUND(AVG(value), 3) AS avg_today,
    COUNT(*) AS sample_count
FROM raw_readings
WHERE dt = DATE_FORMAT(CURRENT_DATE, '%Y-%m-%d')
  AND city = 'Cincinnati'
GROUP BY parameter, units
ORDER BY parameter;
