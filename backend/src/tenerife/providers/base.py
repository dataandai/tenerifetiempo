"""What a provider's adapter must answer. Everything else is common to all providers.

An adapter is pure: the same bytes and the same work give the same result for ever, with
no network, no clock and no setting that changes. Any change of meaning is a new
``version`` beside the old one, which stays as long as a stored response was read with it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from tenerife.domain.model import Row
from tenerife.storage.ledger import StreamKey


class ResponseError(Exception):
    """The body as a whole is unusable, so its rows cannot be counted."""


class EmptyResponse(ResponseError):
    """A right answer that has nothing in it. Not a fault of anybody."""


class UnknownAdapter(Exception):
    """No adapter of this program may read the response. It stays open, unread.

    Not a ResponseError on purpose: that one closes a response as unusable.
    """


@dataclass(frozen=True, slots=True)
class SourceItem:
    """One place in a response, uninterpreted."""

    locator: str  # with the receipt id it names this source row for ever
    time_text: object  # what stands where the time should be, None if nothing does
    content: object  # numbers as their exact text
    # station, sensor, alias and unit, where one response has rows of several streams.
    # None: the work of the response names them.
    names: Mapping[str, str] | None = None
    # What else the source wrote about this row, for finding identical ones (storage/reuse.py).
    # Never sent. ``record``: the whole original row, where ``content`` is only a part of it.
    # ``around``: what stands outside the row and could change its meaning.
    record: object = None
    around: object = None


class Adapter(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def version(self) -> str: ...

    def stream_key(self, work: Mapping[str, str]) -> StreamKey:
        """The stream these names (station, sensor, alias, unit) belong to."""

    def split(self, work: Mapping[str, str], body: bytes) -> list[SourceItem]:
        """Every row in source order. ResponseError if this does not answer the work."""

    def read(
        self, event_id: str, content: object, work: Mapping[str, str], received_at: datetime
    ) -> Row:
        """The meaning of one row: a fact, a missing value or a quarantined row.

        ``work`` holds the names of the row's own stream, nothing else.
        """
