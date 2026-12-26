"""A response that cannot be sent waits on its own and does not hold up the others."""

from alembic import op

revision = "0007"
down_revision = "0006"

SQL = """
ALTER TABLE queue.outbox
    ADD COLUMN attempts integer NOT NULL DEFAULT 0,
    -- Empty: at once. Infinity: parked until a person releases it.
    ADD COLUMN next_try_at timestamptz,
    ADD COLUMN last_error text;
GRANT UPDATE (attempts, next_try_at, last_error) ON queue.outbox TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    # Only the history of refusals is lost. Every response itself stays queued.
    op.execute(
        "ALTER TABLE queue.outbox DROP COLUMN attempts, DROP COLUMN next_try_at,"
        " DROP COLUMN last_error"
    )
