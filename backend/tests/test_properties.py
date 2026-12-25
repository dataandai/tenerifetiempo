import json
import random
from datetime import datetime
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from oracle import RawFact, oracle

from tenerife.domain.decide import project
from tenerife.domain.model import Fact, FactStatus, ReportedValue, SourceRow

CASES = json.loads(
    (Path(__file__).parents[2] / "contracts" / "cases.json").read_text(encoding="utf-8")
)["cases"]
TIMES = ["2026-01-15T12:00:00Z", "2026-01-15T12:10:00Z", "2026-01-15T12:20:00Z"]


def run(deliveries: list[tuple[str, RawFact]]) -> dict[str, object]:
    rows = [
        SourceRow(
            event_id,
            Fact(
                datetime.fromisoformat(at),
                FactStatus(status),
                None if text is None else ReportedValue(text, "°C"),
                revision,
            ),
        )
        for event_id, (at, status, text, revision) in deliveries
    ]
    result = project(rows)

    def name(at: datetime) -> str:
        return at.isoformat().replace("+00:00", "Z")

    return {
        "by_time": {
            name(at): (d.state.value, d.value.text if d.value else None)
            for at, d in result.by_time.items()
        },
        "latest_at": name(result.latest_at) if result.latest_at else None,
        "facts": result.fact_count,
        "source_rows": result.source_row_count,
    }


def facts(revisions: st.SearchStrategy[int | None]) -> st.SearchStrategy[RawFact]:
    numbers = st.sampled_from(["0", "0.0", "15.6", "15.60", "-1.2"])
    valued = st.tuples(
        st.sampled_from(TIMES), st.sampled_from(["raw", "validated"]), numbers, revisions
    )
    withdrawn = st.tuples(st.sampled_from(TIMES), st.just("withdrawn"), st.none(), revisions)
    return st.one_of(valued, valued, withdrawn)


worlds = st.sampled_from([st.none(), st.integers(1, 3), st.none() | st.integers(1, 3)]).flatmap(
    lambda revisions: st.lists(facts(revisions), max_size=8)
)


@settings(max_examples=1000, derandomize=True, deadline=None)
@given(world=worlds, data=st.data())
def test_any_delivery_history_matches_the_oracle(world: list[RawFact], data: st.DataObject) -> None:
    events = [(f"e{i}", fact) for i, fact in enumerate(world)]
    repeats = data.draw(st.lists(st.sampled_from(events), max_size=8)) if events else []
    deliveries = data.draw(st.permutations(events + repeats))
    assert run(deliveries) == run(events) == oracle(events)
    # The state after every partial delivery is right too, not only the final one.
    for end in range(len(deliveries)):
        assert run(deliveries[:end]) == oracle(deliveries[:end])


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_oracle_and_code_match_the_contract_over_1000_random_repeats(case: dict) -> None:  # type: ignore[type-arg]
    events: list[tuple[str, RawFact]] = [
        (event_id, (e["at"], e["status"], e["v"], e.get("revision")))
        for event_id, e in case["events"].items()
    ]
    want = case["expected"]
    want = want | {"by_time": {at: (d["status"], d["v"]) for at, d in want["by_time"].items()}}
    assert oracle(events) == want
    rng = random.Random(case["id"])
    for _ in range(1000):
        deliveries = events + rng.choices(events, k=rng.randrange(6))
        rng.shuffle(deliveries)
        assert run(deliveries) == want
