"""What to collect, the durable tasks with leases, and the shared request quota."""

from alembic import op

revision = "0003"
down_revision = "0002"

SQL = """
CREATE TABLE queue.watch (
    watch_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider     text NOT NULL,
    station      text NOT NULL,
    alias        text NOT NULL,
    every        interval NOT NULL CHECK (every >= interval '1 minute'),
    collect_from date NOT NULL,
    enabled      boolean NOT NULL DEFAULT true,
    -- From the provider's catalogue. Nothing is fetched before the first check.
    sensor       text,
    unit         text,
    checked_at   timestamptz,
    UNIQUE (provider, station, alias),
    CHECK (num_nulls(sensor, unit) IN (0, 2))
);

CREATE TABLE queue.task (
    task_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider    text NOT NULL,
    station     text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('catalogue', 'live', 'backfill')),
    watch_id    bigint REFERENCES queue.watch,
    window_from date,
    window_to   date,
    round_at    timestamptz NOT NULL,
    state       text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'done', 'failed')),
    not_before  timestamptz NOT NULL,
    attempts    integer NOT NULL DEFAULT 0,
    generation  bigint NOT NULL DEFAULT 0,
    lease_until timestamptz,
    last_error  text,
    receipt_id  uuid REFERENCES ledger.receipt,
    finished_at timestamptz,
    CHECK (num_nulls(watch_id, window_from, window_to)
           = CASE kind WHEN 'catalogue' THEN 3 ELSE 0 END),
    CHECK (window_from < window_to),
    CHECK ((state = 'open') = (finished_at IS NULL)),
    UNIQUE NULLS NOT DISTINCT (kind, provider, station, watch_id, window_from, window_to, round_at)
);
-- A backlog of the same live question is pointless: at most one is open.
CREATE UNIQUE INDEX ON queue.task (watch_id) WHERE state = 'open' AND kind = 'live';
CREATE UNIQUE INDEX ON queue.task (provider, station) WHERE state = 'open' AND kind = 'catalogue';
CREATE INDEX ON queue.task (provider, not_before) WHERE state = 'open';
CREATE INDEX ON queue.task (watch_id, window_from);

CREATE TABLE queue.quota (
    provider     text PRIMARY KEY,
    next_at      timestamptz NOT NULL DEFAULT '-infinity',
    claims       bigint NOT NULL DEFAULT 0,
    pause_reason text
);

GRANT SELECT, INSERT, UPDATE ON queue.watch, queue.task, queue.quota TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
