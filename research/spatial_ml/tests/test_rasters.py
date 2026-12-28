import asyncio
import io
import itertools
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("h5py")

import httpx  # noqa: E402
from PIL import Image  # noqa: E402

from spatial_ml.rasters import catalogue as catalogue_module  # noqa: E402
from spatial_ml.rasters import extract, fixture, grids, pictures, preview, store, web  # noqa: E402
from spatial_ml.rasters.__main__ import add_file, ingest_picture, ingest_store, main  # noqa: E402
from spatial_ml.rasters.catalogue import Catalogue, Raster  # noqa: E402
from spatial_ml.rasters.choice import choose  # noqa: E402
from spatial_ml.rasters.pictures import Unusable  # noqa: E402
from spatial_ml.rasters.registry import PRODUCTS, QUESTIONS, RIGHTS, require  # noqa: E402
from spatial_ml.rasters.web import Client, Paused, Reply  # noqa: E402
from spatial_ml.snapshot import AS_KNOWN, RETROSPECTIVE, Station, select, stamp, write  # noqa: E402

T = datetime(2030, 1, 1, 12, tzinfo=UTC)
AGE = timedelta(minutes=30)
TEIDE = (-16.6425, 28.2724)


def minutes(m: float) -> datetime:
    return T + timedelta(minutes=m)


@pytest.fixture
def shelf(tmp_path: Path) -> Any:
    found = Catalogue(tmp_path / "rasters")
    yield found
    found.close()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    def set_to(at: datetime) -> None:
        monkeypatch.setattr(catalogue_module, "now", lambda: at)

    return set_to


def raster(end: float | None, *, revision: str | None = None, use: str = "model_candidate",
           product: str = "mtg-clm") -> Raster:  # fmt: skip
    scan_end = None if end is None else minutes(end)
    start = None if scan_end is None else scan_end - timedelta(minutes=10)
    return Raster(product, "tenerife", start, scan_end, "id", revision, "x", use)


# --- which version at T


def test_the_example_of_the_task(shelf: Catalogue, clock: Callable[[datetime], None]) -> None:
    clock(minutes(7))
    shelf.add(raster(0), b"finished at 12:00, here at 12:07")
    clock(minutes(4))
    shelf.add(raster(2), b"finished at 12:02, here at 12:04")
    clock(minutes(-1))
    older, _ = shelf.add(raster(-10), b"finished at 11:50, here at 11:59")
    versions = shelf.versions("mtg-clm", "tenerife")
    found = choose(versions, T, AS_KNOWN, AGE)
    assert found.version and found.version.version_id == older
    assert found.age == timedelta(minutes=10)
    assert choose(versions, T, AS_KNOWN, timedelta(minutes=5)).version is None
    # Looking back the late one counts, the one that ended after T never does.
    back = choose(versions, T, RETROSPECTIVE, AGE)
    assert back.version and back.version.scan_end == T


def test_without_a_limit_of_age_nothing_is_used(shelf: Catalogue) -> None:
    shelf.add(raster(0), b"1")
    found = choose(shelf.versions("mtg-clm", "tenerife"), T, RETROSPECTIVE, None)
    assert (found.version, found.reason) == (None, "no_age_limit_set")


def test_pictures_and_unknown_times_are_never_chosen(shelf: Catalogue) -> None:
    shelf.add(raster(0, use="display_only"), b"1")
    shelf.add(raster(None), b"2")
    found = choose(shelf.versions("mtg-clm", "tenerife"), T, RETROSPECTIVE, AGE)
    assert (found.version, found.reason) == (None, "not_for_models+time_unknown")


@pytest.mark.parametrize("order", [("1", "2"), ("2", "1")])
def test_a_correction_wins_by_the_providers_order(
    shelf: Catalogue, clock: Callable[[datetime], None], order: tuple[str, str]
) -> None:
    clock(minutes(1))
    for revision in order:
        shelf.add(raster(0, revision=revision), f"content {revision}".encode())
    found = choose(shelf.versions("mtg-clm", "tenerife"), T, AS_KNOWN, AGE)
    assert found.version and found.version.revision == "2"


def test_a_later_correction_does_not_change_what_was_known(
    shelf: Catalogue, clock: Callable[[datetime], None]
) -> None:
    clock(minutes(1))
    first, _ = shelf.add(raster(0, revision="1"), b"first")
    clock(minutes(240))
    second, _ = shelf.add(raster(0, revision="2"), b"after four hours")
    versions = shelf.versions("mtg-clm", "tenerife")
    known, back = (choose(versions, T, mode, AGE).version for mode in (AS_KNOWN, RETROSPECTIVE))
    assert known and back and (known.version_id, back.version_id) == (first, second)


def test_two_contents_without_an_order_are_a_conflict(shelf: Catalogue) -> None:
    shelf.add(raster(-10), b"older")
    shelf.add(raster(0), b"one")
    shelf.add(raster(0), b"another")
    found = choose(shelf.versions("mtg-clm", "tenerife"), T, RETROSPECTIVE, AGE)
    assert found.version and found.version.scan_end == minutes(-10)
    assert found.passed_over == ("conflict at 2030-01-01T12:00:00Z",)


# --- the catalogue


def test_the_same_file_again_is_a_delivery_and_no_observation(shelf: Catalogue) -> None:
    assert shelf.add(raster(0), b"1")[1] and not shelf.add(raster(0), b"1")[1]
    # The same bytes for another time are another item, with one file.
    assert shelf.add(raster(10), b"1")[1]
    found = shelf.summary()
    assert found["products"][0]["versions"] == 2 and found["products"][0]["deliveries"] == 3
    assert found["objects"]["count"] == 1 and found["events_waiting"] == 2


def test_the_event_holds_no_file_and_no_address(shelf: Catalogue, tmp_path: Path) -> None:
    shelf.add(raster(0), b"content")
    key, event = sqlite3.connect(tmp_path / "rasters" / "catalogue.sqlite").execute(
        "SELECT key, event FROM outbox"
    ).fetchone()  # fmt: skip
    assert key.endswith("mtg-clm/tenerife/2030-01-01T12:00:00Z")
    assert json.loads(event)["scan_end"] == "2030-01-01T12:00:00Z"
    assert "http" not in event and str(tmp_path) not in event


def test_a_crash_before_the_announcement_is_finished_later(
    shelf: Catalogue, monkeypatch: pytest.MonkeyPatch, clock: Callable[[datetime], None]
) -> None:
    with monkeypatch.context() as m:
        m.setattr(Catalogue, "announce", lambda self, v: (_ for _ in ()).throw(OSError("killed")))
        with pytest.raises(OSError, match="killed"):
            shelf.add(raster(0), b"1")
    assert shelf.versions("mtg-clm", "tenerife") == []
    clock(minutes(30))
    assert shelf.reconcile()["announced"] == ["1"]
    # Not known by T + 5: the time of the file itself would have claimed more.
    assert choose(shelf.versions("mtg-clm", "tenerife"), T, AS_KNOWN, AGE).version is None
    assert shelf.reconcile()["announced"] == [] and shelf.summary()["events_waiting"] == 1


def test_orphans_missing_and_damaged_files_are_named(shelf: Catalogue) -> None:
    for i in range(3):
        shelf.add(raster(i), str(i).encode())
    paths = [shelf.path(v.sha256) for v in shelf.versions("mtg-clm", "tenerife")]
    paths[0].unlink()
    paths[1].write_bytes(b"broken")
    orphan = shelf._place(b"placed, then killed before the row")
    (paths[2].parent / ".draft-x").write_bytes(b"half")
    found = shelf.reconcile()
    assert found["missing"] == [paths[0].name] and found["damaged"] == [paths[1].name]
    assert found["orphans"] == [orphan] and found["drafts"] == [".draft-x"]
    with pytest.raises(OSError, match="damaged"):
        shelf.read(paths[1].name)


# --- asking


def client(shelf: Catalogue, answer: Callable[[httpx.Request], httpx.Response], **more: Any
           ) -> Client:  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return Client(shelf, "eumetview", 0.0, 2, http, first_wait=0.0, **more)


def ask(c: Client, url: str = "https://example.invalid/secret-token") -> Reply:
    return asyncio.run(c.get("p", "what", url))


@pytest.mark.parametrize(("text", "least"), [("120", 120), (None, 60), ("rubbish", 60)])
def test_429_pauses_the_source_also_for_a_new_program(
    shelf: Catalogue, text: str | None, least: int
) -> None:
    calls = []

    def busy(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": text} if text else {})

    began = catalogue_module.now()
    assert ask(client(shelf, busy)).status == 429
    again = Catalogue(shelf.folder)
    until, _ = again.paused_until("eumetview")
    assert until and until >= began + timedelta(seconds=least)
    with pytest.raises(Paused):
        ask(client(again, busy))
    again.close()
    assert len(calls) == 1


def test_a_passing_fault_is_tried_again_and_an_old_one_forgotten(shelf: Catalogue) -> None:
    answers = iter([httpx.Response(502), httpx.Response(200, content=b"ok")])
    shelf.pause("eumetview", catalogue_module.now() - timedelta(minutes=1), 3)
    assert ask(client(shelf, lambda r: next(answers))).body == b"ok"
    assert shelf.paused_until("eumetview") == (None, 0)


def test_no_address_in_what_is_written_down(shelf: Catalogue) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    reply = ask(client(shelf, broken, tries=1))
    assert reply.failure == "ConnectError"
    ask(client(shelf, lambda r: httpx.Response(200, content=b"x" * 100), max_bytes=10, tries=1))
    kept = (shelf.folder / "catalogue.sqlite").read_bytes()
    kept += (shelf.folder / "catalogue.sqlite-wal").read_bytes()
    assert b"secret-token" not in kept and b"too_large" in kept


def test_few_at_once_and_one_pace(shelf: Catalogue) -> None:
    now, most = 0, 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.02)
        now -= 1
        return httpx.Response(200)

    async def many() -> None:
        c = Client(shelf, "s", 0.001, 2, httpx.AsyncClient(transport=httpx.MockTransport(slow)))
        await asyncio.gather(*(c.get("p", "w", "https://example.invalid") for _ in range(8)))

    asyncio.run(many())
    assert most == 2


# --- pictures


def png(colour: int = 9, size: tuple[int, int] = pictures.SIZE) -> bytes:
    image = Image.new("RGB", size)
    image.putpixel((0, 0), (colour, 0, 0))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def wms(body: bytes, media: str = "image/png", used: str | None = "2030-01-01T12:00:00.000Z"
        ) -> Reply:  # fmt: skip
    warning = f"99 Nearest value used: time={used} ISO8601 (mtg_fd:x)"
    return Reply(200, media, {"warning": warning} if used else {}, body)


ERROR = b'<?xml version="1.0"?><ServiceExceptionReport version="1.1.1"/>'


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (wms(ERROR, "application/vnd.ogc.se_xml"), "error_text_instead_of_picture"),
        (wms(ERROR), "not_a_whole_picture"),
        (wms(b"<html>down for work</html>", "text/html"), "error_text_instead_of_picture"),
        (wms(png()[:-200]), "not_a_whole_picture"),
        (wms(png(size=(10, 10))), "other_size"),
        (wms(png(), used="2030-01-01T11:50:00.000Z"), "other_time"),
        (wms(png(), used=None), "time_not_confirmed"),
        (Reply(None, "", {}, b"", "timeout"), "timeout"),
    ],
)
def test_what_is_not_the_picture_that_was_asked_for(reply: Reply, why: str) -> None:
    with pytest.raises(Unusable, match=why):
        pictures.read_wms(reply, "eumetview-ir105", PRODUCTS["eumetview-ir105"], T)


def test_a_picture_has_its_own_time_and_one_colour_is_marked() -> None:
    p = PRODUCTS["eumetview-h40b"]
    found = pictures.read_wms(wms(png()), "eumetview-h40b", p, T)
    assert (found.scan_start, found.scan_end, found.use) == (T, minutes(10), "display_only")
    assert not found.meta["single_colour"]
    out = io.BytesIO()
    Image.new("RGB", pictures.SIZE, "white").save(out, "PNG")
    assert pictures.read_wms(wms(out.getvalue()), "x", p, T).meta["single_colour"]


def test_the_question_names_the_time_and_the_box_in_the_right_order() -> None:
    url = httpx.URL(pictures.wms_url("mtg_fd:ir105_hrfi", T))
    assert url.params["time"] == "2030-01-01T12:00:00Z"
    assert url.params["bbox"] == "-17.4,27.7,-15.9,28.9" and url.params["version"] == "1.1.1"


def test_the_preview_shows_times_ages_and_gaps(shelf: Catalogue) -> None:
    async def fill() -> None:
        for at in (T, minutes(10), minutes(30)):  # 12:20 is absent
            c = client(shelf, lambda r, at=at: httpx.Response(200, headers={  # type: ignore[misc]
                "content-type": "image/png",
                "warning": f"99 Nearest value used: time={at.isoformat()} ISO8601"},
                content=png(at.minute)))  # fmt: skip
            await ingest_picture(shelf, c, "eumetview-ir105", at)

    asyncio.run(fill())
    radar = io.BytesIO()
    Image.new("P", (4, 4)).save(radar, "GIF")
    shelf.add(pictures.read_radar(radar.getvalue(), "aemet-radar-ca", T), radar.getvalue())
    page = preview.page(shelf, minutes(45))
    assert "01-01 12:30–12:40 UTC, 5 perce" in page and page.count("hiányzó felvétel") == 1
    assert "kora nem ismert" in page and "Contains modified EUMETSAT" in page and "© AEMET" in page


# --- numbers


def test_pixels_hold_the_places_that_they_should() -> None:
    """The centre of every pixel, sent to the globe and back, is that pixel."""
    for grid in (grids.read_cloud(fixture.cloud_file()), grids.read_rain(fixture.rain_file())):
        back = grids.to_satellite(grid.projection)
        for row in (3, 10, len(grid.y) - 4):
            for column in (3, 20, len(grid.x) - 4):
                lon, lat = back.transform(grid.x[column], grid.y[row], direction="INVERSE")
                assert grids.pixel(grid, lon, lat) == (row, column)


def test_the_corners_and_the_coast_are_covered_and_north_is_up() -> None:
    grid = grids.read_cloud(fixture.cloud_file())
    west, south, east, north = pictures.BBOX
    for place in ((west, south), (west, north), (east, south), (east, north), TEIDE):
        found = grids.pixel(grid, *place)
        assert found and 0 < found[0] < len(grid.y) - 1 and 0 < found[1] < len(grid.x) - 1
    anaga, rasca = grids.pixel(grid, -16.13, 28.57), grids.pixel(grid, -16.69, 28.00)
    assert anaga and rasca and anaga[0] < rasca[0] and anaga[1] > rasca[1]
    assert grids.pixel(grid, 0.0, 0.0) is None and grids.pixel(grid, 170.0, 28.0) is None
    # The invented cloud covers the northern half.
    assert grids.at_place(grid, -16.13, 28.75)["cloud_class"] == 1
    assert grids.at_place(grid, -16.69, 27.80)["cloud_class"] == 0


def cloud_around(window: list[list[int]]) -> dict[str, Any]:
    grid = grids.read_cloud(fixture.cloud_file())
    place = grids.pixel(grid, *TEIDE)
    assert place
    grid.values[place[0] - 1 : place[0] + 2, place[1] - 1 : place[1] + 2] = window
    return grids.at_place(grid, *TEIDE)


def test_the_cloud_fraction_counts_only_known_pixels() -> None:
    found = cloud_around([[1, 1, 0], [0, 1, -1], [-1, -1, 0]])
    assert (found["cloud_class"], found["cloud_fraction_3x3"]) == (1.0, 3 / 6)
    assert found["valid_fraction"] == 6 / 9
    unknown_middle = cloud_around([[1, 1, 1], [1, -1, 1], [1, 1, 1]])
    assert (unknown_middle["cloud_class"], unknown_middle["cloud_fraction_3x3"]) == (None, 1.0)
    nothing = cloud_around([[-1] * 3] * 3)
    assert nothing["cloud_fraction_3x3"] is None and nothing["missing_reason"] == "no_valid_pixel"


def test_rain_in_mm_per_hour_a_true_zero_and_a_gap() -> None:
    for tenths, expected in ((25, 2.5), (0, 0.0), (-990, None)):
        grid = grids.read_rain(fixture.rain_file(np.full((120, 120), tenths, np.int16)))
        found = grids.at_place(grid, *TEIDE)
        assert found["rain_rate_mm_h"] == expected
        assert found["missing_reason"] == ("" if expected is not None else "no_valid_pixel")


@pytest.mark.parametrize(
    ("reader", "body", "why"),
    [
        ("clm", b"\x89HDF broken", "not_a_whole_file"),
        ("clm", fixture.cloud_file()[:3000], "not_a_whole_file"),
        ("clm", fixture.rain_file(), "variable_missing"),
        ("clm", fixture.cloud_file(words={"clear": 1, "maybe": 2}), "unknown_class"),
        ("h40b", fixture.rain_file(unit="dBZ"), "unit_unknown"),
    ],
)
def test_a_file_that_does_not_explain_itself_is_refused(reader: str, body: bytes, why: str) -> None:
    with pytest.raises(Unusable, match=why):
        grids.cut(reader, body)


def test_the_cut_comes_back_the_same() -> None:
    small, about = grids.cut("h40b", fixture.rain_file())
    assert small == grids.cut("h40b", fixture.rain_file())[0]
    grid = grids.load(small)
    assert grids.at_place(grid, *TEIDE) == grids.at_place(
        grids.read_rain(fixture.rain_file()), *TEIDE
    )
    assert about["unit"] == "mm/h" and 0 < about["quality"]["valid_fraction"] <= 1


# --- features beside a snapshot of M6


def parent(folder: Path, mode: str) -> Any:
    stations = [
        Station("synthetic", "north", "", "La Orotava", "-16.13", "28.57", "100", True, True),
        Station("synthetic", "south", "", "Arona", "-16.69", "28.00", "50", True, True),
    ]
    return write(folder, origin="synthetic", mode=mode, knowledge="x", stations=stations,
                 rows=select(T, minutes(5), stations, []), source_terms="invented")  # fmt: skip


def give(shelf: Catalogue, body: bytes, end: float, revision: str | None = None,
         product: str = "mtg-clm") -> None:  # fmt: skip
    add_file(shelf.folder, product, body, "SYNTHETIC", minutes(end - 10), minutes(end), revision,
             None)  # fmt: skip


def test_features_from_the_file_to_the_place_and_again(
    shelf: Catalogue, tmp_path: Path, clock: Callable[[datetime], None]
) -> None:
    clock(minutes(2))
    give(shelf, fixture.cloud_file(), -10)
    snapshot = parent(tmp_path / "m6", AS_KNOWN)
    limits = {"mtg-clm": AGE, "hsaf-h40b": AGE}
    spot = [extract.Point("grid/0", *TEIDE)]
    first = extract.extract(shelf, snapshot, limits, tmp_path / "f1", spot)
    assert first["parent_snapshot"] == snapshot.content_sha256
    choice = first["chosen"]["2030-01-01T12:00:00Z"]
    assert (choice["mtg-clm"]["provider_id"], choice["mtg-clm"]["age_seconds"]) == (
        "SYNTHETIC",
        600,
    )
    text = (tmp_path / "f1" / "features.csv").read_text()
    assert len(text.splitlines()) == 4 and text.count(",none") == 3  # no rain file: a reason
    assert extract.replay(tmp_path / "f1") == []
    # What comes later, or ends after T, leaves the known answer as it was.
    clock(minutes(60))
    give(shelf, fixture.cloud_file(np.full((120, 120), 2)), -10, "2")
    give(shelf, fixture.cloud_file(np.full((120, 120), 2)), 10)
    second = extract.extract(shelf, snapshot, limits, tmp_path / "f2", spot)
    assert second["features_sha256"] == first["features_sha256"]
    # The replay needs neither the catalogue nor its files.
    for file in (shelf.folder / "objects").rglob("*"):
        if file.is_file():
            file.unlink()
    assert main(["replay", "--features", str(tmp_path / "f1")]) == 0
    table = tmp_path / "f1" / "features.csv"
    table.write_text(table.read_text().replace("600.0", "601.0"))
    assert main(["replay", "--features", str(tmp_path / "f1")]) == 1


# --- the store


def listing(*items: tuple[str, str, str]) -> Reply:
    features = [
        {"properties": {"identifier": name, "date": date, "updated": updated,
                        "productInformation": {"size": 5895}}}
        for name, date, updated in items
    ]  # fmt: skip
    return Reply(200, "application/json", {}, json.dumps({"features": features}).encode())


def test_the_end_of_a_scan_is_never_put_too_early() -> None:
    ten = timedelta(minutes=10)
    clm, rain = store.entries(
        listing(
            ("x_C_EUMT_20300101120654_L2PF", "2030-01-01T11:50:00Z/2030-01-01T12:00:00Z",
             "2030-01-01T12:07:00Z"),
            ("h40B_C_LIIB_203001011150", "2030-01-01T11:50:00Z/2030-01-01T11:50:00Z",
             "2030-01-01T12:10:00Z"),
        ), ten)  # fmt: skip
    assert clm["scan_end"] == rain["scan_end"] == T
    assert (clm["revision"], rain["revision"]) == ("20300101120654", None)
    found = store.lags([clm], ten)
    assert found["minutes_after_scan_end"]["p50"] == 7.0 and found["gigabytes_per_day"] == 0.85
    with pytest.raises(Unusable):
        store.entries(Reply(200, "text/html", {}, b"<html>"), ten)


def test_without_a_key_it_is_blocked_and_with_a_wrong_one_silent() -> None:
    async def run(settings: dict[str, str]) -> str:
        answer = httpx.MockTransport(lambda r: httpx.Response(401, text="bad very-secret"))
        async with httpx.AsyncClient(transport=answer) as http:
            return await store.token(http, settings)

    with pytest.raises(store.Blocked, match="not set"):
        asyncio.run(run({}))
    with pytest.raises(store.Blocked) as caught:
        asyncio.run(run({store.KEY: "very-secret", store.SECRET: "very-secret"}))
    assert "very-secret" not in str(caught.value)


def test_a_zip_with_one_file_a_bare_file_and_neither() -> None:
    import zipfile

    body = fixture.cloud_file()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("manifest.xml", "<x/>")
        z.writestr("data.nc", body)
    assert store.netcdf_in(out.getvalue()) == store.netcdf_in(body) == body
    for bad in (out.getvalue()[:-30], ERROR, b""):
        with pytest.raises(Unusable):
            store.netcdf_in(bad)


def test_only_two_products_may_become_features() -> None:
    allowed = {n for n, p in PRODUCTS.items() if p["use"] == "model_candidate"}
    assert allowed == set(extract.NAMES) == {"mtg-clm", "hsaf-h40b"}
    for p in PRODUCTS.values():
        assert set(QUESTIONS) < set(RIGHTS[p["rights"]])
    with pytest.raises(store.Blocked, match="ml_use"):
        require("aemet-radar-ca", "automated_access", "ml_use")
    with pytest.raises(store.Blocked):
        require("fci-l1c-hrfi", "automated_access")
    assert web.AGENT == "tenerife-research/0.1"  # names nobody


def test_the_projection_agrees_with_the_formula_of_the_satellite_operators() -> None:
    """CGMS 03, normalised geostationary projection, written out without PROJ."""
    grid = grids.read_cloud(fixture.cloud_file())
    p = grid.projection
    lon, lat = np.radians(TEIDE)
    a, b, far = p["a"], p["b"], p["a"] + p["h"]
    inner = np.arctan(b**2 / a**2 * np.tan(lat))
    r = b / np.sqrt(1 - (1 - b**2 / a**2) * np.cos(inner) ** 2)
    towards = far - r * np.cos(inner) * np.cos(lon)
    east, up = r * np.cos(inner) * np.sin(lon), r * np.sin(inner)
    expected = (np.arctan(east / towards), np.arcsin(up / np.sqrt(towards**2 + east**2 + up**2)))
    found = np.array(grids.to_satellite(p).transform(*TEIDE)) / p["h"]
    assert found == pytest.approx(expected, abs=1e-8)


# --- from the list to the catalogue


class Shop:
    """The list and the files of the store, changeable between two questions."""

    def __init__(self) -> None:
        self.items: list[tuple[str, datetime, str | None, bytes]] = []  # id, start, made, file
        self.asked: list[str] = []
        self.before_page: Callable[[int], None] = lambda first: None

    def add(self, name: str, start: float, body: bytes, made: str | None = None) -> None:
        full = f"W_{name}_C_EUMT_{made}_x" if made else name
        self.items.append((full, minutes(start), made, body))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t"})
        if "/products/" in url.path:
            name = url.path.rsplit("/", 1)[1]
            self.asked.append(name)
            body = next(b for i, _, _, b in self.items if i == name)
            return httpx.Response(200 if body else 404, content=body)
        first = int(url.params["si"])
        self.before_page(first)
        # Stable: files of one scan stay in the order in which they were put here.
        listed = sorted(self.items, key=lambda i: i[1], reverse=True)
        page = listed[first : first + int(url.params["c"])]
        features = [
            {"properties": {"identifier": name, "updated": stamp(start), "date":
             f"{stamp(start)}/{stamp(start + timedelta(minutes=10))}",
             "productInformation": {"size": 1}}}
            for name, start, _, _ in page
        ]  # fmt: skip
        return httpx.Response(200, json={"features": features})


CLOUDS = [fixture.cloud_file(np.full((120, 120), n, np.int8)) for n in (1, 2)]


@pytest.fixture
def shop(monkeypatch: pytest.MonkeyPatch, clock: Callable[[datetime], None]) -> Shop:
    from spatial_ml.rasters import __main__ as program
    from spatial_ml.rasters.registry import SOURCES

    class Here:
        """In this process: starting another one for each case is slow."""

        def __init__(self, workers: int) -> None: ...
        def __enter__(self) -> None: ...
        def __exit__(self, *_: object) -> None: ...

    monkeypatch.setattr(program, "ProcessPoolExecutor", Here)
    monkeypatch.setattr(program, "now", lambda: minutes(5))
    monkeypatch.setitem(SOURCES["eumetsat-search"], "spacing_seconds", 0)
    monkeypatch.setitem(SOURCES["eumetsat-store"], "spacing_seconds", 0)
    monkeypatch.setenv(store.KEY, "k")
    monkeypatch.setenv(store.SECRET, "s")
    return Shop()


def fetch(shelf: Catalogue, shop: Shop) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(shop)) as http:
            return await ingest_store(shelf, http, "mtg-clm")

    return asyncio.run(run())


def at_noon(shelf: Catalogue) -> Any:
    return choose(shelf.versions("mtg-clm", "tenerife"), T, RETROSPECTIVE, AGE)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_two_unordered_files_are_a_conflict_in_either_order(
    shelf: Catalogue, shop: Shop, order: tuple[int, int]
) -> None:
    shop.add("older", -20, CLOUDS[0])
    for n in order:
        shop.add(f"file{n}", -10, CLOUDS[n])
    shop.add("not finished", 0, CLOUDS[0])
    found = fetch(shelf, shop)
    assert (found["chosen"], found["problem"]) == (None, "conflict")
    assert sorted(shop.asked) == ["file0", "file1"]
    choice = at_noon(shelf)
    assert choice.version is None and choice.passed_over == ("conflict at 2030-01-01T12:00:00Z",)
    # An older scan that is here already may be used, with its own time and the reason.
    give(shelf, CLOUDS[0], -10)
    back = at_noon(shelf)
    assert back.version.scan_end == minutes(-10) and back.age == timedelta(minutes=10)
    assert back.passed_over == choice.passed_over


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_a_known_correction_wins_in_every_order(
    shelf: Catalogue, shop: Shop, order: tuple[int, ...]
) -> None:
    files = [(CLOUDS[0], "20300101120100"), (CLOUDS[1], "20300101120300"),
             (CLOUDS[0], "20300101120200")]  # fmt: skip
    for n in order:
        shop.add(f"f{n}", -10, *files[n])
    found = fetch(shelf, shop)
    assert at_noon(shelf).version.revision == "20300101120300" and found["chosen"]
    assert len(shop.asked) == 1 and len(found["offered"]) == 3


@pytest.mark.parametrize("made", [None, "20300101120100"])
def test_the_same_revision_or_none_decides_only_when_the_content_is_the_same(
    shelf: Catalogue, shop: Shop, made: str | None
) -> None:
    shop.add("a", -10, CLOUDS[0], made)
    shop.add("b", -10, CLOUDS[0], made)
    first = fetch(shelf, shop)
    assert first["chosen"] and "problem" not in first
    assert [v["new"] for v in first["versions"]] == [True, False]
    assert at_noon(shelf).version.version_id == first["chosen"]
    shop.add("c", -10, CLOUDS[1], made)
    assert fetch(shelf, shop)["problem"] == "conflict"


def test_a_group_over_the_end_of_a_page_is_read_to_its_end(shelf: Catalogue, shop: Shop) -> None:
    for n in range(store.PAGE - 1):
        shop.add(f"future{n}", 10 * (n + 1), CLOUDS[0])
    shop.add("a", -10, CLOUDS[0])
    shop.add("b", -10, CLOUDS[1])  # the first of the second page

    def one_more(first: int) -> None:
        if first:  # and a new file arrives between the two pages
            shop.before_page = lambda _: None
            shop.add("new", 500, CLOUDS[0])

    shop.before_page = one_more
    found = fetch(shelf, shop)
    assert found["offered"] == ["a", "b"] and found["problem"] == "conflict"


def test_a_list_without_an_end_or_with_a_hole_gives_nothing(shelf: Catalogue, shop: Shop) -> None:
    for n in range(60):
        shop.add(f"x{n}", -10, CLOUDS[0])
    with pytest.raises(Unusable, match="not_whole"):
        fetch(shelf, shop)
    shop.before_page = lambda first: shop.items.clear() if first else None
    with pytest.raises(Unusable, match="list"):
        fetch(shelf, shop)
    assert shop.asked == [] and shelf.versions("mtg-clm", "tenerife") == []


def test_one_file_of_the_group_fails_and_none_is_kept(shelf: Catalogue, shop: Shop) -> None:
    shop.add("a", -10, CLOUDS[0])
    shop.add("b", -10, b"")
    with pytest.raises(Unusable):
        fetch(shelf, shop)
    assert shelf.versions("mtg-clm", "tenerife") == []


def test_a_stop_between_two_announcements_chooses_none(
    shelf: Catalogue, shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop.add("a", -10, CLOUDS[0])
    shop.add("b", -10, CLOUDS[1])
    whole = Catalogue.announce

    def only_first(self: Catalogue, version_id: int) -> bool:
        if version_id > 1:
            raise OSError("killed")
        return whole(self, version_id)

    with monkeypatch.context() as m:
        m.setattr(Catalogue, "announce", only_first)
        with pytest.raises(OSError, match="killed"):
            fetch(shelf, shop)
    again = Catalogue(shelf.folder)  # a new start
    assert at_noon(again).passed_over == ("incomplete at 2030-01-01T12:00:00Z",)
    assert again.reconcile()["announced"] == ["2"]
    assert at_noon(again).passed_over == ("conflict at 2030-01-01T12:00:00Z",)
    again.close()
