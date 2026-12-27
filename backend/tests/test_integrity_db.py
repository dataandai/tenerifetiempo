"""M4.5: only the stored response says how many rows there are and what is in them.

Every case speaks to the sink as Kafka would. No Kafka is needed for that.
"""

import json
import threading
from collections import Counter
from collections.abc import Iterator, Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import Database
from fastapi.testclient import TestClient
from psycopg import Connection
from test_api_db import rows
from test_collect_db import NOW, WORK, one
from test_contract import flink
from test_sink_db import Message

from tenerife.api import create_app
from tenerife.domain.model import MissingRow, collect
from tenerife.ingestion.http import Attempt
from tenerife.messaging import sink
from tenerife.messaging.contract import raw_messages, source_row
from tenerife.messaging.relay import relay_next
from tenerife.providers.cabildo import V1
from tenerife.storage import outbox
from tenerife.storage.ledger import connect, record
from tenerife.storage.receipts import save
from tenerife.storage.verify import verify

pytestmark = pytest.mark.db


@pytest.fixture
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app(db.app, lambda _: NOW)) as client:
        yield client


def day(count: int, value: str = "1.5") -> bytes:
    """``count`` rows, ten minutes apart, all before NOW."""
    start = NOW.replace(tzinfo=None, second=0) - count * timedelta(minutes=10)
    text = ",".join(
        f'{{"observation_date":"{start + n * timedelta(minutes=10):%Y-%m-%dT%H:%M:%S}",'
        f'"observation_value":{value},"validated_value":""}}'
        for n in range(count)
    )
    return (
        '{"readings":{"id_weatherstation":7,"sensors":'
        f'[{{"id_weatherstationsensor":668,"values":[{text}]}}]}}}}'
    ).encode()


def receive(c: Connection, body: bytes, minutes: int = 0) -> UUID:
    at = NOW + timedelta(minutes=minutes)
    attempt = Attempt("http://synthetic/x", at, at, 200, body)
    save(c, "cabildo", attempt, WORK)
    outbox.mark_sent(c, attempt.receipt_id)
    return attempt.receipt_id


def sent(receipt: UUID, body: bytes, **changes: Any) -> list[bytes]:
    """The raw messages for ``body``, each with ``changes``, as if of ``receipt``."""
    return [
        json.dumps(json.loads(value) | changes, ensure_ascii=False).encode()
        for _, value in raw_messages(V1, WORK, body, receipt, NOW)
    ]


_offset = iter(range(1_000_000))


def store(c: Connection, values: Sequence[bytes], **verdict: Any) -> None:
    batch = [Message(flink(value, **verdict), next(_offset)) for value in values]
    sink.store(c, batch)  # type: ignore[arg-type]


def status(c: Connection, receipt: UUID) -> str | None:
    found: str | None = one(c, f"SELECT result FROM queue.outbox WHERE receipt_id = '{receipt}'")
    return found


def shown(client: TestClient) -> list[str | None]:
    found = client.get("/api/v1/stations/7/latest").json()["measurements"]
    return [m["value_text"] for m in found]


# --- P0-01 --------------------------------------------------------------------


def test_100_of_144_rows_are_not_a_delivered_response(db: Database) -> None:
    with connect(db.app) as c:
        body = day(144)
        receipt = receive(c, body)
        false = sent(receipt, body, rows="100")[:100]
        store(c, false)
        assert status(c, receipt) is None
        # The way back stays open, and afterwards every position is there once.
        assert outbox.resend(c, timedelta(0)) == 1
        store(c, sent(receipt, body)[:100])
        assert status(c, receipt) is None
        store(c, sent(receipt, body)[100:])
        assert status(c, receipt) == "delivered"
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 144


def test_repeated_and_foreign_rows_do_not_complete_a_response(db: Database) -> None:
    with connect(db.app) as c:
        body = day(4)
        receipt, other = receive(c, body), receive(c, day(4, "2.5"), 1)
        good = sent(receipt, body)
        store(c, [good[0]] * 4)
        store(c, sent(other, day(4, "2.5")))
        store(c, good[:3])
        assert status(c, receipt) is None
        store(c, good[3:])
        assert status(c, receipt) == "delivered"


@pytest.mark.parametrize("count", ["5", "100000000", "-1", "x"])
def test_a_false_count_neither_completes_nor_blocks(db: Database, count: str) -> None:
    with connect(db.app) as c:
        body = day(4)
        receipt = receive(c, body)
        store(c, sent(receipt, body, rows=count))
        assert status(c, receipt) is None
        store(c, sent(receipt, body))
        assert status(c, receipt) == "delivered"


def test_the_outcomes_stay_apart(db: Database) -> None:
    body = rows((0, "1.0", '""'), (10, '""', '""'), (20, "true", '""'))
    with connect(db.app) as c:
        receipt = receive(c, body)
        values = sent(receipt, body)
        store(c, values[:2])
        found: dict[str, str] = dict(c.execute("SELECT split_part(event_id, 'values', 2), outcome"
                               " FROM ledger.source_row").fetchall())  # fmt: skip
        # The third is simply not there: unprocessed is not the same as missing.
        assert found == {"[0]": "fact", "[1]": "missing"}
        assert status(c, receipt) is None
        store(c, values[2:])
        assert one(c, "SELECT outcome FROM ledger.source_row WHERE event_id LIKE '%[2]'") == (
            "quarantined"
        )
        assert status(c, receipt) == "delivered"


def test_two_sinks_close_a_response_once(db: Database) -> None:
    body = day(40)
    with connect(db.app) as c:
        receipt = receive(c, body)
        values = sent(receipt, body)
        start = threading.Barrier(2)

        def work(half: list[bytes]) -> None:
            with connect(db.app) as other:
                start.wait()
                store(other, half)

        threads = [threading.Thread(target=work, args=(h,)) for h in (values[:20], values[20:])]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert status(c, receipt) == "delivered"
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 40


class Collecting:
    """A broker that takes everything."""

    def __init__(self) -> None:
        self.sent: list[bytes] = []

    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        self.sent += [value for _, value in messages]

    def reachable(self) -> bool:
        return True


def test_an_empty_response_is_complete_and_an_unreadable_one_never(db: Database) -> None:
    with connect(db.app) as c:
        empty = receive(c, day(0))
        broken = receive(c, b'{"readings":{}}', 1)
        c.execute("UPDATE queue.outbox SET sent_at = NULL")
        # Rows for them can only be false. They neither get in nor close anything.
        store(c, sent(empty, TRUE) + sent(broken, TRUE))
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 0
        assert (status(c, empty), status(c, broken)) == (None, None)
        while relay_next(c, Collecting()):
            pass
        assert (status(c, empty), status(c, broken)) == ("delivered", "unusable")


# --- P0-02 --------------------------------------------------------------------

TRUE, FALSE = rows((20, "22.60", '""')), rows((20, "26.60", '""'))


@pytest.mark.parametrize("order", ["false first", "true first"])
@pytest.mark.parametrize("batches", ["one", "two", "two with a restart"])
def test_a_value_the_response_does_not_contain_is_never_shown(
    db: Database, client: TestClient, order: str, batches: str
) -> None:
    c = connect(db.app)
    receipt = receive(c, TRUE)
    values = [sent(receipt, FALSE)[0], sent(receipt, TRUE)[0]]
    if order == "true first":
        values.reverse()
    if batches == "one":
        store(c, values)
        assert shown(client) == ["22.60"]
    else:
        for value in values:
            store(c, [value])
            assert "26.60" not in shown(client)
            if "restart" in batches:
                c.close()
                c = connect(db.app)
    assert shown(client) == ["22.60"]
    assert status(c, receipt) == "delivered"
    # The attempt is kept for diagnosis.
    assert b"26.60" in one(c, "SELECT payload FROM ledger.rejected_message")
    c.close()


@pytest.mark.parametrize(
    "change",
    [
        {"station": "58"},
        {"sensor": "667"},
        {"alias": "HUM"},
        {"unit": "%"},
        {"received_at": "2027-01-15T12:21:00+00:00"},
        {"observation_date": "2026-01-15T12:10:00"},
        {"row": json.dumps({"observation_date": "2026-01-15T12:20:00",
                            "observation_value": "22.6", "validated_value": ""})},
        {"row": json.dumps({"observation_date": "2026-01-15T12:20:00",
                            "observation_value": "22.60", "validated_value": "22.60"})},
        {"row": json.dumps({"observation_date": "2026-01-15T12:10:00",
                            "observation_value": "22.60", "validated_value": ""}),
         "observation_date": "2026-01-15T12:10:00"},
        {"row": None},
    ],
    ids=lambda change: "+".join(change) if isinstance(change, dict) else str(change),
)  # fmt: skip
def test_no_field_can_differ_from_the_response(
    db: Database, client: TestClient, change: dict[str, Any]
) -> None:
    with connect(db.app) as c:
        receipt = receive(c, TRUE)
        store(c, sent(receipt, TRUE, **change))
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 0
        assert (shown(client), status(c, receipt)) == ([], None)
        store(c, sent(receipt, TRUE))
        assert (shown(client), status(c, receipt)) == (["22.60"], "delivered")


@pytest.mark.parametrize("time", [None, "2026-01-15T12:10:00"])
def test_a_damaged_time_of_flink_does_not_block_the_row(
    db: Database, client: TestClient, time: str | None
) -> None:
    with connect(db.app) as c:
        receipt = receive(c, TRUE)
        store(c, sent(receipt, TRUE), observed_at=time)
        assert (shown(client), status(c, receipt)) == ([], None)
        store(c, sent(receipt, TRUE))
        assert (shown(client), status(c, receipt)) == (["22.60"], "delivered")


def test_a_correction_in_a_response_of_its_own_still_counts(
    db: Database, client: TestClient
) -> None:
    checked = rows((20, "22.60", "26.60"))
    with connect(db.app) as c:
        store(c, sent(receive(c, TRUE), TRUE))
        again = receive(c, checked, 1)
        values = [
            json.dumps(json.loads(v) | {"received_at": (NOW + timedelta(minutes=1)).isoformat()})
            for v in sent(again, checked)
        ]
        store(c, [v.encode() for v in values])
        assert shown(client) == ["26.60"]
        assert status(c, again) == "delivered"


def test_a_stranger_is_rejected(db: Database, client: TestClient) -> None:
    with connect(db.app) as c:
        store(c, sent(uuid4(), TRUE))
        assert shown(client) == []
        assert "unknown receipt" in one(c, "SELECT reason FROM ledger.rejected_message")


# --- What older versions may have left behind ----------------------------------


def test_verify_finds_what_was_accepted_before_and_changes_nothing(db: Database) -> None:
    with connect(db.app) as c:
        body = day(4)
        good, short, other = receive(c, body), receive(c, body, 1), receive(c, TRUE, 2)
        for receipt, minutes in ((good, 0), (short, 1)):
            at = (NOW + timedelta(minutes=minutes)).isoformat()
            store(c, sent(receipt, body, received_at=at)[: 4 if receipt == good else 3])
        outbox.finish(c, short, "delivered", None)
        message = json.loads(sent(other, FALSE)[0])
        record(c, V1.stream_key(WORK), collect([source_row(V1, message)]))
        record(c, V1.stream_key(WORK), collect([MissingRow("stranger", NOW)]))
        summary: Counter[str] = Counter()
        found = list(verify(c, summary))
        assert [f["problem"] for f in found if f.get("receipt") == str(short)] == [
            "delivered, incomplete"
        ]
        (wrong,) = [f["problem"] for f in found if f.get("receipt") == str(other)]
        assert "26.60" in str(wrong) and "22.60" in str(wrong)
        assert found[-1] == {"problem": "rows that no stored response has", "count": 1}
        assert len(found) == 3
        assert summary["rows checked"] == 9
        assert list(verify(c, Counter())) == found
        # A row accepted wrongly keeps its response open for ever, in plain sight.
        store(c, [json.dumps(json.loads(v) | {"received_at": (NOW + timedelta(minutes=2))
              .isoformat()}).encode() for v in sent(other, TRUE)])  # fmt: skip
        assert status(c, other) is None
