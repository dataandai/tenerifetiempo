"""Everything that can be measured about the running system, as one JSON object.

    python -m tenerife.status            # exit code 1 if something needs a person
    python -m tenerife.status --dedup    # with the counts of whole tables, slower

Needs TENERIFE_DATABASE_URL (app role). With TENERIFE_KAFKA also the lag of the sink, with
TENERIFE_FLINK (http://host:port) also the job. Read-only, asks no provider. What cannot be
reached is named under "attention", the rest is still told.
"""

import json
import os
import sys
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from confluent_kafka import Consumer, KafkaException, TopicPartition
from psycopg import Connection
from psycopg.rows import dict_row

from tenerife.messaging.contract import RESULT_TOPIC
from tenerife.messaging.sink import GROUP
from tenerife.storage import dedup, outbox
from tenerife.storage.ledger import connect

SILENT = 120  # seconds without a sign of life of a program that did not end
OLD = timedelta(hours=1)
JOB = "tenerife-raw-to-results"


def providers(connection: Connection) -> dict[str, Any]:
    with connection.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "SELECT provider, requests AS request_count, answers AS success_count,"
            " faults AS failure_count, failures AS consecutive_failures, circuit AS circuit_state,"
            " last_attempt_at, last_success_at, last_error,"
            " greatest(blocked_until, CASE WHEN isfinite(next_at) THEN next_at END)"
            "  AS next_allowed_at,"
            " (SELECT count(*) FROM queue.resource r WHERE r.provider = q.provider) AS addresses,"
            " (SELECT count(*) FROM queue.resource r WHERE r.provider = q.provider"
            "  AND r.failures > 0) AS addresses_failing,"
            " (SELECT extract(epoch FROM clock_timestamp() - max(h.latest_observed_at))::bigint"
            "  FROM projection.stream_head h JOIN ledger.stream s USING (stream_id)"
            "  WHERE s.provider = q.provider) AS source_data_age_seconds"
            " FROM queue.quota q ORDER BY provider"
        ).fetchall()
    return {row.pop("provider"): row for row in rows}


def programs(connection: Connection) -> dict[str, Any]:
    """What each program said last about itself. Durations in seconds."""
    return {
        program: {"started_at": started_at, "seconds_since_beat": age, **metrics}
        for program, started_at, age, metrics in connection.execute(
            "SELECT program, started_at,"
            " extract(epoch FROM clock_timestamp() - beat_at)::bigint, metrics"
            " FROM queue.heartbeat ORDER BY program"
        )
    }


def messaging(connection: Connection) -> dict[str, Any]:
    now = outbox.unfinished(connection)
    by_provider = {
        provider: {"pending": pending, "retry_count": int(tries), "oldest_seconds": oldest}
        for provider, pending, tries, oldest in connection.execute(
            "SELECT r.provider, count(*), sum(o.attempts),"
            " extract(epoch FROM clock_timestamp() - min(r.received_at))::bigint"
            " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
            " WHERE o.result IS NULL GROUP BY r.provider ORDER BY r.provider"
        )
    }
    rejected = connection.execute("SELECT count(*) FROM ledger.rejected_message").fetchone()
    assert rejected is not None
    return {
        "waiting": now.waiting,
        "sent_incomplete": now.incomplete,
        "postponed_count": now.postponed,
        "parked_count": now.parked,
        "rejected_count": rejected[0],
        "oldest_pending_receipt_age_seconds": now.oldest and round(now.oldest.total_seconds()),
        "last_sent_at": now.last_sent,
        "last_delivered_at": now.last_delivered,
        "pending_by_provider": by_provider,
    }


def sink_lag(servers: str, group: str = GROUP) -> dict[str, int | None]:
    """By partition of results.v1: written and not yet acknowledged by the sink."""
    probe = Consumer({"bootstrap.servers": servers, "group.id": group, "enable.auto.commit": False})
    try:
        topic = probe.list_topics(RESULT_TOPIC, timeout=5).topics[RESULT_TOPIC]
        asked = [TopicPartition(RESULT_TOPIC, number) for number in sorted(topic.partitions)]
        result: dict[str, int | None] = {}
        for found in probe.committed(asked, timeout=5):
            low, high = probe.get_watermark_offsets(found, timeout=5)
            at = found.offset if found.offset is not None and found.offset >= 0 else low
            result[str(found.partition)] = high - max(at, low)
        return result
    finally:
        probe.close()


def flink(address: str) -> dict[str, Any]:
    def ask(path: str) -> Any:
        with urllib.request.urlopen(address + path, timeout=5) as answer:
            return json.loads(answer.read())

    jobs = [job for job in ask("/jobs/overview")["jobs"] if job["name"] == JOB]
    running = [job for job in jobs if job["state"] == "RUNNING"]
    if not running:
        return {"state": jobs[0]["state"] if jobs else "none"}
    job = running[0]["jid"]
    checkpoints = ask(f"/jobs/{job}/checkpoints")
    last = checkpoints["latest"]["completed"] or {}
    operators = {}
    for vertex in ask(f"/jobs/{job}")["vertices"]:
        base = f"/jobs/{job}/vertices/{vertex['id']}"
        names = [item["id"] for item in ask(f"{base}/subtasks/metrics")]
        wanted = [
            name
            for name in names
            if name.endswith(
                ("records-lag-max", "backPressuredTimeMsPerSecond", "currentOutputWatermark")
            )
        ]
        found = ask(f"{base}/subtasks/metrics?get={','.join(wanted)}") if wanted else []
        operators[vertex["name"][:60]] = {item["id"]: item for item in found}
        for item in found:
            item.pop("id")
        marks = ask(f"{base}/watermarks")
        operators[vertex["name"][:60]]["watermarks"] = [mark["value"] for mark in marks]
    return {
        "state": "RUNNING",
        "job": job,
        "checkpoints_completed": checkpoints["counts"]["completed"],
        "checkpoints_failed": checkpoints["counts"]["failed"],
        "last_checkpoint_ms": last.get("end_to_end_duration"),
        "last_checkpoint_at": last.get("latest_ack_timestamp"),
        "operators": operators,
    }


def attention(found: dict[str, Any]) -> list[str]:
    problems = [
        f"{name}: {p['circuit_state']}, {p['last_error']}"
        for name, p in found["providers"].items()
        if p["circuit_state"] != "closed"
    ]
    problems += [
        f"{name}: no sign of life for {p['seconds_since_beat']} s"
        for name, p in found["programs"].items()
        if name != "verify" and p["seconds_since_beat"] > SILENT
    ]
    checked = found["programs"].get("verify")
    if checked and checked.get("verification_failures"):
        problems.append(f"verify found {checked['verification_failures']} differences")
    messages = found["messaging"]
    if messages["parked_count"]:
        problems.append(f"{messages['parked_count']} parked responses")
    if (messages["oldest_pending_receipt_age_seconds"] or 0) > OLD.total_seconds():
        problems.append("a response waits for more than an hour")
    if (state := found.get("flink", {}).get("state", "RUNNING")) != "RUNNING":
        problems.append(f"flink: {state}")
    return problems


def collect(
    connection: Connection, kafka: str | None, flink_url: str | None, tables: bool
) -> dict[str, Any]:
    found: dict[str, Any] = {
        "providers": providers(connection),
        "programs": programs(connection),
        "messaging": messaging(connection),
    }
    outside: dict[str, Callable[[], Any]] = {}
    if kafka:
        outside["consumer_lag"] = lambda: sink_lag(kafka)
    if flink_url:
        outside["flink"] = lambda: flink(flink_url)
    unreachable = []
    for name, ask in outside.items():
        try:
            found[name] = ask()
        except (OSError, KafkaException, KeyError, ValueError) as error:
            unreachable.append(f"{name}: {type(error).__name__}")
    if tables:
        found["dedup"] = dedup.status(connection)
    found["attention"] = attention(found) + unreachable
    return found


def _text(value: object) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


def main() -> int:
    if set(sys.argv[1:]) - {"--dedup"}:
        print(__doc__)
        return 2
    with connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
        found = collect(
            connection,
            os.environ.get("TENERIFE_KAFKA"),
            os.environ.get("TENERIFE_FLINK"),
            "--dedup" in sys.argv,
        )
    print(json.dumps(found, indent=2, default=_text, ensure_ascii=False))
    return 1 if found["attention"] else 0


if __name__ == "__main__":
    sys.exit(main())
