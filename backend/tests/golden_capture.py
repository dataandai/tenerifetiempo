"""What the program does with fixed synthetic responses, as one JSON document.

    python tests/golden_capture.py tests/golden/cabildo_v1.json

The kept file was written by the code of commit b85b526, before the Cabildo adapter was
split off (M5.1a). Never write it again with newer code: then it would prove nothing.
Only entry points that both versions have are used: save, relay_next and sink.store.
Needs the throwaway server of compose.test.yaml. Expectations are not calculated here.
"""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg import Connection

from tenerife.ingestion.http import Attempt
from tenerife.messaging import sink
from tenerife.messaging.relay import relay_next
from tenerife.storage.receipts import save

RECEIVED = datetime(2026, 1, 16, 0, 2, 3, 456789, tzinfo=UTC)
WORK = {"station": "7", "sensor": "668", "alias": "TEMP", "unit": "ºC"}
FIXTURE = Path(__file__).parent / "fixtures" / "cabildo_mixed.synthetic.json"

# The final state by meaning: no local numbers, no processing times.
TABLES = {
    "streams": "SELECT provider, station, sensor, installation, measurement, statistic, time_rule"
    " FROM ledger.stream",
    "source rows": "SELECT e.event_id, s.station, s.sensor, s.measurement, e.outcome, e.content,"
    " e.route, a.observed_at, a.status, a.value_text, a.unit, a.revision FROM ledger.source_row e"
    " JOIN ledger.stream s USING (stream_id) LEFT JOIN ledger.assertion a USING (assertion_id)",
    "decisions": "SELECT s.station, s.sensor, s.measurement, d.observed_at, d.seq, d.state,"
    " d.value_text, d.unit, d.rule_version FROM ledger.decision d JOIN ledger.stream s"
    " USING (stream_id)",
    "evidence": "SELECT s.station, s.sensor, s.measurement, l.seq, a.observed_at, a.status,"
    " a.value_text FROM ledger.decision_evidence l JOIN ledger.stream s USING (stream_id)"
    " JOIN ledger.assertion a USING (assertion_id)",
    "projection": "SELECT s.station, s.sensor, s.measurement, o.observed_at, o.seq, o.state,"
    " o.value_text, o.unit FROM projection.observation o JOIN ledger.stream s USING (stream_id)",
    "heads": "SELECT s.station, s.sensor, s.measurement, h.seq, h.latest_observed_at"
    " FROM projection.stream_head h JOIN ledger.stream s USING (stream_id)",
    "outbox": "SELECT receipt_id, payload, result, detail, sent_at IS NOT NULL AS sent"
    " FROM queue.outbox",
    "rejected": 'SELECT partition, "offset", reason FROM ledger.rejected_message',
    "audits": "SELECT s.station, s.sensor, r.window_from, r.window_to, r.rule_version, r.before,"
    " r.after FROM ledger.reconciliation r JOIN ledger.stream s USING (stream_id)",
    "anomalies": "SELECT count(*) FROM ledger.anomaly",
}


def answer(*values: str, station: str = "7", sensor: str = "668") -> str:
    return (
        f'{{"readings":{{"id_weatherstation":{station},"sensors":'
        f'[{{"id_weatherstationsensor":{sensor},"values":[{",".join(values)}]}}]}}}}'
    )


def row(minute: int, observation: str, validated: str = '""') -> str:
    at = datetime(2026, 1, 15) + timedelta(minutes=minute)  # noqa: DTZ001
    return (
        f'{{"observation_date":"{at:%Y-%m-%dT%H:%M:%S}","observation_value":{observation},'
        f'"validated_value":{validated}}}'
    )


def dated(date: str, observation: str = "1.5") -> str:
    return f'{{"observation_date":{date},"observation_value":{observation}}}'


def cases() -> list[dict[str, Any]]:
    """name, body and work of every response, in the order they arrive."""
    mixed = FIXTURE.read_text("utf-8")
    numbers = ["22.60", "0", "0.0", "-0.0", "1.50e1", "-3", '"15.60"', "NaN", "Infinity", "true"]
    found: list[tuple[str, str, dict[str, str]]] = [
        ("mixed fixture", mixed.replace("9999", "7").replace("8888", "668"), {}),
        ("22.60", answer(row(20, "22.60")), {}),
        ("the same again", answer(row(20, "22.60")), {}),
        ("22.60 becomes 23.10", answer(row(20, "23.10")), {}),
        ("22.60 validated as 26.60", answer(row(20, "22.60", "26.60")), {}),
        ("numbers", answer(*(row(30 + 10 * n, text) for n, text in enumerate(numbers))), {}),
        (
            "missing",
            answer(row(200, '""'), row(210, "null", "null"), dated('"2026-01-15T03:40:00"', '""')),
            {},
        ),
        ("validated alone", answer(row(230, '""', "15.95")), {}),
        ("no value field", answer('{"observation_date":"2026-01-15T04:00:00"}'), {}),
        (
            "strange rows between good ones",
            answer(row(250, "1.5"), "5", "null", '"x"', "[1]", "{}", '{"x":"ñ"}', row(260, "2.5")),
            {},
        ),
        ("half a surrogate pair", answer(r'{"x":"\ud800"}', row(270, "3.5")), {}),
        (
            "bad times",
            answer(
                dated("1"),
                dated('"x"'),
                dated('"2026-01-15"'),
                dated('"2026-01-15T05:00:00Z"'),
                dated('"2026-13-15T05:00:00"'),
                dated('"2026-01-16T00:07:03"'),
                dated('"2026-01-16T00:07:04"'),
                dated('"' + "9" * 150 + '"'),
            ),
            {},
        ),
        ("huge row", answer(row(280, "1" * 10_050), row(290, "4.5")), {}),
        ("empty", answer(), {}),
        ("html", "<html>busy</html>", {}),
        ("cut off", answer(row(300, "1.5"))[:-9], {}),
        ("not utf-8", answer(row(300, "1.5")).replace("1.5", "\udcff"), {}),
        ("another station", answer(row(300, "1.5"), station="8"), {}),
        ("another sensor", answer(row(300, "1.5"), sensor="1"), {}),
        ("values not a list", answer().replace("[]}", "{}}"), {}),
        ("unknown clock", answer(row(300, "1.5"), "5", station="999"), {"station": "999"}),
        ("wind", answer(row(0, "3"), sensor="12"), {"sensor": "12", "alias": "WSP", "unit": ""}),
        (
            "audit of a whole day",
            answer(*(row(10 * n, f"{n % 30}.{n % 10}0") for n in range(144)), sensor="99"),
            {
                "sensor": "99",
                "audit_from": "2026-01-15T00:00:00+00:00",
                "audit_to": "2026-01-16T00:00:00+00:00",
            },
        ),
    ]
    return [
        {
            "name": name,
            "body": body,
            "work": WORK | work,
            "receipt_id": str(UUID(int=0x4000 << 64 | 8 << 60 | n)),
            "received_at": (RECEIVED + timedelta(seconds=n)).isoformat(),
        }
        for n, (name, body, work) in enumerate(found)
    ]


class Broker:
    def __init__(self) -> None:
        self.sent: list[tuple[bytes, bytes]] = []

    def send(self, messages: list[tuple[bytes, bytes]]) -> None:
        self.sent += messages

    def reachable(self) -> bool:
        return True


class Message:
    def __init__(self, value: bytes, offset: int) -> None:
        self._value, self._offset = value, offset

    def value(self) -> bytes:
        return self._value

    def topic(self) -> str:
        return "results.v1"

    def partition(self) -> int:
        return 0

    def offset(self) -> int:
        return self._offset


def flink(value: bytes, offset: int) -> bytes:
    """The verdict of streaming/job.sql on a message, written here a second time."""
    try:
        text = json.loads(value)["observation_date"]
        at = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S").isoformat()  # noqa: DTZ007
    except (ValueError, TypeError):
        at = None
    return json.dumps(
        {
            "rejected": None,
            "observed_at": at,
            "late": False,
            "raw_partition": 0,
            "raw_offset": offset,
            "message": value.decode(),
        }
    ).encode()


def capture(connection: Connection, given: list[dict[str, Any]]) -> dict[str, Any]:
    """Feed every case and write down what is sent and what is stored in the end."""
    messages: list[list[list[str]]] = []
    offset = 0
    for case in given:
        at = datetime.fromisoformat(case["received_at"])
        body = case["body"].encode("utf-8", "surrogateescape")
        attempt = Attempt(
            "http://synthetic/x", at, at, 200, body, receipt_id=UUID(case["receipt_id"])
        )
        save(connection, "cabildo", attempt, case["work"])
        broker = Broker()
        relay_next(connection, broker)
        messages.append([[key.decode(), value.decode()] for key, value in broker.sent])
        batch = []
        for _, value in broker.sent:
            # A damaged copy comes first. It must leave a reason and nothing else.
            for sent in (value.replace(b"observation_value", b"observation_valve"), value):
                batch.append(Message(flink(sent, offset), offset))
                offset += 1
        for start in range(0, len(batch), 50):
            sink.store(connection, batch[start : start + 50])  # type: ignore[arg-type]
    tables = {}
    for name, query in TABLES.items():
        rows = connection.execute(f'SELECT r::text COLLATE "C" FROM ({query}) r ORDER BY 1')
        tables[name] = [text for (text,) in rows]
    return {"cases": given, "messages": messages, "tables": tables}


def main() -> None:
    from alembic import command
    from alembic.config import Config
    from conftest import Database, _create, _drop

    from tenerife.storage.ledger import connect

    database = Database("golden_capture")
    _create(database.name, "template0")
    try:
        config = Config(
            str(Path(sys.modules["conftest"].__file__ or "").parents[1] / "alembic.ini")
        )
        config.attributes["url"] = database.owner
        command.upgrade(config, "head")
        with connect(database.app) as connection:
            found = capture(connection, cases())
    finally:
        _drop(database.name)
    with open(sys.argv[1], "w", encoding="ascii", newline="\n") as file:
        json.dump(found, file, indent=1)
        file.write("\n")


if __name__ == "__main__":
    main()
