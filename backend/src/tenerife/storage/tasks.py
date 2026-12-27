"""Durable schedule: plan, claim and finish tasks. Every step is one short transaction.

``now`` is always the database clock (see ``clock``), so that several workers
agree about leases. Tests pass their own times.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from psycopg import Connection

DAY = timedelta(days=1)
LEASE = timedelta(minutes=2)
MAX_ATTEMPTS = 5
MAX_WINDOW_DAYS = 9  # one response page holds at most ten days
CATALOGUE_EVERY = timedelta(hours=24)
RETRY_FAILED_AFTER = timedelta(hours=6)
# A measurement appears one or two minutes after its time.
SOURCE_DELAY = timedelta(minutes=2)
# Rows of the last minutes of a day may arrive after midnight.
DAY_SETTLED_AFTER = timedelta(hours=1)
BACKGROUND_SHARE = 5  # every fifth request prefers backfill and audit


@dataclass(frozen=True, slots=True)
class Task:
    task_id: int
    generation: int
    attempts: int
    kind: str
    station: str
    alias: str | None
    sensor: str | None
    unit: str | None
    window_from: date | None
    window_to: date | None


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one attempt means for its task and for the whole provider."""

    state: str  # done, open (try again at not_before) or failed
    error: str | None = None
    not_before: datetime | None = None
    pause_until: datetime | None = None


def clock(connection: Connection) -> datetime:
    row = connection.execute("SELECT clock_timestamp()").fetchone()
    assert row is not None
    now: datetime = row[0]
    return now.astimezone(UTC)


def watch(
    connection: Connection,
    provider: str,
    station: str,
    alias: str,
    every: timedelta,
    collect_from: date,
) -> None:
    connection.execute(
        "INSERT INTO queue.watch (provider, station, alias, every, collect_from)"
        " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (provider, station, alias)"
        " DO UPDATE SET every = EXCLUDED.every, enabled = true,"
        " collect_from = least(queue.watch.collect_from, EXCLUDED.collect_from)",
        [provider, station, alias, every, collect_from],
    )


def day_windows(days: Iterable[date], longest: int = MAX_WINDOW_DAYS) -> list[tuple[date, date]]:
    """Join days into as few half-open windows as possible, without extra days."""
    windows: list[tuple[date, date]] = []
    for day in sorted(set(days)):
        if windows and windows[-1][1] == day and (day - windows[-1][0]).days < longest:
            windows[-1] = (windows[-1][0], day + DAY)
        else:
            windows.append((day, day + DAY))
    return windows


def plan(connection: Connection, provider: str, now: datetime) -> None:
    """Create the work that is due now. A long pause leaves no pile of old rounds."""
    today = now.astimezone(UTC).date()
    with connection.transaction():
        connection.execute(
            "INSERT INTO queue.quota (provider) VALUES (%s) ON CONFLICT DO NOTHING", [provider]
        )
        # One planner at a time.
        connection.execute("SELECT 1 FROM queue.quota WHERE provider = %s FOR UPDATE", [provider])
        connection.execute(
            "UPDATE queue.task SET state = 'failed', finished_at = %(now)s,"
            " last_error = 'worker lost' WHERE provider = %(provider)s AND state = 'open'"
            " AND attempts >= %(max)s AND lease_until <= %(now)s",
            {"now": now, "provider": provider, "max": MAX_ATTEMPTS},
        )
        connection.execute(
            "INSERT INTO queue.task (provider, station, kind, round_at, not_before)"
            " SELECT DISTINCT provider, station, 'catalogue', %(now)s, %(now)s FROM queue.watch w"
            " WHERE provider = %(provider)s AND enabled"
            " AND (checked_at IS NULL OR checked_at <= %(now)s - %(every)s)"
            " AND NOT EXISTS (SELECT 1 FROM queue.task t WHERE t.kind = 'catalogue'"
            "  AND (t.provider, t.station) = (w.provider, w.station)"
            "  AND (t.state = 'open' OR t.finished_at > %(now)s - interval '1 hour'))",
            {"now": now, "provider": provider, "every": CATALOGUE_EVERY},
        )
        _plan_live(connection, provider, now, today)
        _plan_backfill(connection, provider, now, today)
        _plan_audit(connection, provider, now, today)


def _plan_live(connection: Connection, provider: str, now: datetime, today: date) -> None:
    # Yesterday is asked again: its last rows and validations arrive later.
    due = (
        "SELECT watch_id, station, date_bin(every, %(now)s - %(delay)s, 'epoch') AS round_at"
        " FROM queue.watch WHERE provider = %(provider)s AND enabled AND sensor IS NOT NULL"
    )
    values = {
        "now": now,
        "delay": SOURCE_DELAY,
        "provider": provider,
        "start": today - DAY,
        "end": today + DAY,
    }
    connection.execute(
        f"UPDATE queue.task t SET round_at = d.round_at, window_from = %(start)s,"
        f" window_to = %(end)s FROM ({due}) d WHERE t.watch_id = d.watch_id"
        " AND t.kind = 'live' AND t.state = 'open' AND t.round_at < d.round_at"
        " AND (t.lease_until IS NULL OR t.lease_until <= %(now)s)",
        values,
    )
    connection.execute(
        "INSERT INTO queue.task (provider, station, kind, watch_id, window_from, window_to,"
        " round_at, not_before)"
        " SELECT %(provider)s, d.station, 'live', d.watch_id, %(start)s, %(end)s, d.round_at,"
        f" %(now)s FROM ({due}) d WHERE NOT EXISTS (SELECT 1 FROM queue.task t"
        " WHERE t.watch_id = d.watch_id AND t.kind = 'live'"
        " AND (t.state = 'open' OR t.round_at >= d.round_at))",
        values,
    )


def _plan_backfill(connection: Connection, provider: str, now: datetime, today: date) -> None:
    """Days before yesterday that no finished request covers after they ended."""
    missing: dict[tuple[int, str], list[date]] = {}
    for watch_id, station, day in connection.execute(
        "SELECT w.watch_id, w.station, d.day::date FROM queue.watch w"
        " CROSS JOIN LATERAL generate_series(w.collect_from::timestamp, %(last)s::timestamp,"
        "  interval '1 day') AS d(day)"
        " WHERE w.provider = %(provider)s AND w.enabled AND w.sensor IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM queue.task t WHERE t.watch_id = w.watch_id"
        "  AND t.window_from <= d.day::date AND d.day::date < t.window_to"
        "  AND CASE t.state"
        "   WHEN 'done' THEN t.finished_at >= (d.day + interval '1 day') AT TIME ZONE 'UTC'"
        "    + %(settled)s"
        "   WHEN 'open' THEN t.kind = 'backfill'"
        "   ELSE t.kind = 'backfill' AND t.finished_at > %(now)s - %(again)s END)",
        {
            "last": today - 2 * DAY,
            "provider": provider,
            "settled": DAY_SETTLED_AFTER,
            "now": now,
            "again": RETRY_FAILED_AFTER,
        },
    ):
        missing.setdefault((watch_id, station), []).append(day)
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO queue.task (provider, station, kind, watch_id, window_from, window_to,"
            " round_at, not_before) VALUES (%s, %s, 'backfill', %s, %s, %s, %s, %s)",
            [
                (provider, station, watch_id, start, end, now, now)
                for (watch_id, station), days in missing.items()
                for start, end in day_windows(days)
            ],
        )


def _plan_audit(connection: Connection, provider: str, now: datetime, today: date) -> None:
    """Once a day ask the last finished days again: validations and corrections come late."""
    if now < datetime.combine(today, time(), UTC) + DAY_SETTLED_AFTER:
        return
    connection.execute(
        "INSERT INTO queue.task (provider, station, kind, watch_id, window_from, window_to,"
        " round_at, not_before) SELECT provider, station, 'audit', watch_id,"
        " greatest(collect_from, %(first)s), %(today)s, %(round)s, %(now)s FROM queue.watch w"
        " WHERE provider = %(provider)s AND enabled AND sensor IS NOT NULL"
        " AND collect_from < %(today)s"
        " AND NOT EXISTS (SELECT 1 FROM queue.task t WHERE t.watch_id = w.watch_id"
        "  AND t.kind = 'audit' AND (t.state = 'open' OR t.round_at >= %(round)s))",
        {
            "first": today - MAX_WINDOW_DAYS * DAY,
            "today": today,
            "round": datetime.combine(today, time(), UTC),
            "now": now,
            "provider": provider,
        },
    )


def claim(connection: Connection, provider: str, now: datetime, spacing: timedelta) -> Task | None:
    """Lease the next task and reserve its request slot, or None if nothing may run."""
    with connection.transaction():
        quota = connection.execute(
            "SELECT claims FROM queue.quota WHERE provider = %s AND next_at <= %s FOR UPDATE",
            [provider, now],
        ).fetchone()
        if quota is None:
            return None
        background = quota[0] % BACKGROUND_SHARE == BACKGROUND_SHARE - 1
        row = connection.execute(
            "UPDATE queue.task SET lease_until = %(lease)s, generation = generation + 1,"
            " attempts = attempts + 1 WHERE task_id = (SELECT task_id FROM queue.task"
            "  WHERE provider = %(provider)s AND state = 'open' AND not_before <= %(now)s"
            "  AND (lease_until IS NULL OR lease_until <= %(now)s)"
            "  ORDER BY (kind IN ('backfill', 'audit')) = %(background)s DESC,"
            "   kind = 'catalogue' DESC, not_before, task_id"
            "  LIMIT 1 FOR UPDATE SKIP LOCKED)"
            " RETURNING task_id, generation, attempts, kind, station, watch_id,"
            " window_from, window_to",
            {
                "lease": now + LEASE,
                "provider": provider,
                "now": now,
                "background": background,
            },
        ).fetchone()
        if row is None:
            return None
        connection.execute(
            "UPDATE queue.quota SET next_at = %s, claims = claims + 1, pause_reason = NULL,"
            " requests = requests + 1, last_attempt_at = %s WHERE provider = %s",
            [now + spacing, now, provider],
        )
        task_id, generation, attempts, kind, station, watch_id, start, end = row
        alias, sensor, unit = connection.execute(
            "SELECT alias, sensor, unit FROM queue.watch WHERE watch_id = %s", [watch_id]
        ).fetchone() or (None, None, None)
        return Task(task_id, generation, attempts, kind, station, alias, sensor, unit, start, end)


def finish(
    connection: Connection,
    provider: str,
    task: Task,
    outcome: Outcome,
    now: datetime,
    receipt_id: object,
) -> bool:
    """Record the outcome. False if the lease was lost and someone else owns the task."""
    with connection.transaction():
        if outcome.pause_until is not None:
            connection.execute(
                "UPDATE queue.quota SET next_at = greatest(next_at, %s), pause_reason = %s"
                " WHERE provider = %s",
                [outcome.pause_until, outcome.error, provider],
            )
        updated = connection.execute(
            "UPDATE queue.task SET state = %s, last_error = %s, lease_until = NULL,"
            " not_before = coalesce(%s, not_before), receipt_id = %s, finished_at = %s"
            " WHERE task_id = %s AND generation = %s AND state = 'open'",
            [
                outcome.state,
                outcome.error,
                outcome.not_before,
                receipt_id,
                None if outcome.state == "open" else now,
                task.task_id,
                task.generation,
            ],
        )
        return updated.rowcount == 1


def watched_aliases(connection: Connection, provider: str, station: str) -> list[str]:
    return [
        alias
        for (alias,) in connection.execute(
            "SELECT alias FROM queue.watch WHERE provider = %s AND station = %s AND enabled",
            [provider, station],
        )
    ]


def set_sensors(
    connection: Connection,
    provider: str,
    station: str,
    sensors: dict[str, tuple[str, str] | None],
    now: datetime,
) -> None:
    """Store what the catalogue says. An alias it no longer lists is not fetched."""
    with connection.cursor() as cursor:
        cursor.executemany(
            "UPDATE queue.watch SET sensor = %s, unit = %s, checked_at = %s"
            " WHERE provider = %s AND station = %s AND alias = %s",
            [
                (*(found or (None, None)), now, provider, station, alias)
                for alias, found in sensors.items()
            ],
        )
