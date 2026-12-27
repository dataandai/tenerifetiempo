"""One row as the evidence of many identical occurrences (review/ADR-006.md, variant A)."""

from alembic import op

revision = "0010"
down_revision = "0009"

SQL = """
-- A short name that a reference can hold. Rewrites the table once, changes no other column.
ALTER TABLE ledger.source_row ADD COLUMN row_no bigint GENERATED ALWAYS AS IDENTITY;
ALTER TABLE ledger.source_row ADD UNIQUE (row_no);

-- Written by the owner only. Without a row here no reference can replace a row.
CREATE TABLE ledger.reuse_permit (
    permitted_at timestamptz PRIMARY KEY DEFAULT clock_timestamp(),
    reason       text NOT NULL CHECK (reason <> '')
);

-- What was decided about one response, once. ``active`` false: only counted (shadow).
CREATE TABLE ledger.reuse_plan (
    receipt_id  uuid PRIMARY KEY REFERENCES queue.outbox,
    active      boolean NOT NULL,
    adapter     text NOT NULL,
    positions   integer NOT NULL,
    reused      integer NOT NULL CHECK (reused BETWEEN 0 AND positions),
    kept        jsonb NOT NULL,  -- reason -> how many positions go the full way
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- The positions of one response in one stream that say again what a stored row says.
-- rows[n] is the row_no for the n-th of ``positions``. A row, never another reference.
CREATE TABLE ledger.reuse (
    receipt_id uuid NOT NULL REFERENCES ledger.reuse_plan,
    stream_id  bigint NOT NULL REFERENCES ledger.stream,
    active     boolean NOT NULL,
    first_at   timestamptz NOT NULL,
    last_at    timestamptz NOT NULL,
    positions  int4multirange NOT NULL,
    rows       bigint[] NOT NULL CHECK (cardinality(rows) > 0),
    PRIMARY KEY (receipt_id, stream_id),
    -- So that the references to one time are found without reading all later ones.
    CHECK (last_at BETWEEN first_at AND first_at + interval '10 days')
) WITH (toast_tuple_target = 256);
CREATE INDEX ON ledger.reuse (stream_id, last_at, first_at) WHERE active;

CREATE FUNCTION ledger.reuse_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF cardinality(NEW.rows) <> (SELECT sum(upper(r) - lower(r)) FROM unnest(NEW.positions) r) THEN
        RAISE check_violation USING MESSAGE = 'reuse: not one row for each position';
    END IF;
    IF EXISTS (SELECT FROM unnest(NEW.rows) AS n (row_no) LEFT JOIN ledger.source_row e
               USING (row_no) WHERE e.stream_id IS DISTINCT FROM NEW.stream_id
               OR e.outcome <> 'fact') THEN
        RAISE foreign_key_violation USING MESSAGE = 'reuse: no such fact in this stream';
    END IF;
    IF NEW.active IS DISTINCT FROM
        (SELECT p.active FROM ledger.reuse_plan p WHERE p.receipt_id = NEW.receipt_id) THEN
        RAISE check_violation USING MESSAGE = 'reuse: not as planned';
    END IF;
    IF NEW.active AND NOT EXISTS (SELECT FROM ledger.reuse_permit) THEN
        RAISE insufficient_privilege USING MESSAGE = 'reuse: not permitted on this database';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER reuse_check BEFORE INSERT OR UPDATE ON ledger.reuse
    FOR EACH ROW EXECUTE FUNCTION ledger.reuse_check();

-- The complete original text of the row that others may point to. Only saves reading old
-- responses again: it can be emptied at any time, and nothing is proven with it.
CREATE TABLE projection.anchor (
    stream_id   bigint NOT NULL,
    observed_at timestamptz NOT NULL,
    row_no      bigint NOT NULL,
    received_at timestamptz NOT NULL,
    adapter     text NOT NULL,
    original    text NOT NULL,
    PRIMARY KEY (stream_id, observed_at)
);

GRANT SELECT, INSERT ON ledger.reuse_plan, ledger.reuse TO tenerife_app;
GRANT SELECT ON ledger.reuse_permit TO tenerife_app;
GRANT SELECT, INSERT, DELETE ON projection.anchor TO tenerife_app;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    # The program before this migration also works with these tables present.
    op.execute("""
DO $$ BEGIN
    IF EXISTS (SELECT FROM ledger.reuse WHERE active) THEN
        RAISE EXCEPTION 'references are the only evidence here: use tenerife.storage.dedup expand';
    END IF;
END $$;
DROP TABLE projection.anchor, ledger.reuse, ledger.reuse_plan, ledger.reuse_permit;
DROP FUNCTION ledger.reuse_check();
ALTER TABLE ledger.source_row DROP COLUMN row_no;
""")
