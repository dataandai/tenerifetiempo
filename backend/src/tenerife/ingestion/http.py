"""One HTTP attempt with hard limits. No retry and no database here."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx


@dataclass(frozen=True, slots=True)
class Limits:
    timeout_seconds: float = 10.0  # connect, read, write and pool, each
    deadline_seconds: float = 30.0  # the whole attempt, on the monotonic clock
    max_bytes: int = 5_000_000


@dataclass(frozen=True, slots=True)
class Attempt:
    """A complete response, or the reason why there is none."""

    url: str
    started_at: datetime
    received_at: datetime
    status: int | None = None
    body: bytes | None = None
    failure: str | None = None
    retry_after: str | None = None
    receipt_id: UUID = field(default_factory=uuid4)


async def fetch(
    client: httpx.AsyncClient,
    url: str,
    limits: Limits | None = None,
    headers: Mapping[str, str] | None = None,
) -> Attempt:
    limits = limits or Limits()
    started_at = datetime.now(UTC)
    try:
        async with asyncio.timeout(limits.deadline_seconds):
            async with client.stream(
                "GET", url, timeout=limits.timeout_seconds, headers=headers
            ) as response:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > limits.max_bytes:
                        return _failed(url, started_at, "too_large")
                return Attempt(
                    url,
                    started_at,
                    datetime.now(UTC),
                    response.status_code,
                    bytes(body),
                    retry_after=response.headers.get("Retry-After"),
                )
    except TimeoutError:
        return _failed(url, started_at, "deadline")
    except httpx.TimeoutException:
        return _failed(url, started_at, "timeout")
    except httpx.RequestError as error:  # connection lost, body cut short, bad encoding
        return _failed(url, started_at, type(error).__name__)


def _failed(url: str, started_at: datetime, failure: str) -> Attempt:
    return Attempt(url, started_at, datetime.now(UTC), failure=failure)
