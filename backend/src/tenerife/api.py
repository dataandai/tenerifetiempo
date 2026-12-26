"""Read-only HTTP API over the stored measurements.

    uv run uvicorn --factory tenerife.api:create_app

Needs the app role's URL in TENERIFE_DATABASE_URL. Listens on 127.0.0.1 only.
"""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

import psycopg
from fastapi import FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse
from psycopg import Connection
from psycopg_pool import ConnectionPool

from tenerife.providers import cabildo
from tenerife.storage import read
from tenerife.storage.tasks import clock

# Even a mistake in a query cannot write or run for long.
SESSION = (
    "-c timezone=UTC -c default_transaction_read_only=on -c statement_timeout=5s -c lock_timeout=2s"
)


@dataclass(frozen=True, slots=True)
class StationLatest:
    """Every sensor has its own measurement time. Do not merge them into one."""

    station: str
    as_of: datetime
    measurements: list[read.Latest]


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

    app = FastAPI(title="Tenerife mért időjárás", version="1", lifespan=lifespan)

    @app.exception_handler(psycopg.OperationalError)
    def unavailable(_: Request, __: Exception) -> Response:
        # No detail: the message may name the server and the role.
        return JSONResponse({"detail": "database_unavailable"}, 503)

    @app.get("/api/v1/stations/{station}/latest")
    def latest(
        station: Annotated[str, Path(pattern="^[0-9]{1,9}$")], response: Response
    ) -> StationLatest:
        # A stored copy would keep its old freshness for ever.
        response.headers["Cache-Control"] = "no-store"
        with pool.connection() as connection:
            as_of = now(connection)
            found = read.station_latest(connection, cabildo.PROVIDER, station, as_of)
        if found is None:
            raise HTTPException(404, "unknown_station")
        return StationLatest(station, as_of, found)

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
