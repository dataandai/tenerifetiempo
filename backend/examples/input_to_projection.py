"""Follow synthetic source rows from the response bytes to the projection.

    uv run python examples/input_to_projection.py

Writes only into the throwaway server of compose.test.yaml (migrate it first).
"""

from datetime import UTC, datetime
from pathlib import Path

from tenerife.providers.cabildo import parse_readings
from tenerife.storage.ledger import StreamKey, connect, record

URL = "postgresql://tenerife_app:test-only@127.0.0.1:55433/tenerife"
BODY = (
    Path(__file__).parents[1] / "tests" / "fixtures" / "cabildo_mixed.synthetic.json"
).read_bytes()
CORRECTED = BODY.replace(
    b'"observation_value":43.0,"validated_value":""',
    b'"observation_value":43.0,"validated_value":42.90',
)
KEY = StreamKey(
    "synthetic", "9999", "8888", "test", "air_temperature", "unknown", "synthetic-utc-v1"
)

with connect(URL) as connection:
    for receipt_id, body in (("r2", CORRECTED), ("r1", BODY), ("r2", CORRECTED)):
        parsed = parse_readings(
            body,
            receipt_id=receipt_id,
            station_id="9999",
            sensor_id="8888",
            unit="°C",
            time_basis=UTC,
            received_at=datetime(2026, 1, 16, 0, 2, tzinfo=UTC),
        )
        print(receipt_id, record(connection, KEY, parsed))
    print("\nevidence of 2026-01-15T00:30Z -> stored fact -> projection")
    for line in connection.execute(
        "SELECT r.event_id, a.assertion_id, a.status, a.value_text, a.unit,"
        "       o.seq, o.state, o.value_text"
        " FROM projection.observation o"
        " JOIN ledger.assertion a USING (stream_id, observed_at)"
        " JOIN ledger.source_row r USING (assertion_id)"
        " WHERE o.observed_at = '2026-01-15T00:30Z' ORDER BY r.event_id"
    ):
        print(*line, sep=" | ")
