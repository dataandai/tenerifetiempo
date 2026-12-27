"""The real way: relay -> Kafka -> Flink -> Kafka -> sink -> PostgreSQL.

docker compose -f compose.test.yaml --profile streaming up -d --build --wait
uv run pytest -m stream
"""

import json
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from confluent_kafka import Consumer, TopicPartition
from confluent_kafka.admin import AdminClient
from confluent_kafka.cimpl import NewTopic
from conftest import Database
from local_delivery import deliver_all
from psycopg import Connection
from stream_support import (
    KAFKA,
    ask,
    checkpoint,
    compose,
    drain,
    job_stopped,
    metric,
    new_group,
    results_from_now,
    running_job,
    settle_down,
    wait,
)
from test_providers import NOON, hour, network, report

from tenerife.domain.model import Row
from tenerife.ingestion.http import Attempt
from tenerife.messaging import relay, sink
from tenerife.messaging.contract import parse, raw_messages
from tenerife.messaging.relay import KafkaSender, relay_next
from tenerife.providers.cabildo import V1
from tenerife.storage import outbox, replay
from tenerife.storage.ledger import connect
from tenerife.storage.ledger import content as content_of
from tenerife.storage.rebuild import rebuild
from tenerife.storage.receipts import save
from tenerife.storage.verify import verify

pytestmark = pytest.mark.stream

T = datetime(2026, 1, 15, tzinfo=UTC)
RECEIVED = datetime(2026, 1, 16, 0, 2, tzinfo=UTC)
FIXTURE = (Path(__file__).parent / "fixtures" / "cabildo_mixed.synthetic.json").read_bytes()


@pytest.fixture
def source() -> Iterator[Consumer]:
    wait(running_job, 90)
    found = results_from_now()
    yield found
    found.close()


@pytest.fixture(scope="module")
def sender() -> KafkaSender:
    return KafkaSender(KAFKA)


# After a restart Flink may send the rows of earlier tests again. They are unknown here.
OWN_REJECTED = (
    "SELECT count(*) FROM ledger.rejected_message WHERE reason NOT LIKE 'unknown receipt%'"
)


def one(c: Connection, query: str, values: list[Any] | None = None) -> Any:
    found = c.execute(query, values).fetchone()
    assert found is not None
    return found[0] if len(found) == 1 else found


def body(rows: dict[int, str], station: str = "7", sensor: str = "668") -> bytes:
    """Ten-minute slot of the day -> the raw token."""
    values = ",".join(
        f'{{"observation_date":"{T + n * timedelta(minutes=10):%Y-%m-%dT%H:%M:%S}",'
        f'"observation_value":{text},"validated_value":""}}'
        for n, text in rows.items()
    )
    return (
        f'{{"readings":{{"id_weatherstation":{station},"sensors":'
        f'[{{"id_weatherstationsensor":{sensor},"values":[{values}]}}]}}}}'
    ).encode()


def receive(
    c: Connection, content: bytes, station: str = "7", sensor: str = "668"
) -> tuple[UUID, dict[str, str]]:
    attempt = Attempt("http://synthetic/x", RECEIVED, RECEIVED, 200, content)
    work = {"station": station, "sensor": sensor, "alias": "TEMP", "unit": "ºC"}
    save(c, "cabildo", attempt, work)
    return attempt.receipt_id, work


def send_all(c: Connection, sender: KafkaSender) -> None:
    while relay_next(c, sender) is not None:
        pass


def shown(c: Connection) -> list[tuple[Any, ...]]:
    """The business result, without local numbering."""
    return c.execute(
        "SELECT s.station, s.sensor, o.observed_at, o.state, o.value_text, o.unit"
        " FROM projection.observation o JOIN ledger.stream s USING (stream_id) ORDER BY 1, 2, 3"
    ).fetchall()


def test_the_real_way_gives_the_same_ledger_as_the_direct_one(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    mixed = FIXTURE.replace(b"9999", b"7").replace(b"8888", b"668")
    strange = body({100: "15.60"}).replace(b'"values":[', b'"values":[5,null,{},{"x":"\xc3\xb1"},')
    content = "SELECT event_id, outcome, content FROM ledger.source_row ORDER BY event_id"
    with connect(db.app) as c:
        for item in (mixed, strange):
            receive(c, item)
        send_all(c, sender)
        assert outbox.unfinished(c)[:2] == (0, 2)
        drain(c, source)
        rows, view = c.execute(content).fetchall(), shown(c)
        assert len(rows) == 9 + 5
        # Every row says which way it came, on both sides of Flink.
        routes = [r for (r,) in c.execute("SELECT route FROM ledger.source_row")]
        assert all(r.startswith("raw.v1/") and " results.v1/" in r for r in routes)
        jobs = c.execute(
            "SELECT o.payload, r.received_at, b.body, o.receipt_id FROM queue.outbox o"
            " JOIN ledger.receipt r USING (receipt_id) JOIN ledger.raw_body b"
            " ON b.sha256 = r.body_sha256 ORDER BY o.position"
        ).fetchall()
    # The same receipts again, without Kafka.
    direct: list[tuple[str, str]] = []
    for work, received_at, stored, receipt_id in jobs:
        parsed = parse(V1, work, stored, receipt_id, received_at)
        every: list[Row] = [*parsed.rows, *parsed.missing, *parsed.quarantined]
        direct += [(row.event_id, content_of(row)) for row in every]
    assert sorted(direct) == [(event_id, text) for event_id, _, text in rows]
    assert ("raw", "15.60", "ºC") in [row[3:] for row in view]


def test_one_answer_with_many_streams_goes_the_real_way(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    """AEMET, METAR and air quality beside the Cabildo, through the unchanged Flink job."""
    work = {"adapter": "1"}
    now = datetime(2026, 1, 15, 12, 40, tzinfo=UTC)
    air_rows = [
        (1, 83, NOON, 15.6, "T"),
        (43, 83, NOON, None, "N"),
        (43, 83, "2025-07-15T12:00:00", 9.0, "T"),
    ]
    answers = [
        (
            "aemet",
            work | {"station": "C430E"},
            f"[{hour(rest=',"ta":4.20,"hr":null,"prec":0.0')}]".encode("latin-1"),
        ),
        ("metar", work, json.dumps([report({"wdir": "VRB"}), report({}, "GCTS")]).encode()),
        ("air", work, network(*air_rows).encode()),
    ]
    with connect(db.app) as c:
        for provider, names, content in answers:
            save(c, provider, Attempt("http://synthetic/x", now, now, 200, content), names)
        receive(c, body({0: "1.0"}))
        send_all(c, sender)
        drain(c, source)
        assert one(c, "SELECT count(*) FROM queue.outbox WHERE result = 'delivered'") == 4
        assert one(c, OWN_REJECTED) == 0
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 3 + 6 + 3 + 1
        found = c.execute(
            "SELECT s.provider, s.station, s.measurement, o.value_text, o.unit"
            " FROM projection.observation o JOIN ledger.stream s USING (stream_id)"
            " ORDER BY 1, 2, 3"
        ).fetchall()
        assert found == [
            ("aemet", "C430E", "RAIN_1H", "0.0", "mm"),
            ("aemet", "C430E", "TEMP", "4.20", "°C"),
            ("air", "1", "TEMP", "15.6", "°C"),
            ("cabildo", "7", "TEMP", "1.0", "ºC"),
            ("metar", "GCTS", "TEMP", "14", "°C"),
            ("metar", "GCTS", "WDR", "120", "°"),
            ("metar", "GCTS", "WSP", "11", "kt"),
            ("metar", "GCXO", "TEMP", "14", "°C"),
            ("metar", "GCXO", "WSP", "11", "kt"),
        ]
        assert list(verify(c, Counter())) == []


def test_a_nine_day_response_fits_the_topic(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    """The size limit of a topic is for a whole batch of messages, not for one."""
    with connect(db.app) as c:
        receive(c, body({n: "1.5" for n in range(-1296, 1)}))
        send_all(c, sender)
        drain(c, source)
        assert one(c, "SELECT count(*) FROM projection.observation") == 1297


def test_garbage_in_the_topic_is_kept_as_rejected_and_stops_nothing(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    with connect(db.app) as c:
        receipt_id, work = receive(c, body({n: str(n) for n in range(3)}))
        (key, good), *_ = raw_messages(V1, work, body({0: "1"}), uuid4(), RECEIVED)
        no_field = json.loads(good)
        del no_field["unit"]
        other = json.loads(good) | {"schema": "2"}
        garbage = [b"<html>", b"\xff\xfe", b"", b"[1]", b"{}"]
        garbage += [json.dumps(no_field).encode(), json.dumps(other).encode()]
        sender.send([(key, value) for value in garbage])
        send_all(c, sender)
        drain(c, source)
        settle_down(c, source)
        reasons = [
            reason
            for (reason,) in c.execute(
                "SELECT reason FROM ledger.rejected_message WHERE reason LIKE 'flink%'"
                ' ORDER BY partition, "offset"'
            )
        ]
        assert reasons == ["flink: not_json"] * 4 + [
            "flink: schema_unsupported",
            "flink: field_missing",
            "flink: schema_unsupported",
        ]
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 3
        assert receipt_id


def test_a_row_whose_response_is_not_stored_here_is_rejected(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    work = {"station": "7", "sensor": "668", "alias": "TEMP", "unit": "ºC"}
    stranger = uuid4()
    with connect(db.app) as c:
        receive(c, body({0: "1.0"}))
        sender.send(list(raw_messages(V1, work, body({1: "9.9"}), stranger, RECEIVED)))
        send_all(c, sender)
        drain(c, source)
        settle_down(c, source)
        assert [row[4] for row in shown(c)] == ["1.0"]
        assert (
            one(
                c,
                "SELECT count(*) FROM ledger.rejected_message WHERE reason = %s",
                [f"unknown receipt {stranger}"],
            )
            == 1
        )


# --- T11 ----------------------------------------------------------------------


def test_relay_dies_after_the_acknowledgement_and_sends_again(
    db: Database, source: Consumer, sender: KafkaSender, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object) -> None:
        raise RuntimeError("stopped here")

    with connect(db.app) as c:
        receive(c, body({n: f"{n}.0" for n in range(20)}))
        with monkeypatch.context() as patch:
            patch.setattr(outbox, "mark_sent", crash)
            with pytest.raises(RuntimeError):
                relay_next(c, sender)
        assert outbox.unfinished(c)[:2] == (1, 0)
        send_all(c, sender)
        drain(c, source)
        settle_down(c, source)
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 20
        assert one(c, "SELECT count(*) FROM ledger.decision") == 20
        assert one(c, "SELECT count(*) FROM ledger.anomaly") == 0


def test_the_same_event_with_other_content_is_an_incident(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    with connect(db.app) as c:
        receipt_id, work = receive(c, body({0: "22.6"}))
        send_all(c, sender)
        drain(c, source)
        sender.send(list(raw_messages(V1, work, body({0: "99.9"}), receipt_id, RECEIVED)))
        wait(lambda: sink.step(c, source))
        assert one(c, "SELECT reason FROM ledger.rejected_message WHERE reason LIKE 'not what%'")
        assert [row[4] for row in shown(c)] == ["22.6"]


# --- T12 ----------------------------------------------------------------------


@pytest.mark.parametrize("point", ["before_commit", "before_ack"])
def test_a_killed_sink_loses_and_doubles_nothing(
    db: Database, source: Consumer, sender: KafkaSender, point: str
) -> None:
    group = new_group()
    with connect(db.app) as c:
        receive(c, body({n: f"{n}.0" for n in range(20)}))
        send_all(c, sender)
        with subprocess.Popen(
            [sys.executable, Path(__file__).parent / "crash_sink.py", db.app, KAFKA, group, point],
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            assert child.stdout is not None
            assert child.stdout.readline().strip() == "READY"
            child.kill()
        expected = {"before_commit": 0, "before_ack": 20}[point]
        assert one(c, "SELECT count(*) FROM ledger.source_row") == expected
        again = sink.consumer(KAFKA, group)
        try:
            # The broker first has to notice that the old member is gone.
            seen = wait(lambda: sink.step(c, again), 90)
            assert seen > 0
            drain(c, again)
            settle_down(c, again)
        finally:
            again.close()
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 20
        assert one(c, "SELECT count(*) FROM ledger.decision") == 20
        assert one(c, "SELECT count(*) FROM ledger.anomaly") == 0


# --- T13 ----------------------------------------------------------------------


def test_backlog_and_an_old_checkpoint_give_the_same_result(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    with connect(db.app) as c:
        job = wait(running_job)
        receive(c, body({n: "1.5" for n in range(10)}))
        old = checkpoint(job)
        send_all(c, sender)
        drain(c, source)
        first = shown(c)
        # Restart from a checkpoint that does not know these messages were read.
        wait(lambda: (found := checkpoint(job)) and old and found["id"] > old["id"] + 1)
        with job_stopped():
            receive(c, body({n: "2.5" for n in range(10, 20)}))
            send_all(c, sender)
            assert old
            # Stopped: the sent rows pile up in Kafka and nothing arrives.
            assert sum(sink.step(c, source, 1.0) for _ in range(5)) == 0
            assert outbox.unfinished(c)[:2] == (0, 1)
            compose(
                "exec", "-T", "jobmanager", "sh", "/opt/tenerife/submit.sh", "from",
                old["external_path"].removeprefix("file:"),
            )  # fmt: skip
            restored = wait(running_job, 90)
            found = ask(f"/jobs/{restored}/checkpoints")["latest"]["restored"]
            assert found["id"] == old["id"]
        drain(c, source)
        settle_down(c, source)
        assert shown(c)[:10] == first
        assert len(shown(c)) == 20
        assert one(c, "SELECT count(*) FROM ledger.decision") == 20


def test_a_validation_behind_the_watermark_reaches_the_ledger(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    """Also with two silent partitions: one key uses only one of the three."""
    with connect(db.app) as c:
        job = wait(running_job)
        # The watermark follows the slowest partition. The two others hold it back
        # until they count as idle ('scan.watermark.idle-timeout' in job.sql).
        time.sleep(32)
        receive(c, body({n: "1.5" for n in range(100)}))
        send_all(c, sender)
        drain(c, source)
        # Watermarks are sent periodically, not with every message.
        time.sleep(1)
        before = metric(job, ".numRecordsOut") or metric(job, "numRecordsOut")
        late = body({3: "1.5"}).replace(b'"validated_value":""', b'"validated_value":1.7')
        receipt_id, _ = receive(c, late)
        send_all(c, sender)
        drain(c, source)
        state, text, route = one(
            c,
            "SELECT o.state, o.value_text, e.route"
            " FROM projection.observation o, ledger.source_row e"
            " WHERE o.observed_at = %s AND e.event_id LIKE %s",
            [T + timedelta(minutes=30), f"{receipt_id}/%"],
        )
        assert (state, text) == ("validated", "1.7")
        assert route.endswith(" late")

        def counted() -> bool:
            after = metric(job, ".numRecordsOut") or metric(job, "numRecordsOut")
            return any(after[name] > before.get(name, 0) for name in after)

        assert wait(counted, 30)


def test_a_second_sink_takes_over_partitions_without_loss_or_double_effect(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    group = new_group()
    stop = threading.Event()
    seen: dict[int, int] = {0: 0, 1: 0}
    failures: list[BaseException] = []

    def work(number: int) -> None:
        consumer = sink.consumer(KAFKA, group)
        try:
            with connect(db.app) as c:
                while not stop.is_set():
                    seen[number] += sink.step(c, consumer, 0.2)
        except BaseException as error:  # reported by the main thread
            failures.append(error)
        finally:
            consumer.close()

    stations = ["1", "2", "5", "7", "9", "10", "11", "12"]
    with connect(db.app) as c:
        threads = [threading.Thread(target=work, args=(n,)) for n in (0, 1)]
        threads[0].start()
        for round_ in range(6):
            for station in stations:
                receive(
                    c,
                    body({n: "1.5" for n in range(round_ * 20, round_ * 20 + 24)}, station),
                    station,
                )
            send_all(c, sender)
            if round_ == 1:
                threads[1].start()
            time.sleep(1)
        try:
            wait(lambda: failures or outbox.unfinished(c)[:2] == (0, 0), 90)
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        assert failures == []
        assert all(seen.values())  # both of them really worked
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 6 * 8 * 24
        assert one(c, "SELECT count(*) FROM ledger.decision") == 8 * (5 * 20 + 24)
        assert one(c, "SELECT count(*) FROM ledger.anomaly") == 0


@pytest.mark.parametrize("service", ["taskmanager", "jobmanager", "kafka"])
def test_a_killed_service_loses_and_doubles_nothing(
    db: Database, sender: KafkaSender, service: str
) -> None:
    """With the loops of the real relay and sink processes, not with single steps."""
    receipts, rows = 30, 40
    wait(running_job, 90)
    group = new_group()
    failures: list[BaseException] = []
    stopping: list[bool] = []

    def working(loop: Callable[[Connection], None]) -> None:
        try:
            with connect(db.app) as other:
                loop(other)
        except BaseException as error:
            failures.append(error)

    loops: list[Callable[[Connection], None]] = [
        lambda c: relay.run(c, sender, stopping),
        lambda c: sink.run(c, lambda: sink.consumer(KAFKA, group), stopping),
    ]
    threads = [threading.Thread(target=working, args=(loop,)) for loop in loops]
    with connect(db.app) as c:
        for thread in threads:
            thread.start()
        try:
            for n in range(receipts):
                if n == receipts // 2:
                    compose("kill", service)
                receive(c, body({(n + m) % 144: "1.5" for m in range(rows)}))
                if n == receipts // 2:
                    time.sleep(3)
                    stuck = outbox.unfinished(c)[:2]
                    compose("start", service)
                time.sleep(0.2)
            wait(lambda: failures or outbox.unfinished(c)[:2] == (0, 0), 150)
            time.sleep(3)  # repeats may still arrive
        finally:
            stopping.append(True)
            for thread in threads:
                thread.join()
        assert failures == []
        # The JobManager only supervises: without it the running task goes on for a while.
        assert stuck != (0, 0) or service == "jobmanager"
        assert one(c, "SELECT count(*) FROM ledger.source_row") == receipts * rows
        assert one(c, "SELECT count(*) FROM ledger.decision") == receipts + rows - 1
        assert one(c, "SELECT count(*) FROM ledger.anomaly") == 0
        assert one(c, OWN_REJECTED) == 0
    wait(running_job, 90)


# --- T15 ----------------------------------------------------------------------


def test_rows_lost_to_retention_are_noticed_and_come_back_from_postgres(
    db: Database, sender: KafkaSender
) -> None:
    """In a topic of its own: its messages are deleted before anybody reads them."""
    topic = f"test-retention-{uuid4().hex}"
    admin = AdminClient({"bootstrap.servers": KAFKA})
    admin.create_topics([NewTopic(topic, 1, 1)])[topic].result(20)
    lost = KafkaSender(KAFKA, topic)
    source = results_from_now()
    try:
        with connect(db.app) as c:
            receive(c, body({n: "1.5" for n in range(10)}))
            send_all(c, lost)
            end = TopicPartition(topic, 0, 10)
            admin.delete_records([end])[TopicPartition(topic, 0)].result(20)
            settle_down(c, source, 3)
            # Not silently skipped: the response stays open.
            waiting, incomplete, oldest = outbox.unfinished(c)[:3]
            assert (waiting, incomplete) == (0, 1) and oldest is not None
            assert outbox.resend(c, timedelta(hours=1)) == 0
            assert outbox.resend(c, timedelta(0)) == 1
            send_all(c, sender)
            drain(c, source)
            assert len(shown(c)) == 10
    finally:
        source.close()
        admin.delete_topics([topic])[topic].result(20)


def test_the_rebuilt_projection_agrees_after_the_real_way(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    with connect(db.app) as c:
        receive(c, body({0: "22.6", 1: "1.0"}))
        receive(c, body({0: "22.5", 1: "1.0"}))
        send_all(c, sender)
        drain(c, source)
        assert [row[3:5] for row in shown(c)] == [("conflict", None), ("raw", "1.0")]
        deliver_all(c)
    with connect(db.owner) as owner:
        assert rebuild(owner, "rebuilt") == {"stream_head": 0, "observation": 0}


def test_replay_in_another_database_gives_the_same_result(
    db: Database, other_db: Database, source: Consumer, sender: KafkaSender
) -> None:
    with connect(db.app) as c, connect(other_db.app) as copy:
        receive(c, FIXTURE.replace(b"9999", b"7").replace(b"8888", b"668"))
        receive(c, body({0: "22.6", 100: "1.0"}))
        receive(c, body({100: "1.1"}))
        deliver_all(c)
        assert replay.copy_input(c, copy)["queue.outbox"] == 3
        with pytest.raises(ValueError, match="not empty"):
            replay.copy_input(c, copy)
        assert replay.compare(c, copy).subjects["projection"].lost > 0
        send_all(copy, sender)
        drain(copy, source)
        report = replay.compare(c, copy)
        assert report.same, report
        assert {name: s.rows for name, s in report.subjects.items()} == {
            "responses": 3, "results": 3, "source rows": 12, "facts": 8,
            "projection": 6, "stream heads": 1,
        }  # fmt: skip
        copy.execute("UPDATE projection.observation SET value_text = '9' WHERE value_text = '37.0'")
        changed = replay.compare(c, copy)
        assert not changed.same
        assert (changed.subjects["projection"].lost, changed.subjects["projection"].extra) == (1, 1)


# --- M4.5 ---------------------------------------------------------------------


def test_only_the_stored_response_counts_after_the_real_way(
    db: Database, source: Consumer, sender: KafkaSender
) -> None:
    """A false number of rows and a false value first, then the real rows."""
    content = body({n: f"{n}.60" for n in range(144)})
    odd = body({0: "1.5"}).replace(b'"values":[', b'"values":[{"x":"\\ud800"},')
    with connect(db.app) as c:
        receipt_id, work = receive(c, content)
        receive(c, odd, "9")  # half a surrogate pair once stopped the relay
        short = [
            (key, json.dumps(json.loads(value) | {"rows": "100"}).encode())
            for key, value in raw_messages(V1, work, content, receipt_id, RECEIVED)
        ][:100]
        false = list(raw_messages(V1, work, body({0: "26.60"}), receipt_id, RECEIVED))
        sender.send(short + false)
        settle_down(c, source)
        assert shown(c) == []
        assert outbox.unfinished(c)[:2] == (2, 0)
        assert one(c, OWN_REJECTED) == 101
        send_all(c, sender)
        drain(c, source)
        assert [row[4] for row in shown(c) if row[0] == "7"] == [f"{n}.60" for n in range(144)]


def test_kafka_refuses_one_response_and_takes_the_next(db: Database) -> None:
    topic = f"test-small-{uuid4().hex}"
    admin = AdminClient({"bootstrap.servers": KAFKA})
    small = NewTopic(topic, 1, 1, config={"max.message.bytes": "2000"})
    admin.create_topics([small])[topic].result(20)
    try:
        sender = KafkaSender(KAFKA, topic)
        assert sender.reachable()
        assert not KafkaSender(KAFKA, "no-such-topic").reachable()
        with connect(db.app) as c:
            large = body({0: "1.5"}).replace(b'"validated_value":""', b'"x":"' + b"y" * 5000 + b'"')
            first, _ = receive(c, large)
            receive(c, body({0: "1.5"}, "9"), "9")
            send_all(c, sender)
            state = outbox.unfinished(c)
            assert (state.waiting, state.incomplete, state.postponed) == (1, 1, 1)
            assert "MSG_SIZE_TOO_LARGE" in one(
                c, "SELECT last_error FROM queue.outbox WHERE receipt_id = %s", [first]
            )
    finally:
        admin.delete_topics([topic])[topic].result(20)
