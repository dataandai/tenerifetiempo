"""What references would have done with everything collected so far, on a copy.

    cd backend
    export PYTHONPATH="src;tests;../tools/m51c"
    .venv/Scripts/python.exe ../tools/m51c/on_copy.py ../backups/FILE.dump
    .venv/Scripts/python.exe ../tools/m51c/bench_reuse.py clean

Restores a backup into a container of its own, processes the same responses again in ACTIVE
mode in their original rounds of ten minutes, and compares with what the full way had stored.
Relay, decision, sink and ledger are the real ones. Kafka and Flink are replaced by the test's
copy of the job, so this says nothing about them: bench_reuse.py does.
"""

import json
import sys
import time

import bench_reuse
from bench_reuse import NAME, admin, arrive, checked, migrate, prepare, url
from psycopg.rows import scalar_row
from reuse_support import Line, allow

from tenerife.storage import dedup, replay
from tenerife.storage.epoch import renew
from tenerife.storage.ledger import connect
from tenerife.storage.reuse import Mode


def main(dump: str) -> None:
    # The verification of the source is part of the comparison below.
    bench_reuse.checked = lambda name: (0, 0.0, {"left to": "compare"})
    prepare(dump)
    admin("CREATE DATABASE copy_active OWNER tenerife_owner TEMPLATE template0")
    migrate("copy_active")
    with connect(url("copy_active", "tenerife_owner")) as owner:
        renew(owner, "copy")
    allow(url("copy_active", "tenerife_owner"))
    line = Line(url("copy_active"), Mode.ACTIVE)
    with connect(url("source")) as source:
        rounds: dict[int, list] = {}
        for receipt_id, at in source.execute(
            "SELECT o.receipt_id, r.received_at FROM queue.outbox o"
            " JOIN ledger.receipt r USING (receipt_id) ORDER BY o.position"
        ):
            rounds.setdefault(int(at.timestamp() // 600), []).append(receipt_id)
        arrive(source, line.c, "raw_body", None)
        failed = source.cursor(row_factory=scalar_row).execute(
            "SELECT receipt_id FROM ledger.receipt WHERE NOT EXISTS"
            " (SELECT FROM queue.outbox o WHERE o.receipt_id = receipt.receipt_id)"
        )
        arrive(source, line.c, "receipt", failed.fetchall())
        began = time.monotonic()
        for number, key in enumerate(sorted(rounds)):
            arrive(source, line.c, "receipt", rounds[key])
            line.through()
            if number % 20 == 0:
                print(f"round {number} of {len(rounds)}, {time.monotonic() - began:.0f} s,"
                      f" sent {line.sent}, unfinished {line.pending()}", flush=True)  # fmt: skip
        print(f"processed in {time.monotonic() - began:.0f} s, messages {line.sent}", flush=True)
        for name in ("source", "copy_active"):
            with connect(url(name, "postgres")) as owner:
                owner.execute("VACUUM ANALYZE")
                size = owner.execute("SELECT pg_database_size(current_database())").fetchone()
            print(f"{name}: {size[0] / 1e6:.0f} MB")
        print(json.dumps(dedup.status(line.c), indent=1), flush=True)
        began = time.monotonic()
        report = replay.compare(source, line.c)
        print(f"compare: same {report.same}, {time.monotonic() - began:.0f} s")
        for name, s in report.subjects.items():
            print(f"    {name}: {s.rows}, only in source {s.lost}, only in active {s.extra}")
            for example in s.examples:
                print(f"        {example[:300]}")
        print(f"    must be 0: {report.checks}")
        print(f"    may differ: {report.history}", flush=True)
    print("verify of the copy:", checked("copy_active"))
    print(f"container to remove: {NAME}")


main(sys.argv[1])
