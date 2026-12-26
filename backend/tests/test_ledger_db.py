"""The ledger on a real PostgreSQL. Run with: uv run pytest -m db"""

import json
import random
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import permutations
from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import Database
from db_support import KEY, at, batch, raw, row
from psycopg import Connection, errors
from test_ordering_cases import CASES, expected, rows_of

from tenerife.domain.decide import project
from tenerife.domain.model import Fact, FactStatus, ParsedReadings, ReportedValue, SourceRow
from tenerife.providers.cabildo import parse_readings
from tenerife.storage.ledger import connect, current, facts_by_time, known_at, latest, record
from tenerife.storage.rebuild import rebuild

pytestmark = pytest.mark.db


def count(connection: Connection, table: str) -> int:
    found = connection.execute(f"SELECT count(*) FROM {table}").fetchone()
    assert found is not None
    return int(found[0])


def rebuilt_differences(db: Database) -> dict[str, int]:
    with connect(db.owner) as owner:
        return rebuild(owner, "rebuilt")


SAME = {"stream_head": 0, "observation": 0}


def stored_summary(connection: Connection, stream_id: int) -> dict[str, Any]:
    newest = latest(connection, stream_id)
    return {
        "by_time": {
            when: (d.state.value, d.value.text if d.value else None)
            for when, d in current(connection, stream_id).items()
        },
        "latest_at": newest[0] if newest else None,
        "facts": count(connection, "ledger.assertion"),
        "source_rows": count(connection, "ledger.source_row"),
    }


@pytest.mark.parametrize("case_id", CASES)
def test_contract_case_row_by_row(db: Database, case_id: str) -> None:
    case = CASES[case_id]
    rows = rows_of(case)
    with connect(db.app) as c:
        for event_id in case["deliveries"]:
            stream_id = record(c, KEY, batch(rows[event_id])).stream_id
        assert stored_summary(c, stream_id) == expected(case)
        # Every distinct state was logged, and a repeated delivery logged nothing.
        logged = count(c, "ledger.decision")
        for event_id in case["deliveries"]:
            assert record(c, KEY, batch(rows[event_id])).decisions == 0
        assert count(c, "ledger.decision") == logged
        assert stored_summary(c, stream_id) == expected(case)
    assert rebuilt_differences(db) == SAME


def test_every_order_of_every_case_ends_the_same(db: Database) -> None:
    with connect(db.app) as c:
        for case_id, case in CASES.items():
            rows = rows_of(case)
            orders = list(permutations(rows))
            for n, order in enumerate(random.Random(case_id).sample(orders, min(24, len(orders)))):
                key = type(KEY)("synthetic", case_id, str(n), *["x"] * 4)
                for event_id in order:
                    own = SourceRow(f"{case_id}/{n}/{event_id}", rows[event_id].fact)
                    stream_id = record(c, key, batch(own)).stream_id
                want = expected(case)
                view = current(c, stream_id)
                assert {
                    when: (d.state.value, d.value.text if d.value else None)
                    for when, d in view.items()
                } == want["by_time"], order
                newest = latest(c, stream_id)
                assert newest is not None and newest[0] == want["latest_at"]
    assert rebuilt_differences(db) == SAME


# --- two real writers ---------------------------------------------------------


def wait_until_blocked(db: Database) -> None:
    with psycopg.connect(db.owner.replace("tenerife_owner", "postgres"), autocommit=True) as c:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            found = c.execute(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            ).fetchone()
            if found and found[0]:
                return
            time.sleep(0.01)
    raise AssertionError("the second writer never waited for the first")


PAIRS: dict[str, tuple[list[SourceRow], SourceRow, SourceRow]] = {
    "first insert, same time, different raw": ([], raw("a", 20, "22.1"), raw("b", 20, "22.4")),
    "first insert, different times": ([], raw("a", 20, "22.8"), raw("b", 10, "22.1")),
    "first insert, same fact": ([], raw("a", 20, "22.8"), raw("b", 20, "22.8")),
    "raw against validation": (
        [raw("0", 20, "22.8")],
        row("a", 20, "validated", "22.6"),
        raw("b", 20, "22.9"),
    ),
    "newer revision commits first": (
        [row("0", 20, "validated", "22.0", 1)],
        row("a", 20, "validated", "22.3", 3),
        row("b", 20, "validated", "22.2", 2),
    ),
    "withdrawal against older revision": (
        [row("0", 20, "validated", "22.0", 1)],
        row("a", 20, "withdrawn", None, 3),
        row("b", 20, "validated", "22.2", 2),
    ),
    "same revision, different content": (
        [row("0", 20, "validated", "22.0", 1)],
        row("a", 20, "validated", "22.2", 2),
        row("b", 20, "validated", "22.3", 2),
    ),
}


@pytest.mark.parametrize("swap", [False, True], ids=["ab", "ba"])
@pytest.mark.parametrize("name", PAIRS)
def test_overlapping_writers_equal_the_serial_result(db: Database, name: str, swap: bool) -> None:
    before, a, b = PAIRS[name]
    if swap:
        a, b = b, a
    with connect(db.app) as one, connect(db.app) as two, ThreadPoolExecutor(1) as pool:
        if before:
            record(one, KEY, batch(*before))
            one.commit()
        with one.transaction():
            stream_id = record(one, KEY, batch(a)).stream_id
            other = pool.submit(record, two, KEY, batch(b))
            wait_until_blocked(db)
            assert not other.done()
        assert other.result(timeout=10).stream_id == stream_id
        want = project([*before, a, b])
        assert current(two, stream_id) == want.by_time
        newest = latest(two, stream_id)
        assert newest is not None and newest[0] == want.latest_at
        assert count(two, "ledger.source_row") == want.source_row_count
        assert count(two, "ledger.assertion") == want.fact_count
    assert rebuilt_differences(db) == SAME


def test_first_writer_rolls_back_and_the_second_starts_the_stream(db: Database) -> None:
    with connect(db.app) as one, connect(db.app) as two, ThreadPoolExecutor(1) as pool:
        with one.transaction() as outer:
            record(one, KEY, batch(raw("a", 20, "22.1")))
            other = pool.submit(record, two, KEY, batch(raw("b", 10, "22.4")))
            wait_until_blocked(db)
            raise psycopg.Rollback(outer)
        stream_id = other.result(timeout=10).stream_id
        assert current(two, stream_id) == project([raw("b", 10, "22.4")]).by_time


def test_racing_writers_lose_nothing(db: Database) -> None:
    rng = random.Random(20261226)
    statuses: list[tuple[str, list[str | None]]] = [
        ("raw", ["22.1", "22.10"]),
        ("validated", ["22.1", "22.6"]),
        ("withdrawn", [None]),
    ]
    rounds = 25
    with connect(db.app) as one, connect(db.app) as two:
        for n in range(rounds):
            key = type(KEY)("synthetic", str(n), "race", *["x"] * 4)
            rows = []
            for i in range(12):
                status, texts = rng.choice(statuses)
                rows.append(
                    row(
                        f"{n}/{i}",
                        rng.choice([0, 10]),
                        status,
                        rng.choice(texts),
                        rng.choice([1, 2]),
                    )
                )
            start = threading.Barrier(2)

            def write(c: Connection, mine: list[SourceRow], go: threading.Barrier, k: Any) -> int:
                go.wait()
                for item in mine:
                    stream_id = record(c, k, batch(item)).stream_id
                    c.commit()
                return stream_id

            with ThreadPoolExecutor(2) as pool:
                jobs = [
                    pool.submit(write, one, rows[:8], start, key),  # rows 4-7 go to both
                    pool.submit(write, two, rows[4:], start, key),
                ]
                (stream_id,) = {job.result(timeout=30) for job in jobs}
            assert current(one, stream_id) == project(rows).by_time
            one.commit()
        assert count(one, "ledger.source_row") == rounds * 12
    assert rebuilt_differences(db) == SAME


# --- crash --------------------------------------------------------------------


def crash_at(db: Database, point: str) -> None:
    child = subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("crash_writer.py")), db.app, point],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "READY"
    finally:
        child.kill()
        child.wait()
        if child.stdout:
            child.stdout.close()


@pytest.mark.parametrize(("point", "left_behind"), [("before_commit", 0), ("after_commit", 1)])
def test_killed_writer_leaves_all_or_nothing_and_redelivery_is_safe(
    db: Database, point: str, left_behind: int
) -> None:
    crash_at(db, point)
    with connect(db.app) as c:
        tables = ["stream", "assertion", "source_row", "decision", "decision_evidence"]
        assert [count(c, f"ledger.{t}") for t in tables] == [left_behind] * 5
        assert count(c, "projection.observation") == left_behind
        again = record(c, KEY, batch(raw("crash", 20, "22.80")))
        assert (again.new_rows, again.decisions) == (1 - left_behind, 1 - left_behind)
        assert [count(c, f"ledger.{t}") for t in tables] == [1] * 5
    assert rebuilt_differences(db) == SAME


# --- evidence, values, history ------------------------------------------------


def test_response_rows_are_all_accounted_for(db: Database) -> None:
    body = (Path(__file__).parent / "fixtures" / "cabildo_mixed.synthetic.json").read_bytes()

    def parse(receipt: str) -> ParsedReadings:
        return parse_readings(
            body,
            receipt_id=receipt,
            station_id="9999",
            sensor_id="8888",
            unit="°C",
            time_basis=UTC,
            received_at=datetime(2026, 1, 16, 0, 2, tzinfo=UTC),
        )

    with connect(db.app) as c:
        first = record(c, KEY, parse("r1"))
        assert (first.new_rows, first.repeated_rows, first.decisions) == (9, 0, 5)
        again = record(c, KEY, parse("r1"))
        assert (again.new_rows, again.repeated_rows, again.decisions) == (0, 9, 0)
        overlap = record(c, KEY, parse("r2"))
        assert (overlap.new_rows, overlap.decisions) == (9, 0)
        outcomes = c.execute(
            "SELECT outcome, count(*) FROM ledger.source_row GROUP BY outcome ORDER BY outcome"
        ).fetchall()
        assert outcomes == [("fact", 10), ("missing", 2), ("quarantined", 6)]
        assert count(c, "ledger.assertion") == 5
        texts = [d.value.text for d in current(c, first.stream_id).values() if d.value]
        assert sorted(texts) == ["0.0", "15.60", "16.4", "37.0", "43.0"]


@pytest.mark.parametrize(
    "text",
    ["22.80", "0", "0.0", "-0.0", "1e5", "1E-7", "12345678901234567890.10", "1e9999", "1e-9999"],
)
def test_value_text_survives_the_database(db: Database, text: str) -> None:
    with connect(db.app) as c:
        stream_id = record(c, KEY, batch(raw("a", 0, text))).stream_id
        (decision,) = current(c, stream_id).values()
        assert decision.value is not None
        assert (decision.value.text, decision.value.unit) == (text, "°C")
        ((fact,),) = facts_by_time(c, stream_id).values()
        assert fact == raw("a", 0, text).fact
        same = c.execute(
            "SELECT value_number = %s FROM projection.observation", [decision.value.number]
        ).fetchone()
        assert same == (True,)


def test_unit_survives_the_database(db: Database) -> None:
    fact = Fact(at(0), FactStatus.RAW, ReportedValue("5", "W/m²"))
    with connect(db.app) as c:
        stream_id = record(c, KEY, batch(SourceRow("a", fact))).stream_id
        (decision,) = current(c, stream_id).values()
        assert decision.value == fact.value
        assert known_at(c, stream_id, 1) == current(c, stream_id)
        assert list(facts_by_time(c, stream_id)[at(0)]) == [fact]
    assert rebuilt_differences(db) == SAME


def test_unit_difference_is_a_conflict(db: Database) -> None:
    other = SourceRow("b", Fact(at(0), FactStatus.RAW, ReportedValue("22.8", "°F")))
    with connect(db.app) as c:
        stream_id = record(c, KEY, batch(raw("a", 0, "22.8"), other)).stream_id
        assert [d.state.value for d in current(c, stream_id).values()] == ["conflict"]


def test_same_event_id_with_other_content_is_an_anomaly_not_a_fact(db: Database) -> None:
    with connect(db.app) as c:
        stream_id = record(c, KEY, batch(raw("a", 0, "22.8"))).stream_id
        result = record(c, KEY, batch(raw("a", 0, "99.9"), raw("good", 10, "22.9")))
        assert (result.new_rows, result.repeated_rows, result.anomalies) == (1, 0, 1)
        record(c, KEY, batch(raw("a", 0, "99.9")))
        assert count(c, "ledger.anomaly") == 1
        assert (
            current(c, stream_id) == project([raw("a", 0, "22.8"), raw("good", 10, "22.9")]).by_time
        )
        within = record(c, KEY, batch(raw("z", 20, "1"), raw("z", 20, "2")))
        assert (within.new_rows, within.anomalies) == (1, 1)


def test_event_id_of_another_stream_is_an_anomaly(db: Database) -> None:
    other = type(KEY)("synthetic", "other", *["x"] * 5)
    with connect(db.app) as c:
        record(c, KEY, batch(raw("a", 0, "22.8")))
        result = record(c, other, batch(raw("a", 0, "22.8")))
        assert (result.new_rows, result.anomalies) == (0, 1)
        assert current(c, result.stream_id) == {}


def test_past_knowledge_is_tied_to_a_decision(db: Database) -> None:
    steps = [
        raw("a", 0, "22.1"),
        raw("b", 0, "22.4"),
        row("c", 0, "validated", "22.40"),
        raw("d", 10, "22.5"),
    ]
    with connect(db.app) as c:
        for n, step in enumerate(steps, start=1):
            stream_id = record(c, KEY, batch(step)).stream_id
            assert current(c, stream_id) == known_at(c, stream_id, n)
        for n in range(len(steps) + 1):
            assert known_at(c, stream_id, n) == project(steps[:n]).by_time


# --- roles, rebuild, isolation ------------------------------------------------


@pytest.mark.parametrize(
    "table",
    ["stream", "assertion", "source_row", "anomaly", "decision", "decision_evidence"],
)
def test_app_role_cannot_change_or_remove_ledger_rows(db: Database, table: str) -> None:
    with connect(db.app) as c:
        record(c, KEY, batch(raw("a", 0, "22.8")))
        c.commit()
        for statement in (
            f"UPDATE ledger.{table} SET recorded_at = now()"
            if table != "decision_evidence"
            else "UPDATE ledger.decision_evidence SET seq = 5",
            f"DELETE FROM ledger.{table}",
            f"TRUNCATE ledger.{table} CASCADE",
            f"DROP TABLE ledger.{table}",
        ):
            with pytest.raises(errors.InsufficientPrivilege):
                c.execute(statement)
            c.rollback()


TAMPERINGS: dict[str, Callable[[Connection], Any]] = {
    "projection value": lambda c: c.execute(
        "UPDATE projection.observation SET value_text = '22.8'"  # was 22.80, same number
    ),
    "projection row lost": lambda c: c.execute("DELETE FROM projection.observation"),
    "stale latest": lambda c: c.execute(
        "UPDATE projection.stream_head SET latest_observed_at = '2026-01-01Z'"
    ),
    "log and view agree, facts do not": lambda c: c.execute(
        "WITH d AS (UPDATE ledger.decision SET value_text = '9')"
        " UPDATE projection.observation SET value_text = '9', value_number = 9"
    ),
}


@pytest.mark.parametrize("name", TAMPERINGS)
def test_rebuild_notices_a_wrong_projection(db: Database, name: str) -> None:
    with connect(db.app) as c:
        record(c, KEY, batch(raw("a", 0, "22.80")))
    with connect(db.owner) as owner:
        TAMPERINGS[name](owner)
    assert sum(rebuilt_differences(db).values()) > 0


def test_record_refuses_a_stale_snapshot_isolation_level(db: Database) -> None:
    with psycopg.connect(db.app) as c, pytest.raises(ValueError, match="READ COMMITTED"):
        record(c, KEY, batch(raw("a", 0, "22.8")))


def test_quarantine_text_with_nul_and_surrogate_is_storable(db: Database) -> None:
    body = json.dumps(
        {
            "readings": {
                "id_weatherstation": 1,
                "sensors": [
                    {
                        "id_weatherstationsensor": 2,
                        "values": [
                            {"observation_date": "\x00\ud800", "observation_value": 1},
                            {
                                "observation_date": "2026-01-15T00:00:00",
                                "observation_value": "\x00\ud800",
                            },
                        ],
                    }
                ],
            }
        }
    ).encode()
    parsed = parse_readings(
        body,
        receipt_id="r",
        station_id="1",
        sensor_id="2",
        unit="°C",
        time_basis=UTC,
        received_at=datetime(2026, 1, 16, tzinfo=UTC),
    )
    with connect(db.app) as c:
        assert record(c, KEY, parsed).new_rows == 2
