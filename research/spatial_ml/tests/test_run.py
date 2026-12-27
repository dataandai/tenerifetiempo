import json
from dataclasses import replace
from pathlib import Path

import pytest

from spatial_ml.__main__ import main
from spatial_ml.config import Config, load
from spatial_ml.fixture import TEST_FROM, write_fixture
from spatial_ml.run import OPENED, benchmark, compute, replay
from spatial_ml.snapshot import Snapshot, SnapshotError, moment, read, stamp

SPLIT = Config(test_from=stamp(TEST_FROM), bootstrap_samples=200)


@pytest.fixture(scope="module")
def work(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("work")
    write_fixture(folder / "fixture")
    return folder


@pytest.fixture(scope="module")
def done(work: Path) -> Path:
    return benchmark(work / "fixture", work / "runs", SPLIT, open_test=True)


def test_the_fixture_is_the_same_every_time(work: Path, tmp_path: Path) -> None:
    again = write_fixture(tmp_path / "again")
    assert again.content_sha256 == read(work / "fixture").content_sha256


def test_the_run_is_complete_and_says_what_it_is(done: Path) -> None:
    assert {p.name for p in done.iterdir()} == {
        "manifest.json", "config.json", "metrics.json", "predictions.csv", "exclusions.csv",
        "fits.json", "report.md"}  # fmt: skip
    manifest = json.loads((done / "manifest.json").read_text("utf-8"))
    assert manifest["product"] == "estimate, not a measurement"
    assert manifest["input"]["source_terms"] and manifest["peak_memory_mb"] > 0
    assert not Path(manifest["input"]["path"]).is_absolute()
    report = (done / "report.md").read_text("utf-8")
    assert "SZINTETIKUS TESZTADAT" in report and "Retrospektív" in report
    # The invented field is mostly linear, so a correct program finds this order.
    test = json.loads((done / "metrics.json").read_text("utf-8"))["test"]["site_out"]
    mae = {m: v["mae"] for m, v in test["common_points"].items()}
    assert mae["trend_idw"] < mae["idw"] and mae["trend_idw"] < mae["nearest"]
    assert test["paired"]["idw minus trend_idw"]["interval_95"][0] > 0


def test_replay_finds_the_same_and_notices_changes(done: Path, tmp_path: Path) -> None:
    assert replay(done / "manifest.json") == []
    assert main(["replay", "--manifest", str(done / "manifest.json")]) == 0
    write_fixture(tmp_path / "other", seed=8)
    assert replay(done / "manifest.json", tmp_path / "other") == [
        "this is not the input of the run"
    ]
    copy = tmp_path / "copy"
    copy.mkdir()
    for file in done.iterdir():
        (copy / file.name).write_bytes(file.read_bytes())
    (copy / "predictions.csv").write_bytes((copy / "predictions.csv").read_bytes() + b"\n")
    assert replay(copy / "manifest.json", done.parents[1] / "fixture") == [
        "predictions.csv was changed after the run"
    ]


def test_replay_sees_another_calculation(done: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from spatial_ml import models

    real = models.weighted

    def shifted(*given: object) -> models.Estimate:
        found = real(*given)  # type: ignore[arg-type]
        return models.Estimate(None if found.value is None else found.value + 1e-6, found.reason)

    monkeypatch.setattr(models, "weighted", shifted)
    assert len(replay(done / "manifest.json")) > 100


def test_the_closed_period_stays_closed(work: Path) -> None:
    snapshot = read(work / "fixture")
    border = moment(SPLIT.test_from or "")
    _, files, summary = compute(snapshot, SPLIT, open_test=False)
    assert summary["test"] is None and summary["times"]["test"] > 0
    assert stamp(border)[:10] not in files["predictions.csv"].decode()
    assert stamp(border)[:10] not in files["fits.json"].decode()


def test_the_test_period_has_no_say_in_the_recipe(work: Path) -> None:
    snapshot = read(work / "fixture")
    border = moment(SPLIT.test_from or "")
    rows = [
        replace(r, value_text="99.9") if not r.excluded and moment(r.t) >= border else r
        for r in snapshot.rows
    ]
    before = compute(snapshot, SPLIT, open_test=False)
    after = compute(Snapshot(snapshot.manifest, snapshot.stations, rows), SPLIT, open_test=False)
    assert before[0] == after[0]
    for part in ("development", "tuning"):
        assert before[2][part] == after[2][part]


def test_every_opening_of_the_test_is_written_down(work: Path, done: Path) -> None:
    lines = (work / "runs" / OPENED).read_text().splitlines()
    again = benchmark(work / "fixture", work / "runs", SPLIT, open_test=True)
    assert len((work / "runs" / OPENED).read_text().splitlines()) == len(lines) + 1
    manifest = json.loads((again / "manifest.json").read_text("utf-8"))
    assert manifest["test_opened_before"] == len(lines)


def test_refusals(work: Path, tmp_path: Path) -> None:
    with pytest.raises(SnapshotError, match="test_from"):
        benchmark(work / "fixture", tmp_path, Config(), open_test=True)
    assert main(["fixture", "--out", str(work / "fixture")]) == 2
    bad = tmp_path / "config.json"
    bad.write_text('{"idw_pwoer": 3}')
    with pytest.raises(TypeError):
        load(bad)
