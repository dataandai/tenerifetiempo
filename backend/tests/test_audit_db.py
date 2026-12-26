"""T10 on the real path: request, comparison, repair through the normal ledger."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from conftest import Database
from psycopg import Connection
from simulator import Simulator, reply, simulator
from test_collect_db import one
from test_schedule_db import Clock, add, archive, drive

from tenerife.ingestion.deliver import deliver_next
from tenerife.storage.audit import report
from tenerife.storage.ledger import connect

pytestmark = pytest.mark.db

DAY = datetime(2026, 1, 14, tzinfo=UTC)
AUDIT = "/readings/station/7/sensor/6687/from/2026-01-14/to/2026-01-15/1"
TEN = timedelta(minutes=10)


def body(rows: dict[datetime, tuple[Any, Any]]) -> bytes:
    values = [
        {
            "observation_date": f"{at:%Y-%m-%dT%H:%M:%S}",
            "observation_value": raw,
            "validated_value": checked,
        }
        for at, (raw, checked) in rows.items()
    ]
    sensor = {"id_weatherstationsensor": 6687, "values": values}
    return json.dumps({"readings": {"id_weatherstation": 7, "sensors": [sensor]}}).encode()


def day() -> dict[datetime, tuple[Any, Any]]:
    return {DAY + n * TEN: ((DAY + n * TEN).hour, "") for n in range(145)}


def collected(c: Connection, source: Simulator, clock: Clock) -> None:
    """The day is stored by the live request, the audit of 15 January is still ahead."""
    source.default = archive(clock)
    add(c, source, "7", since=date(2026, 1, 14))
    clock.at = datetime(2026, 1, 15, 0, 30, tzinfo=UTC)
    drive(c, source, clock, clock.at + timedelta(minutes=2))
    assert AUDIT not in source.requests


def audited(c: Connection, source: Simulator, clock: Clock) -> tuple[dict[str, Any], ...]:
    clock.at = datetime(2026, 1, 15, 1, 5, tzinfo=UTC)
    drive(c, source, clock, clock.at + timedelta(minutes=2))
    while deliver_next(c):
        pass
    assert source.requests.count(AUDIT) == 1
    found: tuple[dict[str, Any], ...] = one(c, "SELECT before, after FROM ledger.reconciliation")
    return found


def value(c: Connection, at: datetime) -> tuple[Any, ...]:
    found: tuple[Any, ...] = one(
        c, "SELECT state, value_text FROM projection.observation WHERE observed_at = %s", [at]
    )
    return found


def test_an_unchanged_day_is_equal(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        collected(c, source, clock)
        before, after = audited(c, source, clock)
        assert before == after
        assert before["equal"] == 144
        lines, clean = report(c)
        assert clean and "2026-01-14..2026-01-15 equal 144->144" in lines[0]


def test_late_validation_new_row_lost_row_and_silent_change(db: Database) -> None:
    clock = Clock()
    changed = day()
    validated, rewritten, gone, never = (DAY + n * TEN for n in (6, 12, 18, 24))
    changed[validated] = (1, 1.5)
    changed[rewritten] = (99, "")
    del changed[gone]
    first = {at: v for at, v in day().items() if at != never}
    with simulator() as source, connect(db.app) as c:
        for path in (
            "/readings/station/7/sensor/6687/from/2026-01-14/to/2026-01-16/1",
            "/readings/station/7/sensor/6687/from/2026-01-13/to/2026-01-15/1",
        ):
            source.answers[path] = reply(200, body(first))
        source.answers[AUDIT] = reply(200, body(changed))
        collected(c, source, clock)
        # Same number of rows on both sides, different times.
        assert len(first) == len(changed) == 144
        before, after = audited(c, source, clock)

        assert before["different"] == [validated.isoformat(), rewritten.isoformat()]
        assert before["local_missing"] == [never.isoformat()]
        assert before["local_extra"] == [gone.isoformat()]
        # Repaired from the source's own rows, nothing invented.
        assert after["local_missing"] == []
        assert value(c, validated) == ("validated", "1.5")
        assert value(c, never) == ("raw", "4")
        # Two raw claims without a version: no number, and the difference stays visible.
        assert after["different"] == [rewritten.isoformat()]
        assert value(c, rewritten) == ("conflict", None)
        # A row the source dropped is not a withdrawal.
        assert after["local_extra"] == [gone.isoformat()]
        assert value(c, gone) == ("raw", "3")
        assert not report(c)[1]


def test_an_unreachable_source_is_unknown_not_missing(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.answers[AUDIT] = reply(404, b"{}")
        collected(c, source, clock)
        clock.at = datetime(2026, 1, 15, 1, 5, tzinfo=UTC)
        drive(c, source, clock, clock.at + timedelta(hours=3))
        assert source.requests.count(AUDIT) == 1  # the next look is tomorrow
        assert one(c, "SELECT count(*) FROM ledger.reconciliation") == 0
        lines, clean = report(c)
        assert not clean
        assert lines == ["7/TEMP: 2026-01-14..2026-01-15 unknown, http_404"]


def test_the_audit_window_is_at_most_nine_finished_days(db: Database) -> None:
    clock = Clock()
    with simulator() as source, connect(db.app) as c:
        source.default = archive(clock)
        add(c, source, "7", since=date(2025, 12, 20))
        drive(c, source, clock, clock.at + timedelta(minutes=3))
        assert c.execute(
            "SELECT window_from::text, window_to::text FROM queue.task WHERE kind = 'audit'"
        ).fetchall() == [("2026-01-06", "2026-01-15")]
        assert one(c, "SELECT (after->>'equal')::int FROM ledger.reconciliation") == 9 * 144
