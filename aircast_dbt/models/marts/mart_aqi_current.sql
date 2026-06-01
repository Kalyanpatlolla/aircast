{{
  config(
    materialized='table'
  )
}}

-- Latest reading per (city, parameter), with EPA AQI category attached.
-- One row per (city, parameter) — this is the "current air quality" mart.
-- Materialized as a TABLE for fast dashboard reads.

with latest_per_sensor as (

    select
        city,
        country,
        parameter,
        units,
        hour_utc,
        avg_value,
        row_number() over (
            partition by city, parameter
            order by hour_utc desc
        ) as rn
    from {{ ref('int_readings_hourly') }}

),

current_readings as (

    select
        city,
        country,
        parameter,
        units,
        hour_utc      as last_measured_at,
        avg_value     as value
    from latest_per_sensor
    where rn = 1

)

select
    city,
    country,
    parameter,
    units,
    last_measured_at,
    value,

    -- EPA-style AQI category, computed per pollutant.
    -- Thresholds simplified for clarity; real AQI uses break-point tables.
    case
        when parameter = 'pm25' and value <= 12   then 'Good'
        when parameter = 'pm25' and value <= 35   then 'Moderate'
        when parameter = 'pm25' and value <= 55   then 'Unhealthy for Sensitive'
        when parameter = 'pm25' and value <= 150  then 'Unhealthy'
        when parameter = 'pm25'                   then 'Hazardous'

        when parameter = 'pm10' and value <= 54   then 'Good'
        when parameter = 'pm10' and value <= 154  then 'Moderate'
        when parameter = 'pm10' and value <= 254  then 'Unhealthy for Sensitive'
        when parameter = 'pm10' and value <= 354  then 'Unhealthy'
        when parameter = 'pm10'                   then 'Hazardous'

        else 'N/A'   -- gas pollutants need different thresholds; skipping for now
    end as aqi_category,

    -- A simple "is this concerning?" flag, useful for dashboards
    case
        when parameter = 'pm25' and value > 35 then true
        when parameter = 'pm10' and value > 154 then true
        else false
    end as is_concerning,

cast(current_timestamp at time zone 'UTC' as timestamp) as built_at
from current_readings