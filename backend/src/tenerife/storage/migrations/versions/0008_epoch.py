"""Which generation of the database answers. A restored copy needs a new one."""

from alembic import op

revision = "0008"
down_revision = "0007"

SQL = """
CREATE TABLE projection.epoch (
    only_one   boolean PRIMARY KEY DEFAULT true CHECK (only_one),
    -- Grows for ever: milliseconds since 1970 when it was given.
    epoch      bigint NOT NULL CHECK (epoch > 0),
    -- Where it was given. A dump restored elsewhere does not match any more.
    server     bigint NOT NULL,
    database   oid NOT NULL,
    reason     text NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO projection.epoch (epoch, server, database, reason)
    SELECT floor(extract(epoch FROM clock_timestamp()) * 1000), c.system_identifier, d.oid,
        'migration 0008'
    FROM pg_control_system() c, pg_database d WHERE d.datname = current_database();
GRANT SELECT ON projection.epoch TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("DROP TABLE projection.epoch")
