"""Daily second look at finished days, its results, and an index for gaps."""

from alembic import op

revision = "0004"
down_revision = "0003"

SQL = """
ALTER TABLE queue.task DROP CONSTRAINT task_kind_check;
ALTER TABLE queue.task ADD CONSTRAINT task_kind_check
    CHECK (kind IN ('catalogue', 'live', 'backfill', 'audit'));

CREATE TABLE ledger.reconciliation (
    receipt_id   uuid PRIMARY KEY REFERENCES ledger.receipt,
    stream_id    bigint NOT NULL REFERENCES ledger.stream,
    window_from  timestamptz NOT NULL,
    window_to    timestamptz NOT NULL,
    rule_version text NOT NULL,
    -- category -> times, before and after storing the same response
    before       jsonb NOT NULL,
    after        jsonb NOT NULL,
    recorded_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (window_from < window_to)
);
CREATE INDEX ON ledger.reconciliation (stream_id, recorded_at);
CREATE INDEX ON ledger.source_row (stream_id, recorded_at) WHERE outcome = 'missing';

GRANT SELECT, INSERT ON ledger.reconciliation TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
