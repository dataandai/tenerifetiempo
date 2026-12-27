"""Features of places at T from the stored grids. The same code for every kind of place."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from ..snapshot import Snapshot, SnapshotError, as_csv, as_json, moment, publish, sha256, stamp
from .catalogue import Catalogue
from .choice import choose
from .grids import at_place, load

RECIPE = "extract-v1"
NAMES = {
    "mtg-clm": ("cloud_class", "cloud_fraction_3x3"),
    "hsaf-h40b": ("rain_rate_mm_h", "quality_percent"),
}
REGION = "tenerife"


@dataclass(frozen=True, slots=True)
class Point:
    name: str
    longitude: float
    latitude: float
    altitude: float | None = None  # only for places that are no station


def points_of(snapshot: Snapshot) -> list[Point]:
    return [
        Point(f"{s.provider}/{s.station}", float(s.longitude), float(s.latitude))
        for s in snapshot.stations
    ]


def header(products: Sequence[str]) -> list[str]:
    names = ["t", "place"]
    for p in products:
        names += [f"{p}:{n}" for n in (*NAMES[p], "valid_fraction", "age_seconds",
                                       "missing_reason")]  # fmt: skip
    return names


def lines(points: Sequence[Point], times: Sequence[str], products: Sequence[str],
          chosen: Mapping[str, Mapping[str, Any]], bodies: Mapping[str, bytes]
          ) -> bytes:  # fmt: skip
    """From the choice alone, so that a replay needs no catalogue."""
    grids = {digest: load(body) for digest, body in bodies.items()}
    rows = []
    for t in times:
        for point in points:
            row: list[object] = [t, point.name]
            for p in products:
                choice = chosen[t][p]
                if choice["sha256"] is None:
                    found: dict[str, Any] = {"missing_reason": choice["reason"]}
                else:
                    found = at_place(grids[choice["sha256"]], point.longitude, point.latitude)
                    found["age_seconds"] = choice["age_seconds"]
                names = (*NAMES[p], "valid_fraction", "age_seconds", "missing_reason")
                row += [found.get(n) for n in names]
            rows.append(row)
    return as_csv(header(products), rows)


def extract(
    catalogue: Catalogue,
    snapshot: Snapshot,
    max_age: Mapping[str, timedelta | None],
    target: Path,
    extra_points: Sequence[Point] = (),
) -> dict[str, Any]:
    """Beside the snapshot of M6, which stays as it is. ``max_age`` also names the products."""
    points = [*points_of(snapshot), *extra_points]
    if len({p.name for p in points}) != len(points):
        raise SnapshotError("a place twice")
    products = sorted(max_age)
    times = sorted({r.t for r in snapshot.rows})
    mode = snapshot.manifest["mode"]
    chosen: dict[str, dict[str, Any]] = {}
    bodies = {}
    for t in times:
        chosen[t] = {}
        for p in products:
            c = choose(catalogue.versions(p, REGION), moment(t), mode, max_age[p])
            v = c.version
            chosen[t][p] = {
                "sha256": v.sha256 if v else None,
                "provider_id": v.provider_id if v else None,
                "revision": v.revision if v else None,
                "scan_end": stamp(v.scan_end) if v else None,
                "local_ready_at": stamp(v.local_ready_at) if v else None,
                "age_seconds": c.age.total_seconds() if c.age is not None else None,
                "reason": c.reason,
                "passed_over": list(c.passed_over),
            }
            if v:
                bodies[v.sha256] = catalogue.read(v.sha256)
    table = lines(points, times, products, chosen, bodies)
    meaning = {
        "parent_snapshot": snapshot.content_sha256,
        "mode": mode,
        "recipe": RECIPE,
        "max_age_minutes": {
            p: None if a is None else a.total_seconds() / 60 for p, a in max_age.items()
        },
        "chosen": chosen,
        "points": [[p.name, p.longitude, p.latitude, p.altitude] for p in points],
        "features_sha256": sha256(table),
    }
    manifest = {**meaning, "feature_snapshot_hash": sha256(as_json(meaning))}
    # The small grids go along: the replay does not depend on what the catalogue still has.
    publish(
        target,
        {
            "features.csv": table,
            **{f"{digest}.npz": body for digest, body in sorted(bodies.items())},
            "manifest.json": as_json(manifest),
        },
    )
    return manifest


def replay(folder: Path) -> list[str]:
    manifest = json.loads((folder / "manifest.json").read_bytes())
    meaning = {k: v for k, v in manifest.items() if k != "feature_snapshot_hash"}
    if sha256(as_json(meaning)) != manifest["feature_snapshot_hash"]:
        return ["the manifest was changed"]
    wanted = {
        c["sha256"] for per_t in manifest["chosen"].values() for c in per_t.values() if c["sha256"]
    }
    bodies = {digest: (folder / f"{digest}.npz").read_bytes() for digest in sorted(wanted)}
    if any(sha256(body) != digest for digest, body in bodies.items()):
        return ["a grid was changed"]
    points = [Point(*p) for p in manifest["points"]]
    table = lines(points, sorted(manifest["chosen"]), sorted(manifest["max_age_minutes"]),
                  manifest["chosen"], bodies)  # fmt: skip
    if sha256((folder / "features.csv").read_bytes()) != manifest["features_sha256"]:
        return ["features.csv was changed"]
    return [] if sha256(table) == manifest["features_sha256"] else ["other features"]
