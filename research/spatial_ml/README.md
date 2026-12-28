# Hőmérsékleti becslés · kísérlet (M6)

Adott időpont léghőmérsékletét becsli egy elrejtett állomás helyén, a többi állomás méréséből. **Nem mérés, nem előrejelzés, és nem része az alkalmazásnak.** Az adatbázist csak olvassa.

- [Döntési javaslat](../../review/ADR-008.md) · [mezőtérkép](FIELD-MAP.md) · [átadás és mérések](../../review/M6.1-RESPONSE.md)

## Futtatás

Ebből a mappából. A `work/` nincs Gitben, ide kerül minden adat és futás.

```sh
uv sync                                   # a becsléshez elég
uv run python -m spatial_ml fixture --out work/fixture
uv run python -m spatial_ml benchmark --input work/fixture --out work/runs \
    --config configs/fixture.json --open-test
uv run python -m spatial_ml replay --manifest work/runs/<run_id>/manifest.json
```

Kilépési kód: 0 rendben, 1 a visszajátszás eltér, 2 elutasított kérés.

## Valódi adat, csak olvasva

```sh
uv sync --extra export                    # ehhez kell a backend csomagja is
# TENERIFE_DATABASE_URL: az app szerepkör címe, lásd docs/LOCAL.md
uv run python -m spatial_ml export --from 2026-12-25T00:00Z --to 2026-12-27T13:00Z \
    --known 2026-12-27T16:24Z --out work/real/back
uv run python -m spatial_ml benchmark --input work/real/back --out work/runs-real --accept-raw
uv run python -m spatial_ml delays --input work/real/back --from 2026-12-26T22:00Z --to 2026-12-27T10:00Z
uv run python -m spatial_ml capture --out work/captures
```

- `--known cutoff`: csak a T+5 percig rögzített döntések. Egy időpont: az addig rögzítettek
- `--cutoff-minutes 30`: a T+30 percig rögzítettek, összehasonlításhoz. Az alapérték 5 maradt, a `capture` csak ezzel megy
- `capture`: megvárja a következő határidőt, és 15 másodperccel előtte menti, ami olvasható. Csak ez `as_known`
- `--accept-raw`: a forrás által nem ellenőrzött értékeket is elfogadja. Alapból csak az ellenőrzötteket
- `--open-test`: megnyitja a lezárt időszakot. Minden megnyitás bekerül az `opened-tests.jsonl` fájlba

Két határidő összevetése ugyanazokon az elrejtett méréseken. A `truth` a később rögzített, teljes export:

```sh
uv run python -m spatial_ml cutoffs --truth work/cut/truth --cut work/cut/t05 --cut work/cut/t30 --out work/cut/result
```

## Műhold és radar (M7)

Egyszeri, kézi kérések. Nincs folyamatos gyűjtés, és semmi sem kerül az alkalmazásba. [Átadás](../../review/M7.1-RESPONSE.md) · [döntési javaslat](../../review/ADR-009.md) · termékek és jogok: [products.json](src/spatial_ml/rasters/products.json)

```sh
uv sync --extra rasters                   # a radarhoz --extra export is kell
R="uv run python -m spatial_ml.rasters"

# Hálózat nélkül, kitalált adattal
$R world --out work/world
uv run python -m spatial_ml benchmark --input work/world/m6 --out work/world/m6-runs
M6=work/world/m6-runs/<run_id>            # a fenti futás: az ott kiválasztott recepttel számol az A–D
$R compare --snapshot work/world/m6 --features work/world/features --reference $M6 --out work/world/run
$R replay --snapshot work/world/m6 --features work/world/features --reference $M6 --run work/world/run
$R trace --features work/world/features --run work/world/run --time 2030-01-01T06:00:00Z --place grid/0

# Valódi források
$R discover                               # méret, késés, hézag. Fájlt nem tölt le
$R ingest --product eumetview-ir105 --time 2026-12-27T16:30:00Z
$R ingest --product aemet-radar-ca        # AEMET_API_KEY, TENERIFE_DATABASE_URL
$R ingest --product mtg-clm               # EUMETSAT_CONSUMER_KEY, EUMETSAT_CONSUMER_SECRET
$R preview --out work/preview.html
$R timeline --snapshot work/real/back --out work/timeline.html     # mért pontok, felhőkép, radar egy idővonalon
$R timeline --snapshot work/real/back --without-pictures --out work/timeline-dead.html
$R status

# Valódi állomásadat mellé
$R extract --snapshot work/real/back --max-age mtg-clm=30 --point racs/0,-16.6,28.3,900 --out work/features
$R compare --snapshot work/real/back --features work/features --reference work/runs-real/<run_id> --out work/compare
```

- A program a `.env` fájlt nem olvassa, a kulcsokat környezeti változóból veszi. A minta: [.env.example](../../.env.example)
- Kilépési kód: 0 rendben, 1 blokkolt vagy elutasított termék, hibás tár vagy eltérő visszajátszás, 2 elutasított kérés
- **Leállítás:** Ctrl+C bármikor. Utána `$R reconcile`: befejezi a félbemaradt bejegyzést, és megnevezi az árva, hiányzó vagy sérült fájlt. Nem töröl
- **Visszaállítás:** a teljes `work/rasters` mappa másolata elég, futó program nélkül. Az eredeti nagy fájl nincs meg, csak az ellenőrzőösszege és a kivágat
- **Megőrzés:** automatikus törlés nincs. Egy `extract` mappa a saját rácsait is tartalmazza, ezért a tár nélkül is visszajátszható

Az idővonal egyetlen helyi fájl, hálózati kérése nincs. Minden réteg a saját idejét írja ki, a hiányzó felvétel helyét nem tölti ki a szomszédos. A felhőkép illeszkedését a partvonalhoz képenként méri, és kiírja, ha a kép ehhez nem elég kontrasztos. **Nyitott:** a radar vetülete és gépi időpontja, ezért az külön panelen van.

## Ellenőrzés

```sh
uv run pytest -q                          # kb. 3 perc
uv run pytest -q -m db                    # előtte: docker compose -f compose.test.yaml up -d --wait
uv run ruff check . && uv run mypy        # a mypyhoz is kell az export kiegészítés
```

Eltávolítás: a mappa törölhető, más kód nem hivatkozik rá.
