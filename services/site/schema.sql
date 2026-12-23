-- Run by the site server every time it connects, so every line must be safe to repeat.
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- One row per reading. A hypertable is a normal table that TimescaleDB splits
-- into one piece per day. Finished days are compressed by its built-in policy.
CREATE TABLE IF NOT EXISTS readings (
    ts      timestamptz NOT NULL,  -- when the controller read it from the device
    point   text        NOT NULL,  -- id from contracts/points.yaml
    value   double precision,      -- null unless quality is good. On/off is 1/0.
    quality text        NOT NULL,  -- good, stale or bad
    PRIMARY KEY (point, ts)
) WITH (
    tsdb.hypertable,
    tsdb.partition_column = 'ts',
    tsdb.chunk_interval = '1 day',
    tsdb.segmentby = 'point',
    tsdb.orderby = 'ts DESC'
);
SELECT add_retention_policy('readings', INTERVAL '30 days', if_not_exists => true);

-- One row each time an alarm was raised
CREATE TABLE IF NOT EXISTS alarms (
    id         uuid PRIMARY KEY,
    rule       text        NOT NULL,  -- id from contracts/alarms.yaml
    value      double precision,      -- the reading when it was raised
    raised_at  timestamptz NOT NULL,
    acked_at   timestamptz,
    cleared_at timestamptz
);
CREATE INDEX IF NOT EXISTS alarms_by_time ON alarms (raised_at DESC);
CREATE INDEX IF NOT EXISTS alarms_by_rule ON alarms (rule, raised_at DESC);

-- The vector detector. 26 numbers per window: see services/detector/window.py.
-- No index on purpose: a few thousand rows are searched exactly in milliseconds.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS detector_model (version text PRIMARY KEY);
CREATE TABLE IF NOT EXISTS normal_windows (id serial PRIMARY KEY, v vector(26) NOT NULL);
CREATE TABLE IF NOT EXISTS fault_patterns (id serial PRIMARY KEY, label text NOT NULL, v vector(26) NOT NULL);
CREATE TABLE IF NOT EXISTS detector_alerts (
    id         uuid PRIMARY KEY,
    raised_at  timestamptz NOT NULL,
    cleared_at timestamptz,
    details    jsonb       NOT NULL  -- distance, readings and the rest, as shown when it was raised
);

-- Past incidents, for "have we seen this before?" (services/incidents). The record
-- itself is a file. This is what is searched: its text, and that text as a vector.
-- No vector index, for the same reason as above. The bm25 index is not for speed:
-- it holds the word counts that the keyword score needs.
CREATE EXTENSION IF NOT EXISTS pg_textsearch;
CREATE TABLE IF NOT EXISTS incidents (
    id      text PRIMARY KEY,
    body    text NOT NULL,
    v       vector(384) NOT NULL,
    version text NOT NULL  -- of the record and the text model it was made with
);
CREATE INDEX IF NOT EXISTS incidents_by_words ON incidents USING bm25 (body) WITH (text_config = 'english');
