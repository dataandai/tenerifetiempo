from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spatial_ml.snapshot import (
    RETROSPECTIVE,
    DecisionRow,
    Row,
    SnapshotError,
    Station,
    publish,
    read,
    select,
    write,
)

T = datetime(2026, 12, 26, 12, tzinfo=UTC)
LIMIT = T + timedelta(minutes=5)
S = Station("p", "1", "one", "Adeje", "-16.7", "28.2", "100.0", True, True)


def decision(
    minutes: float = 0, *, seq: int = 1, late: float = 2, **changes: object
) -> DecisionRow:
    at = T + timedelta(minutes=minutes)
    made = DecisionRow("p", "1", "x", 1, seq, at, at + timedelta(minutes=late), "validated", "0.0",
                       "ºC", "r")  # fmt: skip
    return replace(made, **changes)  # type: ignore[arg-type]


def one(*decisions: DecisionRow, station: Station = S, limit: datetime = LIMIT) -> Row:
    (row,) = select(T, limit, [station], decisions)
    return row


def test_the_window_is_open_at_its_start_and_closed_at_t() -> None:
    assert one(decision(0)).excluded == ""
    assert one(decision(-9.99)).excluded == ""
    assert one(decision(-10)).excluded == "no_measurement"
    # Measured after T, although known before the cut-off.
    assert one(decision(1)).excluded == "no_measurement"
    assert one(decision(-5), decision(1, seq=2, value_text="9")).value_text == "0.0"


def test_zero_is_a_value_and_its_text_is_kept() -> None:
    assert one(decision(value_text="0.0")).value_text == "0.0"
    assert one(decision(value_text="16.30")).value_text == "16.30"


def test_the_limit_of_knowledge() -> None:
    assert one(decision(late=5)).excluded == ""
    assert one(decision(late=5.01)).excluded == "not_known_by_limit"
    # A later correction is not seen, the decision of that moment is.
    corrected = decision(seq=2, late=60, value_text="1.0")
    assert one(decision(), corrected).value_text == "0.0"
    assert one(decision(), corrected, limit=T + timedelta(hours=2)).value_text == "1.0"


@pytest.mark.parametrize("state", ["conflict", "withdrawn"])
def test_no_older_measurement_replaces_a_disputed_one(state: str) -> None:
    bad = decision(0, seq=2, state=state, value_text=None, unit=None)
    row = one(decision(-5), bad)
    assert (row.excluded, row.value_text, row.decision_id) == (state, "", "1/2")
    # Resolved later: again a value.
    assert one(decision(-5), bad, decision(0, seq=3, late=3)).excluded == ""


def test_the_order_of_the_rows_does_not_matter() -> None:
    rows = [decision(-5), decision(0, seq=2, value_text="1"), decision(0, seq=3, value_text="2")]
    assert one(*rows) == one(*reversed(rows))
    assert one(*rows).value_text == "2"


def test_other_reasons() -> None:
    assert one(decision(unit="K")).excluded == "unit_unknown"
    assert one(decision(state="new")).excluded == "state_unknown"
    assert one(decision(), station=replace(S, altitude_m="")).excluded == "altitude_unknown"
    assert one(decision(), station=replace(S, clock_proven=False)).excluded == "clock_not_proven"
    assert one(decision(), station=replace(S, has_sensor=False)).excluded == "no_sensor"
    two = one(decision(), decision(stream_id=2))
    assert (two.excluded, two.value_text) == ("several_instruments", "")


def test_t_is_a_tenth_minute() -> None:
    with pytest.raises(SnapshotError):
        select(T + timedelta(minutes=3), LIMIT, [S], [])


def make(folder: Path, *rows: Row) -> None:
    write(folder, origin="synthetic", mode=RETROSPECTIVE, knowledge="cutoff", stations=[S],
          rows=rows, source_terms="none")  # fmt: skip


def test_written_once_read_the_same_and_changes_are_noticed(tmp_path: Path) -> None:
    make(tmp_path / "a", one(decision(value_text="16.30")))
    make(tmp_path / "b", one(decision(value_text="16.30")))
    a, b = read(tmp_path / "a"), read(tmp_path / "b")
    assert a.rows[0].value_text == "16.30" and a.content_sha256 == b.content_sha256
    with pytest.raises(SnapshotError, match="never overwritten"):
        make(tmp_path / "a", one(decision()))
    file = tmp_path / "a" / "rows.csv"
    file.write_bytes(file.read_bytes().replace(b"16.30", b"16.31"))
    with pytest.raises(SnapshotError, match="not the file"):
        read(tmp_path / "a")
    manifest = tmp_path / "b" / "manifest.json"
    manifest.write_bytes(manifest.read_bytes().replace(b"retrospective", b"as_known"))
    with pytest.raises(SnapshotError, match="manifest"):
        read(tmp_path / "b")


def test_a_failed_writing_leaves_nothing(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        publish(tmp_path / "x", {"good": b"1", "bad": None})  # type: ignore[dict-item]
    assert list(tmp_path.iterdir()) == []
