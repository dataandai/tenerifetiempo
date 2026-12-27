"""Read-only HTTP API over the stored measurements.

    uv run uvicorn --factory tenerife.api:create_app

Needs the app role's URL in TENERIFE_DATABASE_URL. Listens on 127.0.0.1 only.
TENERIFE_LOCAL_SOURCES=1 also shows the sources that we may only use ourselves
(review/ADR-007.md). Never set it where others can reach the answers.
"""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Annotated

import psycopg
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime

from tenerife.domain.times import CANARY, day_bounds
from tenerife.providers.stations import LOCAL_ONLY, OROTAVA, RHYTHMS, Station, shown
from tenerife.storage import epoch, read
from tenerife.storage.tasks import clock

# Even a mistake in a query cannot write or run for long.
SESSION = (
    "-c timezone=UTC -c default_transaction_read_only=on -c statement_timeout=5s -c lock_timeout=2s"
)

LONGEST = timedelta(days=8)  # of history in one answer
STATION = "^[0-9]{1,9}$|^[a-z]{1,9}-[0-9A-Z]{1,9}$"


@dataclass(frozen=True, slots=True)
class Catalogue:
    stations: list[Station]


@dataclass(frozen=True, slots=True)
class Today:
    """The calendar day in the Canaries, from the measurements that arrived."""

    start: datetime
    end: datetime
    complete: bool
    lowest: read.Measured | None
    highest: read.Measured | None


@dataclass(frozen=True, slots=True)
class ValleyStation:
    station: Station
    latest: read.Latest | None
    today: Today | None


@dataclass(frozen=True, slots=True)
class Valley:
    as_of: datetime
    projection_epoch: int
    measurement: str
    stations: list[ValleyStation]


@dataclass(frozen=True, slots=True)
class MapStation:
    station: Station
    latest: read.Latest | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    as_of: datetime
    projection_epoch: int
    measurement: str
    stations: list[MapStation]


@dataclass(frozen=True, slots=True)
class StationLatest:
    """Every sensor has its own measurement time. Do not merge them into one."""

    station: Station
    as_of: datetime
    projection_epoch: int
    measurements: list[read.Latest]


@dataclass(frozen=True, slots=True)
class StationHistory(read.History):
    projection_epoch: int


def usable(station: Station, measurement: str) -> bool:
    """Whether what the ledger holds may be shown as this station's measurement now.

    By the present catalogue and clock list, not by those at the time of collection.
    The evidence itself stays, see /observations.
    """
    return station.clock_proven and measurement in station.sensors


def _temperatures(
    connection: Connection, as_of: datetime, stations: list[Station]
) -> dict[str, read.Latest]:
    result = {}
    for provider in sorted({station.provider for station in stations}):
        own = {
            station.source_id: station.station
            for station in stations
            if station.provider == provider and usable(station, "TEMP")
        }
        found = read.latest(connection, provider, as_of, list(own), "TEMP")
        result.update({own[source_id]: latest for source_id, (latest,) in found.items()})
    return result


def _history(
    connection: Connection,
    station: Station,
    stream: int,
    window: tuple[datetime, datetime],
    as_of: datetime,
) -> read.History | None:
    rhythm = RHYTHMS[station.provider]
    return read.history(
        connection,
        station.provider,
        station.source_id,
        stream,
        window,
        as_of,
        rhythm.every,
        rhythm.delay,
    )


def create_app(
    url: str | None = None,
    now: Callable[[Connection], datetime] = clock,
    local_sources: bool | None = None,
) -> FastAPI:
    if local_sources is None:
        local_sources = os.environ.get("TENERIFE_LOCAL_SOURCES") == "1"
    catalogue = partial(shown, local_sources)
    pool = ConnectionPool(
        url or os.environ["TENERIFE_DATABASE_URL"],
        kwargs={"autocommit": True, "options": SESSION, "connect_timeout": 5},
        min_size=0,
        max_size=4,
        timeout=5,
        open=False,
        configure=read.snapshot_reads,
        check=ConnectionPool.check_connection,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        pool.open()
        try:
            yield
        finally:
            pool.close()

    def today(
        connection: Connection, as_of: datetime, latest: read.Latest, station: Station
    ) -> Today:
        window = day_bounds(as_of.astimezone(CANARY).date())
        found = _history(connection, station, latest.stream_id, window, as_of)
        assert found is not None
        return Today(found.start, found.end, found.complete, found.lowest, found.highest)

    app = FastAPI(title="Tenerife mért időjárás", version="1", lifespan=lifespan)

    @app.exception_handler(psycopg.OperationalError)
    def unavailable(_: Request, __: Exception) -> Response:
        # No detail: the message may name the server and the role.
        return JSONResponse({"detail": "database_unavailable"}, 503)

    @app.exception_handler(epoch.StaleEpoch)
    def restored(_: Request, __: Exception) -> Response:
        return JSONResponse({"detail": "restored_database_needs_new_epoch"}, 503)

    @app.get("/api/v1/stations")
    def stations() -> Catalogue:
        return Catalogue(list(catalogue().values()))

    @app.get("/api/v1/valleys/orotava")
    def orotava(response: Response) -> Valley:
        """All from one moment of the database. Every number has its own time."""
        response.headers["Cache-Control"] = "no-store"
        rows = []
        with pool.connection() as connection, connection.transaction():
            as_of, generation = now(connection), epoch.current(connection)
            found = _temperatures(connection, as_of, OROTAVA)
            for station in OROTAVA:
                latest = found.get(station.station)
                rows.append(
                    ValleyStation(
                        station,
                        latest,
                        today(connection, as_of, latest, station) if latest else None,
                    )
                )
        return Valley(as_of, generation, "TEMP", rows)

    @app.get("/api/v1/map/snapshot")
    def snapshot(response: Response) -> Snapshot:
        """Every station of the catalogue, also those without a temperature."""
        response.headers["Cache-Control"] = "no-store"
        stations = list(catalogue().values())
        with pool.connection() as connection, connection.transaction():
            as_of, generation = now(connection), epoch.current(connection)
            found = _temperatures(connection, as_of, stations)
        rows = [MapStation(station, found.get(station.station)) for station in stations]
        return Snapshot(as_of, generation, "TEMP", rows)

    @app.get("/api/v1/stations/{station}/history")
    def history(
        station: Annotated[str, Path(pattern=STATION)],
        stream: Annotated[int, Query(gt=0, lt=2**63)],
        response: Response,
        start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
        end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    ) -> StationHistory:
        """Without ``from`` and ``to``: today in the Canaries."""
        response.headers["Cache-Control"] = "no-store"
        known = catalogue().get(station)
        if (start is None) != (end is None):
            raise HTTPException(422, "from_and_to_belong_together")
        if start is not None and end is not None and not start < end <= start + LONGEST:
            raise HTTPException(422, "window_empty_or_too_long")
        with pool.connection() as connection, connection.transaction():
            as_of, generation = now(connection), epoch.current(connection)
            if start is None or end is None:
                window = day_bounds(as_of.astimezone(CANARY).date())
            else:
                window = (start.astimezone(UTC), end.astimezone(UTC))
            found = _history(connection, known, stream, window, as_of) if known else None
        if found is None:
            raise HTTPException(404, "unknown_stream")
        parts = {field.name: getattr(found, field.name) for field in fields(found)}
        return StationHistory(**parts, projection_epoch=generation)

    @app.get("/api/v1/stations/{station}/latest")
    def latest(station: Annotated[str, Path(pattern=STATION)], response: Response) -> StationLatest:
        # A stored copy would keep its old freshness for ever.
        response.headers["Cache-Control"] = "no-store"
        known = catalogue().get(station)
        with pool.connection() as connection, connection.transaction():
            as_of, generation = now(connection), epoch.current(connection)
            if known is None:
                raise HTTPException(404, "unknown_station")
            found = read.station_latest(connection, known.provider, known.source_id, as_of)
        found = [latest for latest in found if usable(known, latest.measurement)]
        # Nothing collected yet, or its clock is not proven: known, but without a number.
        return StationLatest(known, as_of, generation, found)

    @app.get("/api/v1/observations/{observation_id}")
    def observation(observation_id: str, response: Response) -> read.Observation:
        response.headers["Cache-Control"] = "no-store"
        key = read.parse_id(observation_id)
        if key is not None:
            with pool.connection() as connection:
                found = read.observation(connection, *key)
            if found is not None and (local_sources or found.source not in LOCAL_ONLY):
                return found
        raise HTTPException(404, "unknown_observation")

    return app
