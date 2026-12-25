"""Ordering cases from contracts/cases.json (synthetic, never live data)."""

import json
from datetime import datetime
from itertools import permutations
from pathlib import Path
from typing import Any

import pytest

from tenerife.domain.decide import project
from tenerife.domain.model import Fact, FactStatus, Projection, ReportedValue, SourceRow

CASES_FILE = Path(__file__).parents[2] / "contracts" / "cases.json"
CASES: dict[str, Any] = {
    case["id"]: case for case in json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]
}


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text)


def rows_of(case: dict[str, Any]) -> dict[str, SourceRow]:
    return {
        event_id: SourceRow(
            event_id,
            Fact(
                utc(e["at"]),
                FactStatus(e["status"]),
                None if e["v"] is None else ReportedValue(e["v"], "°C"),
                e.get("revision"),
            ),
        )
        for event_id, e in case["events"].items()
    }


def summary(projection: Projection) -> dict[str, Any]:
    return {
        "by_time": {
            at: (d.state.value, d.value.text if d.value else None)
            for at, d in projection.by_time.items()
        },
        "latest_at": projection.latest_at,
        "facts": projection.fact_count,
        "source_rows": projection.source_row_count,
    }


def expected(case: dict[str, Any]) -> dict[str, Any]:
    e = case["expected"]
    return {
        "by_time": {utc(at): (d["status"], d["v"]) for at, d in e["by_time"].items()},
        "latest_at": utc(e["latest_at"]),
        "facts": e["facts"],
        "source_rows": e["source_rows"],
    }


def test_contract_file_is_the_expected_synthetic_set() -> None:
    contract = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    assert contract["synthetic"] is True
    assert list(CASES) == [f"V{n:02}" for n in range(1, 13)]


@pytest.mark.parametrize("case_id", CASES)
def test_delivery_order_from_contract(case_id: str) -> None:
    case = CASES[case_id]
    rows = rows_of(case)
    assert summary(project(rows[i] for i in case["deliveries"])) == expected(case)


@pytest.mark.parametrize("case_id", CASES)
def test_every_order_and_repetition_gives_the_same_projection(case_id: str) -> None:
    case = CASES[case_id]
    rows = rows_of(case)
    for order in permutations(rows):
        for deliveries in (order, order + order, order + order[::-1]):
            assert summary(project(rows[i] for i in deliveries)) == expected(case), deliveries
