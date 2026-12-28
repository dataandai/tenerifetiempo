"""The same real responses with and without references, over the real Kafka and Flink.

    cd backend
    docker compose -f ../compose.test.yaml --profile streaming up -d --build --wait
    export PYTHONPATH="src;tests"
    .venv/Scripts/python.exe ../tools/m51c/bench_reuse.py prepare ../backups/FILE.dump
    .venv/Scripts/python.exe ../tools/m51c/bench_reuse.py run off       # then: run active
    .venv/Scripts/python.exe ../tools/m51c/bench_reuse.py after         # compare, restore, back
    .venv/Scripts/python.exe ../tools/m51c/bench_reuse.py clean

``prepare`` restores a backup into a container of its own and migrates it there, so it is a
rehearsal of the migration too. ``run`` lets the responses arrive in their original rounds of
ten minutes; a round begins when the one before is finished, as in life, only without the
waiting. ``run MODE backlog`` lets everything arrive at once. Nothing leaves this computer,
no provider is asked, the development database is not touched.
"""

import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from confluent_kafka import Consumer, TopicPartition
from stream_support import KAFKA, new_group, running_job, wait

from tenerife.messaging import relay, sink
from tenerife.messaging.contract import RAW_TOPIC
from tenerife.messaging.relay import KafkaSender
from tenerife.storage import dedup, outbox, replay
from tenerife.storage.epoch import renew
from tenerife.storage.ledger import connect
from tenerife.storage.reuse import Mode
from tenerife.storage.verify import verify

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/adapter"))
from bench import peak_mb  # noqa: E402

NAME, PORT = "tenerife-bench-postgres", 55435
SERVER = f"127.0.0.1:{PORT}"
TABLES = [
    "ledger.raw_body", "ledger.receipt", "ledger.source_row", "ledger.assertion",
    "ledger.decision", "ledger.decision_evidence", "ledger.reuse", "ledger.reuse_plan",
    "projection.anchor", "projection.observation", "queue.outbox",
]  # fmt: skip


def url(name: str, role: str = "tenerife_app") -> str:
    return f"postgresql://{role}:test-only@{SERVER}/{name}"


def docker(*arguments: str) -> str:
    done = subprocess.run(
        ["docker", *arguments], capture_output=True, text=True, encoding="utf-8",
        env=os.environ | {"MSYS_NO_PATHCONV": "1"},
    )  # fmt: skip
    if done.returncode:
        raise SystemExit(done.stderr[-2000:])
    return done.stdout


def admin(query: str) -> None:
    with psycopg.connect(url("postgres", "postgres"), autocommit=True) as c:
        c.execute(query)


def migrate(name: str, target: str = "head") -> float:
    config = Config("alembic.ini")
    config.attributes["url"] = url(name, "tenerife_owner")
    began = time.monotonic()
    command.upgrade(config, target)
    return time.monotonic() - began


def checked(name: str) -> tuple[int, float, dict]:
    summary: Counter[str] = Counter()
    began = time.monotonic()
    with connect(url(name)) as c:
        found = list(verify(c, summary))
    for finding in found[:5]:
        print("   ", finding)
    return len(found), time.monotonic() - began, dict(summary)


def prepare(dump: str) -> None:
    roles = (ROOT / "infra/postgres").as_posix()
    docker(
        *("run", "-d", "--name", NAME, "-p", f"{SERVER}:5432", "-m", "1g", "--shm-size", "256m"),
        *("-e", "POSTGRES_PASSWORD=test-only", "-e", "TENERIFE_OWNER_PASSWORD=test-only"),
        *("-e", "TENERIFE_APP_PASSWORD=test-only"),
        *("-v", f"{roles}:/docker-entrypoint-initdb.d:ro", "postgres:17.12"),
        *("-c", "track_io_timing=on"),
    )

    def ready() -> bool:
        try:
            psycopg.connect(url("tenerife", "postgres"), connect_timeout=2).close()
        except psycopg.OperationalError:
            return False
        return True

    wait(ready, 120)
    admin("CREATE DATABASE source OWNER tenerife_owner TEMPLATE template0")
    docker("cp", dump, f"{NAME}:/tmp/source.dump")
    began = time.monotonic()
    docker("exec", NAME, "pg_restore", "-U", "postgres", "-d", "source", "/tmp/source.dump")
    print(f"restore of the real backup: {time.monotonic() - began:.1f} s")
    with psycopg.connect(url("source", "postgres")) as c:
        before = facts(c)
    print(f"migration 0009 and 0010 on the real data: {migrate('source'):.1f} s")
    with psycopg.connect(url("source", "postgres")) as c:
        print("every older column the same:", facts(c) == before)
    count, took, summary = checked("source")
    print(f"verify: {count} differences, {took:.1f} s, {summary}")


def facts(c: psycopg.Connection) -> list[object]:
    return [
        c.execute(
            f"SELECT count(*), md5(string_agg(md5(t::text), '' ORDER BY {key})) FROM"
            f" (SELECT {columns} FROM {table}) t"
        ).fetchone()
        for table, columns, key in (
            ("ledger.source_row", "event_id, stream_id, outcome, assertion_id, content,"
             " recorded_at, route", "event_id"),
            ("ledger.assertion", "*", "assertion_id"),
            ("projection.observation", "*", "stream_id, observed_at"),
            ("queue.outbox", "*", "position"),
        )
    ]  # fmt: skip


def cpu(container: str) -> float:
    text = docker("exec", container, "cat", "/sys/fs/cgroup/cpu.stat")
    return int(text.split("usage_usec ")[1].split()[0]) / 1e6


def ends() -> dict[int, int]:
    probe = Consumer({"bootstrap.servers": KAFKA, "group.id": "bench-probe"})
    try:
        return {p: probe.get_watermark_offsets(TopicPartition(RAW_TOPIC, p), timeout=10)[1]
                for p in range(3)}  # fmt: skip
    finally:
        probe.close()


def run(mode: Mode, backlog: bool) -> None:
    name = f"bench_{mode.value}" + ("_backlog" if backlog else "")
    admin(f"CREATE DATABASE {name} OWNER tenerife_owner TEMPLATE template0")
    migrate(name)
    with connect(url(name, "tenerife_owner")) as owner:
        renew(owner, "bench")
        dedup.permit(owner, "benchmark on a copy")
    wait(running_job, 90)
    stopping: list[bool] = []
    failures: list[BaseException] = []
    group, sender = new_group(), KafkaSender(KAFKA)

    def working(loop) -> None:
        try:
            with connect(url(name)) as c:
                loop(c)
        except BaseException as error:
            failures.append(error)

    threads = [
        threading.Thread(target=working, args=(loop,))
        for loop in (
            lambda c: relay.run(c, sender, stopping, mode),
            lambda c: sink.run(c, lambda: sink.consumer(KAFKA, group), stopping),
        )
    ]
    containers = {
        "postgres": NAME, "kafka": "tenerife-test-kafka-1",
        "flink": "tenerife-test-taskmanager-1",
    }  # fmt: skip
    relay.IDLE_SECONDS = 0.05  # a round waits for the answer, not for the pause between looks
    with connect(url("source")) as source, connect(url(name)) as target:
        rounds: dict[int, list] = {}
        for receipt_id, at in source.execute(
            "SELECT o.receipt_id, r.received_at FROM queue.outbox o"
            " JOIN ledger.receipt r USING (receipt_id) ORDER BY o.position"
        ):
            rounds.setdefault(0 if backlog else int(at.timestamp() // 600), []).append(receipt_id)
        arrive(source, target, "raw_body", None)
        wal = target.execute("SELECT pg_current_wal_lsn()").fetchone()[0]
        used = {key: cpu(container) for key, container in containers.items()}
        first, process, began = ends(), time.process_time(), time.monotonic()
        for thread in threads:
            thread.start()
        for number, key in enumerate(sorted(rounds)):
            arrive(source, target, "receipt", rounds[key])
            end = time.monotonic() + 1800
            while (
                not failures
                and target.execute(
                    "SELECT EXISTS (SELECT FROM queue.outbox WHERE result IS NULL)"
                ).fetchone()[0]
            ):
                time.sleep(0.05)
                if time.monotonic() > end:
                    raise SystemExit(f"round {number}: {outbox.unfinished(target)}")
            if failures:
                raise failures[0]
        took, own_cpu = time.monotonic() - began, time.process_time() - process
        stopping.append(True)
        for thread in threads:
            thread.join()
        written = target.execute(
            "SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), %s)::bigint", [wal]
        ).fetchone()[0]
        beats = dict(target.execute("SELECT program, metrics FROM queue.heartbeat").fetchall())
        latency = target.execute(
            "SELECT percentile_cont(ARRAY[0.5, 0.95, 0.99]) WITHIN GROUP (ORDER BY"
            " extract(epoch FROM o.done_at - r.recorded_at))"
            " FROM queue.outbox o JOIN ledger.receipt r USING (receipt_id)"
        ).fetchone()[0]
        with connect(url(name, "postgres")) as owner:
            owner.execute("VACUUM ANALYZE")
        sizes = {
            table: target.execute(
                "SELECT pg_table_size(%s::text::regclass), pg_indexes_size(%s::text::regclass),"
                f" (SELECT count(*) FROM {table})",
                [table, table],
            ).fetchone()
            for table in TABLES
        }
        occurrences = target.execute(
            "SELECT (SELECT count(*) FROM ledger.source_row)"
            " + (SELECT coalesce(sum(cardinality(rows)), 0) FROM ledger.reuse WHERE active)"
        ).fetchone()[0]
        span = source.execute(
            "SELECT extract(epoch FROM max(received_at) - min(received_at)) / 3600"
            " FROM ledger.receipt"
        ).fetchone()[0]
        result = {
            "mode": name,
            "seconds": round(took, 1),
            "rounds": len(rounds),
            "hours_covered": round(float(span), 1),
            "occurrences": int(occurrences),
            "occurrences_per_second": round(int(occurrences) / took),
            "cpu_seconds": {"relay_and_sink": round(own_cpu, 1)}
            | {key: round(cpu(c) - used[key], 1) for key, c in containers.items()},
            "peak_mb_relay_and_sink": round(peak_mb()),
            "wal_bytes": written,
            "kafka_messages": sum(ends().values()) - sum(first.values()),
            "producer": beats["relay"],
            "sink": beats["sink"],
            "latency_seconds_p50_p95_p99": [round(float(x), 2) for x in latency],
            "table_index_bytes_rows": sizes,
            "dedup": dedup.status(target),
        }
    count, verify_took, summary = checked(name)
    result["verify"] = {"differences": count, "seconds": round(verify_took, 1), **summary}
    print(json.dumps(result, indent=1, default=str))
    (ROOT / "backups" / f"{name}.json").write_text(json.dumps(result, indent=1, default=str))


def arrive(source, target, table: str, receipts: list | None) -> None:
    """Bodies first and all at once, so that they are in neither measurement."""
    if table == "raw_body":
        jobs = [("ledger.raw_body", "sha256, body", "")]
    else:
        jobs = [
            ("ledger.receipt", "receipt_id, provider, url, started_at, received_at, http_status,"
             " failure, body_sha256", " WHERE receipt_id = ANY(%s)"),
            ("queue.outbox", "receipt_id, payload",
             " WHERE receipt_id = ANY(%s) ORDER BY position"),
        ]  # fmt: skip
    with target.transaction():
        for name, columns, where in jobs:
            with (
                source.cursor() as reader,
                target.cursor() as writer,
                reader.copy(
                    f"COPY (SELECT {columns} FROM {name}{where}) TO STDOUT",
                    [receipts] if where else None,
                ) as out,
                writer.copy(f"COPY {name} ({columns}) FROM STDIN") as into,
            ):
                for block in out:
                    into.write(block)


def after() -> None:
    with connect(url("bench_off")) as full, connect(url("bench_active")) as short:
        began = time.monotonic()
        report = replay.compare(full, short)
        print(f"compare off and active: same {report.same}, {time.monotonic() - began:.1f} s")
        for name, s in report.subjects.items():
            print(f"    {name}: {s.rows}, only in off {s.lost}, only in active {s.extra}")
        print(f"    {report.history}")
    for name in ("bench_off", "bench_active"):
        began = time.monotonic()
        docker("exec", NAME, "pg_dump", "-U", "postgres", "-Fc", "-f", f"/tmp/{name}", name)
        saved = time.monotonic() - began
        size = int(docker("exec", NAME, "stat", "-c", "%s", f"/tmp/{name}"))
        admin(f"CREATE DATABASE {name}_restored OWNER tenerife_owner TEMPLATE template0")
        began = time.monotonic()
        docker("exec", NAME, "pg_restore", "-U", "postgres", "-d", f"{name}_restored",
               f"/tmp/{name}")  # fmt: skip
        print(f"{name}: backup {saved:.1f} s, {size / 1e6:.1f} MB,"
              f" restore {time.monotonic() - began:.1f} s")  # fmt: skip
    count, took, summary = checked("bench_active_restored")
    print(f"restored active: verify {count} differences, {took:.1f} s, {summary}")
    with connect(url("bench_active")) as c, connect(url("bench_active_restored")) as copy:
        print("restored active: same meaning", replay.compare(c, copy).same)
        began = time.monotonic()
        print(f"expand: {dedup.expand(copy)} rows in {time.monotonic() - began:.1f} s")
    print(f"expanded: verify {checked('bench_active_restored')[0]} differences")


def main() -> None:
    match sys.argv[1:]:
        case ["prepare", dump]:
            prepare(dump)
        case ["run", mode, *rest]:
            run(Mode(mode), rest == ["backlog"])
        case ["after"]:
            after()
        case ["clean"]:
            docker("rm", "-f", "-v", NAME)
        case _:
            print(__doc__)


if __name__ == "__main__":
    main()
