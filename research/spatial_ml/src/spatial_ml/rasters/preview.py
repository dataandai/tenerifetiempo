"""One local page to look at the pictures. Satellite and radar each on their own time line."""

import html
from base64 import b64encode
from datetime import datetime, timedelta

from ..snapshot import stamp
from .catalogue import Catalogue, Version

LABELS = {
    "eumetview-vis06": "Látható fény, 0,6 µm (éjjel sötét, ez nem derült ég)",
    "eumetview-ir105": "Infravörös, 10,5 µm",
    "eumetview-geocolour": "Színes összeállítás",
    "eumetview-h40b": "Műholdas csapadékbecslés (nem radar)",
}


def _image(catalogue: Catalogue, v: Version, media: str) -> str:
    data = b64encode(catalogue.read(v.sha256)).decode()
    return f'<img src="data:{media};base64,{data}" alt="">'


def page(catalogue: Catalogue, at: datetime) -> str:
    """The time and the age stand at every picture. A missing one is a named gap."""
    parts = []
    for product, label in LABELS.items():
        by_start: dict[datetime, Version] = {}
        for v in catalogue.versions(product, "tenerife"):
            assert v.scan_start is not None
            # The server draws the same scan in two ways. The choice does not hang on arrival.
            old = by_start.get(v.scan_start)
            if old is None or v.sha256 < old.sha256:
                by_start[v.scan_start] = v
        cells: list[str] = []
        for start in sorted(by_start)[-12:]:
            v = by_start[start]
            assert v.scan_end is not None
            before = start - timedelta(minutes=10)
            if cells and before not in by_start:
                cells.append('<figure class="gap"><p>hiányzó felvétel</p></figure>')
            age = int((at - v.scan_end).total_seconds() // 60)
            note = "<br>egyszínű: nem jelenti, hogy nincs eső" if v.meta["single_colour"] else ""
            cells.append(
                f"<figure>{_image(catalogue, v, 'image/png')}<figcaption>"
                f"{start:%m-%d %H:%M}–{v.scan_end:%H:%M} UTC, {age} perce{note}</figcaption>"
                "</figure>"
            )
        credit = by_start[max(by_start)].meta["credit"] if by_start else ""
        parts.append(
            f"<h2>{html.escape(label)}</h2><div>{''.join(cells) or '<p>nincs kép</p>'}</div>"
            f"<small>{html.escape(credit)}</small>"
        )
    radar = catalogue.versions("aemet-radar-ca", "canarias")
    cells = [
        f"<figure>{_image(catalogue, v, 'image/gif')}<figcaption>letöltve "
        f"{v.meta['received_at'][:16].replace('T', ' ')} UTC. A felvétel ideje a képen, "
        "kora nem ismert</figcaption></figure>"
        for v in radar[-6:]
    ]
    parts.append(
        "<h2>AEMET-radar, visszaverődés (dBZ), saját idővonal</h2><div>"
        f"{''.join(cells) or '<p>nincs kép</p>'}</div>"
        "<small>© AEMET. A dBZ nem mm/óra.</small>"
    )
    return (
        '<!DOCTYPE html><html lang="hu"><meta charset="utf-8"><title>Raszterek</title>'
        "<style>body{font:15px system-ui;margin:1rem;background:#fff;color:#222}"
        "div{display:flex;gap:.6rem;overflow-x:auto}figure{margin:0;width:300px;flex:none}"
        "img{width:300px;image-rendering:pixelated;outline:1px solid #ccc}"
        ".gap{border:1px dashed #999;display:grid;place-items:center;height:270px}</style>"
        f"<h1>Műhold és radar, helyi előnézet</h1><p>Készült {html.escape(stamp(at)[:16])} UTC. "
        "Képek, nem mérések. A képpontok finomabbak, mint a műszer felbontása.</p>"
        f"{''.join(parts)}</html>"
    )
