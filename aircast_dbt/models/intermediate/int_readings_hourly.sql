{{
  config(
    materialized='view'
  )
}}

-- Hourly time series per (city, parameter).
-- - Aggregates readings to the hour boundary (most stations report hourly anyway)
-- - Averages when multiple sensors at the same station measure the same pollutant
-- - One row per (city, parameter, hour) — clean grain for time-series analysis

with hourly as (

    select
        city,
        country,
        parameter,
        units,
        date_trunc('hour', measured_at)  as hour_utc,
        avg(value)                       as avg_value,
        min(value)                       as min_value,
        max(value)                       as max_value,
        count(*)                         as reading_count
    from {{ ref('stg_readings') }}
    group by
        city,
        country,
        parameter,
        units,
        date_trunc('hour', measured_at)

)

select
    city,
    country,
    parameter,
    units,
    hour_utc,
    avg_value,
    min_value,
    max_value,
    reading_count
from hourly