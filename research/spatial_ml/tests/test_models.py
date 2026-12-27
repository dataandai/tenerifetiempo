"""Against a second, plain-Python calculation and against invented degenerate layouts."""

import math
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from spatial_ml.config import Config
from spatial_ml.models import MODELS, Fit, Training, fit_trend, surrounded, trend_idw, weighted
from spatial_ml.sites import project
from spatial_ml.snapshot import SnapshotError

CONFIG = Config()


def layout(count: int = 12, seed: int = 1) -> Training:
    random = np.random.default_rng(seed)
    xyz = np.column_stack(
        [
            random.uniform(320_000, 380_000, count),
            random.uniform(3_100_000, 3_160_000, count),
            random.uniform(0, 2000, count),
        ]
    )
    return Training(tuple(f"s{i:02}" for i in range(count)), xyz, random.uniform(5, 25, count))


def by_hand(training: Training, target: list[float], power: int) -> float:
    """Normal equations in exact fractions, then the residuals by distance."""
    points = [[Fraction(v) for v in row] for row in training.xyz.tolist()]
    values = [Fraction(v) for v in training.values.tolist()]
    n = len(points)
    mean = [sum((p[k] for p in points), Fraction(0)) / n for k in range(3)]
    rows = [[Fraction(1), *(p[k] - mean[k] for k in range(3))] for p in points]
    system: list[list[Fraction]] = [
        [sum((r[i] * r[j] for r in rows), Fraction(0)) for j in range(4)]
        + [sum((r[i] * v for r, v in zip(rows, values, strict=True)), Fraction(0))]
        for i in range(4)
    ]
    for i in range(4):
        pivot = system[i][i]
        system[i] = [v / pivot for v in system[i]]
        for j in range(4):
            if j != i:
                system[j] = [
                    a - system[j][i] * b for a, b in zip(system[j], system[i], strict=True)
                ]
    b: list[Fraction] = [row[4] for row in system]

    def trend(p: list[Fraction]) -> Fraction:
        return sum((b[k + 1] * (p[k] - mean[k]) for k in range(3)), start=b[0])

    at = [Fraction(v) for v in target]
    weights = [float((p[0] - at[0]) ** 2 + (p[1] - at[1]) ** 2) ** (-power / 2) for p in points]
    rest = [v - trend(p) for p, v in zip(points, values, strict=True)]
    total = sum(w * float(r) for w, r in zip(weights, rest, strict=True))
    return float(trend(at)) + total / sum(weights)


@pytest.mark.parametrize("seed", range(8))
def test_trend_with_residuals_equals_the_calculation_by_hand(seed: int) -> None:
    training = layout(seed=seed)
    target = training.xyz.mean(axis=0) + [500.0, -700.0, 100.0]
    found = trend_idw(training, target, CONFIG)
    assert found.value == pytest.approx(by_hand(training, target.tolist(), 2), abs=1e-7)


def test_an_exactly_linear_field_comes_back_exactly() -> None:
    training = layout()
    values = 15 + (training.xyz - training.xyz.mean(axis=0)) @ [1e-5, -2e-5, -0.0065]
    training = Training(training.sites, training.xyz, values)
    fit = fit_trend(training, CONFIG)
    assert isinstance(fit, Fit)
    assert fit.slope == pytest.approx([1e-5, -2e-5, -0.0065], rel=1e-9)
    assert abs(fit.residuals).max() < 1e-9


def test_idw_by_hand() -> None:
    d, v = np.array([1000.0, 2000.0]), np.array([10.0, 20.0])
    assert weighted(d, v, 2).value == pytest.approx((10 / 1 + 20 / 4) / (1 + 1 / 4))
    assert weighted(d, v, 1).value == pytest.approx((10 / 1 + 20 / 2) / (1 + 1 / 2))


def test_at_the_place_of_a_station_its_own_value_even_zero() -> None:
    assert weighted(np.array([0.0, 5.0]), np.array([0.0, 20.0]), 2).value == 0.0
    disputed = weighted(np.array([0.0, 0.0, 5.0]), np.array([1.0, 2.0, 3.0]), 2)
    assert (disputed.value, disputed.reason) == (None, "disputed_place")


def test_nearest_of_two_equal_distances_does_not_depend_on_the_order() -> None:
    xyz = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
    training = Training(("a", "b"), xyz, np.array([1.0, 2.0]))
    assert MODELS["nearest"](training, np.array([1.0, 0.0, 0.0]), CONFIG).value == 1.0


@pytest.mark.parametrize("model", MODELS)
def test_nothing_to_learn_from(model: str) -> None:
    empty = Training((), np.empty((0, 3)), np.empty(0))
    found = MODELS[model](empty, np.zeros(3), CONFIG)
    assert (found.value, found.reason) == (None, "too_few_sites")


def test_seven_sites_are_too_few_and_eight_are_enough() -> None:
    target = np.array([350_000.0, 3_130_000.0, 100.0])
    assert trend_idw(layout(7), target, CONFIG).reason == "too_few_sites"
    assert trend_idw(layout(8), target, CONFIG).reason != "too_few_sites"


def test_layouts_without_a_single_answer() -> None:
    training = layout()
    flat = training.xyz.copy()
    flat[:, 2] = 100.0  # all at one altitude
    line = training.xyz.copy()
    line[:, 1] = 2 * line[:, 0]  # all on one line
    slope = training.xyz.copy()
    slope[:, 2] = slope[:, 0] / 100  # altitude follows from the easting
    for xyz in (flat, line, slope):
        bad = Training(training.sites, xyz, training.values)
        assert fit_trend(bad, CONFIG) == "rank_deficient"
        assert trend_idw(bad, xyz.mean(axis=0), CONFIG).value is None


def test_altitude_that_almost_follows_the_easting_is_refused() -> None:
    training = layout()
    xyz = training.xyz.copy()
    xyz[:, 2] = xyz[:, 0] / 100 + np.linspace(-0.5, 0.5, len(xyz))
    assert fit_trend(Training(training.sites, xyz, training.values), CONFIG) == "ill_conditioned"


def test_outside_and_on_the_edge_of_the_hull() -> None:
    ring = np.array([[0, 0], [10e3, 0], [10e3, 10e3], [0, 10e3], [5e3, 2e3], [2e3, 5e3], [7e3, 7e3],
                     [4e3, 8e3]], float) + [350e3, 3130e3]  # fmt: skip
    heights = np.array([0, 100, 900, 300, 50, 700, 20, 400], float)
    training = Training(tuple("abcdefgh"), np.column_stack([ring, heights]), heights / -100 + 20)
    inside, edge, outside = ([350e3 + e, 3130e3 + n, 0.0] for e, n in
                             ((5e3, 5e3), (5e3, 0.0), (5e3, -1.0)))  # fmt: skip
    assert surrounded(training, np.array(inside)) and surrounded(training, np.array(edge))
    assert not surrounded(training, np.array(outside))
    assert trend_idw(training, np.array(outside), CONFIG).reason == "outside_hull"


@settings(max_examples=200, deadline=None)
@given(st.integers(0, 10**6), st.floats(1, 3), st.integers(3, 20))
def test_idw_stays_between_the_measured_values(seed: int, power: float, count: int) -> None:
    training = layout(count, seed)
    found = MODELS["idw"](
        training, layout(1, seed + 1).xyz[0], CONFIG.with_changes(idw_power=power)
    )
    assert found.value is not None
    assert training.values.min() - 1e-9 <= found.value <= training.values.max() + 1e-9


def transverse_mercator(longitude: float, latitude: float) -> tuple[float, float]:
    """UTM 28N by Krueger's series, independent of PROJ."""
    a, f = 6378137.0, 1 / 298.257223563
    n = f / (2 - f)
    radius = a / (1 + n) * (1 + n**2 / 4 + n**4 / 64)
    alpha = [n / 2 - 2 * n**2 / 3 + 5 * n**3 / 16, 13 * n**2 / 48 - 3 * n**3 / 5, 61 * n**3 / 240]
    phi, lam = math.radians(latitude), math.radians(longitude + 15)
    k = 2 * math.sqrt(n) / (1 + n)
    t = math.sinh(math.atanh(math.sin(phi)) - k * math.atanh(k * math.sin(phi)))
    xi, eta = math.atan2(t, math.cos(lam)), math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    east = eta + sum(
        c * math.cos(2 * j * xi) * math.sinh(2 * j * eta) for j, c in enumerate(alpha, 1)
    )
    north = xi + sum(
        c * math.sin(2 * j * xi) * math.cosh(2 * j * eta) for j, c in enumerate(alpha, 1)
    )
    return 500_000 + 0.9996 * radius * east, 0.9996 * radius * north


@pytest.mark.parametrize("spot", [(-16.514323, 28.406577), (-16.9, 28.35), (-16.13, 28.57)])
def test_projection_and_order_of_the_axes(spot: tuple[float, float]) -> None:
    assert project(*spot) == pytest.approx(transverse_mercator(*spot), abs=0.01)
    with pytest.raises(SnapshotError):
        project(spot[1], spot[0])
