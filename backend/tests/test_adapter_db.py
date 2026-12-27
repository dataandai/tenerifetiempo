"""M5.1a: a response that no adapter may read is neither sent, stored nor closed."""

import json
from collections import Counter
from typing import Any
from uuid import UUID

import pytest
from conftest import Database
from psycopg import Connection
from test_collect_db import NOW, WORK, one
from test_integrity_db import Collecting, day, sent, status, store

from tenerife.ingestion.http import Attempt
from tenerife.messaging.relay import relay_next
from tenerife.providers import cabildo, registry
from tenerife.providers.base import UnknownAdapter
from tenerife.providers.registry import adapter_for
from tenerife.storage import outbox, read
from tenerife.storage.ledger import connect
from tenerife.storage.receipts import save
from tenerife.storage.verify import verify
from tenerife.trace import trace

STRANGE: list[tuple[str, dict[str, Any]]] = [
    ("aemet", {}),
    ("Cabildo", {}),
    ("", {}),
    ("aemet", {"adapter": "2"}),
    ("grafcan", {"adapter": "1"}),
    ("cabildo", {"adapter": "2"}),
    ("cabildo", {"adapter": ""}),
    ("cabildo", {"adapter": None}),
    ("cabildo", {"adapter": 1}),
    ("cabildo", {"adapter": ["1"]}),
]


def receive(c: Connection, provider: str, work: dict[str, Any], body: bytes) -> UUID:
    attempt = Attempt("http://synthetic/x", NOW, NOW, 200, body)
    save(c, provider, attempt, WORK | work)
    return attempt.receipt_id


@pytest.mark.parametrize(("provider", "work"), STRANGE)
def test_there_is_no_substitute(provider: str, work: dict[str, Any]) -> None:
    with pytest.raises(UnknownAdapter):
        adapter_for(provider, WORK | work)


@pytest.mark.parametrize("work", [{}, {"adapter": "1"}])
def test_old_work_without_a_version_is_cabildo_v1(work: dict[str, Any]) -> None:
    assert adapter_for("cabildo", WORK | work) is cabildo.V1


def test_a_new_provider_must_name_its_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(registry.ADAPTERS, ("aemet", "1"), cabildo.V1)
    assert adapter_for("aemet", WORK | {"adapter": "1"})
    with pytest.raises(UnknownAdapter):
        adapter_for("aemet", WORK)


@pytest.mark.db
@pytest.mark.parametrize(("provider", "work"), STRANGE)
# A complete, an empty and an unreadable body: none may be closed by the wrong reader.
@pytest.mark.parametrize("body", [day(3), day(0), b"<html>"], ids=["rows", "empty", "html"])
def test_an_unknown_adapter_stops_only_its_own_response(
    db: Database, provider: str, work: dict[str, Any], body: bytes
) -> None:
    with connect(db.app) as c:
        strange, good = receive(c, provider, work, body), receive(c, "cabildo", {}, day(3))
        broker = Collecting()
        for _ in range(4):
            relay_next(c, broker)
        assert {json.loads(v)["receipt_id"] for v in broker.sent} == {str(good)}
        now = outbox.unfinished(c)
        assert (now.parked, now.incomplete) == (1, 1)
        assert "no adapter" in one(
            c, f"SELECT last_error FROM queue.outbox WHERE receipt_id = '{strange}'"
        )
        # Even perfect messages, from whatever hand, do not get in. The others do.
        store(c, sent(strange, day(3)) + sent(good, day(3)))
        assert not outbox.settle(c, strange)
        assert (status(c, strange), status(c, good)) == (None, "delivered")
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 3
        assert one(c, "SELECT count(*) FROM ledger.rejected_message"
                      " WHERE reason LIKE 'no adapter%'") == 3  # fmt: skip
        (finding,) = verify(c, Counter())
        assert finding["receipt"] == str(strange) and "no adapter" in str(finding["problem"])


@pytest.mark.db
def test_the_response_is_not_lost_once_its_adapter_exists(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connect(db.app) as c:
        receipt = receive(c, "cabildo", {"adapter": "2"}, day(3))
        relay_next(c, Collecting())
        monkeypatch.setitem(registry.ADAPTERS, ("cabildo", "2"), cabildo.V1)
        assert outbox.release(c) == 1
        broker = Collecting()
        relay_next(c, broker)
        store(c, broker.sent)
        assert status(c, receipt) == "delivered"
        assert list(verify(c, Counter())) == []


@pytest.mark.db
def test_an_adapter_taken_away_is_noticed(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    with connect(db.app) as c, connect(db.app) as reader:
        read.snapshot_reads(reader)
        receipt = receive(c, "cabildo", {}, day(3))
        broker = Collecting()
        relay_next(c, broker)
        store(c, broker.sent)
        stream_id, at = c.execute(
            "SELECT stream_id, observed_at FROM projection.observation LIMIT 1"
        ).fetchone() or (0, NOW)
        assert trace(reader, stream_id, at)[1] == []
        monkeypatch.delitem(registry.ADAPTERS, ("cabildo", "1"))
        assert any("no adapter" in problem for problem in trace(reader, stream_id, at)[1])
        problems = [str(f["problem"]) for f in verify(c, Counter())]
        assert any("cannot be checked" in p for p in problems)
        assert status(c, receipt) == "delivered"  # what is stored stays as it is


@pytest.mark.db
def test_a_message_cannot_choose_its_reader(db: Database) -> None:
    with connect(db.app) as c:
        receipt = receive(c, "cabildo", {}, day(1))
        outbox.mark_sent(c, receipt)
        for name in ("provider", "adapter"):
            store(c, sent(receipt, day(1), **{name: "cabildo" if name == "provider" else "1"}))
        assert one(c, "SELECT count(*) FROM ledger.source_row") == 0
        store(c, sent(receipt, day(1)))
        assert status(c, receipt) == "delivered"
