"""Shared start and stop of the long-running message processes."""

import logging
import signal
import time
from collections.abc import Callable

import psycopg
from psycopg import Connection

log = logging.getLogger("tenerife.database")

LONGEST_PAUSE = 30.0


def until_stopped(work: Callable[[list[bool]], None]) -> None:
    """``work`` must return soon after the list it gets is no longer empty."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stopping: list[bool] = []
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stopping.append(True))
    work(stopping)


def with_database(
    connect: Callable[[], Connection], work: Callable[[Connection], None], stopping: list[bool]
) -> None:
    """Do ``work`` until stopped, with a new connection whenever the database went away.

    ``work`` must be able to begin again at any point. Only errors that a repetition can
    cure are taken here. Anything else ends the program, visibly.
    """
    pause = 1.0
    while not stopping:
        began = time.monotonic()
        try:
            with connect() as connection:
                work(connection)
        except psycopg.OperationalError as error:
            if time.monotonic() - began > LONGEST_PAUSE:
                pause = 1.0  # it had worked for a while
            log.warning("database: %s, again in %.0f s", type(error).__name__, pause)
            deadline = time.monotonic() + pause
            while not stopping and time.monotonic() < deadline:
                time.sleep(0.2)
            pause = min(pause * 2, LONGEST_PAUSE)
