"""The collector of AEMET, METAR and air quality, against made-up servers in memory."""

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from conftest import Database
from fastapi.testclient import TestClient
from local_delivery import deliver_all
from psycopg import Connection
from test_collect_db import one, readings
from test_providers import NOON, hour, network, report
from test_schedule_db import Clock

from tenerife.api import create_app
from tenerife.ingestion.http import Attempt
from tenerife.ingestion.sources import Source, resume, sources, step
from tenerife.providers import aemet, air, metar
from tenerife.storage import read
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save
from tenerife.storage.verify import verify
from tenerife.trace import trace

pytestmark = pytest.mark.db

NOW = datetime(2026, 1, 15, 12, 40, tzinfo=UTC)
KEY = "synthetic-key-0123456789"
SIGNED = "https://d1.cloudfront.net/x?Signature=synthetic-signature&Key-Pair-Id=K"
IZANA = aemet.url("C430E")
DATA = f"[{hour(rest=',"ta":4.20,"prec":0.0')}]".encode("latin-1")

type Handler = Callable[[httpx.Request], httpx.Response]


def link(address: str = SIGNED, estado: int = 200) -> httpx.Response:
    return httpx.Response(200, json={"estado": estado, "datos": address, "metadatos": "x"})


def ok(request: httpx.Request) -> httpx.Response:
    if request.url.host == "opendata.aemet.es":
        return link()
    return httpx.Response(200, content=DATA)


def only(provider: str, station: str | None = None) -> list[Source]:
    return [s for s in sources([provider]) if station in (None, s.work.get("station"))]


def take(
    c: Connection, group: list[Source], handler: Handler, now: datetime = NOW, count: int = 1
) -> list[bool]:
    async def work() -> list[bool]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return [await step(c, client, group, KEY, lambda: now) for _ in range(count)]

    return asyncio.run(work())


def test_the_key_and_the_signed_address_stay_out_of_everything(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return ok(request)

    with connect(db.app) as c:
        take(c, only("aemet", "C430E"), handler)
        assert [r.headers.get("api_key") for r in seen] == [KEY, None]
        assert KEY not in str(seen[0].url)
        assert one(c, "SELECT url, http_status FROM ledger.receipt") == (IZANA, 200)
        assert one(c, "SELECT body FROM ledger.raw_body") == DATA
        kept = str(c.execute("SELECT r.*, o.* FROM ledger.receipt r, queue.outbox o").fetchall())
    for text in (kept, caplog.text):
        assert KEY not in text and "ignature" not in text


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (httpx.Response(401, json={"datos": SIGNED}), "link_http_401"),
        (link(estado=404), "link_http_404"),
        (link("http://d1.cloudfront.net/x"), "link_unusable"),
        (link("https://example.org/x"), "link_unusable"),
        (link("https://cloudfront.net.example.org/x"), "link_unusable"),
        (httpx.Response(200, text="<html>"), "link_unusable"),
        (httpx.Response(200, json=[1]), "link_unusable"),
    ],
)
def test_a_bad_link_is_not_followed_and_its_body_not_kept(
    db: Database, answer: httpx.Response, failure: str
) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer

    with connect(db.app) as c:
        take(c, only("aemet", "C430E"), handler)
        assert len(seen) == 1
        assert one(c, "SELECT url, failure FROM ledger.receipt") == (IZANA, failure)
        assert one(c, "SELECT count(*) FROM ledger.raw_body") == 0
        assert one(c, "SELECT count(*) FROM queue.outbox") == 0


def test_a_refused_key_stops_the_whole_provider_for_an_hour(db: Database) -> None:
    group = only("aemet") + only("metar")
    with connect(db.app) as c:
        take(c, group[:17], lambda _: httpx.Response(401))
        assert {s.due for s in group[:17]} == {NOW + timedelta(hours=1)}
        assert group[17].due < NOW
        assert take(c, group[:17], ok, NOW + timedelta(minutes=59)) == [False]


def test_a_busy_server_decides_when_to_ask_again(db: Database) -> None:
    group = only("aemet")
    busy = httpx.Response(429, headers={"Retry-After": "600"})
    with connect(db.app) as c:
        take(c, group, lambda _: busy)
        assert min(s.due for s in group) == NOW + timedelta(minutes=10)


def test_the_pause_grows_and_ends_with_the_normal_rhythm(db: Database) -> None:
    group = only("metar")
    waits, now = [], NOW
    with connect(db.app) as c:
        for _ in range(7):
            take(c, group, lambda _: httpx.Response(500, text="no"), now)
            waits.append(group[0].due - now)
            now = group[0].due
        assert waits[0] < timedelta(minutes=1.3)
        assert waits[1] > waits[0] and max(waits) <= timedelta(minutes=12.5)
        assert one(c, "SELECT count(*) FROM queue.outbox") == 0
        body = json.dumps([report({})]).encode()
        take(c, group, lambda _: httpx.Response(200, content=body), now)
        assert (group[0].due, group[0].failures) == (now + timedelta(minutes=10), 0)


def test_an_unusable_answer_is_kept_but_not_queued(db: Database) -> None:
    with connect(db.app) as c:
        take(c, group := only("metar"), lambda _: httpx.Response(200, text="[]"))
        assert group[0].failures == 1
        assert one(c, "SELECT body FROM ledger.raw_body") == b"[]"
        assert one(c, "SELECT count(*) FROM queue.outbox") == 0


def test_every_answer_is_queued_and_a_restart_asks_nothing_twice(db: Database) -> None:
    with connect(db.app) as c:
        group = only("aemet", "C430E")
        take(c, group, ok)
        take(c, group, ok, NOW + timedelta(minutes=31))
        # The same bytes twice, but two occurrences (ADR-004, ADR-006 is only a draft).
        assert one(c, "SELECT count(*) FROM ledger.raw_body") == 1
        assert one(c, "SELECT count(*) FROM queue.outbox") == 2
        last = one(c, "SELECT max(started_at) FROM ledger.receipt")
        again = only("aemet", "C430E")
        resume(c, again)
        assert again[0].due == last + timedelta(minutes=30)
        assert take(c, again, ok, again[0].due - timedelta(seconds=1)) == [False]
        assert take(c, again, ok, again[0].due) == [True]


# --- to the reader ------------------------------------------------------------


def fill(c: Connection) -> None:
    reports = json.dumps([report({}), report({"temp": 19}, "GCTS", degrees="19/06")]).encode()
    rows = network((1, 83, NOON, 15.6, "T"), (43, 83, NOON, None, "N")).encode()
    take(c, only("air"), lambda _: httpx.Response(200, content=rows))
    # The text of a report has no month, so this one must also have arrived that day.
    save(c, "metar", Attempt(metar.URL, NOW, NOW, 200, reports), {"adapter": "2"})
    take(c, only("aemet", "C430E"), ok)
    # The Cabildo has a station 1 too, somewhere else.
    work = {"station": "1", "sensor": "5", "alias": "TEMP", "unit": "ºC"}
    text = readings(("2026-01-15T12:00:00", "9.9"), sensor="5", station="1")
    save(c, "cabildo", Attempt("http://synthetic/x", NOW, NOW, 200, text), work)
    deliver_all(c)


@pytest.fixture
def filled(db: Database) -> Iterator[Database]:
    with connect(db.app) as c:
        fill(c)
        # The response arrived "now" by the clock of this computer, not of the test.
        assert one(c, "SELECT count(*) FROM queue.outbox WHERE result = 'delivered'") == 4
        assert list(verify(c, Counter())) == []
    yield db


def temperatures(client: TestClient) -> dict[str, str]:
    rows = client.get("/api/v1/map/snapshot").json()["stations"]
    return {r["station"]["station"]: r["latest"]["value_text"] for r in rows if r["latest"]}


def test_every_provider_reaches_the_map_under_its_own_name(filled: Database) -> None:
    clock = Clock(NOW)
    with TestClient(create_app(filled.app, lambda _: clock(), local_sources=True)) as client:
        assert temperatures(client) == {
            "aemet-C430E": "4.20",
            "metar-GCXO": "14",
            "metar-GCTS": "19",
            "air-1": "15.6",
            "1": "9.9",
        }
        (own,) = client.get("/api/v1/stations/1/latest").json()["measurements"]
        assert (own["source"], own["value_text"]) == ("cabildo", "9.9")
        found = client.get("/api/v1/stations/aemet-C430E/latest").json()
        assert found["station"]["provider"] == "aemet"
        kept: dict[str, Any] = {m["measurement"]: m for m in found["measurements"]}
        assert {name: m["value_text"] for name, m in kept.items()} == {
            "TEMP": "4.20",
            "RAIN_1H": "0.0",
        }
        stream = kept["TEMP"]["stream_id"]
        url = "/api/v1/stations/{}/history"
        day = client.get(url.format("aemet-C430E"), params={"stream": stream}).json()
        assert len(day["points"]) == 1
        # One value an hour is expected here, not one every ten minutes.
        assert [m["observed_at"][11:16] for m in day["missing"]] == [
            f"{h:02}:00" for h in range(12)
        ]
        assert client.get(url.format("air-1"), params={"stream": stream}).status_code == 404


def test_without_permission_nothing_of_the_air_network_is_answered(filled: Database) -> None:
    clock = Clock(NOW)
    with connect(filled.app) as c:
        stream = one(
            c, "SELECT stream_id FROM ledger.stream WHERE provider = 'air' AND station='1'"
        )
        read.snapshot_reads(c)
        lines, problems = trace(c, stream, datetime(2026, 1, 15, 12, tzinfo=UTC))
        assert lines and not problems
    with TestClient(create_app(filled.app, lambda _: clock(), local_sources=False)) as client:
        assert set(temperatures(client)) == {"1", "aemet-C430E", "metar-GCXO", "metar-GCTS"}
        assert client.get("/api/v1/stations/air-1/latest").status_code == 404
        assert (
            client.get("/api/v1/stations/air-1/history", params={"stream": stream}).status_code
            == 404
        )
        assert client.get(f"/api/v1/observations/{stream}-20260115T120000Z").status_code == 404


def test_the_addresses_hold_no_secret() -> None:
    every = sources(["aemet", "metar", "air"])
    assert len({s.url for s in every}) == len(every) == 19
    assert {s.url for s in every} >= {metar.URL, air.URL, IZANA}
    assert {(s.provider, s.work["adapter"]) for s in every} == {
        ("aemet", "1"),
        ("metar", "2"),
        ("air", "1"),
    }


def test_the_aemet_station_of_the_valley_has_only_its_own_numbers(db: Database) -> None:
    body = DATA.replace(b'"C430E"', b'"C458Z"')

    def handler(request: httpx.Request) -> httpx.Response:
        return link() if request.url.host == "opendata.aemet.es" else ok_with(body)

    with connect(db.app) as c:
        take(c, only("aemet", "C458Z"), handler)
        deliver_all(c)
    clock = Clock(NOW)
    with TestClient(create_app(db.app, lambda _: clock(), local_sources=False)) as client:
        rows = client.get("/api/v1/valleys/orotava").json()["stations"]
    assert [r["station"]["station"] for r in rows if r["latest"]] == ["aemet-C458Z"]
    (row,) = [r for r in rows if r["latest"]]
    assert (row["latest"]["value_text"], row["latest"]["source"]) == ("4.20", "aemet")
    assert row["today"]["lowest"]["value_text"] == row["today"]["highest"]["value_text"] == "4.20"
    assert row["today"]["complete"] is False  # the hours before it did not arrive


def ok_with(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body)
