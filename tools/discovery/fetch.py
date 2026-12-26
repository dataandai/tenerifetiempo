"""Polite, read-only GET for source discovery. Every answer is kept byte for byte outside Git.

    python tools/discovery/fetch.py NAME URL [NAME URL ...]

Bodies go to raw-data/m5/, one line per request to raw-data/m5/index.jsonl. Nothing here
touches the running system: no database, no Kafka, no import of the application.

The AEMET key is read from AEMET_API_KEY or the .env file and sent as a header, never in
a URL. ``masked`` runs on every text before it is written or printed.
"""

import hashlib
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "raw-data" / "m5"
AGENT = "tenerife-discovery/0.1 (read-only source check)"
SPACING = {"opendata.aemet.es": 4.0, "datos.tenerife.es": 40.0}  # seconds, else 1.5
MAX_BYTES = 60_000_000
_last: dict[str, float] = {}


class SetupError(Exception):
    """Safe to print: never holds the key."""


def aemet_key() -> str:
    key = os.environ.get("AEMET_API_KEY", "")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("AEMET_API_KEY="):
                key = line.split("=", 1)[1].strip().strip("\"'")
    if not key:
        raise SetupError("AEMET_API_KEY is not set")
    return key


def masked(text: str) -> str:
    """Removes credentials: query parameters by name, and anything that looks like a JWT."""
    names = "api_?key|token|apikey|access_token|signature|key-pair-id"
    text = re.sub(rf"(?i)\b({names})=[^&\s\"']+", r"\1=***", text)
    return re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]*", "***", text)


def get(name: str, url: str, *, aemet: bool = False, timeout: float = 60) -> bytes | None:
    """The body, or None after a transport error. A non-200 answer is kept and returned too."""
    host = urlsplit(url).netloc
    wait = _last.get(host, 0) + SPACING.get(host, 1.5) - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    headers = {"User-Agent": AGENT}
    if aemet:
        headers["api_key"] = aemet_key()
    started = datetime.now(UTC)
    line: dict[str, object] = {"name": name, "url": masked(url), "started_at": started.isoformat()}
    body = None
    try:
        with httpx.stream(
            "GET", url, headers=headers, timeout=timeout, follow_redirects=not aemet
        ) as answer:
            parts, size = [], 0
            for part in answer.iter_bytes():
                size += len(part)
                if size > MAX_BYTES:
                    raise ValueError("answer too large")
                parts.append(part)
            body = b"".join(parts)
            keep = (
                "content-type",
                "date",
                "last-modified",
                "etag",
                "retry-after",
                "cache-control",
                "remaining-request-count",
                "access-control-allow-origin",
                "content-encoding",
            )
            line |= {
                "status": answer.status_code,
                "headers": {k: masked(v) for k, v in answer.headers.items() if k in keep},
                "wire_bytes": answer.num_bytes_downloaded,
            }
    except (httpx.HTTPError, ValueError) as error:
        line["failure"] = f"{type(error).__name__}: {masked(str(error))}"
    _last[host] = time.monotonic()
    line["received_at"] = datetime.now(UTC).isoformat()
    OUT.mkdir(parents=True, exist_ok=True)
    if body is not None:
        stamp = started.strftime("%Y%m%dT%H%M%S")
        file = OUT / f"{name}-{stamp}.body"
        file.write_bytes(body)
        line |= {"file": file.name, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    with (OUT / "index.jsonl").open("a", encoding="utf-8") as index:
        index.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(name, line.get("status", line.get("failure")), line.get("bytes", 0), file=sys.stderr)
    return body


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    pairs = sys.argv[1:]
    if not pairs or len(pairs) % 2:
        sys.exit(__doc__)
    for given, address in zip(pairs[::2], pairs[1::2], strict=True):
        found = get(given, address)
        if found is not None:
            print(f"== {given}\n{masked(found[:1500].decode('utf-8', 'replace'))}\n")
