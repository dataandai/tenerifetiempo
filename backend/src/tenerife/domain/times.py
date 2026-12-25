"""Turn source timestamps into UTC, or say exactly why that is not possible."""

from datetime import UTC, date, datetime, time, timedelta, tzinfo
from importlib.resources import files
from zoneinfo import ZoneInfo


def _pinned_zone(key: str) -> ZoneInfo:
    # Always the locked tzdata package, never the operating system's copy.
    with files("tzdata").joinpath("zoneinfo", *key.split("/")).open("rb") as file:
        return ZoneInfo.from_file(file, key=key)


CANARY = _pinned_zone("Atlantic/Canary")


class InvalidTime(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def utc_candidates(local: datetime, zone: tzinfo) -> list[datetime]:
    """Every UTC instant whose local wall-clock reading is ``local`` (0, 1 or 2)."""
    if local.tzinfo is not None:
        raise ValueError("local must be naive")
    candidates = {local.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)}
    return sorted(at for at in candidates if at.astimezone(zone).replace(tzinfo=None) == local)


def parse_observed_at(
    text: str,
    basis: tzinfo | None,
    *,
    received_at: datetime,
    max_ahead: timedelta = timedelta(minutes=5),
) -> datetime:
    """Resolve a zone-less source timestamp with the proven time basis of its station."""
    try:
        local = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")  # noqa: DTZ007
    except ValueError as error:
        raise InvalidTime("time_malformed", repr(text)) from error
    if basis is None:
        raise InvalidTime("time_basis_unknown", text)
    candidates = utc_candidates(local, basis)
    if not candidates:
        raise InvalidTime("time_nonexistent", text)
    if len(candidates) > 1:
        raise InvalidTime("time_ambiguous", text)
    if candidates[0] > received_at + max_ahead:
        raise InvalidTime("time_in_future", text)
    return candidates[0]


def day_bounds(day: date, zone: tzinfo = CANARY) -> tuple[datetime, datetime]:
    """The half-open UTC interval [start, end) of a local calendar day."""
    start, end = (
        datetime.combine(d, time(), tzinfo=zone).astimezone(UTC)
        for d in (day, day + timedelta(days=1))
    )
    return start, end
