-- raw.v1 -> results.v1. Exactly one result for every message, whatever it contains.
--
-- Checks the envelope, reads the measurement time as UTC and marks late rows.
-- It drops nothing, waits for nothing and does not choose between values: that
-- is done by the sink. Format: backend/src/tenerife/messaging/contract.py
SET 'pipeline.name' = 'tenerife-raw-to-results';
SET 'parallelism.default' = '1';
SET 'table.local-time-zone' = 'UTC';

CREATE TEMPORARY TABLE raw_rows (
  k STRING,
  message STRING,
  raw_partition INT METADATA FROM 'partition' VIRTUAL,
  raw_offset BIGINT METADATA FROM 'offset' VIRTUAL,
  measured AS TO_TIMESTAMP(
    JSON_VALUE(message, '$.observation_date'), 'yyyy-MM-dd''T''HH:mm:ss'),
  received AS TO_TIMESTAMP(
    SUBSTRING(JSON_VALUE(message, '$.received_at') FROM 1 FOR 19), 'yyyy-MM-dd''T''HH:mm:ss'),
  -- A missing time or a clock in the future must not push the watermark.
  event_time AS CAST(COALESCE(
    CASE WHEN TO_TIMESTAMP(JSON_VALUE(message, '$.observation_date'), 'yyyy-MM-dd''T''HH:mm:ss')
           <= TO_TIMESTAMP(SUBSTRING(JSON_VALUE(message, '$.received_at') FROM 1 FOR 19),
                           'yyyy-MM-dd''T''HH:mm:ss') + INTERVAL '5' MINUTE
         THEN TO_TIMESTAMP(JSON_VALUE(message, '$.observation_date'), 'yyyy-MM-dd''T''HH:mm:ss')
    END, TIMESTAMP '1970-01-01 00:00:00') AS TIMESTAMP(3)),
  WATERMARK FOR event_time AS event_time - INTERVAL '1' HOUR
) WITH (
  'connector' = 'kafka',
  'topic' = 'raw.v1',
  'properties.bootstrap.servers' = 'kafka:9092',
  'properties.group.id' = 'flink-raw-to-results',
  -- Only without a checkpoint. Reading everything again is harmless.
  'scan.startup.mode' = 'earliest-offset',
  'scan.watermark.idle-timeout' = '30s',
  'key.format' = 'raw',
  'key.fields' = 'k',
  'value.format' = 'raw',
  'value.fields-include' = 'EXCEPT_KEY'
);

CREATE TEMPORARY TABLE result_rows (
  k STRING,
  rejected STRING,
  observed_at STRING,
  late BOOLEAN,
  raw_partition INT,
  raw_offset BIGINT,
  message STRING
) WITH (
  'connector' = 'kafka',
  'topic' = 'results.v1',
  'properties.bootstrap.servers' = 'kafka:9092',
  'properties.acks' = 'all',
  -- Repeats after a restart are expected, the sink recognises them by event_id.
  'sink.delivery-guarantee' = 'at-least-once',
  'key.format' = 'raw',
  'key.fields' = 'k',
  'value.format' = 'json',
  'value.fields-include' = 'EXCEPT_KEY'
);

INSERT INTO result_rows
SELECT
  k,
  CASE
    WHEN message IS NULL OR message IS NOT JSON OBJECT THEN 'not_json'
    WHEN COALESCE(JSON_VALUE(message, '$.schema'), '') <> '1' THEN 'schema_unsupported'
    WHEN JSON_VALUE(message, '$.event_id') IS NULL
      OR JSON_VALUE(message, '$.receipt_id') IS NULL
      OR JSON_VALUE(message, '$.position') IS NULL
      OR JSON_VALUE(message, '$.rows') IS NULL
      OR JSON_VALUE(message, '$.station') IS NULL
      OR JSON_VALUE(message, '$.sensor') IS NULL
      OR JSON_VALUE(message, '$.alias') IS NULL
      OR JSON_VALUE(message, '$.unit') IS NULL
      OR received IS NULL THEN 'field_missing'
  END,
  DATE_FORMAT(measured, 'yyyy-MM-dd''T''HH:mm:ss'),
  COALESCE(event_time <= CURRENT_WATERMARK(event_time), FALSE),
  raw_partition,
  raw_offset,
  message
FROM raw_rows;
