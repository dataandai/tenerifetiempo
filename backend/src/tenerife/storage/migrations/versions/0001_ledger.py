"""Ledger (append-only for the app role) and rebuildable projection."""

from alembic import op

revision = "0001"
down_revision = None

SQL = """
CREATE SCHEMA ledger;
CREATE SCHEMA projection;

CREATE TABLE ledger.stream (
    stream_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider    text NOT NULL,
    station     text NOT NULL,
    sensor      text NOT NULL,
    installation text NOT NULL,
    measurement text NOT NULL,
    statistic   text NOT NULL,
    time_rule   text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (provider, station, sensor, installation, measurement, statistic, time_rule)
);

CREATE TABLE ledger.assertion (
    assertion_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    stream_id    bigint NOT NULL REFERENCES ledger.stream,
    observed_at  timestamptz NOT NULL CHECK (isfinite(observed_at)),
    status       text NOT NULL CHECK (status IN ('raw', 'validated', 'withdrawn')),
    value_text   text,
    value_number numeric CHECK (value_number NOT IN ('NaN', 'Infinity', '-Infinity')),
    unit         text,
    revision     bigint,
    recorded_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (num_nulls(value_text, value_number, unit)
           = CASE status WHEN 'withdrawn' THEN 3 ELSE 0 END),
    CHECK (value_number = value_text::numeric),
    UNIQUE NULLS NOT DISTINCT (stream_id, observed_at, status, value_text, unit, revision)
);

-- Inbox and evidence in one: every identified source row, exactly once.
CREATE TABLE ledger.source_row (
    event_id     text PRIMARY KEY,
    stream_id    bigint NOT NULL REFERENCES ledger.stream,
    outcome      text NOT NULL CHECK (outcome IN ('fact', 'missing', 'quarantined')),
    assertion_id bigint REFERENCES ledger.assertion,
    content      text NOT NULL,
    recorded_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((outcome = 'fact') = (assertion_id IS NOT NULL))
);
CREATE INDEX ON ledger.source_row (stream_id);
CREATE INDEX ON ledger.source_row (assertion_id);

CREATE TABLE ledger.anomaly (
    event_id    text NOT NULL REFERENCES ledger.source_row,
    stream_id   bigint NOT NULL REFERENCES ledger.stream,
    content     text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (event_id, stream_id, content)
);

-- seq is the local commit order of one stream. It says nothing about the source.
CREATE TABLE ledger.decision (
    stream_id    bigint NOT NULL REFERENCES ledger.stream,
    seq          bigint NOT NULL CHECK (seq > 0),
    observed_at  timestamptz NOT NULL,
    state        text NOT NULL CHECK (state IN ('raw', 'validated', 'withdrawn', 'conflict')),
    value_text   text,
    unit         text,
    rule_version text NOT NULL,
    recorded_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (stream_id, seq),
    CHECK (num_nulls(value_text, unit) = CASE WHEN state IN ('raw', 'validated') THEN 0 ELSE 2 END)
);
CREATE INDEX ON ledger.decision (stream_id, observed_at, seq);

CREATE TABLE ledger.decision_evidence (
    stream_id    bigint NOT NULL,
    seq          bigint NOT NULL,
    assertion_id bigint NOT NULL REFERENCES ledger.assertion,
    PRIMARY KEY (stream_id, seq, assertion_id),
    FOREIGN KEY (stream_id, seq) REFERENCES ledger.decision
);

-- One row per stream, created with it. Its row lock serialises the writers.
CREATE TABLE projection.stream_head (
    stream_id          bigint PRIMARY KEY REFERENCES ledger.stream,
    seq                bigint NOT NULL DEFAULT 0,
    latest_observed_at timestamptz
);

CREATE TABLE projection.observation (
    stream_id    bigint NOT NULL,
    observed_at  timestamptz NOT NULL,
    seq          bigint NOT NULL,
    state        text NOT NULL,
    value_text   text,
    value_number numeric,
    unit         text,
    PRIMARY KEY (stream_id, observed_at),
    FOREIGN KEY (stream_id, seq) REFERENCES ledger.decision,
    CHECK (num_nulls(value_text, value_number, unit)
           = CASE WHEN state IN ('raw', 'validated') THEN 0 ELSE 3 END)
);

GRANT USAGE ON SCHEMA ledger, projection TO tenerife_app;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA ledger TO tenerife_app;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA projection TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    raise NotImplementedError("dropping the ledger loses data, restore a backup instead")
