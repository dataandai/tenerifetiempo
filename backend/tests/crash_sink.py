"""Child process: a real sink that stops at one point and waits to be killed."""

import sys
import time

from tenerife.messaging import sink
from tenerife.storage.ledger import connect

url, kafka, group, point = sys.argv[1:]


def hang(*_: object, **__: object) -> None:
    print("READY", flush=True)
    time.sleep(120)


connection = connect(url)
source = sink.consumer(kafka, group)
original = sink.store


def store(*arguments: object) -> None:
    if point == "before_commit":
        with connection.transaction():
            original(*arguments)  # type: ignore[arg-type]
            hang()
    original(*arguments)  # type: ignore[arg-type]
    hang()


sink.store = store  # type: ignore[assignment]
while True:
    sink.step(connection, source)
