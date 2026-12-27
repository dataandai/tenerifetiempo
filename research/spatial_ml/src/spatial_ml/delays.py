"""How soon is a measurement decided? From a snapshot that looks back from much later."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from .snapshot import Snapshot, SnapshotError, moment

LIMITS = (5, 10, 15, 20, 30, 45, 60)


def delays(snapshot: Snapshot, start: datetime, end: datetime, enough: int = 8) -> dict[str, Any]:
    """Of the measurements at start <= T < end, the share recorded within some minutes of T."""
    if snapshot.manifest["knowledge"] == "cutoff":
        raise SnapshotError("a snapshot cut at T+5 hides the late ones")
    rows = [
        r for r in snapshot.rows if r.recorded_at and start <= moment(r.t) < end and r.observed_at
    ]
    if not rows:
        raise SnapshotError("no measurement in this period")
    late = np.array(
        [(moment(r.recorded_at) - moment(r.observed_at)).total_seconds() / 60 for r in rows]
    )
    times = sorted({r.t for r in snapshot.rows if start <= moment(r.t) < end})
    known: defaultdict[int, Counter[str]] = defaultdict(Counter)
    for r in rows:
        for limit in LIMITS:
            if moment(r.recorded_at) <= moment(r.t) + timedelta(minutes=limit):
                known[limit][r.t] += 1
    return {
        "measurements": len(rows),
        "times": len(times),
        "minutes_from_measurement_to_record": {
            f"p{q}": round(float(np.quantile(late, q / 100)), 1) for q in (5, 25, 50, 75, 95, 99)
        },
        "by_minutes_after_t": {
            str(limit): {
                "share_of_measurements": round(sum(known[limit].values()) / len(rows), 3),
                "median_stations": float(np.median([known[limit][t] for t in times])),
                f"share_of_times_with_{enough}_stations": round(
                    sum(known[limit][t] >= enough for t in times) / len(times), 3
                ),
            }
            for limit in LIMITS
        },
    }
