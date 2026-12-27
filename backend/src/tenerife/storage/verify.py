"""Compare the ledger with the stored responses it came from. Changes nothing.

    python -m tenerife.storage.verify   # exit code 1 if anything differs

Needs TENERIFE_DATABASE_URL (app role). One JSON line per difference, then a
summary. Finds what older versions may have accepted from a damaged message, and
references (storage/reuse.py) that do not lead to an identical earlier row.
Nothing is repaired: a found difference is for a person to judge.
"""

import json
import os
import sys
from collections import Counter, OrderedDict
from collections.abc import Container, Iterator, Mapping, Sequence
from datetime import UTC, datetime

import psycopg
from psycopg import Connection
from psycopg.pq import TransactionStatus

from tenerife.messaging import contract
from tenerife.providers.base import Adapter, ResponseError, SourceItem, UnknownAdapter
from tenerife.providers.registry import adapter_for

from .heartbeat import beat
from .ledger import connect, differences
from .reuse import Origin, Origins, broken, name_of, original, references

type Finding = dict[str, str | int]


def verify(connection: Connection, summary: Counter[str]) -> Iterator[Finding]:
    """Every difference, from one snapshot. ``summary`` is filled on the way."""
    outer = connection.info.transaction_status != TransactionStatus.IDLE
    with connection.transaction():
        if not outer:  # otherwise the caller has chosen the snapshot
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        accounted = 0
        originals = _Originals(connection)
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
                    items = adapter.split(work, body)
                    source = contract.messages_of(items, work, receipt_id, received_at)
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
                rows = contract.rows_of(adapter, source)
                wrong: dict[str, str] = {}
                for key, stored in contract.grouped(rows).items():
                    wrong |= differences(connection, key, stored)
                absent = [event for event, what in wrong.items() if what == "not in the ledger"]
                accounted += len(source) - len(absent)
                for active in (True, False):
                    found = references(connection, receipt_id, active)
                    summary["references checked" if active else "shadow references"] += len(found)
                    bad = broken(connection, receipt_id, received_at, found, rows)
                    bad |= originals.differing(adapter, work, items, found, bad)
                    for position, what in bad.items():
                        yield {"receipt": receipt, "position": position, "problem": what}
                    if active:
                        covered = {rows[n][1].event_id for n in found if n not in bad}
                        absent = [event for event in absent if event not in covered]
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
        lost = connection.execute(
            "SELECT count(*) FROM ledger.reuse_plan p WHERE reused <> (SELECT"
            " coalesce(sum(cardinality(rows)), 0) FROM ledger.reuse u"
            " WHERE u.receipt_id = p.receipt_id)"
        ).fetchone()
        if lost != (0,):
            assert lost is not None
            yield {"problem": "responses with other references than planned", "count": lost[0]}
        for query, problem in (
            ("SELECT count(*) FROM ledger.source_row", "rows that no stored response has"),
            ("SELECT count(*) FROM ledger.anomaly", "other content refused for a known row"),
        ):
            row = connection.execute(query).fetchone()
            assert row is not None
            extra = row[0] - (accounted if "source_row" in query else 0)
            if extra:
                yield {"problem": problem, "count": extra}


class _Originals:
    """Compares the complete text on both sides of a reference, each from its own response.

    A row is referred to by hundreds of later responses: its text is read once and then kept
    for as long as it is in use, instead of reading its whole response again each time.
    """

    KEPT = 200_000  # rows, about two days of all sources

    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        self._origins = Origins(connection)
        self._texts: OrderedDict[int, Origin | None] = OrderedDict()  # by row_no, oldest use first

    def _load(self, row_nos: set[int]) -> None:
        for row_no, event_id in self._connection.execute(
            "SELECT row_no, event_id FROM ledger.source_row WHERE row_no = ANY(%s) ORDER BY row_no",
            [sorted(row_nos - self._texts.keys())],
        ).fetchall():
            self._texts[row_no] = self._origins.of(event_id)
        for row_no in row_nos:
            self._texts.move_to_end(row_no)

    def differing(
        self,
        adapter: Adapter,
        work: Mapping[str, str],
        items: Sequence[SourceItem],
        found: Mapping[int, int],
        known: Container[int],
    ) -> dict[int, str]:
        # Those in ``known`` may point to nothing at all, and are reported already.
        checked = {position: row for position, row in found.items() if position not in known}
        self._load(set(checked.values()))
        result = {}
        for position, row_no in checked.items():
            origin = self._texts[row_no]
            if origin is None or origin.adapter != name_of(adapter):
                result[position] = f"row {row_no} was read in another way"
            elif origin.text != original(work, items[position]):
                result[position] = f"the text of row {row_no} is another one"
        while len(self._texts) > self.KEPT:
            self._texts.popitem(last=False)
        return result


def main() -> int:
    summary: Counter[str] = Counter()
    found = 0
    started_at = datetime.now(UTC)
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        for finding in verify(connection, summary):
            found += 1
            print(json.dumps(finding, ensure_ascii=False))
        try:  # for tenerife.status. Without it the check is worth just as much
            beat(connection, "verify", started_at, {"verification_failures": found, **summary})
        except psycopg.Error:
            pass
    print(", ".join(f"{name}: {count}" for name, count in summary.items()), f"differences: {found}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
