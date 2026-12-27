"""Compare the ledger with the stored responses it came from. Changes nothing.

    python -m tenerife.storage.verify   # exit code 1 if anything differs

Needs TENERIFE_DATABASE_URL (app role). One JSON line per difference, then a
summary. Finds what older versions may have accepted from a damaged message.
Nothing is repaired: a found difference is for a person to judge.
"""

import json
import os
import sys
from collections import Counter
from collections.abc import Iterator

from psycopg import Connection
from psycopg.pq import TransactionStatus

from tenerife.messaging import contract
from tenerife.providers.base import ResponseError, UnknownAdapter
from tenerife.providers.registry import adapter_for

from .ledger import connect, differences

type Finding = dict[str, str | int]


def verify(connection: Connection, summary: Counter[str]) -> Iterator[Finding]:
    """Every difference, from one snapshot. ``summary`` is filled on the way."""
    outer = connection.info.transaction_status != TransactionStatus.IDLE
    with connection.transaction():
        if not outer:  # otherwise the caller has chosen the snapshot
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        accounted = 0
        with connection.cursor("responses") as responses:
            responses.itersize = 20  # bodies: only a few in memory at once
            responses.execute(
                "SELECT o.receipt_id, r.provider, o.payload, o.result, r.received_at, b.body"
                " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
                " JOIN ledger.raw_body b ON b.sha256 = r.body_sha256 ORDER BY o.position"
            )
            for receipt_id, provider, work, result, received_at, body in responses:
                summary[f"responses {result or 'pending'}"] += 1
                receipt = str(receipt_id)
                try:
                    adapter = adapter_for(provider, work)
                    source = contract.expected(adapter, work, body, receipt_id, received_at)
                except UnknownAdapter as error:
                    # Whatever its state: nobody here can say that it is right.
                    yield {"receipt": receipt, "problem": f"cannot be checked: {error}"}
                    continue
                except ResponseError as error:
                    if result == "delivered":
                        yield {"receipt": receipt, "problem": f"delivered, unreadable: {error!a}"}
                    continue
                if result == "unusable":
                    yield {"receipt": receipt, "problem": "unusable, but it can be read"}
                wrong: dict[str, str] = {}
                for key, rows in contract.by_stream(adapter, source).items():
                    wrong |= differences(connection, key, rows)
                absent = [event for event, what in wrong.items() if what == "not in the ledger"]
                accounted += len(source) - len(absent)
                summary["rows checked"] += len(source)
                if result == "delivered" and absent:
                    yield {
                        "receipt": receipt,
                        "problem": "delivered, incomplete",
                        "missing": len(absent),
                        "rows": len(source),
                        "first": absent[0],
                    }
                for event_id, what in wrong.items():
                    if what != "not in the ledger":
                        yield {"receipt": receipt, "event": event_id, "problem": what}
        for query, problem in (
            ("SELECT count(*) FROM ledger.source_row", "rows that no stored response has"),
            ("SELECT count(*) FROM ledger.anomaly", "other content refused for a known row"),
        ):
            row = connection.execute(query).fetchone()
            assert row is not None
            extra = row[0] - (accounted if "source_row" in query else 0)
            if extra:
                yield {"problem": problem, "count": extra}


def main() -> int:
    summary: Counter[str] = Counter()
    found = 0
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        for finding in verify(connection, summary):
            found += 1
            print(json.dumps(finding, ensure_ascii=False))
    print(", ".join(f"{name}: {count}" for name, count in summary.items()), f"differences: {found}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
