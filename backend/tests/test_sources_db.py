"""The collector of AEMET, METAR and air quality, against made-up servers in memory."""

import asyncio
import json
import logging
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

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
from tenerife.ingestion.sources import Source, ask, prepare, sources, store
from tenerife.providers import aemet, air, metar
from tenerife.storage import pacing, read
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


def take(c: Connection, group: list[Source], handler: Handler) -> int:
    """Ask everything that is due now, one after the other. How many questions that were."""
    provider = group[0].provider
    prepare(c, provider, group)
    known = {source.url: source for source in group}

    async def work() -> int:
        count = 0
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            while claim := pacing.claim(c, provider, uuid4(), list(known)):
                source, question = known[claim.resource_key], uuid4()

                async def slot(question: UUID = question) -> None:
                    assert pacing.take_slot(c, provider, question, timedelta(0)).granted

                store(c, source, claim, await ask(client, source, KEY, slot))
                count += 1
        return count

    return asyncio.run(work())


def later(c: Connection, time: timedelta) -> None:
    """Time passes: everything that was planned comes nearer."""
    c.execute("UPDATE queue.resource SET next_due_at = next_due_at - %s", [time])
    c.execute(
        "UPDATE queue.quota SET next_at = next_at - %(t)s, blocked_until = blocked_until - %(t)s",
        {"t": time},
    )


def wait(c: Connection, provider: str) -> float:
    """Minutes until the next question to a provider."""
    return float(
        one(
            c,
            "SELECT extract(epoch FROM greatest(min(next_due_at), max(blocked_until))"
            f" - clock_timestamp()) / 60 FROM queue.resource JOIN queue.quota USING (provider)"
            f" WHERE provider = '{provider}'",
        )
    )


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


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_stops_its_own_provider_for_an_hour(db: Database, status: int) -> None:
    with connect(db.app) as c:
        assert take(c, only("aemet"), lambda _: httpx.Response(status)) == 1
        assert 59 < wait(c, "aemet") <= 60
        later(c, timedelta(minutes=59))
        assert take(c, only("aemet"), ok) == 0
        body = json.dumps([report({})]).encode()
        assert take(c, only("metar"), lambda _: httpx.Response(200, content=body)) == 1
        later(c, timedelta(minutes=1))
        assert take(c, only("aemet"), ok) == 17


def test_a_busy_server_decides_when_to_ask_again(db: Database) -> None:
    busy = httpx.Response(429, headers={"Retry-After": "1800"})
    with connect(db.app) as c:
        assert take(c, only("aemet"), lambda _: busy) == 1
        later(c, timedelta(minutes=5))
        # ``only`` and ``prepare`` anew: all that a restarted program has.
        assert take(c, only("aemet"), ok) == 0
        assert 24.9 < wait(c, "aemet") <= 25
        later(c, timedelta(minutes=25))
        assert take(c, only("aemet"), ok) == 17


def test_the_pause_grows_and_ends_with_the_normal_rhythm(db: Database) -> None:
    group = only("metar")
    waits = []
    with connect(db.app) as c:
        for _ in range(12):
            assert take(c, group, lambda _: httpx.Response(500, text="no")) == 1
            waits.append(wait(c, "metar"))
            later(c, timedelta(minutes=waits[-1] + 0.01))
        assert waits[0] < 1.3 and waits[1] > waits[0]
        assert max(waits[:4]) <= 12.5  # its own address: never slower than the rhythm by much
        assert 29 < max(waits) <= 30  # the circuit: half an hour at most
        assert one(c, "SELECT count(*) FROM queue.outbox") == 0
        body = json.dumps([report({})]).encode()
        take(c, group, lambda _: httpx.Response(200, content=body))
        assert 9.9 < wait(c, "metar") <= 10
        assert one(c, "SELECT failures FROM queue.resource") == 0
        assert one(c, "SELECT circuit FROM queue.quota") == "closed"


def test_an_unusable_answer_is_kept_but_not_queued(db: Database) -> None:
    with connect(db.app) as c:
        take(c, group := only("metar"), lambda _: httpx.Response(200, text="[]"))
        assert one(c, "SELECT failures FROM queue.resource") == 0  # an empty answer is right
        assert 9.9 < wait(c, "metar") <= 10
        assert group
        assert one(c, "SELECT body FROM ledger.raw_body") == b"[]"
        assert one(c, "SELECT count(*) FROM queue.outbox") == 0


def test_every_answer_is_queued_and_a_restart_asks_nothing_twice(db: Database) -> None:
    with connect(db.app) as c:
        group = only("aemet", "C430E")
        assert take(c, group, ok) == 1
        later(c, timedelta(minutes=31))
        assert take(c, group, ok) == 1
        # The same bytes twice, but two occurrences (ADR-004).
        assert one(c, "SELECT count(*) FROM ledger.raw_body") == 1
        assert one(c, "SELECT count(*) FROM queue.outbox") == 2
        # Also the first start of this version goes on from the last answer.
        connect(db.owner).execute("DELETE FROM queue.resource")
        assert take(c, only("aemet", "C430E"), ok) == 0
        assert 29 < wait(c, "aemet") <= 30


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
