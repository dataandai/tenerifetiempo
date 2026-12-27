"""Errors of the consumer, without a broker."""

from collections.abc import Callable
from typing import Any

import pytest
from confluent_kafka import KafkaError, KafkaException

from tenerife.messaging import sink


class Message:
    def __init__(self, error: KafkaError | None = None) -> None:
        self._error = error

    def error(self) -> KafkaError | None:
        return self._error


class Source:
    def __init__(self, *messages: Message, on_commit: KafkaError | None = None) -> None:
        self.messages, self.on_commit, self.log = list(messages), on_commit, list[str]()
        self.closed = False

    def consume(self, *_: object) -> list[Message]:
        return self.messages

    def close(self) -> None:
        self.closed = True

    def commit(self, **_: object) -> None:
        self.log.append("commit")
        if self.on_commit is not None:
            raise KafkaException(self.on_commit)


@pytest.fixture
def step(monkeypatch: pytest.MonkeyPatch) -> Callable[[Source], int]:
    def store(_: object, messages: list[Message]) -> None:
        current.log.append(f"store {len(messages)}")

    current: Any = None
    monkeypatch.setattr(sink, "store", store)

    def run(source: Source) -> int:
        nonlocal current
        current = source
        return sink.step(None, source)  # type: ignore[arg-type]

    return run


ERROR = KafkaError(KafkaError.NOT_COORDINATOR)


def test_an_error_does_not_lose_the_good_messages_beside_it(
    step: Callable[[Source], int],
) -> None:
    source = Source(Message(), Message(ERROR), Message())
    with pytest.raises(KafkaException):
        step(source)
    assert source.log == ["store 2", "commit"]


def test_only_an_error_means_nothing_to_acknowledge(step: Callable[[Source], int]) -> None:
    source = Source(Message(ERROR))
    with pytest.raises(KafkaException):
        step(source)
    assert source.log == []


@pytest.mark.parametrize("broken", [Source(Message(ERROR)), Source(Message(), on_commit=ERROR)])
def test_after_any_error_a_new_consumer_takes_over(
    broken: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopping: list[bool] = []
    good = Source(Message())
    opened = iter([broken, good])

    def store(_: object, messages: list[Message]) -> None:
        if messages is not None and broken.closed:
            stopping.append(True)

    monkeypatch.setattr(sink, "store", store)
    monkeypatch.setattr(sink, "RECONNECT_SECONDS", 0)
    monkeypatch.setattr(sink, "beat", lambda *_: None)
    sink.run(None, lambda: next(opened), stopping)  # type: ignore[arg-type, return-value]
    assert broken.closed and good.closed
    assert good.log == ["commit"]
