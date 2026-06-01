
CREATE EXTERNAL TABLE IF NOT EXISTS aircast.raw_readings (
    city            STRING,
    country         STRING,
    location_id     BIGINT,
    location_name   STRING,
    sensor_id       BIGINT,
    parameter       STRING,
    units           STRING,
    value           DOUBLE,
    measured_at_utc STRING,
    ingested_at_utc STRING
)
PARTITIONED BY (dt STRING)
STORED AS PARQUET
LOCATION 's3://aircast-kalyan-9f2x/raw/'
TBLPROPERTIES (
    'projection.enabled'        = 'true',
    'projection.dt.type'        = 'date',
    'projection.dt.format'      = 'yyyy-MM-dd',
    'projection.dt.range'       = '2026-01-01,NOW',
    'projection.dt.interval'    = '1',
    'projection.dt.interval.unit' = 'DAYS',
    'storage.location.template' = 's3://aircast-kalyan-9f2x/raw/dt=${dt}/'
);
