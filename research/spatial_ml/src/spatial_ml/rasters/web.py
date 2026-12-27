"""Asking politely: one pace per source, few at once, and a pause that survives a restart."""

import asyncio
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from .catalogue import Catalogue, now

AGENT = "tenerife-research/0.1"
LONGEST = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class Reply:
    status: int | None
    media: str
    headers: Mapping[str, str]
    body: bytes
    failure: str = ""  # a word, never a text of the library: that could hold an address


class Paused(Exception):
    """The source may not be asked now."""


@dataclass
class Client:
    catalogue: Catalogue
    source: str
    spacing: float
    concurrency: int
    http: httpx.AsyncClient
    max_bytes: int = 20_000_000
    deadline: float = 60.0
    tries: int = 3
    first_wait: float = 2.0
    _next: float = 0.0
    _pace: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        self._few = asyncio.Semaphore(self.concurrency)

    async def get(
        self, product: str, asked: str, url: str, headers: Mapping[str, str] | None = None
    ) -> Reply:
        """``asked`` is what may be written down about the question. The address is not."""
        for turn in range(1, self.tries + 1):
            until, _ = self.catalogue.paused_until(self.source)
            if until is not None and until > now():
                raise Paused(self.source)
            async with self._few:
                await self._wait_turn()
                began = time.monotonic()
                reply = await self._once(url, headers)
                seconds = time.monotonic() - began
            outcome = reply.failure or f"http_{reply.status}"
            self.catalogue.tried(self.source, product, asked, outcome, len(reply.body), seconds)
            again = self._judge(reply)
            if not again or turn == self.tries:
                return reply
            # Without holding a place: others may go on meanwhile.
            await asyncio.sleep(random.uniform(0, self.first_wait * 2**turn))
        raise AssertionError

    async def _wait_turn(self) -> None:
        async with self._pace:
            await asyncio.sleep(max(0.0, self._next - time.monotonic()))
            self._next = time.monotonic() + self.spacing

    def _judge(self, reply: Reply) -> bool:
        """Whether asking again now can help. Notes a pause of the whole source."""
        if reply.status in (401, 403):
            self.catalogue.pause(self.source, now() + LONGEST, 1)
            return False
        if reply.status in (429, 503):
            _, failures = self.catalogue.paused_until(self.source)
            wait = retry_after(reply.headers.get("retry-after"), now())
            own = min(LONGEST, timedelta(minutes=1) * 2 ** min(failures, 6))
            self.catalogue.pause(self.source, now() + max(wait or own, own), failures + 1)
            return False
        if reply.status == 200:
            self.catalogue.pause(self.source, None, 0)
        return reply.status is None or reply.status >= 500

    async def _once(self, url: str, headers: Mapping[str, str] | None) -> Reply:
        body = bytearray()
        try:
            async with (
                asyncio.timeout(self.deadline),
                self.http.stream(
                    "GET", url, headers={"User-Agent": AGENT, **(headers or {})}
                ) as answer,
            ):
                async for chunk in answer.aiter_bytes():
                    body += chunk
                    if len(body) > self.max_bytes:
                        return Reply(None, "", {}, b"", "too_large")
                media = answer.headers.get("content-type", "").split(";")[0].strip()
                return Reply(answer.status_code, media, dict(answer.headers), bytes(body))
        except TimeoutError:
            return Reply(None, "", {}, b"", "deadline")
        except httpx.TimeoutException:
            return Reply(None, "", {}, b"", "timeout")
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            return Reply(None, "", {}, b"", type(error).__name__)


def retry_after(text: str | None, at: datetime) -> timedelta | None:
    from email.utils import parsedate_to_datetime

    if text is None:
        return None
    try:
        if text.strip().isdecimal():
            wait = timedelta(seconds=min(int(text), 86400))
        else:
            wait = parsedate_to_datetime(text) - at
    except (ValueError, TypeError, OverflowError):
        return None
    return min(max(wait, timedelta(0)), timedelta(days=1))
