"""Who may ask a provider, and when. Kept in the database, so a restart changes nothing.

Two things are kept apart. ``queue.quota``: the whole provider, its spacing, pauses and
circuit. ``queue.resource``: one address, when it is due and how its last tries went. A
fault of one provider is never written to another one.

All times are the database's clock. Every function is one short transaction, and none is
open while somebody waits for the network.
"""

import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from tenerife.ingestion.verdict import Verdict

LEASE = timedelta(minutes=5)  # longer than two requests, their waits and the storing
PROBE = timedelta(minutes=2)
TRIP_AT = 5  # faults in a row
FIRST_PAUSE = timedelta(minutes=1)
LONGEST_PAUSE = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class Claim:
    provider: str
    resource_key: str
    generation: int


@dataclass(frozen=True, slots=True)
class Slot:
    granted: bool
    wait: timedelta = timedelta(0)
    blocked: bool = False  # by a pause of the provider, not by the usual spacing


def register(connection: Connection, provider: str, resources: Mapping[str, datetime]) -> None:
    """Make the addresses known. ``resources`` says when a new one is due for the first time."""
    with connection.transaction():
        connection.execute(
            "INSERT INTO queue.quota (provider) VALUES (%s) ON CONFLICT DO NOTHING", [provider]
        )
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO queue.resource (provider, resource_key, next_due_at)"
                " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                [(provider, key, due) for key, due in sorted(resources.items())],
            )


def claim(connection: Connection, provider: str, owner: UUID, known: list[str]) -> Claim | None:
    """Lease the address that has waited longest. None: nothing is due, or a pause is on."""
    row = connection.execute(
        "UPDATE queue.resource SET lease_owner = %(owner)s, generation = generation + 1,"
        " lease_until = clock_timestamp() + %(lease)s"
        " WHERE (provider, resource_key) = (SELECT r.provider, r.resource_key"
        "  FROM queue.resource r JOIN queue.quota q USING (provider)"
        "  WHERE r.provider = %(provider)s AND r.resource_key = ANY(%(known)s)"
        "  AND r.next_due_at <= clock_timestamp()"
        "  AND (r.lease_until IS NULL OR r.lease_until <= clock_timestamp())"
        "  AND (q.blocked_until IS NULL OR q.blocked_until <= clock_timestamp())"
        # One question is trying the provider out: nothing else is taken meanwhile.
        "  AND (q.circuit <> 'half_open' OR q.probe_until <= clock_timestamp())"
        "  ORDER BY r.next_due_at, r.resource_key LIMIT 1 FOR UPDATE OF r SKIP LOCKED)"
        " RETURNING resource_key, generation",
        {"owner": owner, "lease": LEASE, "provider": provider, "known": known},
    ).fetchone()
    return None if row is None else Claim(provider, row[0], row[1])


def release(connection: Connection, claim: Claim) -> None:
    """Give an address back without a verdict: it stays due."""
    connection.execute(
        "UPDATE queue.resource SET lease_owner = NULL, lease_until = NULL"
        " WHERE (provider, resource_key, generation) = (%s, %s, %s)",
        [claim.provider, claim.resource_key, claim.generation],
    )


def release_all(connection: Connection, owner: UUID) -> None:
    """At the end of a program: also a lease that it was given but never learnt about."""
    connection.execute(
        "UPDATE queue.resource SET lease_owner = NULL, lease_until = NULL WHERE lease_owner = %s",
        [owner],
    )


def take_slot(connection: Connection, provider: str, owner: UUID, spacing: timedelta) -> Slot:
    """The right to send one request now. All workers of all processes share the same row.

    ``owner`` is one question, not one program: after a pause only one question goes out.
    """
    with connection.transaction():
        row = connection.execute(
            "SELECT greatest(next_at, now.at) - now.at, blocked_until - now.at,"
            " circuit <> 'closed',"
            " CASE WHEN probe_owner <> %s THEN probe_until - now.at END"
            " FROM queue.quota, (SELECT clock_timestamp() AS at) now"
            " WHERE provider = %s FOR UPDATE OF quota",
            [owner, provider],
        ).fetchone()
        assert row is not None
        spaced, blocked, tripped, probed = row
        nothing = timedelta(0)
        if blocked is not None and blocked > nothing:
            return Slot(False, blocked, blocked=True)
        if tripped and probed is not None and probed > nothing:
            return Slot(False, probed, blocked=True)  # somebody else is trying it out
        if spaced is not None and spaced > nothing:
            return Slot(False, spaced)
        connection.execute(
            "UPDATE queue.quota SET next_at = clock_timestamp() + %(spacing)s,"
            " claims = claims + 1, requests = requests + 1, last_attempt_at = clock_timestamp(),"
            " circuit = CASE circuit WHEN 'closed' THEN 'closed' ELSE 'half_open' END,"
            " probe_owner = CASE circuit WHEN 'closed' THEN NULL ELSE %(owner)s END,"
            " probe_until = CASE circuit WHEN 'closed' THEN NULL"
            "  ELSE clock_timestamp() + %(probe)s END"
            " WHERE provider = %(provider)s",
            {"spacing": spacing, "owner": owner, "probe": PROBE, "provider": provider},
        )
        return Slot(True)


def settle(connection: Connection, claim: Claim, verdict: Verdict, every: timedelta) -> datetime:
    """Record a verdict, in the caller's transaction. Returns when the address is due again.

    A worker that has lost its lease changes nothing of the address any more. What it learnt
    about the provider counts all the same.
    """
    note(connection, claim.provider, verdict)
    # 1 minute, 2, 4 ... but never slower than its normal rhythm. A little spread.
    spread = 0.75 + random.random() / 2
    row = connection.execute(
        "UPDATE queue.resource SET lease_owner = NULL, lease_until = NULL,"
        " last_attempt_at = clock_timestamp(),"
        " last_success_at = CASE WHEN %(good)s THEN clock_timestamp() ELSE last_success_at END,"
        " last_error = CASE WHEN %(good)s THEN NULL ELSE %(category)s END,"
        " failures = CASE WHEN %(good)s THEN 0 ELSE failures + 1 END,"
        " next_due_at = clock_timestamp() + CASE WHEN %(good)s THEN %(every)s"
        "  ELSE least(%(every)s, interval '1 minute' * 2 ^ least(failures, 10)) * %(spread)s END"
        " WHERE (provider, resource_key, generation) = (%(provider)s, %(key)s, %(generation)s)"
        " RETURNING next_due_at",
        {
            "good": verdict.good,
            "category": verdict.category,
            "every": every,
            "spread": spread,
            "provider": claim.provider,
            "key": claim.resource_key,
            "generation": claim.generation,
        },
    ).fetchone()
    if row is None:
        row = connection.execute(
            "SELECT next_due_at FROM queue.resource WHERE (provider, resource_key) = (%s, %s)",
            [claim.provider, claim.resource_key],
        ).fetchone()
        assert row is not None
    due: datetime = row[0]
    return due


def note(
    connection: Connection, provider: str, verdict: Verdict, now: datetime | None = None
) -> None:
    """What the verdict means for the whole provider: its circuit, and no other's.

    ``next_at`` is moved as well: that is the only gate the Cabildo's tasks look at.
    ``now`` is for its tests, which bring their own clock.
    """
    with connection.transaction():
        row = connection.execute(
            "SELECT circuit, blocked_until, trips, failures, coalesce(%s, clock_timestamp())"
            " FROM queue.quota WHERE provider = %s FOR UPDATE",
            [now, provider],
        ).fetchone()
        assert row is not None
        circuit, blocked_until, trips, failures, now = row
        assert now is not None
        paused = blocked_until is not None and blocked_until > now
        if not verdict.fault:
            # Any complete answer proves that the provider is there, also a useless one.
            connection.execute(
                "UPDATE queue.quota SET answers = answers + 1, last_success_at = %s"
                " WHERE provider = %s",
                [now, provider],
            )
            if not paused:  # an answer to an older question does not lift a newer pause
                connection.execute(
                    "UPDATE queue.quota SET circuit = 'closed', blocked_until = NULL, trips = 0,"
                    " failures = 0, last_error = NULL, probe_owner = NULL, probe_until = NULL"
                    " WHERE provider = %s",
                    [provider],
                )
            return
        failures += 1
        if verdict.pause is not None or failures >= TRIP_AT or circuit != "closed":
            circuit = "open"
            if verdict.pause is not None:
                until = now + verdict.pause
            else:
                until = now + min(LONGEST_PAUSE, FIRST_PAUSE * 2 ** min(trips, 10))
            if paused:  # late news of the same trouble
                until = max(until, blocked_until)
            else:
                trips += 1
            blocked_until = until
        connection.execute(
            "UPDATE queue.quota SET circuit = %(circuit)s, blocked_until = %(until)s,"
            " trips = %(trips)s, failures = %(failures)s, faults = faults + 1,"
            " last_error = %(error)s, next_at = greatest(next_at, %(until)s),"
            " probe_owner = NULL, probe_until = NULL WHERE provider = %(provider)s",
            {
                "circuit": circuit,
                "until": blocked_until,
                "trips": trips,
                "failures": failures,
                "error": verdict.category,
                "provider": provider,
            },
        )


def ready(connection: Connection) -> bool:
    """Whether the database has the tables of this module (migration 0009)."""
    row = connection.execute("SELECT to_regclass('queue.resource') IS NOT NULL").fetchone()
    return row == (True,)
