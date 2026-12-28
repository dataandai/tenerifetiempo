"""What would waiting longer than T + 5 minutes bring? Only a comparison, always looking back.

Every cut-off gets the same targets: each measurement of the export that knows everything.
A target is estimated from the other sites, from what was recorded by the cut-off. Nothing
measured after T is used, whatever the cut-off.
"""

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config
from .evaluate import moments
from .models import trend_idw
from .snapshot import RETROSPECTIVE, Snapshot, SnapshotError, as_csv, as_json, moment, publish, read

GROUPS: dict[str, Callable[["Target"], bool]] = {
    "all": lambda p: True,
    "below_500_m": lambda p: p.altitude < 500,
    "500_to_1500_m": lambda p: 500 <= p.altitude < 1500,
    "from_1500_m": lambda p: p.altitude >= 1500,
    "aguamansa_87": lambda p: p.station == "cabildo/87",
}


@dataclass(frozen=True, slots=True)
class Target:
    t: str
    station: str
    altitude: float
    measured: float
    estimates: tuple[float | None, ...]  # one per cut-off
    reasons: tuple[str, ...]


def targets(truth: Snapshot, cuts: Sequence[Snapshot], config: Config) -> list[Target]:
    names = [cut.manifest["cutoff"] for cut in cuts]
    if len(set(names)) != len(names):
        raise SnapshotError("the same cut-off twice")
    if truth.manifest["knowledge"] == "cutoff":
        raise SnapshotError("the truth must know everything, also what came late")
    for cut in cuts:
        if cut.manifest["knowledge"] != "cutoff" or cut.manifest["mode"] != RETROSPECTIVE:
            raise SnapshotError("a cut is an export with --known cutoff")
        if cut.stations != truth.stations or {r.t for r in cut.rows} != {r.t for r in truth.rows}:
            raise SnapshotError("other stations or other times than the truth")
        limit = timedelta(minutes=int(cut.manifest["cutoff"][2:-3]))
        for r in cut.rows:
            if r.observed_at and moment(r.observed_at) > moment(r.t):
                raise SnapshotError("a measurement from after T")
            if r.recorded_at and moment(r.recorded_at) > moment(r.t) + limit:
                raise SnapshotError("something recorded after the cut-off")
    known = [{m.t: m for m in moments(cut, config)[0]} for cut in cuts]
    result = []
    for at in moments(truth, config)[0]:
        for i, place in enumerate(at.places):
            found = []
            for cut_at in known:
                training = cut_at[at.t].training
                hidden = np.array([site == place.site for site in training.sites], bool)
                found.append(trend_idw(training.without(hidden), at.training.xyz[i], config))
            result.append(
                Target(
                    at.t,
                    place.key,
                    float(at.training.xyz[i][2]),
                    float(at.training.values[i]),
                    tuple(e.value for e in found),
                    tuple(e.reason for e in found),
                )
            )
    return result


def _errors(pairs: Iterable[tuple[float | None, float]]) -> dict[str, Any]:
    errors = np.array([e - m for e, m in pairs if e is not None], float)
    if not len(errors):
        return {"estimates": 0, "mae": None, "bias": None, "p95_abs": None}
    return {
        "estimates": len(errors),
        "mae": round(float(np.abs(errors).mean()), 3),
        "bias": round(float(errors.mean()), 3),
        "p95_abs": round(float(np.quantile(np.abs(errors), 0.95)), 3),
    }


def summary(truth: Snapshot, cuts: Sequence[Snapshot], found: Sequence[Target]) -> dict[str, Any]:
    times = sorted({r.t for r in truth.rows})
    result: dict[str, Any] = {
        "kind": RETROSPECTIVE,
        "note": "a record's time does not prove that it could be read then",
        "times": len(times),
        "first_t": times[0],
        "last_t": times[-1],
        "inputs": {"truth": truth.content_sha256},
        "cutoffs": {},
    }
    for n, cut in enumerate(cuts):
        name = cut.manifest["cutoff"]
        result["inputs"][name] = cut.content_sha256
        usable = Counter(r.t for r in cut.rows if not r.excluded)
        stations = [usable[t] for t in times]
        with_any = Counter(p.t for p in found if p.estimates[n] is not None)
        result["cutoffs"][name] = {
            "stations_known": {
                "median": float(np.median(stations)),
                "least": min(stations),
                "most": max(stations),
            },
            "places_estimated_at_a_time": {
                "median": float(np.median([with_any[t] for t in times])),
                "times_without_any": sum(with_any[t] == 0 for t in times),
            },
            "why_not": dict(sorted(Counter(p.reasons[n] for p in found if p.reasons[n]).items())),
            "groups": {
                group: {"targets": sum(map(belongs, found))}
                | _errors((p.estimates[n], p.measured) for p in found if belongs(p))
                for group, belongs in GROUPS.items()
            },
        }
    both = [p for p in found if None not in p.estimates]
    result["on_common_targets"] = {
        cut.manifest["cutoff"]: _errors((p.estimates[n], p.measured) for p in both)
        for n, cut in enumerate(cuts)
    }
    return result


def write(truth: Path, cuts: Sequence[Path], out: Path) -> str:
    # Values of the first days are not validated yet, as in the run on real data of M6.
    config = Config().with_changes(accepted_states=["raw", "validated"])
    whole, parts = read(truth), [read(cut) for cut in cuts]
    found = targets(whole, parts, config)
    text = as_json(summary(whole, parts, found) | {"config": config.as_dict()})
    names = [part.manifest["cutoff"] for part in parts]
    head = ["t", "station", "altitude_m", "measured"]
    rows = ([p.t, p.station, p.altitude, p.measured, *p.estimates, *p.reasons] for p in found)
    columns = [f"estimate {n}" for n in names] + [f"reason {n}" for n in names]
    publish(out, {"summary.json": text, "targets.csv": as_csv(head + columns, rows)})
    return text.decode()
