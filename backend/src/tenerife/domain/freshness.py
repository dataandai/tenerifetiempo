"""How old a measurement is, from its own time. Being fetched again does not make it younger."""

from datetime import datetime, timedelta
from enum import StrEnum

FRESH = timedelta(minutes=30)
HIDDEN_AFTER = timedelta(hours=3)


class Freshness(StrEnum):
    FRESH = "fresh"
    OLDER = "older"
    EXPIRED = "expired"  # the number is no longer shown as current
    TIME_ERROR = "time_error"  # measured after ``as_of``: some clock is wrong


def freshness(observed_at: datetime, as_of: datetime) -> Freshness:
    age = as_of - observed_at
    if age < timedelta(0):
        return Freshness.TIME_ERROR
    if age <= FRESH:
        return Freshness.FRESH
    return Freshness.OLDER if age <= HIDDEN_AFTER else Freshness.EXPIRED
