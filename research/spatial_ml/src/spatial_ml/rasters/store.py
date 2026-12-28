"""EUMETSAT Data Store: a public list of products, and files for those with an account."""

import json
import os
import re
from base64 import b64encode
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import numpy as np

from ..snapshot import moment, stamp
from .pictures import Unusable
from .web import AGENT, Client, Reply

SEARCH = "https://api.eumetsat.int/data/search-products/1.0.0/os"
DOWNLOAD = "https://api.eumetsat.int/data/download/1.0.0/collections"
TOKEN = "https://api.eumetsat.int/token"
KEY, SECRET = "EUMETSAT_CONSUMER_KEY", "EUMETSAT_CONSUMER_SECRET"
# WMO file name: the time at which the provider made this version of the file.
_MADE = re.compile(r"_C_EUMT_(\d{14})_")

PAGE, PAGES, MOST = 10, 5, 6


class Blocked(Exception):
    """No right or no key for it. Names what is missing."""


def search_url(collection: str, count: int, first: int = 0) -> str:
    return f"{SEARCH}?" + urlencode(
        {"format": "json", "pi": collection, "c": count, "si": first, "sort": "start,time,0"}
    )


def entries(reply: Reply, repeat: timedelta) -> list[dict[str, Any]]:
    """One line per product file. ``scan_end`` is never earlier than the truth."""
    if reply.status != 200 or reply.media != "application/json":
        raise Unusable(reply.failure or "no_list")
    try:
        found = []
        for f in json.loads(reply.body)["features"]:
            p = f["properties"]
            start, end = map(moment, p["date"].split("/"))
            made = _MADE.search(p["identifier"])
            found.append(
                {
                    "id": p["identifier"],
                    "scan_start": start,
                    # H SAF gives one time. As the start of the scan it ends a cycle later,
                    # as its end this is only too careful.
                    "scan_end": end if end > start else start + repeat,
                    "issued_at": moment(p["updated"]),
                    "revision": made[1] if made else None,
                    "kilobytes": int(p["productInformation"]["size"]),
                    "md5": p.get("extraInformation", {}).get("md5"),
                }
            )
        return found
    except (ValueError, KeyError, TypeError):
        raise Unusable("no_list") from None


def lags(found: list[dict[str, Any]], repeat: timedelta) -> dict[str, Any]:
    """How late the provider publishes after the end of the scan, and what is missing."""
    late = [(e["issued_at"] - e["scan_end"]).total_seconds() / 60 for e in found]
    starts = sorted({e["scan_start"] for e in found})
    expected = round((starts[-1] - starts[0]) / repeat) + 1
    size = float(np.mean([e["kilobytes"] for e in found])) / 1000
    per_day = timedelta(days=1) / repeat
    return {
        "files": len(found),
        "from": stamp(starts[0]),
        "to": stamp(starts[-1]),
        "missing_cycles": expected - len(starts),
        "minutes_after_scan_end": {
            f"p{q}": round(float(np.quantile(late, q / 100)), 1) for q in (0, 50, 95, 100)
        },
        "megabytes_each": round(size, 1),
        "gigabytes_per_day": round(size * per_day / 1000, 2),
        "gigabytes_per_30_days": round(size * per_day * 30 / 1000, 1),
    }


async def token(http: httpx.AsyncClient, settings: Mapping[str, str] | None = None) -> str:
    """A short-lived token from the key in the local settings. Neither is ever written down."""
    settings = os.environ if settings is None else settings
    key, secret = settings.get(KEY, ""), settings.get(SECRET, "")
    if not key or not secret:
        raise Blocked(f"{KEY} and {SECRET} are not set")
    login = b64encode(f"{key}:{secret}".encode()).decode()
    try:
        answer = await http.post(
            TOKEN,
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {login}", "User-Agent": AGENT},
            timeout=30,
        )
        if answer.status_code != 200:
            raise Blocked(f"the login was answered with {answer.status_code}")
        return str(answer.json()["access_token"])
    except (httpx.HTTPError, ValueError, KeyError) as error:
        raise Blocked(f"the login failed: {type(error).__name__}") from None


async def download(client: Client, product: str, collection: str, entry: Mapping[str, Any],
                   bearer: str) -> bytes:  # fmt: skip
    """The netCDF of one product. The token goes in a header and to this host only."""
    base = f"{DOWNLOAD}/{quote(collection, safe='')}/products/{quote(entry['id'], safe='')}"
    reply = await client.get(product, str(entry["id"]), base, {"Authorization": f"Bearer {bearer}"})
    if reply.status != 200:
        raise Unusable(reply.failure or f"http_{reply.status}")
    return netcdf_in(reply.body)


def netcdf_in(body: bytes) -> bytes:
    """A product comes as the file itself or as a zip with one data file in it."""
    import io
    import zipfile

    if body.startswith(b"\x89HDF"):
        return body
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as packed:
            files = [i for i in packed.infolist() if i.filename.endswith(".nc")]
            if len(files) != 1 or files[0].file_size > 200_000_000:
                raise Unusable("not_one_data_file")
            return packed.read(files[0])
    except (zipfile.BadZipFile, EOFError, ValueError):
        raise Unusable("not_a_whole_file") from None


def group_of(found: Sequence[Mapping[str, Any]], at: datetime) -> list[dict[str, Any]]:
    """Every file of the newest finished scan, in an order that says nothing."""
    done = [e for e in found if e["scan_end"] <= at]
    if not done:
        raise Unusable("none_finished")
    end = max(e["scan_end"] for e in done)
    once = {(e["id"], e["revision"], e["md5"]): dict(e) for e in done if e["scan_end"] == end}
    return [once[key] for key in sorted(once, key=str)]


async def newest(
    client: Client, product: str, collection: str, repeat: timedelta, at: datetime
) -> list[dict[str, Any]]:
    """As ``group_of``, but only when the list proves that the group is whole.

    Pages overlap by one line. New files push the rest down, which the overlap allows. If the
    line is gone the list was changed in another way, and nothing is concluded from it.
    """
    found: list[dict[str, Any]] = []
    for _ in range(PAGES):
        first = max(0, len(found) - 1)
        reply = await client.get(product, "list", search_url(collection, PAGE, first))
        page = entries(reply, repeat)
        ids = [e["id"] for e in page]
        if found and found[-1]["id"] not in ids:
            raise Unusable("the_list_changed")
        found += page[ids.index(found[-1]["id"]) + 1 :] if found else page
        starts = [e["scan_start"] for e in found]
        if starts != sorted(starts, reverse=True):
            raise Unusable("the_list_is_not_in_order")
        done = [e["scan_end"] for e in found if e["scan_end"] <= at]
        if len(page) < PAGE or (done and min(done) < max(done)):
            return group_of(found, at)
    raise Unusable("the_group_is_not_whole")


def needed(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which files must be looked at: the one the provider itself put last, else all."""
    revisions = [e["revision"] for e in group]
    if None not in revisions and revisions.count(max(revisions)) == 1:
        return [e for e in group if e["revision"] == max(revisions)]
    if len(group) > MOST:
        raise Unusable("too_many_files_for_one_scan")
    return group
