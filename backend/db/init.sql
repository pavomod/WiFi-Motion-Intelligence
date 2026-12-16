-- PostgreSQL + TimescaleDB schema for Wi-Fi Motion Intelligence.
-- Applied automatically by docker-compose (mounted in /docker-entrypoint-initdb.d).
CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS events (
    id          BIGSERIAL,
    time        TIMESTAMPTZ NOT NULL,            -- partitioning column (= to_timestamp(ts))
    ts          DOUBLE PRECISION NOT NULL,       -- unix seconds, used by the API
    type        TEXT NOT NULL,
    severity    TEXT NOT NULL,
    zone        TEXT,
    track_id    TEXT,
    confidence  DOUBLE PRECISION,
    message     TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('demo', 'live', 'analysis')),
    PRIMARY KEY (id, time)
);
CREATE INDEX IF NOT EXISTS ix_events_src_ts ON events (source, ts DESC);

CREATE TABLE IF NOT EXISTS metrics (
    time             TIMESTAMPTZ NOT NULL,
    ts               DOUBLE PRECISION NOT NULL,
    source           TEXT NOT NULL CHECK (source IN ('demo', 'live', 'analysis')),
    entity_count     INTEGER,
    motion_intensity DOUBLE PRECISION,
    events_per_min   DOUBLE PRECISION,
    quality          DOUBLE PRECISION,
    active_links     INTEGER,
    active_nodes     INTEGER
);
CREATE INDEX IF NOT EXISTS ix_metrics_src_ts ON metrics (source, ts DESC);

CREATE TABLE IF NOT EXISTS track_points (
    time       TIMESTAMPTZ NOT NULL,
    ts         DOUBLE PRECISION NOT NULL,
    source     TEXT NOT NULL CHECK (source IN ('demo', 'live', 'analysis')),
    track_id   TEXT NOT NULL,
    x          DOUBLE PRECISION,
    y          DOUBLE PRECISION,
    zone       TEXT,
    speed      DOUBLE PRECISION,
    confidence DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS ix_tp_src_ts ON track_points (source, ts DESC);

-- Hypertables (1-day chunks) on the TIMESTAMPTZ column.
SELECT create_hypertable('events',       'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
SELECT create_hypertable('metrics',      'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
SELECT create_hypertable('track_points', 'time', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);

-- Optional retention: keep 90 days of raw track points.
-- SELECT add_retention_policy('track_points', INTERVAL '90 days');
