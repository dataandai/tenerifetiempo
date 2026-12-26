"""M4.5: a restored database, and stations that must no longer show anything."""

from collections.abc import Iterator
from dataclasses import replace

import pytest
from conftest import Database, _create, _drop
from fastapi.testclient import TestClient
from test_api_db import receive, rows
from test_collect_db import NOW, one

from tenerife import api
from tenerife.api import create_app
from tenerife.providers.stations import OROTAVA, STATIONS
from tenerife.storage.epoch import renew
from tenerife.storage.ledger import connect

pytestmark = pytest.mark.db

URLS = [
    "/api/v1/map/snapshot",
    "/api/v1/valleys/orotava",
    "/api/v1/stations/7/latest",
    "/api/v1/stations/7/history?stream=1",
]


@pytest.fixture
def client(db: Database) -> Iterator[TestClient]:
    receive(db, rows((20, "22.6", '""')))
    with TestClient(create_app(db.app, lambda _: NOW)) as client:
        yield client


def test_every_answer_names_the_same_epoch(db: Database, client: TestClient) -> None:
    with connect(db.owner) as owner:
        epoch = one(owner, "SELECT epoch FROM projection.epoch")
        assert {client.get(url).json()["projection_epoch"] for url in URLS} == {epoch}
        # Later even if the clock of the server is far behind.
        owner.execute("UPDATE projection.epoch SET epoch = 9000000000000")
        assert renew(owner, "test") == 9000000000001
    assert client.get(URLS[0]).json()["projection_epoch"] == 9000000000001


def test_a_restored_copy_answers_only_after_it_got_an_epoch(
    db: Database, client: TestClient
) -> None:
    before = client.get(URLS[0]).json()["projection_epoch"]
    client.__exit__(None, None, None)
    copy = Database(db.name + "_copy")
    _create(copy.name, db.name)
    try:
        with TestClient(create_app(copy.app, lambda _: NOW)) as restored:
            for url in URLS:
                answer = restored.get(url)
                assert answer.status_code == 503
                assert answer.json() == {"detail": "restored_database_needs_new_epoch"}
            with connect(copy.owner) as owner:
                renew(owner, "restored")
            answers = [restored.get(url) for url in URLS]
            assert all(a.json()["projection_epoch"] > before for a in answers)
    finally:
        _drop(copy.name)


@pytest.mark.parametrize("change", [{"clock_proven": False}, {"sensors": ["HUM"]}])
def test_an_unusable_station_shows_no_number_but_keeps_its_evidence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, change: dict[str, object]
) -> None:
    assert "22.6" in client.get(URLS[0]).text
    (known,) = client.get(URLS[2]).json()["measurements"]
    changed = replace(STATIONS["7"], **change)  # type: ignore[arg-type]
    monkeypatch.setitem(STATIONS, "7", changed)
    monkeypatch.setattr(api, "OROTAVA", [changed if s.station == "7" else s for s in OROTAVA])
    for url in URLS[:3]:
        assert "22.6" not in client.get(url).text
    evidence = client.get(f"/api/v1/observations/{known['observation_id']}").json()
    assert evidence["value_text"] == "22.6"
