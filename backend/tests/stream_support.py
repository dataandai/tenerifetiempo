"""Controls for the real Kafka and Flink of compose.test.yaml. Never the development ones."""

import json
import subprocess
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from confluent_kafka import Consumer, TopicPartition
from psycopg import Connection

from tenerife.messaging import sink
from tenerife.messaging.contract import RESULT_TOPIC
from tenerife.storage import outbox

KAFKA = "127.0.0.1:59095"
FLINK = "http://127.0.0.1:58082"
JOB = "tenerife-raw-to-results"
COMPOSE = Path(__file__).parents[2] / "compose.test.yaml"


def compose(*arguments: str) -> str:
    return subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE), "--profile", "streaming", *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def ask(path: str, method: str = "GET", body: dict[str, Any] | None = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(FLINK + path, data, method=method)
    with urllib.request.urlopen(request, timeout=10) as answer:
        text = answer.read()
    return json.loads(text) if text else None


def wait(condition: Callable[[], Any], seconds: float = 60) -> Any:
    end = time.monotonic() + seconds
    while True:
        if found := condition():
            return found
        if time.monotonic() > end:
            raise TimeoutError("the condition did not come true")
        time.sleep(0.5)


def running_job() -> str | None:
    jobs = [
        job["jid"]
        for job in ask("/jobs/overview")["jobs"]
        if job["name"] == JOB and job["state"] == "RUNNING" and job["tasks"]["running"]
    ]
    return str(jobs[0]) if jobs else None


def checkpoint(job: str) -> dict[str, Any] | None:
    found = ask(f"/jobs/{job}/checkpoints")["latest"]["completed"]
    return None if found is None else dict(found)


def metric(job: str, name: str) -> dict[str, float]:
    """Sum over the subtasks, for every operator that has this metric."""
    result: dict[str, float] = {}
    for vertex in ask(f"/jobs/{job}")["vertices"]:
        base = f"/jobs/{job}/vertices/{vertex['id']}/subtasks/metrics"
        for item in ask(base):
            if item["id"].endswith(name):
                (value,) = ask(f"{base}?get={urllib.parse.quote(item['id'])}&agg=sum")
                result[item["id"]] = value["sum"]
    return result


@contextmanager
def job_stopped() -> Iterator[str]:
    """No job runs inside, and nobody restarts it. Yields the cancelled job's id."""
    compose("stop", "job")
    job = running_job()
    assert job
    try:
        ask(f"/jobs/{job}?mode=cancel", "PATCH")
        wait(lambda: running_job() is None)
        yield job
    finally:
        compose("start", "job")
        wait(running_job, 90)


def new_group() -> str:
    """A consumer group of this test alone, which starts at the present end."""
    group = f"test-{uuid4().hex}"
    config = {"bootstrap.servers": KAFKA, "group.id": group}
    probe = Consumer(config)
    partitions = [TopicPartition(RESULT_TOPIC, p) for p in range(3)]
    ends = [
        TopicPartition(p.topic, p.partition, probe.get_watermark_offsets(p, timeout=10)[1])
        for p in partitions
    ]
    probe.commit(offsets=ends, asynchronous=False)
    probe.close()
    return group


def results_from_now() -> Consumer:
    return sink.consumer(KAFKA, new_group())


def drain(connection: Connection, source: Consumer, seconds: float = 60) -> None:
    """Run the sink until no stored response is unfinished."""

    def finished() -> bool:
        sink.step(connection, source, 0.5)
        waiting, incomplete = outbox.unfinished(connection)[:2]
        return waiting == incomplete == 0

    wait(finished, seconds)


def settle_down(connection: Connection, source: Consumer, quiet_polls: int = 6) -> None:
    """Also take the messages that follow after everything is complete already."""
    quiet = 0
    while quiet < quiet_polls:
        quiet = 0 if sink.step(connection, source, 0.5) else quiet + 1
