"""Every db test gets its own fresh, migrated database on the throwaway server."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from tenerife.storage.epoch import renew
from tenerife.storage.ledger import connect

# compose.test.yaml. The password is not a secret: that server holds nothing.
SERVER = os.environ.get("TENERIFE_TEST_SERVER", "127.0.0.1:55433")
ADMIN_URL = f"postgresql://postgres:test-only@{SERVER}/postgres"


@dataclass(frozen=True)
class Database:
    name: str

    def url(self, role: str) -> str:
        return f"postgresql://{role}:test-only@{SERVER}/{self.name}"

    @property
    def app(self) -> str:
        return self.url("tenerife_app")

    @property
    def owner(self) -> str:
        return self.url("tenerife_owner")


def _create(name: str, template: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=5) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER tenerife_owner TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )


def _own_epoch(database: Database) -> None:
    """A copy of the template is a restored database, as far as the API can see."""
    with connect(database.owner) as owner:
        renew(owner, "test")


def _drop(name: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def migrated() -> Iterator[Database]:
    database = Database(f"test_template_{uuid4().hex}")
    _create(database.name, "template0")
    config = Config(Path(__file__).parents[1] / "alembic.ini")
    config.attributes["url"] = database.owner
    command.upgrade(config, "head")
    yield database
    _drop(database.name)


@pytest.fixture
def db(migrated: Database) -> Iterator[Database]:
    database = Database(f"test_{uuid4().hex}")
    _create(database.name, migrated.name)
    _own_epoch(database)
    yield database
    _drop(database.name)


@pytest.fixture
def other_db(migrated: Database) -> Iterator[Database]:
    database = Database(f"test_{uuid4().hex}")
    _create(database.name, migrated.name)
    _own_epoch(database)
    yield database
    _drop(database.name)
