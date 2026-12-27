"""M5.1c: an identical row is stored once, and every occurrence is still there.

Most cases run on two databases at once, with and without references, and end with the same
question: is everything that means something equal? (tenerife.storage.replay compare)
"""

import json
import random
import threading
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from confluent_kafka import KafkaException
from conftest import Database
from psycopg import Connection
from reuse_support import Line, allow, body, row
from test_collect_db import NOW, WORK, one
from test_providers import hour, report

from tenerife.domain.model import Fact, FactStatus, MissingRow, ReportedValue, Row, SourceRow
from tenerife.domain.reading import loads_exact
from tenerife.messaging import contract
from tenerife.providers import registry
from tenerife.providers.base import SourceItem
from tenerife.storage import audit, dedup, outbox, read, replay, reuse
from tenerife.storage.ledger import StreamKey, connect, record
from tenerife.storage.reuse import Mode
from tenerife.storage.verify import verify
from tenerife.trace import trace

pytestmark = pytest.mark.db


class Pair:
    """The same responses, once the full way and once with references."""

    def __init__(self, full: Line, short: Line) -> None:
        self.full, self.short = full, short
        self.lines = (full, short)

    def receive(self, content: bytes, minutes: float = 0, **kw: Any) -> UUID:
        receipt = self.full.receive(content, minutes, **kw)
        return self.short.receive(content, minutes, receipt=receipt, **kw)

    def through(self) -> None:
        for line in self.lines:
            line.through()

    def say(self, content: bytes, minutes: float = 0, **kw: Any) -> UUID:
        receipt = self.receive(content, minutes, **kw)
        self.through()
        return receipt

    def references(self) -> int:
        return int(
            one(self.short.c, "SELECT coalesce(sum(cardinality(rows)), 0) FROM ledger.reuse")
        )

    def rows(self) -> tuple[int, int]:
        full, short = (one(line.c, "SELECT count(*) FROM ledger.source_row") for line in self.lines)
        return full, short

    def assert_same(self) -> None:
        assert [line.pending() for line in self.lines] == [0, 0]
        report = replay.compare(self.full.c, self.short.c)
        assert report.same, report
        assert report.history["quarantined rows"][0] == report.history["quarantined rows"][1]
        assert [line.problems() for line in self.lines] == [[], []]
        assert everything_shown(self.full.c) == everything_shown(self.short.c)


def everything_shown(c: Connection) -> list[Any]:
    """The evidence of every time as the API tells it: claims, first and last, how often."""
    keys = c.execute(
        "SELECT s.provider, s.station, s.sensor, s.measurement, o.stream_id, o.observed_at"
        " FROM projection.observation o JOIN ledger.stream s USING (stream_id)"
        " ORDER BY 1, 2, 3, 4, 6"
    ).fetchall()
    c.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    try:
        shown = []
        for *name, stream_id, at in keys:
            found = read.observation(c, stream_id, at)
            assert found is not None
            claims = sorted(found.claims, key=repr)
            shown.append((name, at, found.state, found.value_text, found.unit, claims))
            lines, problems = trace(c, stream_id, at)
            assert not problems
            assert sum("received " in line for line in lines) >= sum(x.responses for x in claims)
        return shown
    finally:
        c.isolation_level = psycopg.IsolationLevel.READ_COMMITTED


@pytest.fixture
def pair(db: Database, other_db: Database) -> Iterator[Pair]:
    allow(other_db.owner)
    found = Pair(Line(db.app), Line(other_db.app, Mode.ACTIVE))
    yield found
    for line in found.lines:
        line.c.close()


# --- the usual case -----------------------------------------------------------


def test_a_repeated_response_keeps_every_occurrence_without_new_rows(pair: Pair) -> None:
    text = body(row(0), row(10, "22.8"))
    pair.say(text)
    for n in range(1, 4):
        pair.say(text, 10 * n)
    assert pair.rows() == (8, 2)
    assert pair.references() == 6
    assert (pair.full.sent, pair.short.sent) == (8, 2)
    pair.assert_same()


def test_the_new_time_goes_the_full_way_beside_the_references(pair: Pair) -> None:
    pair.say(body(row(0), row(10)))
    pair.say(body(row(0), row(10), row(20)), 10)
    assert pair.short.reasons() == {"new": 1}
    pair.say(body(row(0), row(5, '""'), row(10), row(15, "true"), row(20)), 20)
    assert pair.short.reasons() == {"missing": 1, "quarantined": 1}
    assert pair.rows() == (10, 5)
    pair.assert_same()


def test_an_answer_with_many_streams(pair: Pair) -> None:
    metar = json.dumps([report({}), report({"temp": 19}, "GCTS", degrees="19/06")]).encode()
    aemet = f"[{hour(rest=',"ta":4.20,"prec":0.0,"hr":null')}]".encode("latin-1")
    for n in range(3):
        pair.say(metar, 10 * n, provider="metar", work={"adapter": "2"})
        pair.say(aemet, 10 * n, provider="aemet", work={"adapter": "1", "station": "C430E"})
    assert pair.references() > 10
    pair.assert_same()


# --- what must never be taken for the same ------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        (row(0, "22.6"), row(0, "22.60"), "other_meaning"),
        (row(0, "0"), row(0, "null"), "missing"),
        (row(0, "null"), row(0, "0"), "new"),
        (row(0, "0"), row(0, "0.0"), "other_meaning"),
        (row(0, "0"), row(0, "-0"), "other_meaning"),
        (row(0), row(0, validated="22.60"), "other_meaning"),  # raw, then validated
        (row(0), row(0, more=',"flag":"D"'), "other_text"),
        (row(0, more=',"flag":"D"'), row(0, more=',"flag":"T"'), "other_text"),
        (row(0, more=',"window":10'), row(0, more=',"window":60'), "other_text"),
        (row(0, more=',"n":1'), row(0, more=',"n":"1"'), "other_text"),  # number and text
        (row(0, more=',"n":1'), row(0, more=',"n":1.0'), "other_text"),
        (row(0, "22.60"), row(0, '"22.60"'), "other_text"),
        (row(0), row(0, "true"), "quarantined"),
        (row(0), row(10), "new"),
        (row(0), row(0, more=',"a":1,"a":1'), "repeated_name"),
    ],
)
def test_what_differs_goes_the_full_way(pair: Pair, first: str, second: str, reason: str) -> None:
    pair.say(body(first))
    pair.say(body(second), 10)
    assert pair.short.reasons() == {reason: 1}
    assert pair.references() == 0
    pair.say(body(first), 20)
    pair.say(body(second), 30)
    pair.assert_same()


@pytest.mark.parametrize(
    ("other", "work", "reason"),
    [
        (body(row(0)), {"unit": "ºF"}, "other_meaning"),
        (body(row(0), sensor="669"), {"sensor": "669"}, "new"),
        (body(row(0), station="9"), {"station": "9"}, "new"),
        (body(row(0)), {"alias": "HUM"}, "new"),
        (body(row(0), around='"units":"other",'), {}, "other_text"),
    ],
)
def test_another_unit_sensor_station_quantity_or_frame(
    pair: Pair, other: bytes, work: dict[str, str], reason: str
) -> None:
    pair.say(body(row(0)))
    pair.say(other, 10, work=WORK | work)
    assert pair.short.reasons() == {reason: 1}
    pair.assert_same()


def test_two_providers_never_share_a_row(pair: Pair) -> None:
    pair.say(
        f"[{hour(rest=',"ta":22.60')}]".encode("latin-1"),
        provider="aemet",
        work={"adapter": "1", "station": "C430E"},
    )
    pair.say(body(row(0)), 1)
    assert pair.short.reasons() == {"new": 1}
    pair.assert_same()


def test_another_version_of_the_adapter_uses_no_row_of_the_old_one(pair: Pair) -> None:
    text = json.dumps([report({})]).encode()
    for n, version in enumerate(["1", "1", "2", "2", "1"]):
        pair.say(text, n, provider="metar", work={"adapter": version})
        reasons = pair.short.reasons()
        assert reasons == [{"new": 3}, {}, {"other_adapter": 3}, {"other_adapter": 3}, {}][n]
    pair.assert_same()


def test_a_row_that_was_too_early_becomes_valid(pair: Pair) -> None:
    """The same bytes, but the time of arrival changes what they mean."""
    text = body(row(50))  # half an hour after NOW
    pair.say(text)
    assert pair.short.reasons() == {"quarantined": 1}
    pair.say(text, 40)
    assert pair.short.reasons() == {"new": 1}
    pair.say(text, 50)
    assert pair.short.reasons() == {}
    assert one(pair.short.c, "SELECT state FROM projection.observation") == "raw"
    pair.assert_same()


def test_the_same_row_twice_in_one_response(pair: Pair) -> None:
    text = body(row(0), row(0), row(10), row(0, "9"), row(10))
    for n in range(3):
        pair.say(text, n)
    assert pair.short.reasons() == {"several_claims": 3}
    assert pair.rows()[1] == 5 + 3 + 3
    pair.assert_same()


def test_a_row_that_arrived_later_is_no_evidence_for_an_earlier_response(pair: Pair) -> None:
    pair.say(body(row(0)), 30)
    pair.say(body(row(0)), 10)
    assert pair.short.reasons() == {"arrived_later": 1}
    pair.say(body(row(0)), 40)
    pair.assert_same()


# --- A -> B -> A --------------------------------------------------------------

A, B = "22.60", "23.10"


@pytest.mark.parametrize("order", [(A, B, A), (B, A, A), (A, A, B), (A, B, A, B, A)])
def test_a_value_that_comes_back_without_revision_stays_a_conflict(
    pair: Pair, order: tuple[str, ...]
) -> None:
    for n, value in enumerate(order):
        pair.say(body(row(10, value)), 10 * n)
    assert one(pair.short.c, "SELECT state FROM projection.observation") == "conflict"
    pair.assert_same()


def test_the_correction_is_still_under_way_when_the_old_value_returns(pair: Pair) -> None:
    pair.say(body(row(10, A)))
    pair.receive(body(row(10, B)), 10)
    for line in pair.lines:
        line.relay()
    late = {line: line.under_way[:] for line in pair.lines}
    for line in pair.lines:
        line.under_way.clear()
    pair.say(body(row(10, A)), 20)
    assert one(pair.short.c, "SELECT state FROM projection.observation") == "raw"
    assert pair.references() == 1  # nothing said so far that anything else is there
    for line in pair.lines:
        line.under_way = late[line]
        line.sink()
    assert one(pair.short.c, "SELECT state FROM projection.observation") == "conflict"
    pair.say(body(row(10, A)), 30)
    assert pair.short.reasons() == {"several_claims": 1}
    pair.assert_same()


def test_the_flag_that_comes_back(pair: Pair) -> None:
    good, doubtful = row(10, A, more=',"flag":"T"'), row(10, A, more=',"flag":"D"')
    for n, text in enumerate([good, doubtful, good, doubtful]):
        pair.say(body(text), 10 * n)
    # Only the first text has an anchor. The other one is stored each time.
    assert pair.rows() == (4, 3)
    pair.assert_same()


@dataclass(frozen=True, slots=True)
class Revised:
    """A made-up provider with revisions and withdrawals, which none of the real ones has."""

    provider: str = "synthetic"
    version: str = "1"

    def stream_key(self, work: Mapping[str, str]) -> StreamKey:
        return StreamKey("synthetic", work["station"], "1", "unknown", "TEMP", "mean", "utc")

    def split(self, work: Mapping[str, str], body: bytes) -> list[SourceItem]:
        return [SourceItem(f"[{n}]", item["at"], item) for n, item in enumerate(loads_exact(body))]

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        assert isinstance(content, dict)
        at = datetime.fromisoformat(content["at"]).replace(tzinfo=UTC)
        if content.get("withdrawn"):
            fact = Fact(at, FactStatus.WITHDRAWN, None, int(content["rev"]))
        elif content["value"] is None:
            return MissingRow(event_id, at)
        else:
            value = ReportedValue(str(content["value"]), "°C")
            fact = Fact(at, FactStatus.RAW, value, int(content["rev"]))
        return SourceRow(event_id, fact)


def revised(rev: int, value: str | None, withdrawn: bool = False) -> bytes:
    said = value if value is not None else "null"
    more = ',"withdrawn":true' if withdrawn else ""
    return f'[{{"at":"2026-01-15T12:10:00","value":{said},"rev":{rev}{more}}}]'.encode()


@pytest.mark.parametrize("shuffled", [False, True])
def test_real_revisions_decide_and_a_withdrawal_is_not_a_gap(
    pair: Pair, monkeypatch: pytest.MonkeyPatch, shuffled: bool
) -> None:
    monkeypatch.setitem(registry.ADAPTERS, ("synthetic", "1"), Revised())
    said = [
        revised(1, A),
        revised(2, B),
        revised(3, A),
        revised(3, A),
        revised(3, None),
        revised(4, None, withdrawn=True),
        revised(4, None, withdrawn=True),
        revised(5, A),
        revised(5, A),
    ]
    # The rule in force (decide-v1): a raw value does not undo a withdrawal.
    for keep, state in ((4, ("raw", A)), (7, ("withdrawn", None)), (9, ("withdrawn", None))):
        start = {4: 0, 7: 4, 9: 7}[keep]
        part = list(enumerate(said))[start:keep]
        if shuffled:
            random.Random(keep).shuffle(part)
        for n, text in part:
            pair.say(text, n, provider="synthetic", work=WORK | {"adapter": "1"})
        for line in pair.lines:
            found = one(line.c, "SELECT state, value_text FROM projection.observation")
            assert found == state
    pair.assert_same()


def test_a_withdrawal_repeated_alone_is_referred_to(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(registry.ADAPTERS, ("synthetic", "1"), Revised())
    for n in range(3):
        pair.say(
            revised(4, None, withdrawn=True),
            n,
            provider="synthetic",
            work=WORK | {"adapter": "1"},
        )
    assert pair.references() == 2
    pair.assert_same()


# --- deliveries, losses and parallel work -------------------------------------


def test_the_same_messages_again_and_a_resend_change_nothing(pair: Pair) -> None:
    pair.say(body(row(0)))
    pair.receive(body(row(0), row(10)), 10)
    for line in pair.lines:
        line.relay()
        again = line.under_way[:]
        line.under_way.clear()  # lost on the way
        assert line.pending() == 1
        outbox.resend(line.c, timedelta(0))
        line.relay()
        line.under_way += again + again
        line.sink()
    assert pair.references() == 1
    pair.assert_same()


def test_the_first_decision_is_final_whatever_the_mode_is_later(pair: Pair) -> None:
    short = pair.short
    pair.say(body(row(0)))
    pair.receive(body(row(0), row(10)), 10)
    short.up = False  # decided, but Kafka is away
    with pytest.raises(KafkaException):
        short.relay()
    assert pair.references() == 1 and short.pending() == 1
    short.up, short.mode = True, Mode.OFF
    pair.through()
    assert pair.references() == 1 and pair.rows() == (3, 2)
    pair.say(body(row(0), row(10)), 20)
    assert pair.references() == 1 and pair.rows() == (5, 4)
    short.mode = Mode.SHADOW
    pair.receive(body(row(0), row(10)), 30)
    short.relay()
    short.mode = Mode.ACTIVE
    outbox.resend(short.c, timedelta(0))
    pair.through()
    assert pair.rows() == (7, 6)
    pair.assert_same()


def test_a_row_that_is_not_committed_yet_is_no_evidence(pair: Pair, other_db: Database) -> None:
    text = body(row(0))
    first = pair.receive(text)
    second = pair.receive(text, 10)
    pair.full.through()
    short = pair.short
    with connect(other_db.app) as writer, writer.transaction():
        job = outbox.stored(writer, first)
        assert job is not None
        adapter = registry.adapter_for(job.provider, job.work)
        rows = contract.parse(adapter, job.work, job.body, first, job.received_at)
        record(writer, adapter.stream_key(job.work), rows)
        short.relay()  # decides about both while the row is only promised
        assert one(short.c, "SELECT sum(reused) FROM ledger.reuse_plan") == 0
        raise psycopg.Rollback
    short.sink()
    assert second
    assert pair.rows() == (2, 2)
    pair.assert_same()


def test_parallel_relays_and_sinks_end_with_the_same_result(pair: Pair, other_db: Database) -> None:
    texts = [body(*[row(n, v) for n in range(20)]) for v in ("1", "1", "1", "2")]
    pair.say(texts[0])
    for n in range(1, 13):
        pair.receive(texts[n % 4], n)
    pair.full.through()
    errors: list[BaseException] = []

    def work() -> None:
        line = Line(other_db.app, Mode.ACTIVE)
        try:
            for _ in range(3):  # everybody takes the same work, on purpose without the lock
                line.through()
                outbox.resend(line.c, timedelta(0))
        except BaseException as error:
            errors.append(error)
        finally:
            line.c.close()

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    outbox.resend(pair.short.c, timedelta(0))
    pair.short.through()
    assert pair.references() > 0
    pair.assert_same()


def test_a_crash_after_the_decision_or_before_the_note_of_sending(pair: Pair) -> None:
    pair.say(body(row(0)))
    pair.receive(body(row(0), row(10)), 10)
    pair.full.through()
    short = pair.short
    with short.c.transaction():
        short.relay()
        raise psycopg.Rollback  # nothing of it was committed, but the messages are out
    assert pair.references() == 0 and len(short.under_way) == 1
    short.through()
    assert pair.references() == 1
    pair.assert_same()


def test_a_half_stored_response_does_not_prove_itself(pair: Pair) -> None:
    """Sent without a decision, half of it arrived, and it is sent again in the active mode."""
    pair.receive(body(row(0), row(10)))
    pair.short.mode = Mode.OFF
    for line in pair.lines:
        line.relay()
        del line.under_way[1:]
        line.sink()
        outbox.resend(line.c, timedelta(0))
    pair.short.mode = Mode.ACTIVE
    pair.through()
    assert pair.short.reasons() == {"own": 1, "new": 1}
    pair.assert_same()


def test_a_response_without_any_new_row_is_closed_by_the_relay(pair: Pair) -> None:
    pair.say(body(row(0)))
    receipt = pair.receive(body(row(0)), 10)
    pair.short.relay()
    assert pair.short.under_way == []
    assert (
        one(pair.short.c, f"SELECT result FROM queue.outbox WHERE receipt_id = '{receipt}'")
        == "delivered"
    )


# --- the second look at finished days -----------------------------------------


def test_the_audit_counts_an_occurrence_by_reference(pair: Pair) -> None:
    """What the audited response first brought is confirmed by a later one, by reference."""
    window = {"audit_from": "2026-01-15T00:00:00+00:00", "audit_to": "2026-01-16T00:00:00+00:00"}
    pair.receive(body(row(0), row(10)), 0, work=WORK | window)
    for line in pair.lines:
        line.relay()
        line.sink()
    pair.say(body(row(0), row(10)), 10)
    pair.say(body(row(0), row(10)), 20, work=WORK | window)
    query = "SELECT before, after FROM ledger.reconciliation ORDER BY after->>'equal', recorded_at"
    looks = [line.c.execute(query).fetchall() for line in pair.lines]
    assert looks[0] == looks[1] and len(looks[0]) == 2
    for line in pair.lines:
        receipt, stream = one(
            line.c, "SELECT receipt_id, stream_id FROM ledger.reconciliation ORDER BY recorded_at"
        )
        others = audit._without(line.c, receipt, stream, (NOW - timedelta(days=1), NOW))
        assert len(others) == 2  # known without the first response, too
    pair.assert_same()


# --- shadow and permission ----------------------------------------------------


def test_shadow_only_counts(pair: Pair) -> None:
    pair.short.mode = Mode.SHADOW
    for n in range(3):
        pair.say(body(row(0), row(10), row(20, '""')), 10 * n)
    assert pair.rows() == (9, 9) and pair.full.sent == pair.short.sent
    found = dedup.status(pair.short.c)
    assert found["reference_count"] == 0
    assert found["shadow"] == {
        "responses": 3,
        "received_occurrences": 9,
        "duplicate_occurrences": 4,
        "full_processing_fallback_count": 5,
        "fallback_reasons": {"missing": 3, "new": 2},
        "dedup_ratio": 0.4444,
    }
    summary: Counter[str] = Counter()
    assert list(verify(pair.short.c, summary)) == []
    assert summary["shadow references"] == 4
    pair.assert_same()


def test_active_needs_the_permission_of_the_owner(db: Database) -> None:
    line = Line(db.app, Mode.ACTIVE)
    with pytest.raises(reuse.NotPermitted):
        reuse.require_permit(line.c)
    line.receive(body(row(0)))
    line.through()
    line.receive(body(row(0)), 10)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        line.relay()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        dedup.permit(line.c, "not the owner")
    line.mode = Mode.OFF
    line.through()
    assert line.pending() == 0 and line.problems() == []
    line.c.close()


@pytest.mark.parametrize("text", ["on", "ACTIVE", " active", "true"])
def test_a_misspelt_mode_is_an_error(text: str) -> None:
    assert reuse.configured({}) is reuse.configured({"TENERIFE_DEDUP_MODE": ""}) is Mode.OFF
    with pytest.raises(ValueError, match="is not a valid Mode"):
        reuse.configured({"TENERIFE_DEDUP_MODE": text})


# --- the database refuses, verify finds ---------------------------------------


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"rows": [999]}, psycopg.errors.ForeignKeyViolation),
        ({"rows": "missing"}, psycopg.errors.ForeignKeyViolation),
        ({"rows": "other stream"}, psycopg.errors.ForeignKeyViolation),
        ({"rows": [1, 1]}, psycopg.errors.CheckViolation),
        ({"positions": "{[0,3)}"}, psycopg.errors.CheckViolation),
        ({"active": False}, psycopg.errors.CheckViolation),
        ({"receipt_id": uuid4()}, psycopg.errors.CheckViolation),
        ({"last_at": NOW + timedelta(days=11)}, psycopg.errors.CheckViolation),
    ],
)
def test_the_database_itself_refuses_a_reference_to_nothing(
    pair: Pair, change: dict[str, Any], error: type[Exception]
) -> None:
    c = pair.short.c
    pair.say(body(row(0), row(10, '""')))
    pair.say(body(row(0), sensor="669"), 1, work=WORK | {"sensor": "669"})
    receipt = pair.say(body(row(20)), 10)
    stream = one(c, "SELECT stream_id FROM ledger.stream WHERE sensor = '668'")
    good = one(c, "SELECT row_no FROM ledger.source_row WHERE outcome = 'fact' ORDER BY row_no")
    values = {
        "receipt_id": receipt,
        "stream_id": stream,
        "active": True,
        "first_at": NOW,
        "last_at": NOW,
        "positions": "{[0,1)}",
        "rows": [good],
    } | change
    if values["rows"] == "missing":
        values["rows"] = [one(c, "SELECT row_no FROM ledger.source_row WHERE outcome = 'missing'")]
    if values["rows"] == "other stream":
        values["rows"] = [
            one(c, f"SELECT row_no FROM ledger.source_row WHERE stream_id <> {stream}")
        ]
    with pytest.raises(error):
        c.execute(
            "INSERT INTO ledger.reuse VALUES (%(receipt_id)s, %(stream_id)s, %(active)s,"
            " %(first_at)s, %(last_at)s, %(positions)s::int4multirange, %(rows)s)",
            values,
        )


DAMAGE = [
    ("DELETE FROM ledger.source_row WHERE row_no = (SELECT min(rows[1]) FROM ledger.reuse)", True),
    ("UPDATE ledger.source_row SET content = replace(content, '22.60', '22.61')"
     " WHERE row_no = (SELECT min(rows[1]) FROM ledger.reuse)", True),
    ("UPDATE ledger.reuse SET rows = ARRAY[rows[2], rows[1]]", True),
    ("DELETE FROM ledger.reuse", True),
    ("UPDATE ledger.reuse SET positions = '{[1,3)}'", True),
    ("UPDATE ledger.reuse_plan SET reused = 0", True),
    ("DELETE FROM projection.anchor", False),  # only a memory, not a proof
]  # fmt: skip


@pytest.mark.parametrize(("damage", "found"), DAMAGE)
def test_every_damage_to_a_reference_is_found(
    pair: Pair, other_db: Database, damage: str, found: bool
) -> None:
    pair.say(body(row(0), row(10, "7")))
    pair.say(body(row(0), row(10, "7")), 10)
    with psycopg.connect(other_db.url("postgres"), autocommit=True) as admin:
        admin.execute("SET session_replication_role = replica")  # past every check
        assert admin.execute(damage).rowcount > 0
    assert bool(pair.short.problems()) is found
    if found:
        assert not replay.compare(pair.full.c, pair.short.c).same


def test_a_damaged_anchor_cannot_pass_for_the_original(pair: Pair, other_db: Database) -> None:
    pair.say(body(row(0, more=',"flag":"T"')))
    pair.say(body(row(0, more=',"flag":"T"')), 10)
    with psycopg.connect(other_db.url("postgres"), autocommit=True) as admin:
        admin.execute("UPDATE projection.anchor SET original = replace(original, 'T\"}', 'D\"}')")
    pair.say(body(row(0, more=',"flag":"D"')), 20)
    assert pair.references() == 2
    assert "the text of row" in str(pair.short.problems())


def test_a_response_is_not_closed_on_a_broken_reference(pair: Pair, other_db: Database) -> None:
    pair.say(body(row(0)))
    pair.receive(body(row(0), row(10)), 10)
    pair.short.relay()
    with psycopg.connect(other_db.url("postgres"), autocommit=True) as admin:
        admin.execute("SET session_replication_role = replica")
        admin.execute("DELETE FROM ledger.source_row")
    pair.short.sink()
    assert pair.short.pending() == 1


# --- the way back -------------------------------------------------------------


def test_expanded_references_are_ordinary_rows_again(pair: Pair) -> None:
    for n in range(4):
        pair.say(body(row(0), row(10)), 10 * n)
    assert pair.rows() == (8, 2)
    pair.assert_same()
    assert dedup.expand(pair.short.c) == 6
    assert dedup.expand(pair.short.c) == 0
    assert pair.rows() == (8, 8)
    pair.assert_same()
    columns = "event_id, outcome, content"
    left, right = (
        line.c.execute(f"SELECT {columns} FROM ledger.source_row ORDER BY 1").fetchall()
        for line in pair.lines
    )
    assert left == right


def test_old_anchors_are_forgotten_and_found_again(pair: Pair) -> None:
    pair.say(body(row(0)))
    pair.say(body(row(0)), 10)
    assert reuse.forget_old_anchors(pair.short.c) == (
        1 if datetime.now(UTC) - NOW > reuse.ANCHORS_KEPT else 0
    )
    pair.say(body(row(0)), 20)
    assert pair.references() == 2
    pair.assert_same()
