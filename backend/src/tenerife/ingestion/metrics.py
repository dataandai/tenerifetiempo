"""Numbers of one running program. Written to queue.heartbeat, read by tenerife.status."""

import threading
from collections import deque
from typing import Any

SAMPLES = 1000


class Metrics:
    """Used from the event loop and from the database threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, float] = {}
        self._samples: dict[str, deque[float]] = {}

    def add(self, name: str, amount: float = 1) -> None:
        with self._lock:
            self._counts[name] = self._counts.get(name, 0) + amount

    def put(self, name: str, value: float) -> None:
        with self._lock:
            self._counts[name] = value

    def seen(self, name: str, seconds: float) -> None:
        with self._lock:
            self._samples.setdefault(name, deque(maxlen=SAMPLES)).append(seconds)

    def report(self) -> dict[str, Any]:
        """Counters, and p50, p95, p99 and maximum of the last thousand samples."""
        with self._lock:
            result: dict[str, Any] = dict(self._counts)
            samples = {name: sorted(values) for name, values in self._samples.items()}
        for name, values in samples.items():
            last = len(values) - 1
            result[name] = {
                "p50": round(values[last // 2], 4),
                "p95": round(values[round(last * 0.95)], 4),
                "p99": round(values[round(last * 0.99)], 4),
                "max": round(values[-1], 4),
                "samples": len(values),
            }
        return result
