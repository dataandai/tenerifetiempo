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
- `capture`: megvárja a következő határidőt, és 15 másodperccel előtte menti, ami olvasható. Csak ez `as_known`
- `--accept-raw`: a forrás által nem ellenőrzött értékeket is elfogadja. Alapból csak az ellenőrzötteket
- `--open-test`: megnyitja a lezárt időszakot. Minden megnyitás bekerül az `opened-tests.jsonl` fájlba

## Ellenőrzés

```sh
uv run pytest -q                          # kb. 100 másodperc
uv run pytest -q -m db                    # előtte: docker compose -f compose.test.yaml up -d --wait
uv run ruff check . && uv run mypy        # a mypyhoz is kell az export kiegészítés
```

Eltávolítás: a mappa törölhető, más kód nem hivatkozik rá.
