"""Prove that a backup of the development database comes back whole on an empty server.

    backend/.venv/Scripts/python.exe tools/restore/drill.py

Only reads the live database (container tenerife-postgres-1), which may go on collecting:
the dump and the checksums come from one snapshot. Everything else happens in a new
container with its own empty volume, removed at the end. The dump stays in backups/.
Exit code 0 only if every step agreed.
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient
from tenerife.api import create_app

ROOT = Path(__file__).resolve().parents[2]
LIVE, DRILL, PORT = "tenerife-postgres-1", "tenerife-restore-drill", 55434
IMAGE = "postgres:17.12"
SERVER = f"127.0.0.1:{PORT}"  # the password protects nothing, loopback only
OWNER = f"postgresql://tenerife_owner:test-only@{SERVER}/"
APP = f"postgresql://tenerife_app:test-only@{SERVER}/"
TABLES = (
    "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables"
    " WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1"
)
# Does not depend on the order of rows. Every column counts, as its exact text.
DIGEST = (
    "SELECT count(*) || ' ' || coalesce(sum(('x' || substr(h, 1, 16))::bit(64)::bigint::numeric"
    " + ('x' || substr(h, 17))::bit(64)::bigint::numeric * 3), 0)"
    " FROM (SELECT md5(t::text) AS h FROM {} t) x"
)
failed: list[str] = []


def run(*command: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT / "backend",
        env=os.environ | {"MSYS_NO_PATHCONV": "1"} | (env or {}),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def must(*command: str, env: dict[str, str] | None = None) -> str:
    done = run(*command, env=env)
    if done.returncode:
        raise SystemExit(f"{' '.join(command[:4])}: {done.stderr[-2000:]}")
    return done.stdout


def check(name: str, good: bool, said: object = "") -> None:
    print("OK  " if good else "FAIL", name, said, flush=True)
    if not good:
        failed.append(name)


class Session:
    """One psql inside a container, so no password of the live server is needed."""

    def __init__(self, container: str, database: str) -> None:
        self.process = subprocess.Popen(
            ["docker", "exec", "-i", container, "psql", "-qAtX", "-v", "ON_ERROR_STOP=1"]
            + ["-U", "postgres", "-d", database],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.ask("SET timezone = 'UTC'; SET search_path = pg_catalog")

    def ask(self, query: str) -> list[str]:
        assert self.process.stdin and self.process.stdout
        self.process.stdin.write(f"{query};\n\\echo END-OF-ANSWER\n")
        self.process.stdin.flush()
        lines: list[str] = []
        for line in self.process.stdout:
            if line == "END-OF-ANSWER\n":
                return lines
            lines.append(line.rstrip("\n"))
        raise SystemExit(f"psql ended at: {query[:100]}")

    def digests(self) -> dict[str, str]:
        return {table: self.ask(DIGEST.format(table))[0] for table in self.ask(TABLES)}

    def close(self) -> None:
        self.process.communicate("\\q\n")


def dump(path: Path) -> dict[str, str]:
    live = Session(LIVE, "tenerife")
    inside = f"/tmp/{path.name}"
    try:
        live.ask("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshot = live.ask("SELECT pg_export_snapshot()")[0]
        must(
            *("docker", "exec", LIVE, "pg_dump", "-U", "postgres", "-Fc"),
            *(f"--snapshot={snapshot}", "-f", inside, "tenerife"),
        )
        must("docker", "cp", f"{LIVE}:{inside}", str(path))
        return live.digests()
    finally:
        live.close()
        run("docker", "exec", LIVE, "rm", "-f", inside)


def start() -> None:
    roles = (ROOT / "infra" / "postgres").as_posix()
    # Fails if the name is taken: nothing that exists is reused or replaced.
    must(
        *("docker", "run", "-d", "--name", DRILL, "-p", f"{SERVER}:5432", "-m", "512m"),
        *("-e", "POSTGRES_PASSWORD=test-only", "-e", "TENERIFE_OWNER_PASSWORD=test-only"),
        *("-e", "TENERIFE_APP_PASSWORD=test-only"),
        *("-v", f"{roles}:/docker-entrypoint-initdb.d:ro", IMAGE),
    )


def wait() -> None:
    for _ in range(120):
        ready = run("docker", "exec", DRILL, "pg_isready", "-h", "127.0.0.1", "-d", "tenerife")
        if ready.returncode == 0:
            return
        time.sleep(0.5)
    raise SystemExit("the empty server did not start")


def schema(database: str) -> list[str]:
    text = must("docker", "exec", DRILL, "pg_dump", "-U", "postgres", "-s", database)
    # A random word of pg_dump, new at every run.
    return [line for line in text.splitlines() if not re.match(r"\\(un)?restrict ", line)]


def restored(path: Path, before: dict[str, str]) -> None:
    psql = ("docker", "exec", DRILL, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1")
    # A clean installation, to compare the structure with.
    must(*psql, "-c", "CREATE DATABASE clean OWNER tenerife_owner")
    must(
        sys.executable, "-m", "alembic", "upgrade", "head",
        env={"TENERIFE_MIGRATION_URL": OWNER + "clean"},
    )  # fmt: skip

    began = time.monotonic()
    must("docker", "cp", str(path), f"{DRILL}:/tmp/restore.dump")
    must(
        *("docker", "exec", DRILL, "pg_restore", "-U", "postgres", "--exit-on-error"),
        *("-d", "tenerife", "/tmp/restore.dump"),
    )
    print(f"     restored in {time.monotonic() - began:.1f} s", flush=True)

    check("structure and rights as in a clean installation", schema("clean") == schema("tenerife"))
    session = Session(DRILL, "tenerife")
    after = session.digests()
    session.close()
    different = sorted(t for t in before.keys() | after.keys() if before.get(t) != after.get(t))
    rows = sum(int(digest.split()[0]) for digest in after.values())
    check(
        "every table is identical", not different, different or f"{len(after)} tables, {rows} rows"
    )

    owner, app = {"TENERIFE_MIGRATION_URL": OWNER + "tenerife"}, APP + "tenerife"
    with TestClient(create_app(app, local_sources=True)) as api:
        address = "/api/v1/map/snapshot"
        check("the API refuses before a new epoch", api.get(address).status_code == 503)
        must(sys.executable, "-m", "tenerife.storage.epoch", f"drill: {path.name}", env=owner)
        answer = api.get(address)
        shown = sum(s["latest"] is not None for s in answer.json().get("stations", []))
        check("the API answers after it", answer.status_code == 200 and shown > 0, f"{shown} shown")

    for name, module, env in (
        ("ledger agrees with the stored answers", "verify", {"TENERIFE_DATABASE_URL": app}),
        ("projection rebuilt from the ledger", "rebuild", owner),
    ):
        arguments = ["drill"] if module == "rebuild" else []
        done = run(sys.executable, "-m", f"tenerife.storage.{module}", *arguments, env=env)
        said = (done.stdout or done.stderr).strip().splitlines()[-1:]
        check(name, done.returncode == 0, *said)

    # A new server has an empty Kafka: what was sent but not finished must be sent again.
    with psycopg.connect(OWNER + "tenerife") as connection:
        work = connection.execute(
            "SELECT (SELECT count(*) FROM queue.outbox WHERE result IS NULL),"
            " (SELECT json_object_agg(state, n) FROM"
            "  (SELECT state, count(*) AS n FROM queue.task GROUP BY 1) t)"
        ).fetchone()
    assert work is not None
    print(f"     unfinished answers: {work[0]}, tasks: {json.dumps(work[1])}")


def main() -> int:
    began = time.monotonic()
    path = ROOT / "backups" / f"drill-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.dump"
    path.parent.mkdir(exist_ok=True)
    start()
    try:
        before = dump(path)
        size = path.stat().st_size
        print(f"     dump and checksums in {time.monotonic() - began:.1f} s, {size} bytes")
        wait()
        restored(path, before)
    finally:
        run("docker", "rm", "-f", "-v", DRILL)  # only what start() made
    print(f"{'FAILED: ' + ', '.join(failed) if failed else 'all steps agreed'},"
          f" {time.monotonic() - began:.1f} s in all")  # fmt: skip
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
