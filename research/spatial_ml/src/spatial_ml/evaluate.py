"""Hide a site or a region, estimate it from the rest, compare with what it measured."""

import hashlib
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np

from .config import Config
from .models import MODELS, Estimate, Fit, Training, fit_trend
from .sites import Place, places
from .snapshot import Row, Snapshot, moment

SCHEMES: dict[str, Callable[[Place], str]] = {
    "site_out": lambda place: place.site,
    "region_out": lambda place: place.region,
}


@dataclass(frozen=True, slots=True)
class Prediction:
    """``t``, ``scheme``, ``site`` and ``model`` name the line."""

    t: str
    scheme: str
    site: str
    model: str
    station: str
    region: str
    side: str
    altitude_m: float
    training_sites: int
    training_sha: str
    above_or_below_training: bool
    measured_text: str
    estimate: float | None
    error: float | None  # estimate minus measured
    reason: str


@dataclass(frozen=True, slots=True)
class Excluded:
    t: str
    station: str
    reason: str


@dataclass(frozen=True, slots=True)
class Moment:
    """All that one T offers: one measurement per physical site."""

    t: str
    training: Training
    places: tuple[Place, ...]
    texts: tuple[str, ...]


def number(text: str) -> float | None:
    """Only here does the source's text become a binary number."""
    try:
        exact = Decimal(text)
    except InvalidOperation:
        return None
    return float(exact) if exact.is_finite() else None


def moments(snapshot: Snapshot, config: Config) -> tuple[list[Moment], list[Excluded]]:
    """Every row of the snapshot is either in a moment or excluded with a reason."""
    known = places(snapshot.stations, config)
    by_time: defaultdict[str, list[Row]] = defaultdict(list)
    for row in snapshot.rows:
        by_time[row.t].append(row)
    found, excluded = [], []
    for t, rows in sorted(by_time.items()):
        at_site: defaultdict[str, list[tuple[Place, str, float]]] = defaultdict(list)
        for row in rows:
            key = f"{row.provider}/{row.station}"
            reason, value = row.excluded, None
            if not reason and row.state not in config.accepted_states:
                reason = f"state_{row.state}_not_accepted"
            if not reason and (value := number(row.value_text)) is None:
                reason = "value_not_a_number"
            if reason:
                excluded.append(Excluded(t, key, reason))
            else:
                assert value is not None
                at_site[known[key].site].append((known[key], row.value_text, value))
        used = []
        for _, several in sorted(at_site.items()):
            several.sort(key=lambda found: found[0].key)
            disputed = len({value for _, _, value in several}) > 1
            if not disputed:
                used.append(several[0])
            for place, _, _ in several if disputed else several[1:]:
                reason = "site_disputed" if disputed else "same_site_as_another"
                excluded.append(Excluded(t, place.key, reason))
        found.append(
            Moment(
                t=t,
                training=Training(
                    tuple(p.site for p, _, _ in used),
                    np.array([(p.east, p.north, p.altitude) for p, _, _ in used], float).reshape(
                        -1, 3
                    ),
                    np.array([value for _, _, value in used], float),
                ),
                places=tuple(p for p, _, _ in used),
                texts=tuple(text for _, text, _ in used),
            )
        )
    return found, sorted(excluded, key=lambda e: (e.t, e.station))


def training_sha(sites: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(sites).encode()).hexdigest()[:16]


def predict(
    found: Iterable[Moment],
    config: Config,
    models: Sequence[str] = tuple(MODELS),
    table: Mapping[str, Callable[..., Estimate]] = MODELS,
) -> list[Prediction]:
    result = []
    for at in found:
        for scheme, fold_of in SCHEMES.items():
            folds = np.array([fold_of(place) for place in at.places])
            for i, place in enumerate(at.places):
                # The hidden value is not in what the model gets, nor in any mean of it.
                training = at.training.without(folds == folds[i])
                target = at.training.xyz[i]
                heights = training.xyz[:, 2]
                beyond = not len(heights) or not heights.min() <= target[2] <= heights.max()
                for name in models:
                    estimate = table[name](training, target, config)
                    result.append(
                        Prediction(
                            t=at.t,
                            scheme=scheme,
                            site=place.site,
                            model=name,
                            station=place.key,
                            region=place.region,
                            side=place.side,
                            altitude_m=float(target[2]),
                            training_sites=len(training.sites),
                            training_sha=training_sha(training.sites),
                            above_or_below_training=bool(beyond),
                            measured_text=at.texts[i],
                            estimate=estimate.value,
                            error=None
                            if estimate.value is None
                            else estimate.value - float(at.training.values[i]),
                            reason=estimate.reason,
                        )
                    )
    return result


def fits(found: Iterable[Moment], config: Config) -> list[dict[str, Any]]:
    """The fit on all sites of each T. Kept as a record, never used for the errors."""
    result = []
    for at in found:
        fit = fit_trend(at.training, config)
        state: dict[str, Any] = {"t": at.t, "sites": list(at.training.sites)}
        if isinstance(fit, Fit):
            state |= {
                "reason": "",
                "centre_m": fit.centre.tolist(),
                "level_c": fit.level,
                "slope_c_per_m": fit.slope.tolist(),
                "condition": fit.condition,
                "residuals_c": fit.residuals.tolist(),
            }
        else:
            state["reason"] = fit
        result.append(state)
    return result


# --- metrics


def days(predictions: Iterable[Prediction]) -> list[date]:
    return sorted({moment(p.t).date() for p in predictions})


def errors_of(predictions: Sequence[Prediction]) -> dict[str, Any]:
    errors = np.array([p.error for p in predictions if p.error is not None], float)
    result: dict[str, Any] = {
        "targets": len(predictions),
        "estimates": len(errors),
        "coverage": len(errors) / len(predictions) if predictions else None,
        "sites": len({p.site for p in predictions if p.error is not None}),
        "times": len({p.t for p in predictions if p.error is not None}),
        "no_estimate": dict(
            sorted(Counter(p.reason for p in predictions if p.error is None).items())
        ),
        "mae": None,
        "rmse": None,
        "bias": None,
        "p95_abs": None,
    }
    if len(errors):
        size = np.abs(errors)
        result |= {
            "mae": float(size.mean()),
            "rmse": math.sqrt(float((errors**2).mean())),
            "bias": float(errors.mean()),
            "p95_abs": float(np.quantile(size, 0.95)),
        }
    return result


def by_model(predictions: Iterable[Prediction]) -> dict[str, list[Prediction]]:
    found: dict[str, list[Prediction]] = {}
    for p in predictions:
        found.setdefault(p.model, []).append(p)
    return found


def common(predictions: Sequence[Prediction]) -> list[Prediction]:
    """The targets for which every model gave an estimate."""
    failed = {(p.t, p.scheme, p.site) for p in predictions if p.error is None}
    return [p for p in predictions if (p.t, p.scheme, p.site) not in failed]


def altitude_band(p: Prediction) -> str:
    for low, high in ((0, 300), (300, 600), (600, 1000), (1000, 1500)):
        if p.altitude_m < high:
            return f"{low:04}-{high:04} m"
    return "1500 m and above"


def hours(p: Prediction) -> str:
    start = moment(p.t).hour // 6 * 6
    return f"{start:02}-{start + 6:02} UTC"


def training_band(p: Prediction) -> str:
    for limit in (8, 20, 40):
        if p.training_sites < limit:
            return f"under {limit} training sites"
    return "40 or more training sites"


SPLITS: dict[str, Callable[[Prediction], str]] = {
    "altitude": altitude_band,
    "side": lambda p: p.side,
    "hours": hours,
    "training_sites": training_band,
    "altitude_beyond_training": lambda p: "yes" if p.above_or_below_training else "no",
    "site": lambda p: p.site,
}


def metrics(predictions: Sequence[Prediction], config: Config) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for scheme in SCHEMES:
        mine = [p for p in predictions if p.scheme == scheme]
        shared = common(mine)
        result[scheme] = {
            "own_coverage": {m: errors_of(ps) for m, ps in by_model(mine).items()},
            "common_points": {m: errors_of(ps) for m, ps in by_model(shared).items()},
            "paired": {
                f"{other} minus trend_idw": difference(shared, other, "trend_idw", config)
                for other in ("nearest", "idw")
            },
            "common_points_by": {
                name: {
                    label: {
                        m: errors_of(ps)
                        for m, ps in by_model(p for p in shared if of(p) == label).items()
                    }
                    for label in sorted({of(p) for p in shared})
                }
                for name, of in SPLITS.items()
            },
        }
    return result


def difference(
    shared: Sequence[Prediction], first: str, second: str, config: Config
) -> dict[str, Any]:
    """Mean of |error of first| - |error of second| on the same targets.

    The interval comes from drawing blocks of consecutive days again. Ten-minute samples
    are not independent, so they are never drawn one by one.
    """
    sizes = {
        m: {(p.t, p.site): abs(p.error) for p in ps if p.error is not None}
        for m, ps in by_model(shared).items()
    }
    pairs = {key: size - sizes[second][key] for key, size in sizes.get(first, {}).items()}
    totals: defaultdict[date, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for (t, _), value in sorted(pairs.items()):
        totals[moment(t).date()][0] += value
        totals[moment(t).date()][1] += 1
    result: dict[str, Any] = {
        "pairs": len(pairs),
        "days": len(totals),
        "mean_abs_error_difference": sum(pairs.values()) / len(pairs) if pairs else None,
        "interval_95": None,
        "evidence": "insufficient",
    }
    if len(totals) < max(config.min_days_bootstrap, 2 * config.block_days):
        return result
    first_day, last_day = min(totals), max(totals)
    length = (last_day - first_day).days + 1
    # A day without data stays in its place, so a block is always consecutive days.
    table = np.array(
        [totals.get(first_day + timedelta(days=i), [0.0, 0.0]) for i in range(length)], float
    )
    random = np.random.default_rng(config.seed)
    count = math.ceil(length / config.block_days)
    starts = random.integers(
        0, length - config.block_days + 1, size=(config.bootstrap_samples, count)
    )
    drawn = (starts[:, :, None] + np.arange(config.block_days)).reshape(len(starts), -1)
    sums = table[drawn[:, :length]].sum(axis=1)
    means = sums[sums[:, 1] > 0, 0] / sums[sums[:, 1] > 0, 1]
    result["interval_95"] = [float(q) for q in np.quantile(means, [0.025, 0.975])]
    result["evidence"] = "interval from day blocks"
    return result


def tune(found: Sequence[Moment], config: Config) -> tuple[Config, dict[str, Any]]:
    """Choose the two powers on the development times only. The first candidate wins a tie."""
    sampled = {moment(at.t).date() for at in found if len(at.training.sites)}
    report: dict[str, Any] = {"days": len(sampled), "candidates": {}}
    scores: dict[str, dict[float, float | None]] = {"idw": {}, "trend_idw": {}}
    for power in config.tuning_powers:
        candidate = config.with_changes(idw_power=power, residual_power=power)
        tried = [p for p in predict(found, candidate, tuple(scores)) if p.scheme == "site_out"]
        for model, ps in by_model(tried).items():
            scores[model][power] = errors_of(ps)["mae"]
    report["candidates"] = {
        model: {str(power): mae for power, mae in tested.items()}
        for model, tested in scores.items()
    }
    if len(sampled) < config.min_days_tuning:
        report["result"] = "too few days, the starting powers stay"
        return config, report
    best = {}
    for model, tested in scores.items():
        usable = {power: mae for power, mae in tested.items() if mae is not None}
        if not usable:
            report["result"] = "no estimates, the starting powers stay"
            return config, report
        best[model] = min(usable, key=lambda power: usable[power])
    report["result"] = "chosen on the development times"
    return config.with_changes(idw_power=best["idw"], residual_power=best["trend_idw"]), report
