"""python -m spatial_ml.rasters discover | ingest | file | status | reconcile | preview |
fixture | world | extract | replay | compare | trace"""

import argparse
import asyncio
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from .. import snapshot
from ..snapshot import SnapshotError, moment, read, stamp
from . import compare, extract, fit, fixture, grids, pictures, preview, store, timeline
from .catalogue import Catalogue, Raster, now
from .choice import settle
from .registry import PRODUCTS, SOURCES, require
from .web import Client, Paused


def client(catalogue: Catalogue, source: str, http: httpx.AsyncClient, **more: Any) -> Client:
    rules = SOURCES[source]
    return Client(catalogue, source, rules["spacing_seconds"], rules["concurrency"], http, **more)


async def discover(catalogue: Catalogue, http: httpx.AsyncClient, count: int) -> dict[str, Any]:
    """What the public list says of every numeric product: size, delay, gaps. No file."""
    asking = client(catalogue, "eumetsat-search", http)
    found: dict[str, Any] = {}
    for name, p in PRODUCTS.items():
        if "collection" not in p:
            continue
        repeat = timedelta(minutes=p["repeat_minutes"])
        reply = await asking.get(name, "list", store.search_url(p["collection"], count))
        try:
            # Where the one time given is the end already, nothing is added to it.
            length = timedelta(0) if p["nominal"] == "accumulation_end" else repeat
            found[name] = {"use": p["use"], **store.lags(store.entries(reply, length), repeat)}
        except pictures.Unusable as error:
            found[name] = {"use": p["use"], "failed": str(error)}
    return found


async def ingest_picture(
    catalogue: Catalogue, asking: Client, name: str, at: datetime
) -> dict[str, Any]:
    p = PRODUCTS[name]
    reply = await asking.get(name, stamp(at), pictures.wms_url(p["layer"], at))
    # Decoding is work for the processor, the loop goes on meanwhile.
    raster = await asyncio.to_thread(pictures.read_wms, reply, name, p, at)
    version, new = await asyncio.to_thread(_add, catalogue.folder, raster, reply.body)
    return {"version": version, "new": new, "single_colour": raster.meta["single_colour"]}


def _add(folder: Path, raster: Raster, body: bytes) -> tuple[int, bool]:
    own = Catalogue(folder)  # a database connection belongs to one thread
    try:
        return own.add(raster, body)
    finally:
        own.close()


async def ingest_store(catalogue: Catalogue, http: httpx.AsyncClient, name: str) -> dict[str, Any]:
    p = PRODUCTS[name]
    if "reader" not in p:
        raise store.Blocked(p.get("why_not_model", "no reader for it yet"))
    bearer = await store.token(http)  # first: without it not even the list is asked for
    repeat = timedelta(minutes=p["repeat_minutes"])
    asking = client(catalogue, "eumetsat-search", http)
    group = await store.newest(asking, name, p["collection"], repeat, now())
    asking = client(catalogue, "eumetsat-store", http)
    cuts = []
    with ProcessPoolExecutor(1) as pool:
        # All of them before the first is written down: a missing one leaves no half group.
        for entry in store.needed(group):
            body = await store.download(asking, name, p["collection"], entry, bearer)
            cuts.append(
                await asyncio.get_running_loop().run_in_executor(
                    pool, cut_file, name, body, entry["id"], entry["scan_start"],
                    entry["scan_end"], entry["revision"], entry["issued_at"],
                )
            )  # fmt: skip
    added = await asyncio.to_thread(add_group, catalogue.folder, cuts)
    end = group[0]["scan_end"]
    found = [v for v in catalogue.versions(name, extract.REGION) if v.scan_end == end]
    winner, why = settle(found)
    return {
        "scan_end": stamp(end),
        "offered": [e["id"] for e in group],
        "versions": [{"version": v, "new": new} for v, new in added],
        "chosen": winner.version_id if winner else None,
        **({"problem": why} if why else {}),
    }


def cut_file(name: str, body: bytes, provider_id: str, start: datetime, end: datetime,
             revision: str | None, issued_at: datetime | None
             ) -> tuple[Raster, bytes]:  # fmt: skip
    """Check one netCDF and cut it. The whole file is not kept, only its checksum."""
    p = PRODUCTS[name]
    small, about = grids.cut(p["reader"], body)
    return Raster(
        product=name,
        region=extract.REGION,
        scan_start=start,
        scan_end=end,
        provider_id=provider_id,
        revision=revision,
        media="application/x-npz",
        use=p["use"],
        issued_at=issued_at,
        meta={
            "provider": p["provider"],
            "original_sha256": snapshot.sha256(body),
            "original_bytes": len(body),
            "credit": pictures.CREDIT.format(year=start.year),
            **about,
        },
    ), small


def add_group(folder: Path, cuts: list[tuple[Raster, bytes]]) -> list[tuple[int, bool]]:
    """Files of one scan together, each with the names and checksums of all."""
    candidates = [
        {
            "provider_id": raster.provider_id,
            "revision": raster.revision,
            "original_sha256": raster.meta["original_sha256"],
            "sha256": snapshot.sha256(small),
        }
        for raster, small in cuts
    ]
    catalogue = Catalogue(folder)
    try:
        return catalogue.add_all(
            [(replace(r, meta={**r.meta, "candidates": candidates}), small) for r, small in cuts]
        )
    finally:
        catalogue.close()


def add_file(folder: Path, name: str, body: bytes, provider_id: str, start: datetime,
             end: datetime, revision: str | None, issued_at: datetime | None
             ) -> dict[str, Any]:  # fmt: skip
    raster, small = cut_file(name, body, provider_id, start, end, revision, issued_at)
    ((version, new),) = add_group(folder, [(raster, small)])
    return {"version": version, "new": new, "bytes_kept": len(small), "of": len(body)}


async def ingest(catalogue: Catalogue, names: list[str], times: list[datetime]) -> dict[str, Any]:
    """Every product by itself: a blocked or broken one does not stop another."""

    async def one(name: str) -> tuple[str, Any]:
        try:
            p = PRODUCTS[name]
            require(name, "automated_access", "local_retention")
            if p["source"] == "eumetview":
                asking = client(catalogue, "eumetview", http)
                results = {}
                for at in times:
                    try:
                        results[stamp(at)] = await ingest_picture(catalogue, asking, name, at)
                    except pictures.Unusable as error:
                        results[stamp(at)] = {"refused": str(error)}
                return name, results
            if p["source"] == "aemet":
                from . import radar

                body, received = await radar.fetch(p["path"])
                raster = pictures.read_radar(body, name, received)
                version, new = catalogue.add(raster, body)
                return name, {"version": version, "new": new, "bytes": len(body)}
            return name, await ingest_store(catalogue, http, name)
        except store.Blocked as error:
            return name, {"blocked": str(error)}
        except pictures.Unusable as error:
            return name, {"refused": str(error)}
        except Paused:
            return name, {"paused_until": stamp(catalogue.paused_until(p["source"])[0])}

    async with httpx.AsyncClient(follow_redirects=False) as http:
        return dict([await one(name) for name in names])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m spatial_ml.rasters")
    parser.add_argument("--store", type=Path, default=Path("work/rasters"))
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("discover", help="sizes, delays and gaps from the public list")
    c.add_argument("--count", type=int, default=100)
    c = commands.add_parser("ingest", help="ask once for the named products")
    c.add_argument("--product", action="append", required=True, choices=sorted(PRODUCTS))
    c.add_argument("--time", action="append", default=[], help="for pictures, start, with zone")
    c = commands.add_parser("file", help="register a netCDF that is on the disk already")
    c.add_argument("--product", required=True, choices=["mtg-clm", "hsaf-h40b"])
    c.add_argument("--file", type=Path, required=True)
    c.add_argument("--scan-start", required=True)
    c.add_argument("--revision")
    commands.add_parser("status")
    commands.add_parser("reconcile", help="after a crash. Deletes nothing")
    c = commands.add_parser("preview")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("timeline", help="measured points, clouds and radar together")
    c.add_argument("--snapshot", type=Path, required=True)
    c.add_argument("--coast", type=Path, default=Path("../../frontend/src/coast.json"))
    c.add_argument("--without-pictures", action="store_true", help="as if no service answered")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("fixture", help="invented netCDF files")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("extract", help="features for the times and places of a snapshot")
    c.add_argument("--snapshot", type=Path, required=True)
    c.add_argument("--max-age", action="append", required=True, help="mtg-clm=30, in minutes")
    c.add_argument("--point", action="append", default=[], help="name,longitude,latitude,altitude")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("world", help="invented snapshot, grids and features together")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("compare", help="the trend of M6 with and without the features")
    c.add_argument("--snapshot", type=Path, required=True)
    c.add_argument("--features", type=Path, required=True)
    c.add_argument("--reference", type=Path, required=True, help="the run of M6 on it")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("trace", help="from one estimate back to the provider's file")
    c.add_argument("--run", type=Path, required=True)
    c.add_argument("--features", type=Path, required=True)
    c.add_argument("--time", required=True)
    c.add_argument("--place", required=True)
    c = commands.add_parser("replay", help="features alone, or a comparison made of them")
    c.add_argument("--features", type=Path, required=True)
    c.add_argument("--run", type=Path)
    c.add_argument("--snapshot", type=Path, help="with --run")
    c.add_argument("--reference", type=Path, help="with --run")
    return parser


def main(arguments: list[str] | None = None) -> int:
    a = _parser().parse_args(arguments)
    try:
        if a.command in ("fixture", "world", "compare", "trace", "replay"):
            return _offline(a)
        catalogue = Catalogue(a.store)
        try:
            return _do(a, catalogue)
        finally:
            catalogue.close()
    except (SnapshotError, pictures.Unusable, store.Blocked) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2


def _offline(a: argparse.Namespace) -> int:
    """Neither the catalogue nor the network."""
    match a.command:
        case "fixture":
            fixture.write(a.out)
        case "world":
            fixture.world(a.out)
        case "compare":
            made = compare.run(a.snapshot, a.features, a.reference, a.out)
            print(json.dumps(made, indent=1, ensure_ascii=False))
        case "trace":
            found = compare.trace(a.run, a.features, a.time, a.place)
            print(json.dumps(found, indent=1, ensure_ascii=False))
        case "replay":
            problems = extract.replay(a.features)
            if a.run and not problems:
                if not a.snapshot or not a.reference:
                    raise SnapshotError("--run needs --snapshot and --reference")
                problems = compare.replay(a.run, a.snapshot, a.features, a.reference)
            print("\n".join(problems[:20]) or "the same result")
            return 1 if problems else 0
    return 0


def _do(a: argparse.Namespace, catalogue: Catalogue) -> int:
    def show(value: object) -> None:
        print(json.dumps(value, indent=1, ensure_ascii=False))

    match a.command:
        case "discover":

            async def run() -> dict[str, Any]:
                async with httpx.AsyncClient() as http:
                    return await discover(catalogue, http, a.count)

            show(asyncio.run(run()))
        case "ingest":
            result = asyncio.run(ingest(catalogue, a.product, [moment(t) for t in a.time]))
            show(result)
            return 1 if any("blocked" in r or "refused" in r for r in result.values()) else 0
        case "file":
            start = moment(a.scan_start)
            end = start + timedelta(minutes=PRODUCTS[a.product]["repeat_minutes"])
            show(add_file(a.store, a.product, a.file.read_bytes(), a.file.name, start, end,
                          a.revision, None))  # fmt: skip
        case "status":
            show(catalogue.summary())
        case "reconcile":
            report = catalogue.reconcile()
            show(report)
            return 1 if report["missing"] or report["damaged"] else 0
        case "preview":
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(preview.page(catalogue, now()), "utf-8")
            print(os.fspath(a.out))
        case "timeline":
            shelf = None if a.without_pictures else catalogue
            seen = timeline.data(shelf, read(a.snapshot), fit.coast(a.coast), now())
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(timeline.page(seen), "utf-8")
            print(os.fspath(a.out))
        case "extract":
            limits = {}
            for text in a.max_age:
                name, _, minutes = text.partition("=")
                if name not in extract.NAMES:
                    raise SnapshotError(f"no features from {name}")
                require(name, "ml_use", "derived_result")
                limits[name] = timedelta(minutes=float(minutes)) if minutes else None
            extra = []
            for text in a.point:
                label, *where = text.split(",")
                longitude, latitude, altitude = map(float, where)
                extra.append(extract.Point(label, longitude, latitude, altitude))
            made = extract.extract(catalogue, snapshot.read(a.snapshot), limits, a.out, extra)
            show({k: made[k] for k in ("feature_snapshot_hash", "parent_snapshot", "mode")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
