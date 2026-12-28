"""The trend of M6 with and without satellite features. The same sites, folds and errors.

A is the model of M6 as it is, with the recipe that a run of M6 on the same input has chosen:
A must give the numbers of that run again. B, C and D give its trend one or two more columns.
Where a column cannot be used the estimate goes on without it, and the line says why.
"""

import json
import math
import platform
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import astuple, dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from ..config import Config
from ..evaluate import (
    SCHEMES,
    SPLITS,
    Excluded,
    Moment,
    Prediction,
    by_model,
    common,
    difference,
    errors_of,
    moments,
    predict,
)
from ..models import Estimate, Training, trend_idw
from ..run import TOLERANCE, close, csv_of, git_state
from ..run import compare as lines_that_differ
from ..sites import project
from ..snapshot import SnapshotError, as_csv, as_json, moment, publish, read, read_csv, sha256
from . import extract

VARIANTS = {"A": (), "B": ("cloud",), "C": ("rain",), "D": ("cloud", "rain")}
COLUMNS = {"cloud": "mtg-clm:cloud_fraction_3x3", "rain": "hsaf-h40b:rain_rate_mm_h"}
FALLBACK = "fallback: "
type Table = Mapping[tuple[str, str], Mapping[str, str]]
type Model = Callable[[Training, NDArray[np.float64], Config], Estimate]


def model(names: Sequence[str]) -> Model:
    """``xyz`` has a column for each of COLUMNS after the altitude, NaN where unknown."""

    def estimate(training: Training, target: NDArray[np.float64], config: Config) -> Estimate:
        def with_columns(more: list[int]) -> Estimate:
            use = [0, 1, 2, *more]
            # In rows, as M6 has it: the sums then agree to the last bit.
            xyz = np.ascontiguousarray(training.xyz[:, use])
            return trend_idw(
                Training(training.sites, xyz, training.values),
                target[use],
                config,
            )

        plain = with_columns([])
        if plain.value is None:
            return plain
        columns, dropped = [], []
        for name in names:
            i = 3 + list(COLUMNS).index(name)
            known = training.xyz[:, i]
            if not math.isfinite(target[i]):
                dropped.append(f"{name} missing here")
            elif not np.isfinite(known).all():
                # The sites stay the same for every variant, so none is left out for this.
                dropped.append(f"{name} missing at a training site")
            elif np.ptp(known) < 1e-6:
                dropped.append(f"{name} the same at all training sites")
            else:
                columns.append(i)
        if columns and len(training.sites) < config.min_sites_trend + len(columns):
            columns, dropped = [], [*dropped, "too few sites for more columns"]
        found = with_columns(columns) if columns else plain
        if found.value is None:
            found, dropped = plain, [*dropped, found.reason]
        return Estimate(found.value, FALLBACK + ", ".join(dropped) if dropped else "")

    return estimate


MODELS: dict[str, Model] = {name: model(columns) for name, columns in VARIANTS.items()}


def features(folder: Path, parent: str) -> tuple[dict[str, Any], Table]:
    problems = extract.replay(folder)
    if problems:
        raise SnapshotError(f"features: {problems[0]}")
    manifest: dict[str, Any] = json.loads((folder / "manifest.json").read_bytes())
    if manifest["parent_snapshot"] != parent:
        raise SnapshotError("the features belong to another snapshot")
    rows = read_csv((folder / "features.csv").read_bytes())
    return manifest, {(r["t"], r["place"]): r for r in rows}


def numbers(line: Mapping[str, str]) -> list[float]:
    return [float(line[c]) if line.get(c) else math.nan for c in COLUMNS.values()]


def extended(at: Moment, table: Table) -> Moment:
    more = np.array([numbers(table[at.t, p.key]) for p in at.places], float)
    wide = np.hstack([at.training.xyz, more.reshape(-1, len(COLUMNS))])
    return replace(at, training=Training(at.training.sites, wide, at.training.values))


def sun_height(longitude: float, latitude: float, at: datetime) -> float:
    """Degrees above the horizon, good to about one degree. For day and night only."""
    day = at.timetuple().tm_yday + (at.hour + at.minute / 60) / 24
    turn = 2 * math.pi * (day - 1) / 365.25
    tilt = math.radians(
        0.3964 - 22.9133 * math.cos(turn) + 4.0254 * math.sin(turn)
        - 0.3872 * math.cos(2 * turn) + 0.0520 * math.sin(2 * turn)
    )  # fmt: skip
    ahead = 229.18 * (
        0.000075 + 0.001868 * math.cos(turn) - 0.032077 * math.sin(turn)
        - 0.014615 * math.cos(2 * turn) - 0.040849 * math.sin(2 * turn)
    )  # fmt: skip
    solar_hour = at.hour + at.minute / 60 + (ahead + 4 * longitude) / 60
    angle, north = math.radians(15 * (solar_hour - 12)), math.radians(latitude)
    return math.degrees(
        math.asin(
            math.sin(north) * math.sin(tilt) + math.cos(north) * math.cos(tilt) * math.cos(angle)
        )
    )


def verdict(change: Mapping[str, Any], used: int) -> str:
    if not used:
        return "never_used"
    if change["interval_95"] is None:
        return "insufficient_evidence"
    low, high = change["interval_95"]
    return "smaller_error" if low > 0 else "larger_error" if high < 0 else "no_proven_difference"


def summary(
    predictions: Sequence[Prediction], splits: Mapping[str, Callable[[Prediction], str]],
    config: Config,
) -> dict[str, Any]:  # fmt: skip
    result: dict[str, Any] = {}
    for scheme in SCHEMES:
        mine = [p for p in predictions if p.scheme == scheme]
        shared = common(mine)
        kinds = by_model(mine)
        against = {}
        for name in list(VARIANTS)[1:]:
            whole = [
                p for p in kinds.get(name, [])
                if p.error is not None and not p.reason.startswith(FALLBACK)
            ]  # fmt: skip
            change = difference(shared, "A", name, config)
            missed = Counter(
                kind
                for p in kinds.get(name, [])
                for part in p.reason.removeprefix(FALLBACK).split(", ")
                if p.reason.startswith(FALLBACK)
                for kind in (kind_of(part),)
            )
            against[name] = {
                **change,
                "used_share": _share(kinds, name),
                "columns_missed": dict(sorted(missed.items())),
                "with_all_columns": len(whole),
                "verdict": verdict(change, _changed(kinds, name)),
            }
        result[scheme] = {
            "full_operation": {m: errors_of(ps) for m, ps in kinds.items()},
            "common_points": {m: errors_of(ps) for m, ps in by_model(shared).items()},
            "error_of_A_minus_error_of": against,
            "fallback": {
                m: dict(sorted(Counter(
                    p.reason for p in ps if p.reason.startswith(FALLBACK)).items()))
                for m, ps in kinds.items()
            },
            "common_points_by": {
                name: {
                    label: {
                        m: errors_of(ps)
                        for m, ps in by_model(p for p in shared if of(p) == label).items()
                    }
                    for label in sorted({of(p) for p in shared})
                }
                for name, of in splits.items()
            },
        }  # fmt: skip
    return result


def kind_of(reason: str) -> str:
    """The three causes are counted apart: they need different answers."""
    for end, kind in (
        ("missing here", "target_missing"),
        ("missing at a training site", "training_site_missing"),
        ("the same at all training sites", "constant_field"),
    ):
        if reason.endswith(end):
            return kind
    return "other"


def _share(kinds: Mapping[str, list[Prediction]], name: str) -> float | None:
    """Of the targets with an estimate: in how many at least one more column took part."""
    plain = {(p.t, p.site): p.estimate for p in kinds.get("A", [])}
    mine = [p for p in kinds.get(name, []) if p.estimate is not None]
    return sum(p.estimate != plain[p.t, p.site] for p in mine) / len(mine) if mine else None


def _changed(kinds: Mapping[str, list[Prediction]], name: str) -> int:
    plain = {(p.t, p.site): p.estimate for p in kinds.get("A", [])}
    return sum(p.estimate != plain[p.t, p.site] for p in kinds.get(name, []))


@dataclass(frozen=True, slots=True)
class Reference:
    """A run of M6: its chosen recipe, and what it said."""

    recipe: Config
    about: dict[str, Any]
    lines: list[dict[str, str]]
    exclusions: bytes


def reference(folder: Path, parent: str) -> Reference:
    """Refuses a run that is damaged or belongs to another input."""
    whole = (folder / "manifest.json").read_bytes()
    manifest = json.loads(whole)
    files = {}
    for name in ("config.json", "predictions.csv", "exclusions.csv"):
        files[name] = (folder / name).read_bytes()
        if sha256(files[name]) != manifest["files"][name]:
            raise SnapshotError(f"reference: {name} was changed after the run")
    recipe = json.loads(files["config.json"])["recipe"]
    if sha256(as_json(recipe)) != manifest["recipe_sha256"]:
        raise SnapshotError("reference: the recipe is not the one of its manifest")
    if manifest["input"]["content_sha256"] != parent:
        raise SnapshotError("reference: run M6 on this snapshot first, it was made on another")
    return Reference(
        Config(**recipe),
        {
            "run_id": manifest["run_id"],
            "manifest_sha256": sha256(whole),
            "recipe_sha256": manifest["recipe_sha256"],
            "predictions_sha256": manifest["files"]["predictions.csv"],
        },
        [r for r in read_csv(files["predictions.csv"]) if r["model"] == "trend_idw"],
        files["exclusions.csv"],
    )


def same_as(of: Reference, predictions: Sequence[Prediction], times: set[str]) -> None:
    """A gives again what M6 gave: the same targets, folds, numbers and gaps."""
    m6 = {(r["t"], r["scheme"], r["site"]): r for r in of.lines if r["t"] in times}
    mine = {(p.t, p.scheme, p.site): p for p in predictions if p.model == "A"}
    if m6.keys() != mine.keys():
        raise SnapshotError("A has other targets than the reference")
    for key, p in mine.items():
        was = m6[key]
        same = (was["training_sha"], was["measured_text"], was["reason"]) == (
            p.training_sha, p.measured_text, p.reason)  # fmt: skip
        if same and p.estimate is not None and was["estimate"]:
            same = abs(float(was["estimate"]) - p.estimate) <= TOLERANCE
        elif same:
            same = p.estimate is None and not was["estimate"]
        if not same:
            raise SnapshotError(f"A differs from the reference at {', '.join(key)}")


def compute(source: Path, folder: Path, m6: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    snapshot = read(source)
    made_of, table = features(folder, snapshot.content_sha256)
    of = reference(m6, snapshot.content_sha256)
    config = of.recipe
    found, excluded = moments(snapshot, config)
    if csv_of(Excluded, excluded) != of.exclusions:
        raise SnapshotError("other rows are excluded than in the reference")
    # The closed period of M6 stays closed: this comparison never opens it.
    border = moment(config.test_from) if config.test_from else None
    open_times = [at for at in found if border is None or moment(at.t) < border]
    wide = [extended(at, table) for at in open_times]
    predictions = predict(wide, config, tuple(MODELS), MODELS)
    same_as(of, predictions, {at.t for at in open_times})
    where = {f"{s.provider}/{s.station}": (float(s.longitude), float(s.latitude))
             for s in snapshot.stations}  # fmt: skip

    def of_feature(column: str, low: str, high: str) -> Callable[[Prediction], str]:
        def label(p: Prediction) -> str:
            text = table[p.t, p.station].get(COLUMNS[column])
            return "unknown" if not text else high if float(text) > 0 else low

        return label

    splits: dict[str, Callable[[Prediction], str]] = {
        "side": SPLITS["side"],
        "altitude": SPLITS["altitude"],
        "sun": lambda p: "day" if sun_height(*where[p.station], moment(p.t)) > 0 else "night",
        "rain": of_feature("rain", "dry", "wet"),
        "cloud": of_feature("cloud", "clear", "some or full cloud"),
    }
    points = []
    for name, longitude, latitude, altitude in made_of["points"]:
        if name in where:
            continue
        east, north = project(longitude, latitude, config.crs)
        for at in wide:
            target = np.array([east, north, altitude, *numbers(table[at.t, name])], float)
            for variant, estimator in MODELS.items():
                estimate = estimator(at.training, target, config)
                points.append([at.t, "point", name, variant, estimate.value, estimate.reason,
                               len(at.training.sites)])  # fmt: skip
    metrics = summary(predictions, splits, config)
    files = {
        "predictions.csv": as_csv([f.name for f in fields(Prediction)], map(astuple, predictions)),
        "points.csv": as_csv(
            ["t", "scheme", "site", "model", "estimate", "reason", "training_sites"], points
        ),
        "metrics.json": as_json(metrics),
        "config.json": as_json(config.as_dict()),
    }
    about = {
        "product": "estimate, not a measurement",
        "origin": snapshot.manifest["origin"],
        "mode": snapshot.manifest["mode"],
        "parent_snapshot": snapshot.content_sha256,
        "reference": of.about,
        "feature_snapshot_hash": made_of["feature_snapshot_hash"],
        "extract_recipe": made_of["recipe"],
        "times": {"used": len(wide), "closed": len(found) - len(wide)},
        "variants": {name: list(columns) for name, columns in VARIANTS.items()},
        "promotion": "none, a person decides",
        "tolerance": TOLERANCE,
    }
    return about, files


def run(source: Path, folder: Path, m6: Path, target: Path) -> dict[str, Any]:
    about, files = compute(source, folder, m6)
    manifest = {
        **about,
        "made_at": datetime.now(UTC).isoformat(),
        "git": git_state(),
        "python": platform.python_version(),
        "files": {name: sha256(data) for name, data in sorted(files.items())},
    }
    publish(target, {**files, "manifest.json": as_json(manifest)})
    return manifest


def replay(target: Path, source: Path, folder: Path, m6: Path) -> list[str]:
    manifest = json.loads((target / "manifest.json").read_bytes())
    stored = {name: (target / name).read_bytes() for name in manifest["files"]}
    if any(sha256(stored[name]) != digest for name, digest in manifest["files"].items()):
        return ["a file was changed after the run"]
    about, files = compute(source, folder, m6)
    found = [f"{k} differs" for k, v in about.items() if manifest[k] != v]
    for name in ("predictions.csv", "points.csv"):
        found += lines_that_differ(stored[name], files[name], TOLERANCE)
    if not close(json.loads(stored["metrics.json"]), json.loads(files["metrics.json"]), 1e-6):
        found.append("metrics.json differs")
    return found


def trace(target: Path, folder: Path, t: str, place: str) -> dict[str, Any]:
    """One estimate back to the provider's file."""
    chosen = json.loads((folder / "manifest.json").read_bytes())
    run_of = json.loads((target / "manifest.json").read_bytes())
    if run_of["feature_snapshot_hash"] != chosen["feature_snapshot_hash"]:
        raise SnapshotError("the run used other features")
    lines = read_csv((folder / "features.csv").read_bytes())
    line = [r for r in lines if (r["t"], r["place"]) == (t, place)]
    if not line:
        raise SnapshotError("no such place at that time")
    estimates: defaultdict[str, dict[str, Any]] = defaultdict(dict)
    for r in read_csv((target / "predictions.csv").read_bytes()):
        if (r["t"], r["station"]) == (t, place):
            estimates[r["scheme"]][r["model"]] = {
                k: r[k] for k in ("measured_text", "estimate", "reason")
            }
    for r in read_csv((target / "points.csv").read_bytes()):
        if (r["t"], r["site"]) == (t, place):
            estimates["point"][r["model"]] = {k: r[k] for k in ("estimate", "reason")}
    return {
        "files": chosen["chosen"][t],
        "feature_snapshot_hash": chosen["feature_snapshot_hash"],
        "features": line[0],
        "estimates": estimates,
    }
