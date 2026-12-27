"""One benchmark run: its own directory, complete or absent, and repeatable."""

import json
import os
import platform
import subprocess
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import astuple, fields
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

import psutil

from . import report
from .config import Config
from .evaluate import Excluded, Moment, Prediction, fits, metrics, moments, predict, tune
from .snapshot import (
    Snapshot,
    SnapshotError,
    as_csv,
    as_json,
    moment,
    publish,
    read,
    read_csv,
    sha256,
    stamp,
)

TOLERANCE = 1e-9
PACKAGES = ("numpy", "scipy", "pyproj", "psutil")
KEYS = ("t", "scheme", "site", "model")
NUMBERS = ("estimate", "error")
OPENED = "opened-tests.jsonl"


def git_state() -> dict[str, Any]:
    here = Path(__file__).parent

    def git(*words: str) -> str | None:
        try:
            done = subprocess.run(["git", *words], cwd=here, capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            return None
        return done.stdout.decode().strip()

    changed = git("status", "--porcelain", "--", ".")
    code = b"".join(p.read_bytes().replace(b"\r\n", b"\n") for p in sorted(here.rglob("*.py")))
    return {
        "sha": git("rev-parse", "HEAD"),
        "uncommitted_changes": None if changed is None else changed.splitlines(),
        "code_sha256": sha256(code),
    }


def peak_memory_mb() -> float:
    info = psutil.Process().memory_info()
    if hasattr(info, "peak_wset"):
        return float(info.peak_wset) / 2**20
    import resource  # not on Windows

    return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 2**10  # type: ignore[attr-defined,unused-ignore]


def csv_of(kind: type[Prediction] | type[Excluded], rows: Sequence[Any]) -> bytes:
    return as_csv([f.name for f in fields(kind)], (astuple(row) for row in rows))


def compute(
    snapshot: Snapshot, config: Config, open_test: bool
) -> tuple[Config, dict[str, bytes], dict[str, Any]]:
    """Everything that a replay must find again, from the input and the first config."""
    found, excluded = moments(snapshot, config)
    border = moment(config.test_from) if config.test_from else None
    if open_test and border is None:
        raise SnapshotError("--open-test needs test_from in the config")

    def closed(at: Moment) -> bool:
        return border is not None and moment(at.t) >= border

    def reasons(times: list[Moment]) -> dict[str, int]:
        inside = {at.t for at in times}
        return dict(sorted(Counter(e.reason for e in excluded if e.t in inside).items()))

    development = [at for at in found if not closed(at)]
    test = [at for at in found if closed(at)]
    periods = {"development": development, "test": test}
    recipe, tuning = tune(development, config)
    predictions = predict(development, recipe)
    summary: dict[str, Any] = {
        "development": metrics(predictions, recipe),
        "tuning": tuning,
        "test": None,
        "excluded": {name: reasons(times) for name, times in periods.items()},
        "rows": {
            name: sum(len(at.places) for at in times) + sum(reasons(times).values())
            for name, times in periods.items()
        },
        "times": {"development": len(development), "test": len(test)},
        "days": {
            "development": len({at.t[:10] for at in development}),
            "test": len({at.t[:10] for at in test}),
        },
    }
    used = development
    if open_test:
        tested = predict(test, recipe)
        summary["test"] = metrics(tested, recipe)
        predictions += tested
        used = development + test
    files = {
        "predictions.csv": csv_of(Prediction, predictions),
        "exclusions.csv": csv_of(Excluded, excluded),
        "fits.json": as_json(fits(used, recipe)),
        "metrics.json": as_json(summary),
        "config.json": as_json({"given": config.as_dict(), "recipe": recipe.as_dict()}),
    }
    return recipe, files, summary


def benchmark(source: Path, out: Path, config: Config, open_test: bool = False) -> Path:
    began, started = time.monotonic(), datetime.now(UTC)
    snapshot = read(source)
    recipe, files, summary = compute(snapshot, config, open_test)
    recipe_sha = sha256(as_json(recipe.as_dict()))
    run_id = f"{started:%Y%m%dT%H%M%S%fZ}-{snapshot.content_sha256[:8]}-{recipe_sha[:8]}"
    target = out / run_id
    opened = _open(out, run_id, snapshot, config) if open_test else None
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "product": "estimate, not a measurement",
        "started_at": stamp(started),
        "input": {
            # Relative, so the name of the computer's user is not written down.
            "path": _relative(source, target),
            "content_sha256": snapshot.content_sha256,
            **{k: snapshot.manifest[k] for k in ("origin", "mode", "knowledge", "source_terms")},
        },
        "recipe_sha256": recipe_sha,
        "folds": "training_sha in predictions.csv names the training sites of every line",
        "test_opened": open_test,
        "test_opened_before": opened,
        "git": git_state(),
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "packages": {name: version(name) for name in PACKAGES},
        "threads": os.environ.get("OPENBLAS_NUM_THREADS"),
        "seed": config.seed,
        "tolerance": TOLERANCE,
    }
    files["report.md"] = report.write(manifest, recipe, summary).encode()
    manifest["files"] = {name: sha256(data) for name, data in sorted(files.items())}
    manifest["seconds"] = round(time.monotonic() - began, 3)
    manifest["peak_memory_mb"] = round(peak_memory_mb(), 1)
    files["manifest.json"] = as_json(manifest)
    publish(target, files)
    return target


def _relative(source: Path, target: Path) -> str:
    try:
        return Path(os.path.relpath(source.resolve(), target.resolve())).as_posix()
    except ValueError:  # another drive
        return source.name


def _open(out: Path, run_id: str, snapshot: Snapshot, config: Config) -> int:
    """Write down that the closed period is looked at. Returns how often it was before."""
    log = out / OPENED
    before = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    out.mkdir(parents=True, exist_ok=True)
    line = {
        "run_id": run_id,
        "test_from": config.test_from,
        "input": snapshot.content_sha256,
        "origin": snapshot.manifest["origin"],
    }
    with open(log, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(line) + "\n")
    return sum(b["test_from"] == config.test_from and b["origin"] == line["origin"] for b in before)


def replay(manifest_path: Path, source: Path | None = None) -> list[str]:
    """What differs when the run is computed again. Empty: nothing does."""
    folder = manifest_path.parent
    manifest = json.loads(manifest_path.read_bytes())
    stored = {}
    for name, expected in manifest["files"].items():
        stored[name] = (folder / name).read_bytes()
        if sha256(stored[name]) != expected:
            return [f"{name} was changed after the run"]
    snapshot = read(source or folder / manifest["input"]["path"])
    if snapshot.content_sha256 != manifest["input"]["content_sha256"]:
        return ["this is not the input of the run"]
    config = Config(**json.loads(stored["config.json"])["given"])
    recipe, files, _ = compute(snapshot, config, manifest["test_opened"])
    if sha256(as_json(recipe.as_dict())) != manifest["recipe_sha256"]:
        return ["another recipe was chosen"]
    found = compare(stored["predictions.csv"], files["predictions.csv"], manifest["tolerance"])
    if stored["exclusions.csv"] != files["exclusions.csv"]:
        found.append("the exclusions differ")
    for name in ("metrics.json", "fits.json"):
        if not close(json.loads(stored[name]), json.loads(files[name]), 1e-6):
            found.append(f"{name} differs")
    return found


def compare(before: bytes, after: bytes, tolerance: float) -> list[str]:
    old, new = ({tuple(r[k] for k in KEYS): r for r in read_csv(d)} for d in (before, after))
    if old.keys() != new.keys():
        return [
            f"other lines: {len(old.keys() - new.keys())} gone, {len(new.keys() - old.keys())} new"
        ]
    result = []
    for key, was in old.items():
        now = new[key]
        for name in was:
            same = was[name] == now[name]
            if not same and name in NUMBERS and was[name] and now[name]:
                same = abs(float(was[name]) - float(now[name])) <= tolerance
            if not same:
                result.append(f"{key} {name}: {was[name]!r} is now {now[name]!r}")
    return result


def close(a: Any, b: Any, tolerance: float) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k], tolerance) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y, tolerance) for x, y in zip(a, b, strict=True))
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= tolerance * max(1.0, abs(a))
    return bool(a == b)
