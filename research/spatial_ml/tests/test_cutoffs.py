from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spatial_ml import cutoffs
from spatial_ml.config import Config
from spatial_ml.snapshot import (
    AS_KNOWN,
    CUTOFF,
    RETROSPECTIVE,
    DecisionRow,
    Snapshot,
    SnapshotError,
    Station,
    select,
    write,
)

T = datetime(2026, 12, 26, 12, tzinfo=UTC)
TIMES = [T, T + timedelta(minutes=10)]
# A grid of sites. The heights are mixed: on an even slope height and place are one thing.
PLACES = [
    (-16.60 + 0.04 * (n % 4), 28.20 + 0.04 * (n // 4), 100.0 + 170 * (5 * n % 12))
    for n in range(12)
]
STATIONS = [
    Station("cabildo", str(n), str(n), "Adeje", str(x), str(y), str(z), True, True)
    for n, (x, y, z) in enumerate(PLACES)
]


def decisions(late: dict[int, float]) -> list[DecisionRow]:
    """Exactly 6.5 °C colder for each kilometre, recorded ``late`` minutes after T."""
    return [
        DecisionRow(
            "cabildo",
            str(n),
            "x",
            n,
            k,
            t,
            t + timedelta(minutes=late.get(n, 2)),
            "raw",
            f"{20 - 0.0065 * z:.3f}",
            "ºC",
            "r",
        )  # fmt: skip
        for k, t in enumerate(TIMES)
        for n, (_, _, z) in enumerate(PLACES)
    ]


def export(folder: Path, known: str, minutes: int, late: dict[int, float]) -> Snapshot:
    cut = timedelta(minutes=minutes)
    limit = {"cutoff": cut}.get(known, timedelta(days=1))
    rows = [r for t in TIMES for r in select(t, t + limit, STATIONS, decisions(late), cut)]
    return write(
        folder / f"{known}-{minutes}",
        origin="ledger",
        mode=RETROSPECTIVE,
        knowledge=known,
        stations=STATIONS,
        rows=rows,
        source_terms="",
        cutoff=cut,
    )


LATE = {n: 20.0 for n in range(1, 12)}  # only one site is there by T + 5
RAW = Config().with_changes(accepted_states=["raw", "validated"])


def test_the_same_targets_and_only_what_was_known(tmp_path: Path) -> None:
    truth = export(tmp_path, "all", 5, LATE)
    cuts = [export(tmp_path, "cutoff", minutes, LATE) for minutes in (5, 30)]
    found = cutoffs.targets(truth, cuts, RAW)
    assert len(found) == 24
    assert all(p.estimates[0] is None and p.reasons[0] == "too_few_sites" for p in found)
    inside = [p for p in found if p.estimates[1] is not None]
    assert inside
    assert all(abs(p.estimates[1] - p.measured) < 0.01 for p in inside)  # type: ignore[operator]
    told = cutoffs.summary(truth, cuts, found)
    assert told["cutoffs"]["T+5min"]["stations_known"]["median"] == 1
    assert told["cutoffs"]["T+30min"]["stations_known"]["median"] == 12
    assert told["cutoffs"]["T+5min"]["groups"]["all"]["estimates"] == 0
    assert told["cutoffs"]["T+5min"]["places_estimated_at_a_time"]["times_without_any"] == 2
    assert {g["targets"] for g in (c["groups"]["all"] for c in told["cutoffs"].values())} == {24}


def test_the_target_never_helps_its_own_estimate(tmp_path: Path) -> None:
    truth = export(tmp_path, "all", 5, {})
    cut = export(tmp_path, "cutoff", 5, {})
    before = {(p.t, p.station): p.estimates for p in cutoffs.targets(truth, [cut], RAW)}
    for row in cut.rows:
        if row.station == "5":
            object.__setattr__(row, "value_text", "99")
    after = {(p.t, p.station): p.estimates for p in cutoffs.targets(truth, [cut], RAW)}
    mine = [key for key in before if key[1] == "cabildo/5"]
    assert all(before[key] == after[key] for key in mine)
    assert before != after


def test_what_does_not_fit_together_is_refused(tmp_path: Path) -> None:
    truth, cut = export(tmp_path, "all", 5, {}), export(tmp_path, "cutoff", 5, {})
    for one, others in ((truth, [cut, cut]), (cut, [cut]), (truth, [truth])):
        with pytest.raises(SnapshotError):
            cutoffs.targets(one, others, RAW)
    object.__setattr__(cut.rows[0], "recorded_at", "2026-12-26T12:06:00Z")
    with pytest.raises(SnapshotError, match="after the cut-off"):
        cutoffs.targets(truth, [cut], RAW)


def test_five_minutes_stay_the_rule_and_the_default(tmp_path: Path) -> None:
    assert timedelta(minutes=5) == CUTOFF
    (row,) = select(T, T + CUTOFF, STATIONS[:1], decisions({}))
    assert row.cutoff == "2026-12-26T12:05:00Z"
    with pytest.raises(SnapshotError, match="looking back"):
        write(tmp_path / "x", origin="ledger", mode=AS_KNOWN, knowledge="", stations=STATIONS,
              rows=[], source_terms="", cutoff=timedelta(minutes=30))  # fmt: skip
