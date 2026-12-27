"""From the simulated source to the JSON answer, and back to the source bytes."""

from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from conftest import ADMIN_URL, Database
from fastapi.testclient import TestClient
from local_delivery import deliver_all
from psycopg import Connection
from simulator import reply, simulator
from test_collect_db import NOW, one, run
from test_schedule_db import Clock

from tenerife.api import create_app
from tenerife.storage import read
from tenerife.storage.ledger import connect
from tenerife.trace import trace

pytestmark = pytest.mark.db

NOON = datetime(2026, 1, 15, 12, tzinfo=UTC)


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def client(db: Database, clock: Clock) -> Iterator[TestClient]:
    with TestClient(create_app(db.app, lambda _: clock())) as client:
        yield client


def rows(*values: tuple[int, str, str]) -> bytes:
    """Minute after noon, raw token and validated token, exactly as written."""
    text = ",".join(
        f'{{"observation_date":"2026-01-15T12:{m:02}:00","observation_value":{raw},'
        f'"validated_value":{checked}}}'
        for m, raw, checked in values
    )
    return (
        '{"readings":{"id_weatherstation":7,"sensors":'
        f'[{{"id_weatherstationsensor":668,"values":[{text}]}}]}}}}'
    ).encode()


def receive(db: Database, *bodies: bytes) -> None:
    path = "/readings/station/7/sensor/668/from/2026-01-14/to/2026-01-16/1"
    with simulator() as source, connect(db.app) as c:
        for n, body in enumerate(bodies):
            source.answers[path] = reply(200, body)
            at = NOW + n * timedelta(minutes=10)
            run(c, source, now=at, requests=1 if n else 2)
        deliver_all(c)


def latest(client: TestClient) -> dict[str, Any]:
    answer = client.get("/api/v1/stations/7/latest")
    assert answer.status_code == 200
    (found,) = answer.json()["measurements"]
    return dict(found)


def test_the_answer_keeps_the_source_text_and_its_own_time(
    db: Database, client: TestClient
) -> None:
    receive(db, rows((10, "22.1", '""'), (20, "15.60", '""')))
    found = latest(client)
    received = datetime.fromisoformat(found.pop("received_at"))
    assert abs(received - datetime.now(UTC)) < timedelta(minutes=5)
    assert found == {
        "stream_id": 1,
        "observation_id": "1-20260115T122000Z",
        "sensor": "668",
        "measurement": "TEMP",
        "value_text": "15.60",
        "unit": "ºC",
        "observed_at": "2026-01-15T12:20:00Z",
        "as_of": "2026-01-15T12:21:00Z",
        "state": "raw",
        "freshness": "fresh",
        "source_empty_at": None,
        "source": "cabildo",
        "projection_version": 2,
    }
    head = client.get("/api/v1/stations/7/latest").headers
    assert head["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in head


@pytest.mark.parametrize("token", ["0", "0.0", "-0.0", "1.50e1", "12345678901234567890.10"])
def test_number_text_survives_every_boundary(db: Database, client: TestClient, token: str) -> None:
    receive(db, rows((20, token, '""')))
    assert latest(client)["value_text"] == token


def test_an_old_number_is_hidden_but_its_time_is_not(
    db: Database, client: TestClient, clock: Clock
) -> None:
    receive(db, rows((20, "22.8", '""')))
    clock.at = NOON + timedelta(hours=3, minutes=20)
    assert latest(client)["value_text"] == "22.8"
    clock.at += timedelta(seconds=1)
    found = latest(client)
    assert (found["value_text"], found["unit"], found["freshness"]) == (None, None, "expired")
    assert found["observed_at"] == "2026-01-15T12:20:00Z"
    clock.at = NOON
    assert latest(client)["freshness"] == "time_error"
    assert latest(client)["value_text"] is None


def test_an_empty_newest_row_does_not_refresh_the_older_value(
    db: Database, client: TestClient
) -> None:
    receive(db, rows((0, "21.0", '""'), (10, '""', '""'), (20, '""', '""')))
    with connect(db.app) as c:  # the scripted clock is far from the recording time
        found = read.station_latest(c, "cabildo", "7", NOW)
    assert found is not None
    (item,) = found
    assert (item.value_text, item.observed_at) == ("21.0", NOON)
    assert item.source_empty_at == NOON + timedelta(minutes=20)


def test_received_at_is_the_first_answer_with_the_accepted_claim(
    db: Database, client: TestClient
) -> None:
    raw, checked = rows((20, "22.6", '""')), rows((20, "22.6", "22.6"))
    receive(db, raw, raw + b" ", checked, checked + b" ")
    with connect(db.app) as c:
        times = [
            at
            for (at,) in c.execute(
                "SELECT received_at FROM ledger.receipt JOIN queue.outbox USING (receipt_id)"
                " ORDER BY received_at"
            )
        ]
    assert len(times) == 4
    found = latest(client)
    assert found["state"] == "validated"
    # Same number, but the validated claim first came with the third answer.
    assert datetime.fromisoformat(found["received_at"]) == times[2]


def test_a_gap_before_the_newest_value_is_not_reported_as_current(
    db: Database, client: TestClient
) -> None:
    receive(db, rows((0, "21.0", '""'), (10, '""', '""'), (20, "21.4", '""')))
    with connect(db.app) as c:
        found = read.station_latest(c, "cabildo", "7", NOW)
    assert found is not None and found[0].source_empty_at is None


def test_conflict_takes_the_number_away_and_validation_brings_one_back(
    db: Database, client: TestClient
) -> None:
    receive(db, rows((20, "22.6", '""')), rows((20, "22.5", '""')))
    found = latest(client)
    assert (found["state"], found["value_text"], found["received_at"]) == ("conflict", None, None)
    detail = client.get(f"/api/v1/observations/{found['observation_id']}").json()
    assert [c["value_text"] for c in detail["changes"]] == ["22.6", None]
    assert [c["value_text"] for c in detail["claims"]] == ["22.6", "22.5"]


def test_unknown_things_are_404_and_a_known_station_is_empty(
    db: Database, client: TestClient
) -> None:
    assert client.get("/api/v1/stations/999/latest").status_code == 404
    assert client.get("/api/v1/stations/abc/latest").status_code == 422
    for bad in ("1-20260115T122000Z", "x", "1-20269999T000000Z", "0-20260115T122000Z"):
        assert client.get(f"/api/v1/observations/{bad}").status_code == 404
    found = client.get("/api/v1/stations/7/latest").json()
    assert (found["station"]["name"], found["measurements"]) == ("El Rincón", [])


def test_a_dead_database_is_503_without_details(db: Database, client: TestClient) -> None:
    assert client.get("/api/v1/stations/999/latest").status_code == 404
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"ALTER DATABASE {db.name} ALLOW_CONNECTIONS false")
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
            [db.name],
        )
        answer = client.get("/api/v1/stations/999/latest")
        assert (answer.status_code, answer.json()) == (503, {"detail": "database_unavailable"})
        admin.execute(f"ALTER DATABASE {db.name} ALLOW_CONNECTIONS true")
    assert client.get("/api/v1/stations/999/latest").status_code == 404


def test_the_api_session_cannot_write(db: Database) -> None:
    from tenerife.api import SESSION

    with psycopg.connect(db.app, options=SESSION) as c:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            c.execute("INSERT INTO queue.quota (provider) VALUES ('x')")


# --- trace --------------------------------------------------------------------


SHOWN = (
    "UPDATE projection.observation SET value_text = '9.9', value_number = 9.9;"
    " UPDATE ledger.decision SET value_text = '9.9'"
)


def traced(c: Connection, at: datetime) -> tuple[list[str], list[str]]:
    read.snapshot_reads(c)
    with c.transaction():
        return trace(c, 1, at)


def test_trace_reads_the_value_again_from_the_stored_bytes(db: Database) -> None:
    receive(db, rows((20, "22.60", '""')), rows((20, "22.60", "22.7")))
    with connect(db.app) as c:
        lines, problems = traced(c, NOON + timedelta(minutes=20))
        text = "\n".join(lines)
        assert problems == []
        assert "raw 22.60 ºC" in text and "shown: validated 22.7 ºC" in text
        assert text.count("sha256") == 2
        assert traced(c, NOON)[1] == ["no such observation"]


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE projection.observation SET value_text = '9.9', value_number = 9.9",
        "UPDATE ledger.assertion SET value_text = '9.9', value_number = 9.9",
        "UPDATE ledger.decision SET value_text = '9.9'",
        # Consistent with each other, but not with the evidence, or not with the bytes.
        SHOWN,
        SHOWN + "; UPDATE ledger.assertion SET value_text = '9.9', value_number = 9.9",
    ],
)
def test_trace_notices_a_number_that_did_not_come_from_the_source(
    db: Database, damage: str
) -> None:
    receive(db, rows((20, "22.60", '""')))
    with psycopg.connect(db.owner, autocommit=True) as owner:
        owner.execute(damage)
    with connect(db.app) as c:
        assert one(c, "SELECT count(*) FROM projection.observation") == 1
        assert traced(c, NOON + timedelta(minutes=20))[1] != []


# --- today, the valley and the history ----------------------------------------


def history(client: TestClient, **query: str) -> dict[str, Any]:
    answer = client.get("/api/v1/stations/7/history", params={"stream": 1, **query})
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def test_history_keeps_text_gaps_and_the_time_of_the_extremes(
    db: Database, client: TestClient, clock: Clock
) -> None:
    # No 12:30 at all, an empty 12:20, and the extremes twice.
    receive(db, rows((0, "15.60", '""'), (10, "0", '""'), (20, '""', '""'), (40, "15.6", '""')))
    clock.at = NOON + timedelta(minutes=45)
    with psycopg.connect(db.owner, autocommit=True) as owner:  # recorded "today" of the script
        owner.execute("UPDATE ledger.source_row SET recorded_at = %s", [clock.at])
    found = history(client, **{"from": "2026-01-15T12:00:00Z", "to": "2026-01-15T13:00:00Z"})
    assert [(p["observed_at"][11:16], p["value_text"]) for p in found["points"]] == [
        ("12:00", "15.60"),
        ("12:10", "0"),
        ("12:40", "15.6"),
    ]
    assert found["missing"] == [
        {"observed_at": "2026-01-15T12:20:00Z", "reason": "source_empty"},
        {"observed_at": "2026-01-15T12:30:00Z", "reason": "not_received"},
    ]
    assert found["highest"]["observation_id"] == "1-20260115T120000Z"
    assert (found["lowest"]["value_text"], found["complete"]) == ("0", False)


def test_a_corrected_extreme_moves_to_the_next_measurement(
    db: Database, client: TestClient
) -> None:
    receive(
        db,
        rows((0, "15.6", '""'), (10, "99.9", '""')),
        rows((0, "15.6", '""'), (10, "99.9", "15.1")),
    )
    found = history(client)
    assert (found["start"], found["end"]) == ("2026-01-15T00:00:00Z", "2026-01-16T00:00:00Z")
    assert found["highest"]["value_text"] == "15.6"
    assert (found["lowest"]["value_text"], found["lowest"]["state"]) == ("15.1", "validated")


def test_the_day_changes_at_midnight_in_the_canaries(
    db: Database, client: TestClient, clock: Clock
) -> None:
    receive(db, rows((0, "15.6", '""')))
    clock.at = datetime(2026, 7, 1, 23, 0, tzinfo=UTC)  # 00:00 there, on 2 July
    found = history(client)
    assert (found["start"], found["points"]) == ("2026-07-01T23:00:00Z", [])
    assert found["lowest"] is None


def test_a_measurement_after_as_of_is_not_shown_yet(
    db: Database, client: TestClient, clock: Clock
) -> None:
    receive(db, rows((0, "15.6", '""'), (10, "18.0", '""')))
    clock.at = NOON + timedelta(minutes=5)
    assert history(client)["highest"]["value_text"] == "15.6"


@pytest.mark.parametrize(
    ("query", "status"),
    [
        ({"stream": "1"}, 404),
        ({}, 422),
        ({"stream": "1", "from": "2026-01-15T00:00:00Z"}, 422),
        ({"stream": "1", "from": "2026-01-15T00:00:00", "to": "2026-01-16T00:00:00"}, 422),
        ({"stream": "1", "from": "2026-01-15T00:00:00Z", "to": "2026-01-15T00:00:00Z"}, 422),
        ({"stream": "1", "from": "2026-01-01T00:00:00Z", "to": "2026-01-15T00:00:00Z"}, 422),
    ],
)
def test_history_refuses_what_it_cannot_answer(
    client: TestClient, query: dict[str, str], status: int
) -> None:
    assert client.get("/api/v1/stations/7/history", params=query).status_code == status


def test_a_stream_belongs_to_its_own_station(db: Database, client: TestClient) -> None:
    receive(db, rows((0, "15.6", '""')))
    assert client.get("/api/v1/stations/58/history", params={"stream": 1}).status_code == 404


def test_the_valley_never_borrows_a_value(db: Database, client: TestClient) -> None:
    receive(db, rows((10, "15.66", '""'), (20, "15.8", '""')))
    answer = client.get("/api/v1/valleys/orotava")
    assert answer.headers["cache-control"] == "no-store"
    found = {row["station"]["name"]: row for row in answer.json()["stations"]}
    assert len(found) == 9
    assert found["Valle Orotava"]["station"]["provider"] == "aemet"
    mine = found.pop("El Rincón")
    assert mine["latest"]["value_text"] == "15.8"
    assert mine["today"]["lowest"]["value_text"] == "15.66"
    assert mine["today"]["complete"] is False
    assert all(row["latest"] is None and row["today"] is None for row in found.values())


def test_only_the_newest_stream_of_a_replaced_sensor_is_current(
    db: Database, client: TestClient
) -> None:
    receive(db, rows((10, "15.6", '""')))
    with psycopg.connect(db.owner, autocommit=True) as owner:
        owner.execute(
            "INSERT INTO ledger.stream (provider, station, sensor, installation, measurement,"
            " statistic, time_rule) SELECT provider, station, '999', installation, measurement,"
            " statistic, time_rule FROM ledger.stream;"
            "INSERT INTO projection.stream_head VALUES (2, 1, '2026-01-15T12:20Z');"
            "INSERT INTO ledger.decision SELECT 2, 1, '2026-01-15T12:20Z', state, '3.3', unit,"
            " rule_version FROM ledger.decision;"
            "INSERT INTO projection.observation VALUES"
            " (2, '2026-01-15T12:20Z', 1, 'raw', '3.3', 3.3, 'ºC')"
        )
    assert (latest(client)["sensor"], latest(client)["value_text"]) == ("999", "3.3")


def test_catalogue_lists_every_station_with_its_clock(client: TestClient) -> None:
    found = client.get("/api/v1/stations").json()
    count = Counter(station["provider"] for station in found["stations"])
    assert count == {"cabildo": 68, "aemet": 17, "metar": 2}  # air only where it is allowed
    assert [s["station"] for s in found["stations"] if not s["clock_proven"]] == (
        "57 60 89 91 95 198 199 204 215".split()
    )


def test_the_map_has_every_station_and_only_measured_numbers(
    db: Database, client: TestClient
) -> None:
    receive(db, rows((20, "15.66", '""')))
    with psycopg.connect(db.owner, autocommit=True) as owner:  # another measurement is no answer
        owner.execute(
            "INSERT INTO ledger.stream (provider, station, sensor, installation, measurement,"
            " statistic, time_rule) SELECT provider, '9', '1', installation, 'HUM',"
            " statistic, time_rule FROM ledger.stream;"
            "INSERT INTO projection.stream_head VALUES (2, 1, '2026-01-15T12:20Z');"
            "INSERT INTO ledger.decision SELECT 2, 1, '2026-01-15T12:20Z', state, '55', '%',"
            " rule_version FROM ledger.decision;"
            "INSERT INTO projection.observation VALUES"
            " (2, '2026-01-15T12:20Z', 1, 'raw', '55', 55, '%')"
        )
    answer = client.get("/api/v1/map/snapshot")
    assert answer.headers["cache-control"] == "no-store"
    found = {row["station"]["station"]: row["latest"] for row in answer.json()["stations"]}
    assert len(found) == 87
    assert found.pop("7")["value_text"] == "15.66"
    assert set(found.values()) == {None}
