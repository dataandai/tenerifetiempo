"""The same stored responses through two versions of the program.

    python tools/adapter/real.py messages EXPORT      # digest of every key and message
    python tools/adapter/real.py deliver EXPORT NAME  # new database, real Kafka and Flink
    python tools/adapter/real.py compare NAME NAME    # exit code 1 if they differ
    python tools/adapter/real.py drop NAME

Run each version with its own .venv and with its ``tests`` folder in PYTHONPATH. Works only
on the servers of compose.test.yaml (profile streaming). review/M5.1a-RESPONSE.md says how
the export is made. It holds original responses, so it stays outside the repository.
"""

import csv
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from tenerife.ingestion.http import Attempt
from tenerife.storage.ledger import connect

csv.field_size_limit(100_000_000)
# Depends on the order of arrival, so it is only equal if the order was.
ORDERED = {
    "decisions": "SELECT s.station, s.sensor, s.measurement, d.observed_at, d.state,"
    " d.value_text, d.unit, d.rule_version FROM ledger.decision d JOIN ledger.stream s"
    " USING (stream_id)",
    "evidence": "SELECT s.station, s.sensor, s.measurement, d.observed_at, d.state,"
    " d.value_text, a.status, a.value_text FROM ledger.decision_evidence l"
    " JOIN ledger.decision d USING (stream_id, seq) JOIN ledger.stream s USING (stream_id)"
    " JOIN ledger.assertion a USING (assertion_id)",
}


def responses(path: str) -> Iterator[tuple[str, dict[str, str], Attempt]]:
    with open(path, encoding="utf-8", newline="") as file:
        for r in csv.DictReader(file):
            attempt = Attempt(
                r["url"],
                datetime.fromisoformat(r["started_at"]),
                datetime.fromisoformat(r["received_at"]),
                200,
                bytes.fromhex(r["body"]),
                receipt_id=UUID(r["receipt_id"]),
            )
            yield r["provider"], json.loads(r["payload"]), attempt


def messages(path: str) -> None:
    from tenerife.messaging import contract

    digest, count, rows = hashlib.sha256(), 0, 0
    for provider, work, attempt in responses(path):
        given: tuple[Any, ...] = (work, attempt.body, attempt.receipt_id, attempt.received_at)
        if not hasattr(contract, "stream_key"):  # since M5.1a
            from tenerife.providers.registry import adapter_for

            given = (adapter_for(provider, work), *given)
        count += 1
        for key, value in contract.raw_messages(*given):
            digest.update(len(key).to_bytes(4) + key + len(value).to_bytes(4) + value)
            rows += 1
    print(f"{count} responses, {rows} messages, sha256 {digest.hexdigest()}")


def deliver(path: str, name: str) -> None:
    from alembic import command
    from alembic.config import Config
    from conftest import Database, _create
    from stream_support import KAFKA, drain, results_from_now
    from tenerife.messaging.relay import KafkaSender, relay_next
    from tenerife.storage.receipts import save

    database = Database(name)
    _create(name, "template0")
    root = Path(sys.modules["conftest"].__file__ or "").parents[1]
    config = Config(str(root / "alembic.ini"))
    config.attributes["url"] = database.owner
    command.upgrade(config, "head")
    source = results_from_now()
    with connect(database.app) as c:
        for provider, work, attempt in responses(path):
            save(c, provider, attempt, work)
        sender = KafkaSender(KAFKA)
        while relay_next(c, sender) is not None:
            pass
        drain(c, source, 1800)
        print(c.execute("SELECT result, count(*) FROM queue.outbox GROUP BY 1").fetchall())
    source.close()


def compare(left: str, right: str) -> int:
    from conftest import Database
    from tenerife.storage import replay
    from tenerife.storage.verify import verify

    with connect(Database(left).app) as a, connect(Database(right).app) as b:
        report = replay.compare(a, b)
        for name, s in report.subjects.items():
            print(f"{name}: {s.rows}, only left {s.lost}, only right {s.extra}", *s.examples)
        for name, sides in (report.checks | report.history).items():
            print(f"{name}: {sides}")
        for c in (a, b):
            summary: Counter[str] = Counter()
            print("verify:", len(list(verify(c, summary))), "differences,", dict(summary))
        with a.transaction(), b.transaction():
            for name, query in ORDERED.items():
                s = replay._merge(a, b, query)
                print(f"by order of arrival, {name}: {s.rows}, only left {s.lost}, right {s.extra}")
    return 0 if report.same else 1


def main() -> int:
    match sys.argv[1:]:
        case ["messages", path]:
            messages(path)
        case ["deliver", path, name]:
            deliver(path, name)
        case ["compare", left, right]:
            return compare(left, right)
        case ["drop", name]:
            from conftest import _drop

            _drop(name)
        case _:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
