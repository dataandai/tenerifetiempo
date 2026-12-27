"""Random histories of one source: with references, without, and a reference of its own.

The reference below reads the made-up responses with the standard library only and counts by
itself what every time should show and how many responses should stand behind each claim.
"""

import json
import random
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from confluent_kafka import KafkaException
from conftest import Database
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st
from oracle import RawFact, oracle
from reuse_support import Line, allow, body, row
from test_reuse_db import Pair

from tenerife.storage import outbox, read
from tenerife.storage.reuse import Mode

pytestmark = pytest.mark.db

VALUES = ["22.60"] * 5 + ["22.6", "0", "null", '""', "true"]
CHECKED = ['""'] * 7 + ["22.60"]
MORE = [""] * 7 + [',"flag":"D"']


@dataclass(frozen=True)
class Step:
    """One response and what happens around its delivery."""

    rows: tuple[tuple[int, str, str, str], ...]
    arrives: int  # minutes, in any order
    mode: Mode
    relay: str  # "yes", "later", "down": decided but not sent, "rolled back"
    lose: bool  # what is on the way is lost
    twice: bool
    sink: bool
    batch: int
    seed: int


rows = st.tuples(
    st.integers(0, 3).map(lambda n: n * 10),
    st.sampled_from(VALUES),
    st.sampled_from(CHECKED),
    st.sampled_from(MORE),
)
steps = st.builds(
    Step,
    rows=st.lists(rows, min_size=1, max_size=4).map(tuple),
    arrives=st.sampled_from([0, 0, 0, 5, -25]),  # beside its turn, see histories
    mode=st.sampled_from([Mode.ACTIVE] * 5 + [Mode.OFF, Mode.SHADOW]),
    relay=st.sampled_from(["yes"] * 4 + ["later", "down", "rolled back"]),
    lose=st.sampled_from([False] * 4 + [True]),
    twice=st.booleans(),
    sink=st.sampled_from([True] * 3 + [False]),
    batch=st.integers(1, 5),
    seed=st.integers(0, 1000),
)


@st.composite
def histories(draw: st.DrawFn) -> list[Step]:
    """Often the same few rows again, as from a real source."""
    found = draw(st.lists(steps, min_size=2, max_size=8))
    result = [found[0]]
    for step in found[1:]:
        if draw(st.sampled_from([True, True, False])):
            old = result[draw(st.integers(0, len(result) - 1))].rows
            step = replace(step, rows=old + step.rows[: draw(st.integers(0, 1))])
        result.append(step)
    return [replace(s, arrives=max(0, 10 * n + s.arrives)) for n, s in enumerate(result)]


def empty(database: Database) -> None:
    with psycopg.connect(database.url("postgres"), autocommit=True) as admin:
        admin.execute(
            "TRUNCATE ledger.stream, ledger.raw_body, ledger.rejected_message,"
            " projection.anchor CASCADE"
        )


def run(line: Line, step: Step) -> None:
    active = line.mode is not Mode.OFF
    if active:
        line.mode = step.mode
    if step.relay == "yes":
        line.relay()
    elif step.relay == "down":
        line.up = False
        try:
            line.relay()
        except KafkaException:
            pass
        line.up = True
    elif step.relay == "rolled back":
        with line.c.transaction():
            line.relay()
            raise psycopg.Rollback
    if step.lose:
        line.under_way.clear()
    if step.twice:
        line.under_way += line.under_way
    if step.sink:
        line.sink(random.Random(step.seed), step.batch)
    if active:
        line.mode = Mode.ACTIVE  # so that Pair knows it for the next step


def expected(history: list[Step]) -> tuple[dict[str, object], dict[Any, int]]:
    """Projection and number of responses for each claim, without any production code."""
    facts: list[tuple[str, RawFact]] = []
    claims = defaultdict(set)
    for number, step in enumerate(history):
        text = body(*[row(*r) for r in step.rows])
        found = json.loads(text, parse_int=str, parse_float=str)
        for place, item in enumerate(found["readings"]["sensors"][0]["values"]):
            minute = int(item["observation_date"][14:16])
            value, checked = item["observation_value"], item["validated_value"]
            if value is True or minute > 21 + step.arrives + 5:  # no number, or from the future
                continue
            if value in (None, "") and checked in (None, ""):
                continue  # missing
            if value in (None, ""):
                continue  # filled in by the source: refused
            fact = ("validated", checked) if checked else ("raw", value)
            at = item["observation_date"]
            facts.append((f"{number}/{place}", (at, *fact, None)))
            claims[at, *fact].add(number)
    return oracle(facts), {claim: len(numbers) for claim, numbers in claims.items()}


@pytest.fixture(scope="module")
def databases(migrated: Database) -> Iterator[tuple[Database, Database]]:
    from conftest import _create, _drop

    pair = Database("test_property_full"), Database("test_property_short")
    for database in pair:
        _create(database.name, migrated.name)
        allow(database.owner)
    yield pair
    for database in pair:
        _drop(database.name)


@given(history=histories())
@settings(
    max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
def test_any_history_means_the_same_with_and_without_references(
    databases: tuple[Database, Database], history: list[Step]
) -> None:
    for database in databases:
        empty(database)
    pair = Pair(Line(databases[0].app), Line(databases[1].app, Mode.ACTIVE))
    try:
        for step in history:
            pair.receive(body(*[row(*r) for r in step.rows]), step.arrives)
            for line in pair.lines:
                run(line, step)
        for line in pair.lines:
            for _ in range(2):  # what was lost is sent again
                outbox.resend(line.c, timedelta(0))
                line.through()
        event("with references" if pair.references() else "without")
        pair.assert_same()

        want, counts = expected(history)
        shown, responses = {}, {}
        c = pair.short.c
        c.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        for stream_id, at in c.execute(
            "SELECT stream_id, observed_at FROM projection.observation ORDER BY observed_at"
        ).fetchall():
            found = read.observation(c, stream_id, at)
            assert found is not None
            text = f"{at:%Y-%m-%dT%H:%M:%S}"
            shown[text] = (found.state, found.value_text)
            for claim in found.claims:
                responses[text, claim.status, claim.value_text] = claim.responses
        assert shown == want["by_time"]
        assert responses == counts
    finally:
        for line in pair.lines:
            line.c.close()
