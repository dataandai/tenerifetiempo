"""The one place that tells how the system is. It must also notice silence."""

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from conftest import Database
from reuse_support import Line, allow, body, row

from tenerife import status
from tenerife.ingestion.verdict import Verdict
from tenerife.storage import pacing
from tenerife.storage.heartbeat import beat
from tenerife.storage.ledger import connect
from tenerife.storage.reuse import Mode

pytestmark = pytest.mark.db


def test_everything_asked_for_is_told(db: Database) -> None:
    allow(db.owner)
    line = Line(db.app, Mode.ACTIVE)
    pacing.register(line.c, "cabildo", {})
    for n in range(3):
        line.receive(body(row(0), row(10)), n)
        line.through()
    line.receive(body(row(0), row(20)), 3)
    beat(line.c, "relay", datetime.now(UTC), {"producer_latency": {"p50": 0.1}})
    found = status.collect(line.c, None, None, True)
    assert set(found["providers"]["cabildo"]) >= {
        "request_count", "success_count", "failure_count", "consecutive_failures",
        "last_success_at", "next_allowed_at", "circuit_state", "source_data_age_seconds",
    }  # fmt: skip
    assert found["programs"]["relay"]["producer_latency"] == {"p50": 0.1}
    assert found["messaging"]["pending_by_provider"]["cabildo"]["pending"] == 1
    assert set(found["dedup"]) >= {
        "unique_assertions", "reference_count", "correction_count", "conflict_count",
        "estimated_bytes_saved",
    }  # fmt: skip
    assert found["dedup"]["reference_count"] == 4
    assert found["dedup"]["active"]["dedup_ratio"] == 0.6667
    line.c.close()


def test_what_needs_a_person_is_named(db: Database) -> None:
    with connect(db.app) as c:
        pacing.register(c, "metar", {})
        assert status.collect(c, None, None, False)["attention"] == []
        pacing.note(c, "metar", Verdict("refused", fault=True, pause=timedelta(hours=1)))
        beat(c, "sink", datetime.now(UTC), {})
        beat(c, "verify", datetime.now(UTC), {"verification_failures": 2})
        c.execute("UPDATE queue.heartbeat SET beat_at = beat_at - interval '1 hour'")
        found = status.collect(c, "127.0.0.1:1", "http://127.0.0.1:1", False)["attention"]
        assert found == [
            "metar: open, refused",
            "sink: no sign of life for 3600 s",
            "verify found 2 differences",
            "consumer_lag: KafkaException",
            "flink: URLError",
        ]


def test_the_command_prints_json(db: Database) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "tenerife.status"],
        env={"TENERIFE_DATABASE_URL": db.app, "SYSTEMROOT": "C:\\Windows", "PYTHONUTF8": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["messaging"]["waiting"] == 0
