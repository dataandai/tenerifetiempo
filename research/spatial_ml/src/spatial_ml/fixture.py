"""Invented decisions about invented stations. For checking the program, nothing else."""

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from .snapshot import RETROSPECTIVE, DecisionRow, Snapshot, Station, select, stamp, write

START = datetime(2030, 1, 1, tzinfo=UTC)  # far from any real measurement
DAYS = 35
TEST_FROM = START + timedelta(days=21)
EVERY = timedelta(hours=3)
MUNICIPALITIES = (
    "Tegueste",
    "Tacoronte",
    "La Orotava",
    "Garachico",
    "Adeje",
    "Arona",
    "Fasnia",
)


def truth(east: float, north: float, altitude: float, t: datetime) -> float:
    """A known field: linear, plus a bend that no plane can follow, plus the time of day."""
    warm = 2.5 * math.sin((t.hour - 9) / 24 * 2 * math.pi) + 0.1 * ((t - START).days % 7)
    return (
        21.0
        + warm
        - 0.0065 * altitude
        + 1.0 * east
        - 1.5 * north
        + 0.8 * math.sin(3 * east) * math.cos(3 * north)
    )


def make(seed: int = 7) -> tuple[list[Station], list[DecisionRow], list[datetime]]:
    random = np.random.default_rng(seed)
    stations: list[Station] = []
    spots: list[tuple[float, float, float]] = []
    for i in range(40):
        angle, radius = random.uniform(0, 2 * math.pi), math.sqrt(random.uniform(0, 1))
        east, north = radius * math.cos(angle), radius * math.sin(angle)
        altitude = max(5.0, 2000 * (1 - radius) * random.uniform(0.6, 1.0))
        if i == 39:  # stands beside the station before it
            east, north, altitude = spots[38]
        spots.append((east, north, altitude))
        sector = int(math.atan2(north, east) % (2 * math.pi) / (2 * math.pi) * 7) % 7
        stations.append(
            Station(
                provider="synthetic",
                station=f"SYN-{i:02}",
                name=f"Invented {i:02}",
                municipality=MUNICIPALITIES[sector],
                longitude=f"{-16.6 + 0.25 * east:.6f}",
                latitude=f"{28.3 + 0.18 * north:.6f}",
                altitude_m="" if i == 37 else f"{altitude:.1f}",
                clock_proven=i != 36,
                has_sensor=i != 35,
            )
        )
    times = [START + EVERY * k for k in range(DAYS * 24 // 3)]
    decisions = []
    for k, t in enumerate(times):
        if k == 5:
            continue  # nobody measured anything
        for i, (east, north, altitude) in enumerate(spots):
            if k == 6 and i >= 5:
                continue  # only five stations
            if random.uniform() < 0.02:
                continue
            value = truth(east, north, altitude, t) + random.normal(0, 0.3)
            if i == 39:
                value = truth(*spots[38], t) + (0.0 if k % 2 else 5.0)
            text = f"{value:.1f}"
            state, unit = "validated", "ºC"
            if i == 0 and k % 10 == 1:
                state = "conflict"
            elif i == 1 and k % 10 == 2:
                state = "withdrawn"
            elif i == 2 and k % 10 == 3:
                state = "raw"
            elif i == 3 and k % 10 == 4:
                unit = "ºF"
            elif i == 4 and k % 10 == 5:
                t_measured = t - timedelta(minutes=20)  # outside the window
                decisions.append(_decision(i, k, t_measured, state, text, unit))
                continue
            has_value = state in ("raw", "validated")
            decisions.append(
                _decision(i, k, t, state, text if has_value else None, unit if has_value else None)
            )
    return stations, decisions, times


def _decision(
    i: int, k: int, at: datetime, state: str, text: str | None, unit: str | None
) -> DecisionRow:
    # Station 6 answers late every fifth time, long after the cut-off.
    delay = timedelta(hours=1) if i == 6 and k % 5 == 0 else timedelta(minutes=3)
    return DecisionRow(
        provider="synthetic",
        station=f"SYN-{i:02}",
        sensor="synthetic",
        stream_id=i + 1,
        seq=k + 1,
        observed_at=at,
        recorded_at=at + delay,
        state=state,
        value_text=text,
        unit=unit,
        rule_version="synthetic",
    )


def write_fixture(target: Path, seed: int = 7) -> Snapshot:
    stations, decisions, times = make(seed)
    rows = []
    for t in times:
        near = [d for d in decisions if t - timedelta(hours=1) < d.observed_at <= t]
        rows += select(t, t + timedelta(minutes=5), stations, near)
    return write(
        target,
        origin="synthetic",
        mode=RETROSPECTIVE,
        knowledge="cutoff",
        stations=stations,
        rows=rows,
        source_terms="invented data, no source",
        extra={"seed": seed, "suggested_test_from": stamp(TEST_FROM)},
    )
