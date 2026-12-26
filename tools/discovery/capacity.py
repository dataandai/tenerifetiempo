"""Storage and traffic for every source, under two ways of storing. No network, no database.

    python tools/discovery/capacity.py

Every constant below was measured on 2026-12-26 (review/M5.0-CAPACITY.md says how) unless its
comment says ESTIMATED. The totals are therefore ESTIMATED as a whole: rates times constants.
"""

from dataclasses import dataclass

# Development database, 183,233 received rows and 27,374 facts.
SOURCE_ROW = 440  # bytes of table and index for one received row
FACT = 701  # assertion, decision, evidence and projection of one new value
REQUEST = 1240  # receipt, outbox entry and task of one request
WAL = 1266  # per received row, over 63 seconds of normal work
KAFKA = 1096  # both topics, per row (R4)
DUMP_ROW, DUMP_FACT, DUMP_REQUEST = 21, 32, 190  # pg_dump -Fc, after its compression
KAFKA_DAYS = 7
MB = 1e6


@dataclass
class Source:
    name: str
    requests: int  # a day
    received: int  # values a day, with the repeated ones
    unique: int  # new values a day
    raw: float  # bytes a day on the wire, uncompressed
    stored: float  # bytes a day after compressing each answer by itself


SOURCES = [
    # 44 streams every 10 minutes and 51 every 30, on average 216 rows an answer.
    Source("cabildo (now)", 8784, 8784 * 216, 95 * 144, 8784 * 216 * 111, 8784 * 216 * 7.75),
    # 17 stations, two requests each, every 30 minutes; 187 measured fields, 12 hours an answer.
    Source("aemet", 34 * 48, 187 * 12 * 48, 187 * 24, 17 * 48 * 3387, 17 * 48 * 590),
    # 226 signals without NOX, 24 hours in one file. Small version file every 15 minutes.
    Source("air", 24 + 96, 226 * 24 * 24, 226 * 24, 24 * 2_145_367, 24 * 95_496),
    # 228 streams without the dew point, newest value only. Compressed size ESTIMATED as a third.
    Source("grafcan", 17 * 144, 228 * 144, 228 * 144, 17 * 144 * 1545, 17 * 144 * 515),
    # Two airports in one request every 10 minutes, two hours an answer, 6 values. ESTIMATED.
    Source("metar", 144, 144 * 2 * 4 * 6, 2 * 48 * 6, 144 * 5000, 144 * 800),
    # One original sample of each minute of 3471, asked every 15 minutes. ESTIMATED.
    Source("puertos 3471 (if allowed)", 96, 1440, 1440, 96 * 6000, 96 * 1500),
]


def as_now(s: Source) -> dict[str, float]:
    """Every received value becomes a Kafka message and a row, also the 100th copy."""
    return {
        "PostgreSQL": s.received * SOURCE_ROW + s.unique * FACT + s.requests * REQUEST + s.stored,
        "of it raw answers": s.stored,
        "WAL": s.received * WAL,
        "Kafka": s.received * KAFKA,
        "backup": s.received * DUMP_ROW
        + s.unique * DUMP_FACT
        + s.requests * DUMP_REQUEST
        + s.stored,
    }


def only_new(s: Source) -> dict[str, float]:
    """The answer is kept whole, but a row that says nothing new is not sent or stored again."""
    return {
        "PostgreSQL": s.unique * (SOURCE_ROW + FACT) + s.requests * REQUEST + s.stored,
        "of it raw answers": s.stored,
        "WAL": s.unique * WAL + 2 * s.requests * REQUEST + s.stored,
        "Kafka": s.unique * KAFKA,
        "backup": s.unique * (DUMP_ROW + DUMP_FACT) + s.requests * DUMP_REQUEST + s.stored,
    }


if __name__ == "__main__":
    for title, model in (("as now", as_now), ("only new rows", only_new)):
        print(f"\n{title}: MB a day")
        total: dict[str, float] = {}
        for s in SOURCES:
            cost = model(s)
            print(
                f"{s.name:26} requests {s.requests:5} received {s.received:9,} new {s.unique:6,}"
                f" wire {s.raw / MB:6.1f} | "
                + ", ".join(f"{k} {v / MB:.1f}" for k, v in cost.items())
            )
            for k, v in cost.items():
                total[k] = total.get(k, 0) + v
        print("all: " + ", ".join(f"{k} {v / MB:.1f}" for k, v in total.items()))
        for days in (1, 30, 90, 365):
            kept = min(days, KAFKA_DAYS) * total["Kafka"]
            print(
                f"  after {days:3} days, GB: PostgreSQL {days * total['PostgreSQL'] / 1e9:.2f},"
                f" raw answers {days * total['of it raw answers'] / 1e9:.2f},"
                f" Kafka {kept / 1e9:.2f}, WAL written {days * total['WAL'] / 1e9:.2f},"
                f" one full backup {days * total['backup'] / 1e9:.2f}"
            )
