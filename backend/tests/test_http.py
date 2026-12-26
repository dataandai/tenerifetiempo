"""One HTTP attempt against real sockets on this machine."""

import asyncio
import time

import httpx
import pytest
from simulator import Answer, drip, reply, simulator

from tenerife.ingestion.http import Attempt, Limits, fetch

FAST = Limits(timeout_seconds=0.5, deadline_seconds=1.0, max_bytes=1000)


def get(answer: Answer) -> Attempt:
    async def run(url: str) -> Attempt:
        async with httpx.AsyncClient() as client:
            return await fetch(client, url, FAST)

    with simulator() as source:
        source.answers["/x"] = answer
        return asyncio.run(run(f"{source.url}/x"))


@pytest.mark.parametrize("status", [200, 302, 404, 429, 500, 503])
def test_every_complete_answer_keeps_its_status_and_exact_bytes(status: int) -> None:
    attempt = get(reply(status, b"\x00\xff 22.80\n"))
    assert (attempt.status, attempt.body, attempt.failure) == (status, b"\x00\xff 22.80\n", None)
    assert attempt.started_at <= attempt.received_at


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (reply(200, b"half", declared=100), "RemoteProtocolError"),
        (reply(200, b"x" * 1001), "too_large"),
        (lambda request: time.sleep(0.8), "timeout"),
        (drip(b"x" * 100, 0.1), "deadline"),
    ],
    ids=["cut", "too large", "silent", "dripping"],
)
def test_an_incomplete_answer_is_a_failure_without_a_body(answer: Answer, failure: str) -> None:
    start = time.monotonic()
    attempt = get(answer)
    assert (attempt.status, attempt.body, attempt.failure) == (None, None, failure)
    assert time.monotonic() - start < 5


def test_refused_connection_is_a_failure() -> None:
    async def run() -> Attempt:
        async with httpx.AsyncClient() as client:
            return await fetch(client, "http://127.0.0.1:1/x", FAST)

    assert asyncio.run(run()).failure in {"ConnectError", "timeout"}


def test_cancellation_is_not_swallowed() -> None:
    async def run(url: str) -> None:
        async with httpx.AsyncClient() as client:
            task = asyncio.create_task(fetch(client, url, Limits()))
            await asyncio.sleep(0.2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    with simulator() as source:
        source.answers["/x"] = drip(b"x" * 20, 0.05)
        asyncio.run(run(f"{source.url}/x"))
