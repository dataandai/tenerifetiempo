"""M5.1a: the adapter gives what the program gave before it, byte for byte.

golden/cabildo_v1.json was written by commit b85b526 (golden_capture.py). It is a record of
the past: if this test fails, the code is wrong or a new adapter version is needed.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from conftest import Database
from golden_capture import capture, cases

from tenerife.domain.model import Row
from tenerife.messaging.contract import expected, parse, raw_messages, source_row
from tenerife.providers.base import ResponseError
from tenerife.providers.registry import adapter_for
from tenerife.storage.ledger import connect

GOLDEN = json.loads((Path(__file__).parent / "golden" / "cabildo_v1.json").read_text("ascii"))
CASES = list(zip(GOLDEN["cases"], GOLDEN["messages"], strict=True))


def given(case: dict[str, Any]) -> tuple[Any, ...]:
    return (
        adapter_for("cabildo", case["work"]),
        case["work"],
        case["body"].encode("utf-8", "surrogateescape"),
        UUID(case["receipt_id"]),
        datetime.fromisoformat(case["received_at"]),
    )


def test_the_inputs_are_the_recorded_ones() -> None:
    assert cases() == GOLDEN["cases"]


@pytest.mark.parametrize(("case", "messages"), CASES, ids=[c["name"] for c, _ in CASES])
def test_keys_and_messages_are_the_same_bytes(case: dict[str, Any], messages: list[Any]) -> None:
    try:
        found = list(raw_messages(*given(case)))
    except ResponseError:
        assert messages == []
        return
    assert found == [(key.encode(), value.encode()) for key, value in messages]
    direct = parse(*given(case))
    rows: list[Row] = [*direct.rows, *direct.missing, *direct.quarantined]
    if case["name"] != "huge row":  # only a message has a limit
        again = [source_row(given(case)[0], message) for message in expected(*given(case))]
        assert sorted(again, key=lambda r: r.event_id) == sorted(rows, key=lambda r: r.event_id)


@pytest.mark.db
def test_everything_stored_is_the_same(db: Database) -> None:
    with connect(db.app) as c:
        found = capture(c, GOLDEN["cases"])
    assert found["messages"] == GOLDEN["messages"]
    for name, rows in GOLDEN["tables"].items():
        assert found["tables"][name] == rows, name
