"""What one finished question means: for its own address, and for the whole provider. Pure."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

REFUSED = timedelta(hours=1)  # after 401 or 403: repeating does not help
BUSY = timedelta(minutes=1)  # after 429, if the server asks for less or for nothing
LONGEST = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Verdict:
    category: str
    good: bool = False  # the address gave a usable answer, or a right one with nothing in it
    fault: bool = False  # the provider did not do its part, counts towards the circuit
    pause: timedelta | None = None  # nobody asks this provider for so long


def retry_after(header: str | None, now: datetime) -> timedelta | None:
    """The wait a server asks for, at most a day. None if it says nothing usable."""
    if header is None:
        return None
    try:
        if header.strip().isdecimal():
            wait = timedelta(seconds=min(int(header), 86400))
        else:
            wait = parsedate_to_datetime(header).astimezone(UTC) - now
    except (ValueError, OverflowError):
        return None
    return min(max(wait, timedelta(0)), LONGEST)


def judge(status: int | None, failure: str | None, asked: str | None, now: datetime) -> Verdict:
    """``status`` is that of the request that decided. ``asked``: its Retry-After."""
    match status:
        case 401 | 403:
            return Verdict("refused", fault=True, pause=REFUSED)
        case 429:
            return Verdict("busy", fault=True, pause=max(retry_after(asked, now) or BUSY, BUSY))
        case 503:
            return Verdict("http_503", fault=True, pause=retry_after(asked, now) or None)
        case None:
            return Verdict(failure or "no_answer", fault=True)
        case 200:
            return Verdict(failure, good=False) if failure else Verdict("good", good=True)
        case _:
            return Verdict(f"http_{status}", fault=status >= 500)
