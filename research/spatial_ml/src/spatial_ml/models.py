"""The estimators. Each gets the training sites and a place, never the hidden value.

The answer is a number or a reason, never a guess.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import ConvexHull, QhullError

from .config import Config

type Floats = NDArray[np.float64]

SAME_PLACE_M = 1e-3
HULL_TOLERANCE_M = 1e-3


@dataclass(frozen=True, slots=True)
class Training:
    """One row per physical site, ordered by its name."""

    sites: tuple[str, ...]
    xyz: Floats  # easting, northing, altitude in metres
    values: Floats  # °C

    def without(self, hidden: NDArray[np.bool_]) -> "Training":
        names = tuple(s for s, h in zip(self.sites, hidden, strict=True) if not h)
        return Training(names, self.xyz[~hidden], self.values[~hidden])


@dataclass(frozen=True, slots=True)
class Estimate:
    value: float | None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Fit:
    """The state of one fit: reproducible from its training, separate from the recipe."""

    centre: Floats
    level: float  # °C at the centre
    slope: Floats  # °C per metre east, north and up
    residuals: Floats  # measured minus trend
    condition: float


def _distances(training: Training, target: Floats) -> Floats:
    delta = training.xyz[:, :2] - target[:2]
    return np.asarray(np.hypot(delta[:, 0], delta[:, 1]), dtype=np.float64)


def weighted(distances: Floats, values: Floats, power: float) -> Estimate:
    """Inverse distance weights. At the place of a site its own value."""
    here = distances <= SAME_PLACE_M
    if here.any():
        found = np.unique(values[here])
        return Estimate(float(found[0])) if len(found) == 1 else Estimate(None, "disputed_place")
    # Relative to the nearest one, so no power can overflow.
    weights = (distances.min() / distances) ** power
    return Estimate(float(weights @ values / weights.sum()))


def nearest(training: Training, target: Floats, config: Config) -> Estimate:
    if not training.sites:
        return Estimate(None, "too_few_sites")
    # The first of equals: training is ordered by name.
    return Estimate(float(training.values[int(np.argmin(_distances(training, target)))]))


def idw(training: Training, target: Floats, config: Config) -> Estimate:
    if len(training.sites) < config.min_sites_idw:
        return Estimate(None, "too_few_sites")
    return weighted(_distances(training, target), training.values, config.idw_power)


def fit_trend(training: Training, config: Config) -> Fit | str:
    """Least squares on a constant and centred easting, northing, altitude. Or a reason."""
    if len(training.sites) < config.min_sites_trend:
        return "too_few_sites"
    centre = training.xyz.mean(axis=0)
    offset = training.xyz - centre
    scale = offset.std(axis=0)
    if (scale < 1e-6).any():
        return "rank_deficient"
    design = np.column_stack([np.ones(len(offset)), offset / scale])
    solution, _, rank, singular = np.linalg.lstsq(design, training.values, rcond=1e-10)
    if rank < design.shape[1]:
        return "rank_deficient"
    condition = float(singular[0] / singular[-1])
    if condition > config.max_condition:
        return "ill_conditioned"
    return Fit(
        centre=centre,
        level=float(solution[0]),
        slope=np.asarray(solution[1:] / scale, dtype=np.float64),
        residuals=np.asarray(training.values - design @ solution, dtype=np.float64),
        condition=condition,
    )


@lru_cache(maxsize=65536)
def _hull(points: bytes) -> Floats | None:
    try:
        found = ConvexHull(np.frombuffer(points, dtype=np.float64).reshape(-1, 2))
    except QhullError:
        return None
    return np.asarray(found.equations, dtype=np.float64)


def surrounded(training: Training, target: Floats) -> bool:
    """Inside or on the edge of the convex hull of the training sites, seen from above."""
    # Around the target, so the tolerance is not lost in coordinates of millions of metres.
    centre = training.xyz[:, :2].mean(axis=0)
    equations = _hull(np.ascontiguousarray(training.xyz[:, :2] - centre).tobytes())
    if equations is None:
        return False
    return bool(
        (equations[:, :2] @ (target[:2] - centre) + equations[:, 2]).max() <= HULL_TOLERANCE_M
    )


def trend_idw(training: Training, target: Floats, config: Config) -> Estimate:
    fit = fit_trend(training, config)
    if isinstance(fit, str):
        return Estimate(None, fit)
    if not surrounded(training, target):
        return Estimate(None, "outside_hull")
    rest = weighted(_distances(training, target), fit.residuals, config.residual_power)
    if rest.value is None:
        return rest
    return Estimate(fit.level + float(fit.slope @ (target - fit.centre)) + rest.value)


MODELS: dict[str, Callable[[Training, Floats, Config], Estimate]] = {
    "nearest": nearest,
    "idw": idw,
    "trend_idw": trend_idw,
}
