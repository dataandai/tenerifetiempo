"""Shared start and stop of the long-running message processes."""

import logging
import signal
from collections.abc import Callable


def until_stopped(work: Callable[[list[bool]], None]) -> None:
    """``work`` must return soon after the list it gets is no longer empty."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stopping: list[bool] = []
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stopping.append(True))
    work(stopping)
