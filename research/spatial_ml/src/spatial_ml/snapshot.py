"""A fixed input: which decision of which station counts for each time T, and why not.

``select`` never chooses between claims about one measurement: the ledger's decision
log did that. It only picks the measurement time, and says why a station is left out.
"""

import csv
import hashlib
import io
import json
import os
import shutil
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SELECT_RULE = "select-v1"
STEP = timedelta(minutes=10)
WINDOW = timedelta(minutes=10)
CUTOFF = timedelta(minutes=5)
AS_KNOWN = "as_known"
RETROSPECTIVE = "retrospective"
UNITS = {"ºC", "°C"}  # the Cabildo writes the first one (U+00BA)


class SnapshotError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Station:
    provider: str
    station: str
    name: str
    municipality: str
    longitude: str
    latitude: str
    altitude_m: str  # "" when the source does not say
    clock_proven: bool
    has_sensor: bool


@dataclass(frozen=True, slots=True)
class DecisionRow:
    """One line of ledger.decision."""

    provider: str
    station: str
    sensor: str
    stream_id: int
    seq: int
    observed_at: datetime
    recorded_at: datetime
    state: str
    value_text: str | None
    unit: str | None
    rule_version: str
    evidence: str = ""  # assertion ids
    first_received_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Row:
    """One station at one T. ``excluded`` is empty when the measurement may be used."""

    t: str
    cutoff: str
    provider: str
    station: str
    excluded: str
    state: str
    value_text: str
    unit: str
    sensor: str
    decision_id: str
    rule_version: str
    evidence: str
    observed_at: str
    first_received_at: str
    recorded_at: str


def stamp(at: datetime | None) -> str:
    if at is None:
        return ""
    if at.tzinfo is None:
        raise SnapshotError("a time without zone")
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def moment(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        raise SnapshotError(f"a time without zone: {text}")
    return at.astimezone(UTC)


def on_grid(t: datetime) -> bool:
    return t.astimezone(UTC).timestamp() % STEP.total_seconds() == 0


def select(
    t: datetime,
    limit: datetime,
    stations: Sequence[Station],
    decisions: Iterable[DecisionRow],
    cutoff: timedelta = CUTOFF,
) -> list[Row]:
    """What was decided by ``limit`` about the latest measurement of (T - 10 min, T].

    No older measurement stands in for a disputed or withdrawn one.
    """
    if not on_grid(t):
        raise SnapshotError(f"T is not a tenth minute: {stamp(t)}")
    in_window: defaultdict[tuple[str, str], list[DecisionRow]] = defaultdict(list)
    for d in decisions:
        if t - WINDOW < d.observed_at <= t:
            in_window[d.provider, d.station].append(d)
    rows = []
    for s in sorted(stations, key=lambda s: (s.provider, s.station)):
        found = in_window[s.provider, s.station]
        known = [d for d in found if d.recorded_at <= limit]
        chosen: DecisionRow | None = None
        if not s.has_sensor:
            reason = "no_sensor"
        elif not s.clock_proven:
            reason = "clock_not_proven"
        elif not known:
            reason = "not_known_by_limit" if found else "no_measurement"
        else:
            latest = max(d.observed_at for d in known)
            at_latest = [d for d in known if d.observed_at == latest]
            if len({d.stream_id for d in at_latest}) > 1:
                reason = "several_instruments"
            else:
                chosen = max(at_latest, key=lambda d: d.seq)
                reason = _unusable(chosen, s)
        rows.append(_row(t, s, reason, chosen, cutoff))
    return rows


def _unusable(d: DecisionRow, s: Station) -> str:
    if d.state in ("conflict", "withdrawn"):
        return d.state
    if d.state not in ("raw", "validated") or d.value_text is None:
        return "state_unknown"
    if d.unit not in UNITS:
        return "unit_unknown"
    return "" if s.altitude_m else "altitude_unknown"


def _row(t: datetime, s: Station, reason: str, d: DecisionRow | None, cutoff: timedelta) -> Row:
    return Row(
        t=stamp(t),
        cutoff=stamp(t + cutoff),
        provider=s.provider,
        station=s.station,
        excluded=reason,
        state=d.state if d else "",
        value_text=(d.value_text or "") if d else "",
        unit=(d.unit or "") if d else "",
        sensor=d.sensor if d else "",
        decision_id=f"{d.stream_id}/{d.seq}" if d else "",
        rule_version=d.rule_version if d else "",
        evidence=d.evidence if d else "",
        observed_at=stamp(d.observed_at) if d else "",
        first_received_at=stamp(d.first_received_at) if d else "",
        recorded_at=stamp(d.recorded_at) if d else "",
    )


@dataclass(frozen=True, slots=True)
class Snapshot:
    manifest: dict[str, Any]
    stations: list[Station]
    rows: list[Row]

    @property
    def content_sha256(self) -> str:
        found: str = self.manifest["content_sha256"]
        return found


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def as_json(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode()


def as_csv(names: Sequence[str], rows: Iterable[Sequence[object]]) -> bytes:
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(names)
    writer.writerows(rows)
    return text.getvalue().encode()


def read_csv(data: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(data.decode(), newline="")))


ROW_NAMES = [f.name for f in fields(Row)]


def publish(target: Path, files: dict[str, bytes]) -> None:
    """All files or no directory. An existing one is never touched."""
    if target.exists():
        raise SnapshotError(f"{target} exists already and is never overwritten")
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_name(f".draft-{target.name}-{os.getpid()}")
    draft.mkdir()
    try:
        for name, data in files.items():
            with open(draft / name, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        for name, data in files.items():
            if sha256((draft / name).read_bytes()) != sha256(data):
                raise SnapshotError(f"{name} was not written correctly")
        draft.rename(target)
    except BaseException:
        shutil.rmtree(draft, ignore_errors=True)
        raise


def write(
    target: Path,
    *,
    origin: str,
    mode: str,
    knowledge: str,
    stations: Sequence[Station],
    rows: Sequence[Row],
    source_terms: str,
    extra: dict[str, Any] | None = None,
    cutoff: timedelta = CUTOFF,
) -> Snapshot:
    """``knowledge`` says up to when decisions were looked at."""
    if mode == AS_KNOWN and cutoff != CUTOFF:
        raise SnapshotError("another cut-off is only for looking back")
    if mode not in (AS_KNOWN, RETROSPECTIVE):
        raise SnapshotError(f"unknown mode {mode}")
    ordered = sorted(rows, key=lambda r: (r.t, r.provider, r.station))
    if len({(r.t, r.provider, r.station) for r in ordered}) != len(ordered):
        raise SnapshotError("a station twice at the same T")
    listed = sorted(stations, key=lambda s: (s.provider, s.station))
    files = {
        "rows.csv": as_csv(ROW_NAMES, ([getattr(r, n) for n in ROW_NAMES] for r in ordered)),
        "stations.json": as_json([asdict(s) for s in listed]),
    }
    meaning = {
        "origin": origin,
        "mode": mode,
        "knowledge": knowledge,
        "variable": "TEMP",
        "unit": "°C",
        "select_rule": SELECT_RULE,
        "step_minutes": STEP // timedelta(minutes=1),
        "window": "(T-10min, T]",
        "cutoff": f"T+{cutoff // timedelta(minutes=1)}min",
        "source_terms": source_terms,
        "files": {name: sha256(data) for name, data in sorted(files.items())},
    }
    manifest = {
        **meaning,
        "content_sha256": sha256(as_json(meaning)),
        "times": len({r.t for r in ordered}),
        "stations": len(listed),
        "usable_rows": sum(not r.excluded for r in ordered),
        "excluded_rows": dict(sorted(Counter(r.excluded for r in ordered if r.excluded).items())),
        # About this writing of it, not part of the content.
        "made": extra or {},
    }
    files["manifest.json"] = as_json(manifest)
    publish(target, files)
    return Snapshot(manifest, listed, ordered)


MEANING = (
    "origin",
    "mode",
    "knowledge",
    "variable",
    "unit",
    "select_rule",
    "step_minutes",
    "window",
    "cutoff",
    "source_terms",
    "files",
)


def read(source: Path) -> Snapshot:
    """Refuses a file that is not what the manifest says."""
    manifest = json.loads((source / "manifest.json").read_bytes())
    for name, expected in manifest["files"].items():
        if sha256((source / name).read_bytes()) != expected:
            raise SnapshotError(f"{name} is not the file of this snapshot")
    if sha256(as_json({name: manifest[name] for name in MEANING})) != manifest["content_sha256"]:
        raise SnapshotError("the manifest of the snapshot was changed")
    stations = [Station(**s) for s in json.loads((source / "stations.json").read_bytes())]
    rows = [Row(**r) for r in read_csv((source / "rows.csv").read_bytes())]
    return Snapshot(manifest, stations, rows)
