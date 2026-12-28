"""The local page of points, clouds and radar: own times, gaps, fit and a dead service."""

import io
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from spatial_ml.rasters import pictures
from spatial_ml.rasters.catalogue import Catalogue, Raster
from spatial_ml.rasters.fit import REACH, coast, fit, pixel, told
from spatial_ml.rasters.timeline import data, page
from spatial_ml.snapshot import RETROSPECTIVE, DecisionRow, Snapshot, Station, select, write

T = datetime(2030, 1, 1, 12, tzinfo=UTC)
LINE = coast(Path(__file__).parents[3] / "frontend/src/coast.json")
S = Station("cabildo", "1", "</script><b>", "Adeje", "-16.7", "28.2", "100.0", True, True)


def minutes(m: float) -> datetime:
    return T + timedelta(minutes=m)


def island(dx: int = 0, dy: int = 0, land: int = 150, sea: int = 40) -> Image.Image:
    image = Image.new("RGB", pictures.SIZE, (sea,) * 3)
    shape = [(x + dx, y + dy) for x, y in (pixel(*p) for p in LINE)]
    ImageDraw.Draw(image).polygon(shape, fill=(land,) * 3)
    noise = Image.effect_noise(pictures.SIZE, 12).convert("RGB")
    return Image.blend(image, noise, 0.1)


@pytest.mark.parametrize("moved", [(0, 0), (3, 0), (0, -4), (-2, 5)])
def test_a_moved_picture_is_found_out(moved: tuple[int, int]) -> None:
    found = told(fit(island(*moved), LINE))
    assert found["measurable"]
    # Within a pixel: the drawing of the shore itself is rounded.
    assert abs(found["east_px"] - moved[0]) <= 1 and abs(found["south_px"] - moved[1]) <= 1


def test_a_picture_without_a_shore_proves_nothing() -> None:
    assert not told(fit(island(land=40), LINE))["measurable"]
    assert not told(fit(Image.new("RGB", pictures.SIZE), LINE))["measurable"]
    assert not told(fit(island(REACH + 6, 0), LINE))["measurable"]


@pytest.fixture
def shelf(tmp_path: Path) -> Iterator[Catalogue]:
    found = Catalogue(tmp_path / "rasters")
    yield found
    found.close()


def picture(start: datetime) -> tuple[Raster, bytes]:
    out = io.BytesIO()
    island().save(out, "PNG")
    raster = Raster(
        product="eumetview-geocolour",
        region="tenerife",
        scan_start=start,
        scan_end=start + timedelta(minutes=10),
        provider_id=start.isoformat(),
        revision=None,
        media="image/png",
        use="display_only",
        meta={"credit": "Contains modified EUMETSAT Meteosat data 2030"},
    )
    return raster, out.getvalue() + start.isoformat().encode()  # another file each time


@pytest.fixture
def points(tmp_path: Path) -> Snapshot:
    rows = []
    for m in (0, 10, 30):  # nothing at 12:20
        at = minutes(m)
        d = DecisionRow("cabildo", "1", "x", 1, 1, at, at, "raw", "16.30", "ºC", "r")
        rows += select(at, at + timedelta(minutes=5), [S], [d])
    rows += select(minutes(20), minutes(25), [S], [])
    return write(tmp_path / "snapshot", origin="ledger", mode=RETROSPECTIVE, knowledge="",
                 stations=[S], rows=rows, source_terms="")  # fmt: skip


def test_every_layer_keeps_its_own_time_and_its_gaps(shelf: Catalogue, points: Snapshot) -> None:
    for start in (-10, 0, 20):  # the scan from 12:10 is absent
        shelf.add(*picture(minutes(start)))
    gif = io.BytesIO()
    Image.new("P", (4, 4)).save(gif, "GIF")
    shelf.add(pictures.read_radar(gif.getvalue(), "aemet-radar-ca", minutes(33)), gif.getvalue())
    found = data(shelf, points, LINE, minutes(45))
    frames = found["clouds"]["eumetview-geocolour"]
    # By the end of the scan: at 12:00 it is the one from 11:50, never the one that starts then.
    assert [(f["start"], f["end"]) for _, f in sorted(frames.items())] == [
        ("2030-01-01T11:50:00Z", "2030-01-01T12:00:00Z"),
        ("2030-01-01T12:00:00Z", "2030-01-01T12:10:00Z"),
        ("2030-01-01T12:20:00Z", "2030-01-01T12:30:00Z"),
    ]
    assert all(f["fit"]["measurable"] for f in frames.values())
    # The last step is after the radar arrived, not before.
    assert found["steps"][-1] == "2030-01-01T12:40:00Z" and len(found["steps"]) == 5
    assert found["points"]["2030-01-01T12:20:00Z"] == []
    assert found["points"]["2030-01-01T12:40:00Z"] == []
    assert found["points"]["2030-01-01T12:30:00Z"][0][1:] == [
        "16.30",
        "2030-01-01T12:30:00Z",
        "raw",
    ]
    assert "crs" not in found["radar"][0]


def test_without_the_picture_service_the_points_are_the_same(
    shelf: Catalogue, points: Snapshot
) -> None:
    dead, empty = data(None, points, LINE, T), data(shelf, points, LINE, T)
    assert dead == empty
    shelf.add(*picture(minutes(0)))
    assert data(shelf, points, LINE, T)["points"] == dead["points"]


def test_a_damaged_file_is_a_gap_and_not_the_end(shelf: Catalogue, points: Snapshot) -> None:
    raster, body = picture(minutes(0))
    shelf.add(raster, body[:300])
    shelf.add(replace(raster, scan_start=minutes(10), scan_end=minutes(20), provider_id="b"), body)
    frames: dict[str, Any] = data(shelf, points, LINE, T)["clouds"]["eumetview-geocolour"]
    assert "uri" not in frames["2030-01-01T12:10:00Z"]
    assert "uri" in frames["2030-01-01T12:20:00Z"]


def test_a_name_from_outside_cannot_end_the_script(points: Snapshot) -> None:
    text = page(data(None, points, LINE, T))
    assert text.count("</script>") == 1 and "<b>" not in text
