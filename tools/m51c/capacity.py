"""Storage for 30, 90 and 365 days, calculated from measured parts. An estimate, not a measurement.

    python tools/m51c/capacity.py      # needs backups/bench_off.json and bench_active.json

Bytes for one row, reference, fact and response come from the two benchmark runs. How many
of them a day has was counted in the development database on 2026-12-27 (read-only). The
Cabildo's rows are the 1.9 million of the M5.0 capacity document.
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "backups"
off, active = (json.loads((HERE / f"bench_{m}.json").read_text()) for m in ("off", "active"))

# provider: rows, new facts, missing or refused rows, responses, stored bytes of bodies a day
DAY = {
    "cabildo": (1_900_000, 13_580, 585 * 12, 1409 * 6, 1.912e6 * 6),
    "aemet": (8092 * 12, 1588 * 3, 0, 136 * 6, 0.094e6 * 6),
    "air": (10848 * 12, 3610 * 24 // 18, 1314 * 12, 4 * 6, 0.570e6 * 6),
    "metar": (432 * 12, 240, 24 * 12, 24 * 6, 0.008e6 * 6),
}
rows, facts, gaps, responses, bodies = (sum(part) for part in zip(*DAY.values(), strict=True))


def each(run: dict, *tables: str) -> float:
    """Bytes with indexes, for one row of each of the tables."""
    found = (run["table_index_bytes_rows"][table] for table in tables)
    return sum((data + index) / max(count, 1) for data, index, count in found)


FACT = ("ledger.assertion", "ledger.decision", "ledger.decision_evidence", "projection.observation")
common = {
    "facts and view": facts * each(off, *FACT),
    "responses": responses * each(off, "ledger.receipt", "queue.outbox"),
    "original bodies": bodies,
}
full = facts + gaps
reuse = sum(active["table_index_bytes_rows"]["ledger.reuse"][:2])
days = {
    "off": common | {"rows": rows * each(off, "ledger.source_row")},
    "active": common | {
        "rows": full * each(active, "ledger.source_row"),
        "references": (rows - full) * reuse / active["dedup"]["reference_count"],
        "plans": responses * each(active, "ledger.reuse_plan"),
    },
}  # fmt: skip
fixed = {"off": 0.0, "active": 30 * facts * each(active, "projection.anchor")}
print(f"a day: {rows:,} rows, {facts:,} new facts, {gaps:,} gaps, {responses:,} responses")
for mode, parts in days.items():
    total = sum(parts.values())
    print(f"{mode}: {total / 1e6:.0f} MB a day,", {k: round(v / 1e6, 1) for k, v in parts.items()})
    print("   ", {n: f"{(n * total + fixed[mode]) / 1e9:.1f} GB" for n in (30, 90, 365)},
          f"with {fixed[mode] / 1e6:.0f} MB of anchors")  # fmt: skip
for mode, run in (("off", off), ("active", active)):
    print(f"{mode}: WAL {run['wal_bytes'] / run['occurrences']:.0f} bytes for each occurrence")
