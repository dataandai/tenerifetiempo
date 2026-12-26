"""Read-only HTTP API over the stored measurements.

    uv run uvicorn --factory tenerife.api:create_app

Needs the app role's URL in TENERIFE_DATABASE_URL. Listens on 127.0.0.1 only.
"""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from typing import Annotated

import psycopg
from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import AwareDatetime

from tenerife.domain.times import CANARY, day_bounds
from tenerife.providers import cabildo
from tenerife.providers.stations import CATALOGUED_ON, OROTAVA, STATIONS, Station
from tenerife.storage import epoch, read
from tenerife.storage.tasks import clock

# Even a mistake in a query cannot write or run for long.
SESSION = (
    "-c timezone=UTC -c default_transaction_read_only=on -c statement_timeout=5s -c lock_timeout=2s"
)

LONGEST = timedelta(days=8)  # of history in one answer


@dataclass(frozen=True, slots=True)
class Catalogue:
    source: str
    catalogued_on: str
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
    ids = [station.station for station in stations if usable(station, "TEMP")]
    found = read.latest(connection, cabildo.PROVIDER, as_of, ids, "TEMP")
    return {station: latest for station, (latest,) in found.items()}


def create_app(url: str | None = None, now: Callable[[Connection], datetime] = clock) -> FastAPI:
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

    def today(connection: Connection, as_of: datetime, latest: read.Latest, station: str) -> Today:
        window = day_bounds(as_of.astimezone(CANARY).date())
        found = read.history(
            connection,
            cabildo.PROVIDER,
            station,
            latest.stream_id,
            window,
            as_of,
            cabildo.EVERY,
        )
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
        return Catalogue(cabildo.PROVIDER, CATALOGUED_ON, list(STATIONS.values()))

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
                        today(connection, as_of, latest, station.station) if latest else None,
                    )
                )
        return Valley(as_of, generation, "TEMP", rows)

    @app.get("/api/v1/map/snapshot")
    def snapshot(response: Response) -> Snapshot:
        """Every station of the catalogue, also those without a temperature."""
        response.headers["Cache-Control"] = "no-store"
        stations = list(STATIONS.values())
        with pool.connection() as connection, connection.transaction():
            as_of, generation = now(connection), epoch.current(connection)
            found = _temperatures(connection, as_of, stations)
        rows = [MapStation(station, found.get(station.station)) for station in stations]
        return Snapshot(as_of, generation, "TEMP", rows)

    @app.get("/api/v1/stations/{station}/history")
    def history(
        station: Annotated[str, Path(pattern="^[0-9]{1,9}$")],
        stream: Annotated[int, Query(gt=0, lt=2**63)],
        response: Response,
        start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
        end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    ) -> StationHistory:
        """Without ``from`` and ``to``: today in the Canaries."""
        response.headers["Cache-Control"] = "no-store"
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
            found = read.history(
                connection, cabildo.PROVIDER, station, stream, window, as_of, cabildo.EVERY
            )
        if found is None:
            raise HTTPException(404, "unknown_stream")
        parts = {field.name: getattr(found, field.name) for field in fields(found)}
        return StationHistory(**parts, projection_epoch=generation)

    @app.get("/api/v1/stations/{station}/latest")
    def latest(
        station: Annotated[str, Path(pattern="^[0-9]{1,9}$")], response: Response
    ) -> StationLatest:
        # A stored copy would keep its old freshness for ever.
        response.headers["Cache-Control"] = "no-store"
        with pool.connection() as connection, connection.transaction():
            as_of, generation = now(connection), epoch.current(connection)
            found = read.station_latest(connection, cabildo.PROVIDER, station, as_of)
        if station not in STATIONS:
            raise HTTPException(404, "unknown_station")
        known = STATIONS[station]
        found = [latest for latest in found if usable(known, latest.measurement)]
        # Nothing collected yet, or its clock is not proven: known, but without a number.
        return StationLatest(known, as_of, generation, found)

    @app.get("/api/v1/observations/{observation_id}")
    def observation(observation_id: str, response: Response) -> read.Observation:
        response.headers["Cache-Control"] = "no-store"
        key = read.parse_id(observation_id)
        if key is not None:
            with pool.connection() as connection:
                if (found := read.observation(connection, *key)) is not None:
                    return found
        raise HTTPException(404, "unknown_observation")

    return app
