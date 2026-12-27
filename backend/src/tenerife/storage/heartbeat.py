"""One row per running program, for people and for tenerife.status."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb


def beat(
    connection: Connection, program: str, started_at: datetime, metrics: Mapping[str, Any]
) -> None:
    connection.execute(
        "INSERT INTO queue.heartbeat (program, started_at, metrics) VALUES (%s, %s, %s)"
        " ON CONFLICT (program) DO UPDATE SET started_at = EXCLUDED.started_at,"
        " beat_at = clock_timestamp(), metrics = EXCLUDED.metrics",
        [program, started_at, Jsonb(dict(metrics))],
    )
