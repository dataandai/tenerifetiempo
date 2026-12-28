"""Local files by content, and a small database that says what they are.

A version is announced in two steps. First the checked file and its row are committed.
Only then is the clock read: ``local_ready_at`` is a time at which it could really be read.
That time and the message for others (``outbox``) appear in one transaction.
"""

import json
import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..snapshot import moment, sha256, stamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS object (
    sha256 TEXT PRIMARY KEY, bytes INTEGER NOT NULL, media TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS version (
    version_id INTEGER PRIMARY KEY,
    product TEXT NOT NULL, region TEXT NOT NULL,
    scan_start TEXT, scan_end TEXT,   -- NULL: not known, so never for a model
    provider_id TEXT NOT NULL,
    revision TEXT,                    -- the provider's own order, NULL: it has none
    sha256 TEXT NOT NULL REFERENCES object,
    use TEXT NOT NULL,
    issued_at TEXT,
    meta TEXT NOT NULL,
    local_ready_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS version_once ON version
    (product, region, coalesce(scan_end, ''), sha256, coalesce(revision, ''));
CREATE TABLE IF NOT EXISTS delivery (
    version_id INTEGER NOT NULL REFERENCES version, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY, version_id INTEGER NOT NULL UNIQUE REFERENCES version,
    key TEXT NOT NULL, event TEXT NOT NULL, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS attempt (
    at TEXT NOT NULL, source TEXT NOT NULL, product TEXT NOT NULL, asked_for TEXT NOT NULL,
    outcome TEXT NOT NULL, bytes INTEGER NOT NULL, seconds REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pause (
    source TEXT PRIMARY KEY, until TEXT NOT NULL, failures INTEGER NOT NULL
);
"""


@dataclass(frozen=True, slots=True)
class Raster:
    """What an adapter found out about one checked file."""

    product: str
    region: str
    scan_start: datetime | None
    scan_end: datetime | None
    provider_id: str
    revision: str | None
    media: str
    use: str
    issued_at: datetime | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Version:
    version_id: int
    product: str
    region: str
    scan_start: datetime | None
    scan_end: datetime | None
    provider_id: str
    revision: str | None
    sha256: str
    use: str
    issued_at: datetime | None
    local_ready_at: datetime | None
    meta: dict[str, Any]


def now() -> datetime:
    return datetime.now(UTC)


class Catalogue:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(folder / "catalogue.sqlite", isolation_level=None, timeout=30)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA synchronous = FULL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    # --- files

    def path(self, digest: str) -> Path:
        return self.folder / "objects" / digest[:2] / digest

    def _place(self, data: bytes) -> str:
        digest = sha256(data)
        target = self.path(digest)
        if target.exists() and sha256(target.read_bytes()) == digest:
            return digest
        target.parent.mkdir(parents=True, exist_ok=True)
        draft = target.with_name(f".draft-{uuid4().hex}")
        try:
            with open(draft, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            if sha256(draft.read_bytes()) != digest:
                raise OSError("the file was not written correctly")
            os.replace(draft, target)
        finally:
            draft.unlink(missing_ok=True)
        return digest

    def read(self, digest: str) -> bytes:
        """Refuses a file that is not what its name says."""
        data = self.path(digest).read_bytes()
        if sha256(data) != digest:
            raise OSError(f"object {digest} is damaged")
        return data

    # --- versions

    def add(self, raster: Raster, data: bytes) -> tuple[int, bool]:
        """The version, and whether it is new. The same file again is only one more delivery."""
        return self.add_all([(raster, data)])[0]

    def add_all(self, files: Sequence[tuple[Raster, bytes]]) -> list[tuple[int, bool]]:
        """All rows or none: what one scan brought must not be known by half."""
        digests = [self._place(data) for _, data in files]
        with self.transaction() as db:
            added = [
                self._insert(db, raster, digest, len(data))
                for (raster, data), digest in zip(files, digests, strict=True)
            ]
        for version_id, _ in added:
            self.announce(version_id)
        return added

    @staticmethod
    def _insert(db: sqlite3.Connection, raster: Raster, digest: str, size: int) -> tuple[int, bool]:
        end = stamp(raster.scan_end) or None
        db.execute(
            "INSERT INTO object VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            [digest, size, raster.media],
        )
        row = db.execute(
            "SELECT version_id FROM version WHERE (product, region, sha256) = (?, ?, ?)"
            " AND scan_end IS ? AND revision IS ?",
            [raster.product, raster.region, digest, end, raster.revision],
        ).fetchone()
        new = row is None
        if new:
            row = db.execute(
                "INSERT INTO version (product, region, scan_start, scan_end, provider_id,"
                " revision, sha256, use, issued_at, meta)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING version_id",
                [
                    raster.product,
                    raster.region,
                    stamp(raster.scan_start) or None,
                    end,
                    raster.provider_id,
                    raster.revision,
                    digest,
                    raster.use,
                    stamp(raster.issued_at) or None,
                    json.dumps(raster.meta, sort_keys=True, ensure_ascii=False),
                ],
            ).fetchone()
        found: int = row[0]
        db.execute("INSERT INTO delivery VALUES (?, ?)", [found, stamp(now())])
        return found, new

    def announce(self, version_id: int) -> bool:
        """After the commit of ``add``: from now on it is proven that it could be read."""
        version = self.get(version_id)
        if version.local_ready_at is not None:
            return False
        self.read(version.sha256)
        with self.transaction() as db:
            ready = now()
            changed = db.execute(
                "UPDATE version SET local_ready_at = ? WHERE version_id = ?"
                " AND local_ready_at IS NULL",
                [stamp(ready), version_id],
            ).rowcount
            if not changed:
                return False
            end = stamp(version.scan_end) or "unknown"
            provider = version.meta.get("provider", "")
            event = {
                "schema": 1,
                "object": version.sha256,
                "sha256": version.sha256,
                "provider_id": version.provider_id,
                "revision": version.revision,
                "scan_start": stamp(version.scan_start) or None,
                "scan_end": stamp(version.scan_end) or None,
                "issued_at": stamp(version.issued_at) or None,
                "local_ready_at": stamp(ready),
                "use": version.use,
                **{k: version.meta.get(k) for k in ("unit", "crs", "grid", "quality")},
            }
            db.execute(
                "INSERT INTO outbox (event_id, version_id, key, event) VALUES (?, ?, ?, ?)",
                [
                    str(uuid4()),
                    version_id,
                    f"{provider}/{version.product}/{version.region}/{end}",
                    json.dumps(event, sort_keys=True, ensure_ascii=False),
                ],
            )
        return True

    def get(self, version_id: int) -> Version:
        return self._versions("WHERE version_id = ?", [version_id])[0]

    def versions(self, product: str, region: str) -> list[Version]:
        return self._versions(
            "WHERE (product, region) = (?, ?) AND local_ready_at IS NOT NULL", [product, region]
        )

    def _versions(self, where: str, values: list[Any]) -> list[Version]:
        def at(text: str | None) -> datetime | None:
            return moment(text) if text else None

        return [
            Version(
                r[0],
                r[1],
                r[2],
                at(r[3]),
                at(r[4]),
                r[5],
                r[6],
                r[7],
                r[8],
                at(r[9]),
                at(r[10]),
                json.loads(r[11]),
            )  # fmt: skip
            for r in self._db.execute(
                "SELECT version_id, product, region, scan_start, scan_end, provider_id, revision,"
                f" sha256, use, issued_at, local_ready_at, meta FROM version {where}"
                " ORDER BY version_id",
                values,
            )
        ]

    # --- asking

    def tried(self, source: str, product: str, asked: str, outcome: str, size: int,
              seconds: float) -> None:  # fmt: skip
        with self.transaction() as db:
            db.execute(
                "INSERT INTO attempt VALUES (?, ?, ?, ?, ?, ?, ?)",
                [stamp(now()), source, product, asked, outcome, size, round(seconds, 3)],
            )

    def paused_until(self, source: str) -> tuple[datetime | None, int]:
        row = self._db.execute(
            "SELECT until, failures FROM pause WHERE source = ?", [source]
        ).fetchone()
        return (moment(row[0]), row[1]) if row else (None, 0)

    def pause(self, source: str, until: datetime | None, failures: int) -> None:
        """Kept here, so that a new start of the program does not forget it."""
        with self.transaction() as db:
            if until is None:
                db.execute("DELETE FROM pause WHERE source = ?", [source])
            else:
                db.execute(
                    "INSERT INTO pause VALUES (?, ?, ?) ON CONFLICT (source) DO UPDATE"
                    " SET until = excluded.until, failures = excluded.failures",
                    [source, stamp(until), failures],
                )

    # --- after a crash

    def reconcile(self) -> dict[str, list[str]]:
        """Finish what was interrupted, and name what does not fit. Deletes nothing."""
        waiting = [r[0] for r in self._db.execute(
            "SELECT version_id FROM version WHERE local_ready_at IS NULL ORDER BY version_id"
        )]  # fmt: skip
        known = {r[0] for r in self._db.execute("SELECT sha256 FROM object")}
        missing, damaged = [], []
        for digest in sorted(known):
            try:
                self.read(digest)
            except FileNotFoundError:
                missing.append(digest)
            except OSError:
                damaged.append(digest)
        bad = {*missing, *damaged}
        announced = [str(v) for v in waiting if self.get(v).sha256 not in bad and self.announce(v)]
        files = [p for p in (self.folder / "objects").rglob("*") if p.is_file()]
        return {
            "announced": announced,
            "missing": missing,
            "damaged": damaged,
            "orphans": sorted(
                p.name for p in files if p.name not in known and not p.name.startswith(".")
            ),
            "drafts": sorted(p.name for p in files if p.name.startswith(".draft-")),
        }

    def summary(self) -> dict[str, Any]:
        rows = self._db.execute(
            "SELECT product, count(DISTINCT version_id), count(*), min(scan_end), max(scan_end)"
            " FROM version JOIN delivery USING (version_id) GROUP BY product ORDER BY product"
        )
        outcomes = self._db.execute(
            "SELECT source, outcome, count(*), sum(bytes), round(max(seconds), 2) FROM attempt"
            " GROUP BY 1, 2 ORDER BY 1, 2"
        )
        size = self._db.execute("SELECT count(*), coalesce(sum(bytes), 0) FROM object").fetchone()
        return {
            "products": [
                dict(zip(("product", "versions", "deliveries", "first", "last"), r, strict=True))
                for r in rows
            ],
            "attempts": [
                dict(zip(("source", "outcome", "count", "bytes", "slowest"), r, strict=True))
                for r in outcomes
            ],
            "objects": {"count": size[0], "bytes": size[1]},
            "events_waiting": self._db.execute(
                "SELECT count(*) FROM outbox WHERE sent_at IS NULL"
            ).fetchone()[0],
        }
