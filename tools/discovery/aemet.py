"""AEMET OpenData: every request is two steps, a short answer with a link and then the data.

    python tools/discovery/aemet.py NAME PATH [NAME PATH ...]

The key goes only to the first step, as a header. The link of the second step carries no
key, only a temporary id.
"""

import json
import sys

from fetch import get, masked

BASE = "https://opendata.aemet.es/opendata/api"


def dataset(name: str, path: str, meta: bool = False) -> bytes | None:
    first = get(f"{name}-link", BASE + path, aemet=True)
    if first is None:
        return None
    try:
        link = json.loads(first)
    except ValueError:
        print(masked(first[:300].decode("latin-1")))
        return None
    if link.get("estado") != 200:
        print(name, link.get("estado"), masked(str(link.get("descripcion"))))
        return None
    if meta:
        get(f"{name}-meta", link["metadatos"])
    return get(f"{name}-data", link["datos"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    pairs = sys.argv[1:]
    for given, path in zip(pairs[::2], pairs[1::2], strict=True):
        found = dataset(given, path, meta=True)
        if found is not None:
            print(f"== {given} {len(found)} bytes\n{masked(found[:700].decode('latin-1'))}\n")
