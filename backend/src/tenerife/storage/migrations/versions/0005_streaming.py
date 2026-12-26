"""Kafka: what was sent, which way a row came, and results nobody can use."""

from alembic import op

revision = "0005"
down_revision = "0004"

SQL = """
-- Sent is not delivered: result stays empty until every row is in the ledger.
ALTER TABLE queue.outbox ADD COLUMN sent_at timestamptz;
GRANT UPDATE (sent_at) ON queue.outbox TO tenerife_app;

-- Topic, partition and offset on both sides of Flink. Evidence only.
ALTER TABLE ledger.source_row ADD COLUMN route text;

CREATE TABLE ledger.rejected_message (
    topic       text NOT NULL,
    partition   integer NOT NULL,
    "offset"    bigint NOT NULL,
    reason      text NOT NULL,
    payload     bytea NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Not by position alone: a new topic starts its offsets again.
CREATE UNIQUE INDEX ON ledger.rejected_message (topic, partition, "offset", sha256(payload));

GRANT SELECT, INSERT ON ledger.rejected_message TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
