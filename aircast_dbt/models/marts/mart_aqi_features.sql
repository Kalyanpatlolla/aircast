{{
  config(
    materialized='table'
  )
}}

-- ML-ready feature table for next-hour pollution forecasting.
-- One row per (city, parameter, hour). Each row has:
--   - the current value
--   - lag features (value 1/2/3 hours ago)
--   - rolling stats (avg + std dev over the last 6 hours)
--   - time features (hour of day, day of week)
--   - target_next_hour: the value 1 hour after this row (what the model predicts)
--
-- Rows where target_next_hour is null are excluded (last hour per city/parameter).

with hourly as (
    select
        city,
        country,
        parameter,
        units,
        hour_utc,
        avg_value as value
    from {{ ref('int_readings_hourly') }}
),

featured as (

    select
        city,
        country,
        parameter,
        units,
        hour_utc,
        value,

        -- Lag features: value at t-1h, t-2h, t-3h
        lag(value, 1) over (
            partition by city, parameter
            order by hour_utc
        ) as value_lag_1h,

        lag(value, 2) over (
            partition by city, parameter
            order by hour_utc
        ) as value_lag_2h,

        lag(value, 3) over (
            partition by city, parameter
            order by hour_utc
        ) as value_lag_3h,

        -- Rolling stats: average + stddev over the last 6 hours (current + previous 5)
        avg(value) over (
            partition by city, parameter
            order by hour_utc
            rows between 5 preceding and current row
        ) as value_rolling_avg_6h,

        stddev(value) over (
            partition by city, parameter
            order by hour_utc
            rows between 5 preceding and current row
        ) as value_rolling_std_6h,

        -- Time features
        hour(hour_utc)        as hour_of_day,
        day_of_week(hour_utc) as day_of_week,

        -- TARGET: value 1 hour into the future
        lead(value, 1) over (
            partition by city, parameter
            order by hour_utc
        ) as target_next_hour

    from hourly

)

select
    city,
    country,
    parameter,
    units,
    hour_utc,
    value,
    value_lag_1h,
    value_lag_2h,
    value_lag_3h,
    value_rolling_avg_6h,
    value_rolling_std_6h,
    hour_of_day,
    day_of_week,
    target_next_hour,
    cast(current_timestamp at time zone 'UTC' as timestamp) as built_at
from featured
where target_next_hour is not null