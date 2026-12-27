"""The export against the real schema and the real writer of the ledger.

docker compose -f compose.test.yaml up -d --wait   (in the root of the repository)
"""

import importlib.util
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("tenerife")

import psycopg  # noqa: E402
from tenerife.domain.model import (  # noqa: E402
    Fact,
    FactStatus,
    ReportedValue,
    SourceRow,
    collect,
)
from tenerife.storage.ledger import StreamKey, connect, record  # noqa: E402

from spatial_ml import export  # noqa: E402
from spatial_ml.snapshot import AS_KNOWN, SnapshotError, read  # noqa: E402

pytestmark = pytest.mark.db

_spec = importlib.util.spec_from_file_location(
    "backend_conftest", Path(__file__).parents[3] / "backend" / "tests" / "conftest.py"
)
assert _spec and _spec.loader
_backend: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_backend)
migrated, db = _backend.migrated, _backend.db

NOW = datetime.now(UTC)
T = datetime.fromtimestamp(NOW.timestamp() // 600 * 600 - 1200, UTC)


def say(url: str, station: str, text: str | None, status: str = "raw", at: datetime = T,
        measurement: str = "TEMP", receipt: int = 1) -> None:  # fmt: skip
    key = StreamKey("cabildo", station, "s", "i", measurement, "unknown", "cabildo-utc-v1")
    value = None if text is None else ReportedValue(text, "ºC")
    event = f"00000000-0000-0000-0000-{receipt:012}/{station}/{measurement}/{at:%H%M}"
    row = SourceRow(event, Fact(at, FactStatus(status), value))
    with connect(url) as c:
        record(c, key, collect([row]))


@pytest.fixture
def url(db: Any) -> Iterator[str]:
    yield db.app


def test_what_the_ledger_decided_comes_out(url: str, tmp_path: Path) -> None:
    say(url, "1", "16.30")
    say(url, "2", "0.0", "validated")
    say(url, "5", "10.0")
    say(url, "5", "11.0", receipt=2)  # two raw claims: a conflict
    say(url, "7", "12.0", at=T - timedelta(minutes=5))
    say(url, "7", None, "withdrawn", receipt=2)
    say(url, "9", "55", measurement="HUM")
    say(url, "10", "20.0", at=T + timedelta(minutes=1))
    with export.connect(url) as c:
        until = datetime.now(UTC)
        made = export.retrospective(c, tmp_path / "a", [T], until)
        again = export.retrospective(c, tmp_path / "b", [T], until)
        early = export.retrospective(c, tmp_path / "c", [T], "cutoff")
    assert made.content_sha256 == again.content_sha256
    rows = {r.station: r for r in read(tmp_path / "a").rows}
    assert len(rows) == 68
    assert (rows["1"].value_text, rows["1"].state, rows["1"].excluded) == ("16.30", "raw", "")
    assert (rows["2"].value_text, rows["2"].state) == ("0.0", "validated")
    assert rows["5"].excluded == "conflict" and len(rows["5"].evidence.split()) == 2
    assert rows["7"].excluded == "withdrawn"
    assert rows["9"].excluded == rows["10"].excluded == "no_measurement"
    # Everything was recorded more than five minutes after T.
    assert {r.excluded for r in early.rows if r.station in rows and r.station == "1"} == {
        "not_known_by_limit"
    }


def test_a_correction_after_the_limit_is_not_seen(url: str, tmp_path: Path) -> None:
    say(url, "1", "16.3")
    with psycopg.connect(url) as c:
        limit = c.execute("SELECT clock_timestamp()").fetchone()
    assert limit
    say(url, "1", "16.4", "validated", receipt=2)
    with export.connect(url) as c:
        before = export.retrospective(c, tmp_path / "before", [T], limit[0])
        after = export.retrospective(c, tmp_path / "after", [T], datetime.now(UTC))
    assert [r.value_text for r in before.rows if r.station == "1"] == ["16.3"]
    assert [r.value_text for r in after.rows if r.station == "1"] == ["16.4"]


def test_the_connection_cannot_write(url: str) -> None:
    with export.connect(url) as c, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        c.execute("DELETE FROM projection.stream_head")


def test_the_future_is_refused(url: str, tmp_path: Path) -> None:
    ahead = T + timedelta(hours=1)
    with export.connect(url) as c:
        with pytest.raises(SnapshotError):
            export.retrospective(c, tmp_path / "x", [ahead], "cutoff")
        with pytest.raises(SnapshotError):
            export.retrospective(c, tmp_path / "x", [T], datetime.now(UTC) + timedelta(hours=1))


def test_as_known_only_when_read_before_the_cutoff(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    say(url, "1", "16.3")
    monkeypatch.setattr("time.sleep", lambda seconds: None)

    def clocks(*minutes: float) -> None:
        shown = iter([T + timedelta(minutes=m) for m in minutes])
        monkeypatch.setattr(export, "_clock", lambda connection: next(shown))

    with export.connect(url) as c:
        clocks(1, 5.1)
        with pytest.raises(SnapshotError, match="missed"):
            export.as_known(c, tmp_path)
        assert list(tmp_path.iterdir()) == []
        clocks(1, 4.75)
        found = export.as_known(c, tmp_path)
    assert (found.manifest["mode"], found.manifest["times"]) == (AS_KNOWN, 1)
    # Recorded just now, so at T + 4:45 it was not there.
    assert [r.excluded for r in found.rows if r.station == "1"] == ["no_measurement"]
