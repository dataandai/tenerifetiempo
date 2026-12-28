import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("h5py")

from spatial_ml.config import Config  # noqa: E402
from spatial_ml.models import Training, trend_idw  # noqa: E402
from spatial_ml.rasters import compare, fixture  # noqa: E402
from spatial_ml.rasters.__main__ import main  # noqa: E402
from spatial_ml.run import benchmark  # noqa: E402
from spatial_ml.snapshot import SnapshotError, as_json, read_csv, sha256  # noqa: E402

NAN = float("nan")


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("world") / "w"
    fixture.world(folder)
    benchmark(folder / "m6", folder / "runs", Config())
    compare.run(folder / "m6", folder / "features", m6_run(folder), folder / "run")
    return folder


def m6_run(folder: Path, name: str = "runs") -> Path:
    (found,) = [p for p in (folder / name).iterdir() if p.is_dir()]
    return found


def metrics(folder: Path) -> Any:
    return json.loads((folder / "run" / "metrics.json").read_bytes())


def test_an_effect_that_is_there_is_found_and_one_that_is_not_is_not(world: Path) -> None:
    found = metrics(world)["site_out"]
    against = found["error_of_A_minus_error_of"]
    assert against["B"]["verdict"] == against["D"]["verdict"] == "smaller_error"
    assert against["C"]["verdict"] != "smaller_error"
    assert found["common_points"]["B"]["mae"] < 0.6 * found["common_points"]["A"]["mae"]


def test_a_is_the_model_of_m6_and_all_have_the_same_sites(world: Path) -> None:
    recipe = json.loads((m6_run(world) / "config.json").read_bytes())
    # Otherwise this would not show which of the two was used.
    assert recipe["recipe"]["residual_power"] != recipe["given"]["residual_power"]
    lines = read_csv((m6_run(world) / "predictions.csv").read_bytes())
    m6 = {(r["t"], r["scheme"], r["site"]): r for r in lines if r["model"] == "trend_idw"}
    lines = read_csv((world / "run" / "predictions.csv").read_bytes())
    for line in lines:
        was = m6[line["t"], line["scheme"], line["site"]]
        assert line["training_sha"] == was["training_sha"]
        if line["model"] == "A":
            assert (line["estimate"], line["reason"]) == (was["estimate"], was["reason"])


def test_a_missing_file_gives_the_estimate_of_a_and_the_reason(world: Path) -> None:
    lines = read_csv((world / "run" / "predictions.csv").read_bytes())
    at = [r for r in lines if r["t"] == "2030-01-02T06:00:00Z" and r["scheme"] == "site_out"]
    plain = {r["site"]: r["estimate"] for r in at if r["model"] == "A"}
    for r in at:
        assert r["estimate"] == plain[r["site"]]
        if r["model"] != "A" and r["estimate"]:
            assert r["reason"].startswith("fallback: ") and "missing here" in r["reason"]


def sites(cloud: list[float], rain: list[float]) -> Training:
    random = np.random.default_rng(1)
    n = len(cloud)
    xyz = np.column_stack([random.uniform(0, 5e4, (n, 2)), random.uniform(0, 1500, n),
                           cloud, rain])  # fmt: skip
    return Training(tuple(map(str, range(n))), xyz, 20 - 0.006 * xyz[:, 2] - 2 * xyz[:, 3])


def test_dry_everywhere_keeps_the_cloud_and_an_unknown_site_drops_it() -> None:
    clouds = [0.0, 1.0] * 6
    middle = np.array([2.5e4, 2.5e4, 700.0, 1.0, 0.0])
    training = sites(clouds, [0.0] * 12)
    both = compare.MODELS["D"](training, middle, Config())
    assert both.reason == "fallback: rain the same at all training sites"
    assert both.value == compare.MODELS["B"](training, middle, Config()).value
    assert both.value == pytest.approx(20 - 0.006 * 700 - 2)
    gap = sites([NAN, *clouds[1:]], [0.0] * 12)
    gap.values[0] = 15.0
    plain = trend_idw(Training(gap.sites, gap.xyz[:, :3], gap.values), middle[:3], Config())
    dropped = compare.MODELS["B"](gap, middle, Config())
    assert (dropped.value, dropped.reason) == (
        plain.value, "fallback: cloud missing at a training site")  # fmt: skip


def test_the_run_comes_back_and_a_change_is_seen(world: Path, tmp_path: Path) -> None:
    assert compare.replay(world / "run", world / "m6", world / "features", m6_run(world)) == []
    fixture.world(tmp_path / "other", cooling=1.0, days=1)
    with pytest.raises(SnapshotError, match="another snapshot"):
        compare.compute(world / "m6", tmp_path / "other" / "features", m6_run(world))
    few = tmp_path / "few"
    other = tmp_path / "other"
    with pytest.raises(SnapshotError, match="made on another"):
        compare.compute(other / "m6", other / "features", m6_run(world))
    benchmark(other / "m6", other / "runs", Config())
    compare.run(other / "m6", other / "features", m6_run(other), few)
    verdicts = json.loads((few / "metrics.json").read_bytes())["site_out"]
    assert verdicts["error_of_A_minus_error_of"]["B"]["verdict"] == "insufficient_evidence"
    table = few / "predictions.csv"
    table.write_bytes(table.read_bytes() + b"\n")
    again = ["replay", "--run", str(few), "--snapshot", str(other / "m6")]
    again += ["--features", str(other / "features"), "--reference", str(m6_run(other))]
    assert main(again) == 1


def test_the_closed_period_stays_closed(world: Path, tmp_path: Path) -> None:
    config = Config(test_from="2030-01-03T00:00:00Z")
    benchmark(world / "m6", tmp_path / "runs", config, open_test=True)
    about, files = compare.compute(world / "m6", world / "features", m6_run(tmp_path))
    assert about["times"] == {"used": 8, "closed": 40}
    assert b"2030-01-03" not in files["predictions.csv"] + files["points.csv"]


def test_one_estimate_back_to_the_file(world: Path) -> None:
    found = compare.trace(world / "run", world / "features", "2030-01-01T06:00:00Z", "grid/0")
    assert found["files"]["mtg-clm"]["provider_id"] == "SYNTHETIC-mtg-clm-001"
    assert found["features"]["mtg-clm:cloud_fraction_3x3"]
    assert set(found["estimates"]["point"]) == {"A", "B", "C", "D"}


def test_the_height_of_the_sun() -> None:
    place = (-16.5, 28.3)
    noon = compare.sun_height(*place, datetime(2026, 12, 27, 13, 7, tzinfo=UTC))
    assert noon == pytest.approx(90 - 28.3 - 23.3, abs=0.5)
    assert compare.sun_height(*place, datetime(2026, 6, 21, 13, 8, tzinfo=UTC)) > 84
    assert compare.sun_height(*place, datetime(2026, 12, 27, 7, 30, tzinfo=UTC)) < 0
    assert compare.sun_height(*place, datetime(2026, 12, 27, 8, 30, tzinfo=UTC)) > 0


@pytest.mark.parametrize(
    ("file", "old", "new", "why"),
    [
        ("config.json", b'"residual_power": 3.0', b'"residual_power": 2.0', "changed after"),
        ("predictions.csv", b"trend_idw", b"trend_ide", "changed after"),
        ("manifest.json", b'"recipe_sha256": "', b'"recipe_sha256": "0', "not the one"),
    ],
)
def test_a_damaged_reference_is_refused(
    world: Path, tmp_path: Path, file: str, old: bytes, new: bytes, why: str
) -> None:
    copy = tmp_path / "m6run"
    shutil.copytree(m6_run(world), copy)
    whole = (copy / file).read_bytes()
    assert old in whole
    (copy / file).write_bytes(whole.replace(old, new))
    with pytest.raises(SnapshotError, match=why):
        compare.compute(world / "m6", world / "features", copy)


def test_the_starting_recipe_in_place_of_the_chosen_one_is_noticed(
    world: Path, tmp_path: Path
) -> None:
    """Every checksum fits, only the numbers of the run are of another recipe."""
    copy = tmp_path / "m6run"
    shutil.copytree(m6_run(world), copy)
    config = json.loads((copy / "config.json").read_bytes())
    config["recipe"] = config["given"]
    (copy / "config.json").write_bytes(as_json(config))
    manifest = json.loads((copy / "manifest.json").read_bytes())
    manifest["recipe_sha256"] = sha256(as_json(config["recipe"]))
    manifest["files"]["config.json"] = sha256((copy / "config.json").read_bytes())
    (copy / "manifest.json").write_bytes(as_json(manifest))
    with pytest.raises(SnapshotError, match="A differs from the reference"):
        compare.compute(world / "m6", world / "features", copy)


def test_why_a_column_was_missed_is_counted_by_cause(world: Path) -> None:
    found = metrics(world)["site_out"]["error_of_A_minus_error_of"]
    assert found["B"]["columns_missed"] == {"target_missing": 126}
    assert found["C"]["columns_missed"] == {"constant_field": 504, "target_missing": 126}
    assert found["B"]["used_share"] == pytest.approx(882 / 1008)
    assert compare.kind_of("cloud missing at a training site") == "training_site_missing"
