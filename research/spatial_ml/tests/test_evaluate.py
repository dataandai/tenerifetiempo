"""Leaks first: the hidden value must have no way into its own estimate."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from spatial_ml.config import Config
from spatial_ml.evaluate import Prediction, difference, errors_of, moments, number, predict, tune
from spatial_ml.fixture import make
from spatial_ml.models import MODELS, Estimate, Training
from spatial_ml.sites import places
from spatial_ml.snapshot import Row, Snapshot, Station, select, stamp

CONFIG = Config()
LATER = datetime(2031, 1, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def snapshot() -> Snapshot:
    stations, decisions, times = make()
    rows: list[Row] = []
    for t in times[:10]:
        rows += select(t, LATER, stations, decisions)
    return Snapshot({}, stations, rows)


def changed(snapshot: Snapshot, t: str, stations: set[str], text: str) -> Snapshot:
    rows = [
        replace(r, value_text=text) if r.t == t and r.station in stations and not r.excluded else r
        for r in snapshot.rows
    ]
    return Snapshot({}, snapshot.stations, rows)


def test_the_hidden_value_changes_nothing_in_its_own_estimate(snapshot: Snapshot) -> None:
    t = snapshot.rows[0].t
    before = {
        (p.scheme, p.station, p.model): p.estimate
        for p in predict(moments(snapshot, CONFIG)[0][:1], CONFIG)
    }
    assert any(v is not None for (_, _, m), v in before.items() if m == "trend_idw")
    for station in ("SYN-07", "SYN-20", "SYN-21"):
        other = changed(snapshot, t, {station}, "99.9")
        after = {
            (p.scheme, p.station, p.model): p.estimate
            for p in predict(moments(other, CONFIG)[0][:1], CONFIG)
        }
        own = [k for k in before if k[1] == f"synthetic/{station}"]
        assert own and all(before[k] == after[k] for k in own)
        assert any(before[k] != after[k] for k in before.keys() & after.keys())


def test_a_hidden_region_is_hidden_as_a_whole(snapshot: Snapshot) -> None:
    where = places(snapshot.stations, CONFIG)
    region = where["synthetic/SYN-07"].region
    inside = {p.key.split("/")[1] for p in where.values() if p.region == region}
    t = snapshot.rows[0].t
    values = []
    for text in ("1.0", "99.9"):
        found = predict(moments(changed(snapshot, t, inside, text), CONFIG)[0][:1], CONFIG)
        values.append(
            [p.estimate for p in found if p.scheme == "region_out" and p.region == region]
        )
    assert len(values[0]) >= 3 and values[0] == values[1]


def test_what_a_model_is_given_never_has_the_site_or_the_region(
    snapshot: Snapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[Training] = []

    def spy(training: Training, target: object, config: Config) -> Estimate:
        given.append(training)
        return Estimate(None, "spy")

    monkeypatch.setitem(MODELS, "nearest", spy)
    region = {p.site: p.region for p in places(snapshot.stations, CONFIG).values()}
    found = predict(moments(snapshot, CONFIG)[0], CONFIG, ["nearest"])
    assert len(found) == len(given) > 100
    for p, training in zip(found, given, strict=True):
        assert p.site not in training.sites
        if p.scheme == "region_out":
            assert p.region not in {region[s] for s in training.sites}


def test_instruments_that_stand_together_are_one_site(snapshot: Snapshot) -> None:
    where = places(snapshot.stations, CONFIG)
    assert where["synthetic/SYN-39"].site == where["synthetic/SYN-38"].site == "synthetic/SYN-38"
    times = sorted({r.t for r in snapshot.rows})
    found, excluded = moments(snapshot, CONFIG)
    # Even times: the two disagree, so neither counts. Never the mean of them.
    assert "synthetic/SYN-38" not in found[0].training.sites
    assert {e.station for e in excluded if e.t == times[0] and e.reason == "site_disputed"} == {
        "synthetic/SYN-38",
        "synthetic/SYN-39",
    }
    # The same value twice counts once.
    same = changed(snapshot, times[0], {"SYN-38", "SYN-39"}, "12.0")
    found, excluded = moments(same, CONFIG)
    assert found[0].training.sites.count("synthetic/SYN-38") == 1
    assert [e.reason for e in excluded if e.t == times[0] and e.station.endswith("39")] == [
        "same_site_as_another"
    ]


def test_three_in_a_chain_are_one_site() -> None:
    row = [
        Station("p", str(i), "", "Adeje", f"{-16.7 + i * 0.0008:.4f}", "28.2", "1", True, True)
        for i in range(3)
    ]
    assert len({p.site for p in places(row, CONFIG).values()}) == 1
    assert len({p.site for p in places([row[0], row[2]], CONFIG).values()}) == 2


def test_every_row_is_used_or_excluded(snapshot: Snapshot) -> None:
    found, excluded = moments(snapshot, CONFIG)
    assert sum(len(m.places) for m in found) + len(excluded) == len(snapshot.rows)
    reasons = {e.reason for e in excluded}
    assert reasons >= {"conflict", "withdrawn", "state_raw_not_accepted", "unit_unknown",
                       "no_measurement", "clock_not_proven", "no_sensor",
                       "altitude_unknown"}  # fmt: skip


def test_an_empty_time_and_a_time_with_five_sites(snapshot: Snapshot) -> None:
    found, _ = moments(snapshot, CONFIG)
    assert len(found[5].places) == 0 and predict([found[5]], CONFIG) == []
    five = [p for p in predict([found[6]], CONFIG) if p.model == "trend_idw"]
    assert five and {p.reason for p in five} == {"too_few_sites"}


def test_raw_values_only_when_asked_for(snapshot: Snapshot) -> None:
    both = CONFIG.with_changes(accepted_states=["raw", "validated"])
    count = [sum(len(m.places) for m in moments(snapshot, c)[0]) for c in (CONFIG, both)]
    assert count[1] > count[0]


def test_numbers_only_from_whole_decimal_texts() -> None:
    assert (number("0.0"), number("-1.5"), number("16.30")) == (0.0, -1.5, 16.3)
    assert [number(t) for t in ("", "NaN", "Infinity", "16,3", "16.3 C")] == [None] * 5


def line(t: datetime, site: str, model: str, error: float | None, reason: str = "") -> Prediction:
    return Prediction(stamp(t), "site_out", site, model, site, "r", "north", 1.0, 9, "", False,
                      "1", error, error, reason)  # fmt: skip


def test_metrics_by_hand() -> None:
    lines = [line(LATER, str(i), "idw", e) for i, e in enumerate([1.0, -3.0, 2.0])]
    found = errors_of([*lines, line(LATER, "9", "idw", None, "outside_hull")])
    assert (found["mae"], found["bias"], found["coverage"]) == (2.0, 0.0, 0.75)
    assert found["rmse"] == pytest.approx((14 / 3) ** 0.5)
    assert found["p95_abs"] == pytest.approx(2.9)
    assert found["no_estimate"] == {"outside_hull": 1}


def paired(days: int, per_day: int, seed: int = 0) -> list[Prediction]:
    random = np.random.default_rng(seed)
    result = []
    for d in range(days):
        shift = random.normal(0, 1)  # the whole day is good or bad together
        for k in range(per_day):
            t = LATER + timedelta(days=d, minutes=10 * k)
            result += [line(t, "a", "idw", 5 + shift), line(t, "a", "trend_idw", 5.0)]
    return result


def test_more_samples_of_the_same_days_do_not_make_it_more_certain() -> None:
    few, many = (difference(paired(20, n), "idw", "trend_idw", CONFIG) for n in (2, 100))
    assert few["interval_95"] == pytest.approx(many["interval_95"], abs=1e-9)
    assert few["interval_95"][0] < few["mean_abs_error_difference"] < few["interval_95"][1]


def test_few_days_are_called_insufficient() -> None:
    found = difference(paired(3, 100), "idw", "trend_idw", CONFIG)
    assert (found["interval_95"], found["evidence"]) == (None, "insufficient")


def test_powers_are_chosen_only_with_enough_days(
    snapshot: Snapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    found, _ = moments(snapshot, CONFIG)  # two days
    assert tune(found, CONFIG)[0] == CONFIG
    recipe, report = tune(found, CONFIG.with_changes(min_days_tuning=1))
    scores = report["candidates"]["idw"]
    assert scores[str(recipe.idw_power)] == min(scores.values())


def test_an_error_is_the_estimate_minus_the_measurement(snapshot: Snapshot) -> None:
    found = [p for p in predict(moments(snapshot, CONFIG)[0][:1], CONFIG) if p.error is not None]
    assert found
    for p in found:
        assert p.estimate is not None
        assert p.error == p.estimate - float(p.measured_text)
