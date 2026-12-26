"""The generation of the database, so that a device can tell a restore from a mistake.

    python -m tenerife.storage.epoch "restored from the backup of ..."

Run it after every restore, before the API starts. Version numbers only grow
within one epoch; a later epoch replaces everything from an earlier one. A dump
restored into another database or server is noticed without it: the API answers
503 until this has run. A restored disk or snapshot of the same server is not.

Needs the owner URL in TENERIFE_MIGRATION_URL. The server's clock must be right.
"""

import os
import sys

from psycopg import Connection

from .ledger import connect

_HERE = (
    "(SELECT c.system_identifier AS server, d.oid AS database"
    " FROM pg_control_system() c, pg_database d WHERE d.datname = current_database())"
)


class StaleEpoch(Exception):
    """This is a restored copy that nobody has given an epoch of its own."""


def current(connection: Connection) -> int:
    row = connection.execute(
        f"SELECT e.epoch, (e.server, e.database) = (h.server, h.database)"
        f" FROM projection.epoch e, {_HERE} h"
    ).fetchone()
    if row is None or not row[1]:
        raise StaleEpoch
    return int(row[0])


def renew(connection: Connection, reason: str) -> int:
    row = connection.execute(
        "UPDATE projection.epoch e SET server = h.server, database = h.database, reason = %s,"
        " changed_at = clock_timestamp(),"
        " epoch = greatest(e.epoch + 1, floor(extract(epoch FROM clock_timestamp()) * 1000))"
        f" FROM {_HERE} h RETURNING e.epoch",
        [reason],
    ).fetchone()
    assert row is not None
    return int(row[0])


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    with connect(os.environ["TENERIFE_MIGRATION_URL"]) as connection:
        print(renew(connection, sys.argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
