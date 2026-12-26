"""M4.5: the comparison after a replay must notice more than another number."""

import pytest
from conftest import Database
from local_delivery import deliver_all
from psycopg import Connection
from test_collect_db import one
from test_integrity_db import day, receive

from tenerife.storage import replay
from tenerife.storage.ledger import connect

pytestmark = pytest.mark.db


def replayed(c: Connection, copy: Connection) -> None:
    receive(c, day(5, "1.5"))
    receive(c, day(5, "2.5"), 1)  # every time in conflict
    receive(c, day(3).replace(b'"observation_value":1.5', b'"observation_value":true'), 2)
    receive(c, day(1).replace(b'"observation_value":1.5', b'"observation_value":""'), 3)
    c.execute("UPDATE queue.outbox SET sent_at = NULL")
    deliver_all(c)
    replay.copy_input(c, copy)
    deliver_all(copy)


def test_a_faithful_replay_is_the_same(db: Database, other_db: Database) -> None:
    with connect(db.app) as c, connect(other_db.app) as copy:
        replayed(c, copy)
        report = replay.compare(c, copy)
        assert report.same, report
        assert {name: s.rows for name, s in report.subjects.items()} == {
            "responses": 4, "results": 4, "source rows": 14, "facts": 10,
            "projection": 5, "stream heads": 1,
        }  # fmt: skip
        assert report.history["quarantined rows"] == (3, 3)


@pytest.mark.parametrize(
    ("damage", "where"),
    [
        ("DELETE FROM ledger.decision_evidence WHERE ctid ="
         " (SELECT max(ctid) FROM ledger.decision_evidence)", "evidence links missing or wrong"),
        ("DELETE FROM ledger.decision_evidence WHERE ctid ="
         " (SELECT min(e.ctid) FROM ledger.decision_evidence e JOIN ledger.decision d"
         " USING (stream_id, seq) WHERE d.state = 'conflict')", "evidence links missing or wrong"),
        ("DELETE FROM ledger.decision_evidence", "decisions without evidence"),
        ("UPDATE projection.stream_head SET latest_observed_at = '2020-01-01Z'", "stream heads"),
        ("UPDATE projection.stream_head SET seq = seq + 1", "stream head is not the last"),
        ("UPDATE projection.observation SET state = 'withdrawn'", "projection"),
        ("DELETE FROM ledger.source_row WHERE outcome = 'quarantined'", "source rows"),
        ("DELETE FROM ledger.source_row WHERE outcome = 'missing'",
         "rows that differ from their response"),
        ("UPDATE queue.outbox SET result = NULL, done_at = NULL", "results"),
        ("DELETE FROM queue.outbox WHERE position = 1", "responses"),
        ("INSERT INTO ledger.assertion (stream_id, observed_at, status, value_text, value_number,"
         " unit) SELECT stream_id, now(), 'raw', '1', 1, 'x' FROM ledger.stream", "facts"),
    ],
)  # fmt: skip
def test_every_kind_of_damage_is_reported(
    db: Database, other_db: Database, damage: str, where: str
) -> None:
    with connect(db.app) as c, connect(other_db.app) as copy:
        replayed(c, copy)
        with connect(other_db.owner) as owner:
            assert owner.execute(damage).rowcount > 0
        report = replay.compare(c, copy)
        assert not report.same
        damaged = {n for n, s in report.subjects.items() if s.lost or s.extra}
        damaged |= {n for n, (left, right) in report.checks.items() if right and not left}
        assert where in damaged
        # The business numbers alone would not have told.
        if "evidence" in where:
            assert "projection" not in damaged
            assert one(copy, "SELECT count(*) FROM projection.observation") == 5
        assert not replay.compare(copy, c).same


def test_a_clock_that_stepped_back_is_no_damage(db: Database, other_db: Database) -> None:
    with connect(db.app) as c, connect(other_db.app) as copy:
        replayed(c, copy)
        with connect(db.owner) as owner:
            owner.execute("UPDATE ledger.assertion SET recorded_at = recorded_at + '1 hour'")
        assert replay.compare(c, copy).same


def test_more_collected_since_the_copy_is_named(db: Database, other_db: Database) -> None:
    with connect(db.app) as c, connect(other_db.app) as copy:
        replayed(c, copy)
        receive(c, day(1), 9)
        assert replay.compare(c, copy).subjects["responses"].lost == 1
