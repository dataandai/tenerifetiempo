"""Find the rows without a value of one stream without reading all its evidence."""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute(
        "CREATE INDEX source_row_missing ON ledger.source_row (stream_id, recorded_at)"
        " WHERE outcome = 'missing'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ledger.source_row_missing")
