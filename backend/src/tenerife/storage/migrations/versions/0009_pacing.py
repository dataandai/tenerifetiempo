"""What a collector must still know after a restart: pauses, circuit, next question."""

from alembic import op

revision = "0009"
down_revision = "0008"

SQL = """
-- queue.quota stays the one place where a provider's requests are spaced (next_at).
-- Only additions, so the program before this migration goes on working.
ALTER TABLE queue.quota
    -- closed: normal. open: nobody asks before blocked_until. half_open: one probe is out.
    ADD COLUMN circuit text NOT NULL DEFAULT 'closed'
        CHECK (circuit IN ('closed', 'open', 'half_open')),
    ADD COLUMN blocked_until timestamptz,
    ADD COLUMN probe_owner uuid,
    ADD COLUMN probe_until timestamptz,
    ADD COLUMN trips integer NOT NULL DEFAULT 0,  -- openings since the last good answer
    ADD COLUMN failures integer NOT NULL DEFAULT 0,  -- faults of the provider in a row
    ADD COLUMN last_error text,
    ADD COLUMN last_attempt_at timestamptz,
    ADD COLUMN last_success_at timestamptz,
    ADD COLUMN requests bigint NOT NULL DEFAULT 0,  -- HTTP requests, both steps of AEMET
    ADD COLUMN answers bigint NOT NULL DEFAULT 0,
    ADD COLUMN faults bigint NOT NULL DEFAULT 0,
    ADD CHECK (circuit <> 'open' OR blocked_until IS NOT NULL);

-- One address that is asked again and again. Not the provider: its pauses are above.
CREATE TABLE queue.resource (
    provider        text NOT NULL REFERENCES queue.quota,
    resource_key    text NOT NULL,
    next_due_at     timestamptz NOT NULL,
    failures        integer NOT NULL DEFAULT 0,
    last_attempt_at timestamptz,
    last_success_at timestamptz,
    last_error      text,
    -- As in queue.task: a lost worker's claim ends by itself, and it can no longer finish.
    generation      bigint NOT NULL DEFAULT 0,
    lease_owner     uuid,
    lease_until     timestamptz,
    PRIMARY KEY (provider, resource_key),
    CHECK ((lease_owner IS NULL) = (lease_until IS NULL))
);

-- What a running program says about itself. One row per program, replaced again and again.
CREATE TABLE queue.heartbeat (
    program    text PRIMARY KEY,
    started_at timestamptz NOT NULL,
    beat_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    metrics    jsonb NOT NULL
);

GRANT SELECT, INSERT, UPDATE ON queue.resource, queue.heartbeat TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    # Only pauses and counters are lost, no response and no measurement.
    op.execute("""
DROP TABLE queue.heartbeat, queue.resource;
ALTER TABLE queue.quota DROP COLUMN circuit, DROP COLUMN blocked_until, DROP COLUMN probe_owner,
    DROP COLUMN probe_until, DROP COLUMN trips, DROP COLUMN failures, DROP COLUMN last_error,
    DROP COLUMN last_attempt_at, DROP COLUMN last_success_at, DROP COLUMN requests,
    DROP COLUMN answers, DROP COLUMN faults;
""")
