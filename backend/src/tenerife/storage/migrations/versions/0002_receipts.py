"""Every request attempt, its original body, and the work it leaves behind (TX1)."""

from alembic import op

revision = "0002"
down_revision = "0001"

SQL = """
CREATE TABLE ledger.raw_body (
    sha256 bytea PRIMARY KEY CHECK (sha256 = sha256(body)),
    body   bytea NOT NULL
);

CREATE TABLE ledger.receipt (
    receipt_id  uuid PRIMARY KEY,
    provider    text NOT NULL,
    url         text NOT NULL,
    started_at  timestamptz NOT NULL,
    received_at timestamptz NOT NULL,
    http_status integer,
    failure     text,
    body_sha256 bytea REFERENCES ledger.raw_body,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Either a complete response with its body, or the reason why there is none.
    CHECK (num_nulls(http_status, body_sha256) = CASE WHEN failure IS NULL THEN 0 ELSE 2 END)
);

CREATE SCHEMA queue;

CREATE TABLE queue.outbox (
    receipt_id uuid PRIMARY KEY REFERENCES ledger.receipt,
    position   bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    payload    jsonb NOT NULL,
    result     text CHECK (result IN ('delivered', 'unusable')),
    detail     text,
    done_at    timestamptz,
    CHECK ((result IS NULL) = (done_at IS NULL))
);
CREATE INDEX ON queue.outbox (position) WHERE result IS NULL;

GRANT SELECT, INSERT ON ledger.raw_body, ledger.receipt TO tenerife_app;
GRANT USAGE ON SCHEMA queue TO tenerife_app;
GRANT SELECT, INSERT ON queue.outbox TO tenerife_app;
GRANT UPDATE (result, detail, done_at) ON queue.outbox TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    raise NotImplementedError("dropping receipts loses data, restore a backup instead")
