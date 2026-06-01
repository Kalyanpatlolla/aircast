{{
  config(
    materialized='view'
  )
}}

-- Cleaned, deduplicated readings. One row per (sensor_id, measured_at_utc).
-- - Casts string timestamps to proper TIMESTAMP type
-- - Drops nulls in value (sensors sometimes report null)
-- - Drops negative values (impossible for pollutant concentrations)
-- - Deduplicates: many Lambda runs may capture the same measured_at_utc;
--   we keep the FIRST one we ingested.

with source as (
    select * from {{ source('aircast_raw', 'raw_readings') }}
),

cleaned as (
    select
        city,
        country,
        location_id,
        location_name,
        sensor_id,
        lower(parameter)                          as parameter,
        units,
        cast(value as double)                     as value,
        cast(from_iso8601_timestamp(measured_at_utc) at time zone 'UTC' as timestamp)   as measured_at,
        cast(from_iso8601_timestamp(ingested_at_utc) at time zone 'UTC' as timestamp)   as ingested_at,
        dt                                        as partition_dt
    from source
    where value is not null
      and value >= 0
),

deduped as (
    select
        cleaned.*,
        row_number() over (
            partition by sensor_id, measured_at
            order by ingested_at asc
        ) as rn
    from cleaned
)

select
    city,
    country,
    location_id,
    location_name,
    sensor_id,
    parameter,
    units,
    value,
    measured_at,
    ingested_at,
    partition_dt
from deduped
where rn = 1