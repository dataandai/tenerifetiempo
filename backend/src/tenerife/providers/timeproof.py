"""Is a station's zone-less clock UTC? Rules fixed before looking at any result.

The alternatives are Canary local time (UTC in winter, UTC+1 in summer) and a
fixed offset. No single check excludes all of them, so three are combined:

* spring:  local time has no 01:00-01:50 rows on the day the clocks go forward.
* now:     an hour off, the newest row would be from the future or an hour old.
* summer:  sunlight must fit the sunrise and sunset computed in UTC.

Resolution is about 20 minutes: a smaller clock error stays undetected.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from statistics import median

SPRING_DAY = date(2026, 3, 29)
LIGHT = 5.0  # W/m2, above sensor noise at night

type Sample = tuple[datetime, float]  # source time read as if it were UTC


class Verdict(StrEnum):
    UTC = "utc"
    NOT_UTC = "not_utc"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Check:
    verdict: Verdict
    detail: str


def spring(samples: Sequence[Sample]) -> Check:
    hour = datetime.combine(SPRING_DAY, time(1), UTC)
    slots = {hour + timedelta(minutes=10 * n) for n in range(-6, 12)}
    seen = {at for at, _ in samples} & slots
    skipped = sum(hour <= at < hour + timedelta(hours=1) for at in seen)
    around = len(seen) - skipped
    detail = f"01 óra {skipped}/6, körülötte {around}/12"
    if skipped == 6:
        return Check(Verdict.UTC, detail)
    if skipped == 0 and around == 12:
        return Check(Verdict.NOT_UTC, detail)
    return Check(Verdict.UNKNOWN, detail)


def now(samples: Sequence[Sample], received_at: datetime) -> Check:
    if not samples:
        return Check(Verdict.UNKNOWN, "nincs mai mérés")
    minutes = (received_at - max(at for at, _ in samples)).total_seconds() / 60
    detail = f"{minutes:.0f} perces"
    if minutes < -5:
        return Check(Verdict.NOT_UTC, detail)
    # An hour or more may also be a station that is simply late.
    return Check(Verdict.UTC if minutes < 50 else Verdict.UNKNOWN, detail)


def summer(samples: Sequence[Sample], latitude: float, longitude: float) -> Check:
    rises, sets = [], []
    for day in sorted({at.date() for at, _ in samples}):
        lit = [at for at, value in samples if at.date() == day and value > LIGHT]
        count = sum(at.date() == day for at, _ in samples)
        if count < 140 or not lit:
            continue
        sunrise, sunset = sun(day, latitude, longitude)
        rises.append((min(lit) - sunrise).total_seconds() / 60)
        sets.append((max(lit) - sunset).total_seconds() / 60)
    if len(rises) < 3:
        return Check(Verdict.UNKNOWN, f"{len(rises)} teljes nap")
    first, last = median(rises), median(sets)
    detail = f"fény {first:+.0f} / {last:+.0f} perc"
    # Light long before sunrise or long after sunset cannot be UTC.
    if first < -25 or last > 25:
        return Check(Verdict.NOT_UTC, detail)
    # A mountain may hide the sun: then an hour of shift cannot be excluded.
    return Check(Verdict.UTC if first < 35 else Verdict.UNKNOWN, detail)


def proven(checks: Sequence[Check]) -> bool:
    return all(check.verdict is Verdict.UTC for check in checks)


def sun(day: date, latitude: float, longitude: float) -> tuple[datetime, datetime]:
    """Sunrise and sunset in UTC (NOAA equations, good to about a minute or two)."""
    g = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    equation = 229.18 * (
        0.000075
        + 0.001868 * math.cos(g)
        - 0.032077 * math.sin(g)
        - 0.014615 * math.cos(2 * g)
        - 0.040849 * math.sin(2 * g)
    )
    declination = (
        0.006918
        - 0.399912 * math.cos(g)
        + 0.070257 * math.sin(g)
        - 0.006758 * math.cos(2 * g)
        + 0.000907 * math.sin(2 * g)
        - 0.002697 * math.cos(3 * g)
        + 0.00148 * math.sin(3 * g)
    )
    phi = math.radians(latitude)
    angle = math.degrees(
        math.acos(
            math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(declination))
            - math.tan(phi) * math.tan(declination)
        )
    )
    midnight = datetime.combine(day, time(), UTC)
    noon = 720 - 4 * longitude - equation
    return (
        midnight + timedelta(minutes=noon - 4 * angle),
        midnight + timedelta(minutes=noon + 4 * angle),
    )
