"""One radar picture through the collector's own client, quota and pause of AEMET."""

import asyncio
import os
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
from psycopg import Connection
from tenerife.ingestion.sources import POLICIES, Answer, Source, ask
from tenerife.ingestion.verdict import judge
from tenerife.storage import pacing
from tenerife.storage.ledger import connect

from .catalogue import now
from .pictures import Unusable, checked_picture
from .store import Blocked

BASE = "https://opendata.aemet.es/opendata"


async def fetch(path: str) -> tuple[bytes, datetime]:
    """Needs AEMET_API_KEY and TENERIFE_DATABASE_URL, both from the local settings."""
    key, url = os.environ.get("AEMET_API_KEY"), os.environ.get("TENERIFE_DATABASE_URL")
    if not key or not url:
        raise Blocked("AEMET_API_KEY and TENERIFE_DATABASE_URL are not set")
    source = Source("aemet", BASE + path, {}, timedelta(minutes=10))
    with connect(url) as connection:
        async with httpx.AsyncClient() as client:
            return await _ask(connection, client, source, key)


async def _ask(
    connection: Connection, client: httpx.AsyncClient, source: Source, key: str, **more: Any
) -> tuple[bytes, datetime]:
    question = uuid4()

    async def slot() -> None:
        while True:
            given = pacing.take_slot(connection, "aemet", question, POLICIES["aemet"].spacing)
            if given.granted:
                return
            if given.blocked:  # by what the measurements ran into: they go first
                raise Blocked("AEMET is paused by the collector")
            await asyncio.sleep(given.wait.total_seconds())

    answer: Answer = await ask(client, source, key, slot, **more)
    attempt = answer.attempt
    failure = attempt.failure
    if failure is None and attempt.status == 200:
        try:
            checked_picture(attempt.body or b"", "GIF")
        except Unusable as error:
            failure = str(error)
    pacing.note(connection, "aemet", judge(answer.status, failure, attempt.retry_after, now()))
    if failure or attempt.status != 200 or attempt.body is None:
        raise Unusable(failure or f"http_{attempt.status}")
    return attempt.body, attempt.received_at
