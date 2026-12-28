# Üzemeltetés helyben

Csak olyan parancs szerepel itt, amelyet lefuttattunk (2026-12-26 és 27, Windows 11, Docker 29.0.1). A parancsok Git Bashben értendők. PowerShellben a `VÁLTOZÓ=érték parancs` alak helyett `$env:VÁLTOZÓ = "érték"` kell, külön sorban.

## Tesztek

A projekt gyökeréből. A tesztszerver memóriában tárol, a leállításával minden adata elvész. Más projektneve és portja van (55433), mint a fejlesztői adatbázisnak.

```
docker compose -f compose.test.yaml up -d --wait
cd backend
uv sync --locked
uv run pytest            # Docker nélkül is fut
uv run pytest -m db      # valódi PostgreSQL, hibázik, ha a szerver nem fut
cd ..
docker compose -f compose.test.yaml down
```

Kafka és Flink is kell a `stream` tesztekhez, kb. 5 perc. Közben a tesztek szolgáltatásokat lőnek ki. A fejlesztői Kafkával és Flinkkel egyszerre ne fusson, a memória kevés hozzá.

```
docker compose -f compose.test.yaml --profile streaming up -d --build
cd backend
uv run pytest -m stream
cd ..
docker compose -f compose.test.yaml --profile streaming down -v   # csak tesztadat
```

## Egy mérés útja

Futó tesztszerver mellett, a `backend` mappából:

```
TENERIFE_MIGRATION_URL=postgresql://tenerife_owner:test-only@127.0.0.1:55433/tenerife uv run alembic upgrade head
uv run python examples/input_to_projection.py
```

## Fejlesztői adatbázis

1. Másold a `.env.example` fájlt `.env` néven, és adj meg három jelszót.
2. `docker compose --profile core up -d --wait`. A port 127.0.0.1:55432.
3. A `backend` mappából a migráció, a tulajdonosi jelszóval: `TENERIFE_MIGRATION_URL=postgresql://tenerife_owner:…@127.0.0.1:55432/tenerife uv run alembic upgrade head`

4. Gyűjtő, a `backend` mappából, beállított `TENERIFE_DATABASE_URL` mellett (`postgresql://tenerife_app:…@127.0.0.1:55432/tenerife`):

```
uv run python -m tenerife.ingestion.collector watch 7 TEMP 10   # felvétel, 10 percenként
uv run python -m tenerife.ingestion.collector watch 7 TEMP 10 2026-12-17   # ugyanez, visszamenőleg is
uv run python -m tenerife.ingestion.collector run               # élő kéréseket küld, Ctrl+C-ig
uv run python -m tenerife.messaging.relay run                    # külön terminál, TENERIFE_KAFKA=127.0.0.1:59092
uv run python -m tenerife.messaging.sink                         # külön terminál, ugyanazzal
```

A gyűjtő csak eltárolja a válaszokat. A számok a relay, a Flink és a sink után jelennek meg. Ehhez a projekt gyökeréből:

```
docker compose --profile core --profile streaming up -d --build
curl http://127.0.0.1:58081/jobs/overview                        # a feladat állapota RUNNING
```

Leállításkor a megkezdett kérést még befejezi. Kilövés után a félbemaradt feladat 2 perc múlva újra indul. Csak igazolt órájú állomás vehető fel, a lista az [allomasok.md](allomasok.md)-ben van.

5. Olvasás, ugyanazzal a `TENERIFE_DATABASE_URL` értékkel:

```
uv run uvicorn --factory tenerife.api:create_app --port 8010
curl http://127.0.0.1:8010/api/v1/stations/7/latest
uv run python -m tenerife.trace 9-20261226T124000Z   # az API observation_id mezője
uv run python -m tenerife.storage.audit              # 1-es kilépési kód: eltérés vagy ismeretlen
```

6. Felület, a `frontend` mappából, Node 22 vagy újabb, futó API mellett:

```
npm ci
npm run dev                # http://127.0.0.1:5180, csak erről a gépről érhető el
npm test                   # böngésző nélkül
npm run e2e                # a telepített Edge-dzsel, 360 és 390 px, axe-ellenőrzéssel. Képek: test-results/
```

A telepíthető, hálózat nélkül is induló változat: `npx vite build && npx vite preview`, http://127.0.0.1:5181. A `npm run dev` alatt nincs service worker. Windowson a tesztek nagybetűs meghajtóval (`C:`) indított mappából futnak, kis `c:` alatt a vitest hibát jelez.

A partvonal és az ikon újraépítése a `scripts/` két fájljával megy, a letöltés parancsa a `coast.mjs` elején van.

A böngészős tesztek szintetikus adatból dolgoznak, élő API nem kell hozzájuk.

Az állomásjegyzék (`providers/stations.json`) frissítése új leltárból: `uv run python -m tenerife.ingestion.inventory stations ../raw-data/UJ-MAPPA > src/tenerife/providers/stations.json`

Az egyeztetés naponta egyszer, 01:00 UTC után magától fut, ha a gyűjtő megy.

Állapot (`docker compose --profile core exec postgres psql -U postgres -d tenerife`):

```
SELECT kind, state, last_error, count(*) FROM queue.task GROUP BY 1, 2, 3;
SELECT provider, circuit, blocked_until, last_error FROM queue.quota;    -- miért áll a szolgáltató
SELECT * FROM queue.resource WHERE failures > 0;                         -- melyik cím hibázik
```

Ugyanez és minden más mérőszám egyetlen JSON-ban, csak olvasva. 1-es kilépési kód: emberre vár valami, az `attention` mondja meg, mi:

```
uv run python -m tenerife.status           # TENERIFE_KAFKA és TENERIFE_FLINK=http://127.0.0.1:58081 is megadható
uv run python -m tenerife.status --dedup   # teljes táblákat is számol, lassabb
```

**Jelszócsere:** a `.env` átírása egy már létező adatbázisban önmagában nem változtat jelszót. Előbb az adatbázisban cseréld, utána írd át a `.env`-ben is. Ezt az interaktív lépést még nem futtattuk, csak az `ALTER ROLE … PASSWORD` megfelelőjét:

```
docker compose --profile core exec postgres psql -U postgres
\password tenerife_app
\password tenerife_owner
\password postgres
```

Leállítás: `docker compose --profile core stop`. A `down -v` a gyűjtött adatot is törli.

## Ha elakad a Kafka–Flink-út

```
uv run python -m tenerife.messaging.relay status       # várakozó, félretett, hiányos, legrégebbi, utolsó haladás
uv run python -m tenerife.messaging.relay resend 60    # 60 percnél régebben elküldött, hiányos válaszok újra
uv run python -m tenerife.messaging.relay release      # félretett válaszok újra, egy azonosítóval csak az az egy
docker compose logs job --tail 20                      # miből indult újra a feladat
```

Ha a Kafka egy választ visszautasít, az egyre ritkábban próbálkozik (10 másodperctől 15 percig), a többi közben halad. Ha a hiba biztosan magában az üzenetben van, a 8. próbálkozás után félreteszi (`parked`), és a `status` 1-es kóddal lép ki. Ha a Kafka egésze nem érhető el, egyik válasznak sem számol próbálkozást. Az okot az `outbox.last_error` mutatja, a `release` az eredeti azonosítókkal küld újra.

Ismeretlen szolgáltató vagy adapterverzió esetén a válasz azonnal félretett, az ok „no adapter” kezdetű. Előbb a megfelelő programverziót kell telepíteni, utána `release`. Ha már elküldött válaszhoz hiányzik az adapter, a `resend 0` kell.

Az ismételt küldésnek nincs kettős hatása. A feladatot a `job` konténer tartja életben. Adott checkpointból vagy (`none`) a legrégebbi üzenettől így indítható, leállított `job` konténer és feladat mellett:

```
docker compose exec jobmanager sh /opt/tenerife/submit.sh from none
```

## Visszajátszás külön adatbázisba

Üres, migrált céladatbázis és a tesztkörnyezet Kafkája kell hozzá. `TENERIFE_DATABASE_URL`: forrás, csak olvasva. `TENERIFE_REPLAY_URL`: cél.

```
uv run python -m tenerife.storage.replay copy
# relay és sink a céladatbázissal, amíg a relay status 0 várakozót mutat
uv run python -m tenerife.storage.replay compare       # 0-s kilépési kód: nincs eltérés
```

A két oldalon ugyanazoknak a válaszoknak kell lenniük. Ha a forrás a másolás óta tovább gyűjtött, a `responses` sor eltérést jelez: ilyenkor forrásnak egy mentésből visszaállított adatbázist használj.

## Ellenőrzés: egyezik-e a ledger a tárolt válaszokkal

```
uv run python -m tenerife.storage.verify               # csak olvas, eltérésenként egy JSON-sor
```

Megtalálja, ha egy régi programváltozat hibás üzenetet fogadott el. Nem javít, a talált eltérésről ember dönt.

## Mentés

```
export MSYS_NO_PATHCONV=1
mkdir -p backups
docker compose --profile core exec -T postgres pg_dump -U postgres -Fc -f /tmp/tenerife.dump tenerife
docker compose --profile core cp postgres:/tmp/tenerife.dump backups/tenerife.dump
```

A `backups/` nem kerül Gitbe, viszont ugyanazon a lemezen van. Lemezhiba ellen máshová is másold.

## Visszaállítás külön adatbázisba

A meglévő adatbázist nem írja felül. Új szerveren a szerepköröket a `infra/postgres/10-roles.sh` hozza létre az első induláskor, a mentésben nincsenek benne.

```
docker compose --profile core exec -T postgres createdb -U postgres -O tenerife_owner tenerife_restore
docker compose --profile core cp backups/tenerife.dump postgres:/tmp/restore.dump
docker compose --profile core exec -T postgres pg_restore -U postgres --exit-on-error -d tenerife_restore /tmp/restore.dump
docker compose --profile core exec -T postgres psql -U postgres -c "REVOKE ALL ON DATABASE tenerife_restore FROM PUBLIC" -c "GRANT CONNECT ON DATABASE tenerife_restore TO tenerife_app"
```

Az utolsó sor kell: az adatbázisszintű jogokat a mentés nem viszi át, nélküle bármely szerepkör csatlakozhat.

**Minden visszaállítás után, az API indítása előtt új korszak kell** (tulajdonosi szerepkör, a visszaállított adatbázis címével):

```
TENERIFE_MIGRATION_URL=… uv run python -m tenerife.storage.epoch "visszaállítva a … mentésből"
```

Ebből tudják a telefonok, hogy az alacsonyabb verziószám most szándékos. Más adatbázisba vagy szerverre töltött mentésnél az API 503-at ad (`restored_database_needs_new_epoch`), amíg ez el nem készül. Lemezképből vagy pillanatképből ugyanarra a szerverre visszaállítva ezt nem veszi észre, ott a parancs elhagyása néma hiba: a telefonok a régi állapotot mutatják, amíg az el nem avul. A szerver órájának pontosnak kell lennie.

## Visszaállítási próba

Futó fejlesztői rendszer mellett is mehet, az élő adatbázist csak olvassa. Friss mentést készít a `backups/` mappába, majd egy új, üres szerverre (külön konténer, 55434-es port) visszatölti. Összeveti minden tábla minden sorát, a szerkezetet és a jogokat egy tiszta telepítéssel, kipróbálja az API-t, a `verify` és a `rebuild` parancsot. A végén a saját konténerét törli, a mentés megmarad.

```
backend/.venv/Scripts/python.exe tools/restore/drill.py    # 0-s kilépési kód: minden lépés egyezett
```

2026-12-27-én 1 022 951 sor, 25,5 MB-os mentés: a visszatöltés 16,5, a teljes próba 96 másodperc volt.

Ugyanez kis linuxos gépen, két korlátozott konténerrel (1 mag, 512 MB), meglévő mentésből és a commitolt kóddal. Kafka és Flink nélkül:

```
sh tools/restore/linux.sh backups/FILE.dump
```

Új szerveren a Kafka üres. Ha a mentésben befejezetlen válasz van (`unfinished answers`), az új korszak után, futó Kafka és Flink mellett `relay resend 0` kell. Ezt a lépést új szerveren, valódi mentésből még nem futtattuk.

## Ellenőrzés: nézet újraépítése

A ledgerből új sémába építi a nézetet, és összeveti az élővel. Az élő nézetet csak olvassa. Nulla eltérésnél a kilépési kód 0.

```
TENERIFE_MIGRATION_URL=… uv run python -m tenerife.storage.rebuild rebuild_20261226
```

A séma megmarad vizsgálatra. Minden futáshoz új név kell.

## Migráció

Visszafelé nincs automatikus út, mert a ledger törlése adatvesztés. Migráció előtt ments, hiba esetén a mentést állítsd vissza külön adatbázisba.

**M4.5, 0007 és 0008:** csak új oszlopok és egy új tábla. Sorrend: gyűjtő, relay, sink és API leállítása, mentés, `uv run alembic upgrade head`, `verify`, indítás. Az új program a régi sémával nem indul el. Visszaút: a régi program az új sémával is működik, mert a bővítést nem ismeri, ezért a séma maradhat.

**M5.1c, 0009 és 0010:** a 0010 a legnagyobb táblát (`source_row`) újraírja, közben zárolja, és átmenetileg a tábla méretének megfelelő szabad hely kell. Sorrend: minden gyűjtő, a relay, a sink és az API leállítása, mentés, `uv run alembic upgrade head`, `verify`, indítás. Az új program a régi sémával nem indul el. Mért idő és visszaút: [M5.1c-MIGRATION](../review/M5.1c-MIGRATION.md).

## Ismételt sorok hivatkozással (alapból kikapcsolva)

A relay környezeti változója dönt: `TENERIFE_DEDUP_MODE=off|shadow|active`. Az `off` a korábbi viselkedés. A `shadow` mindent teljes úton küld, és csak feljegyzi, mit hagyna ki. Az `active` a bizonyítottan ismételt sorokat hivatkozással tárolja, ehhez a tulajdonos engedélye is kell az adatbázisban. **A fejlesztői adatbázison a `shadow` 2026-12-28 óta fut, Ádám jóváhagyásával. Az `active` a külső ellenőrzés és Ádám külön jóváhagyása előtt nem kapcsolható be.** Részletek: [M5.1c-DEDUP](../review/M5.1c-DEDUP.md).

```
uv run python -m tenerife.storage.dedup status                                     # csak olvas
TENERIFE_MIGRATION_URL=… uv run python -m tenerife.storage.dedup permit "indok"    # tulajdonosi szerepkör
uv run python -m tenerife.storage.dedup expand                                     # visszaút: minden hivatkozásból teljes sor
```

Kikapcsolás: a relay újraindítása `off` móddal. A meglévő hivatkozások érvényesek maradnak, az új program olvassa őket. Régi programra csak az `expand` után szabad visszaállni.

## Új források: AEMET, METAR, levegőminőség

A 0009 és 0010 migráció kell hozzá. A Cabildo gyűjtője mellett, szolgáltatónként külön folyamatban, ugyanazzal a `TENERIFE_DATABASE_URL` értékkel. Így egyik szolgáltató vagy folyamat hibája sem állítja meg a többit. A `--provider` nélküli `run` a Cabildo. Döntések: [ADR-007](../review/ADR-007.md), [M5.1c-ASYNC](../review/M5.1c-ASYNC.md).

```
uv run python -m tenerife.ingestion.collector run --provider aemet   # AEMET_API_KEY is kell
uv run python -m tenerife.ingestion.collector run --provider metar   # külön terminál
uv run python -m tenerife.ingestion.collector run --provider air     # levegőminőség: csak saját gépen
uv run python -m tenerife.ingestion.sources status                 # 1-es kilépési kód: 3 órája nincs jó válasz
```

A levegőminőségi állomások csak akkor látszanak, ha az API `TENERIFE_LOCAL_SOURCES=1` mellett indul. Más által elérhető gépen ne állítsd be, amíg nincs engedély.

Hosszú leállás után csak a válasz ablaka jön vissza: AEMET 12, METAR 3, levegő 24 óra. A korábbi lyuk megmarad.

## AEMET-kulcs: beállítás és csere

A kulcs csak a gitignore-olt `.env` fájlban él, `AEMET_API_KEY` néven. A `tools/discovery/` onnan olvassa, a gyűjtő (`collector run --provider aemet`) az azonos nevű környezeti változóból. Fejlécben megy el, URL-ben soha.

**Csere** lejárat előtt, vagy azonnal, ha a kulcs máshol is megjelent:

1. Kérj új kulcsot az [AEMET OpenData](https://opendata.aemet.es/centrodedescargas/altaUsuario) oldalán. E-mailben érkezik.
2. Írd át a `.env` megfelelő sorát. Ne másold csevegésbe, parancssorba vagy jegyzetbe.
3. Próbáld ki: `backend/.venv/Scripts/python.exe tools/discovery/aemet.py proba /observacion/convencional/datos/estacion/C430E`. Izaña soraival kell válaszolnia.
4. Ha egy program már használja, indítsd újra.
5. Ellenőrizd, hogy nem került Gitbe: `git grep -nE "eyJ[A-Za-z0-9_-]{10,}\."`. Nem adhat találatot.

A régi kulcs visszavonására nem találtunk dokumentált módot, ezért kiszivárgott kulcsnál írj az AEMET-nek. A mostani kulcs a saját lejárati mezője szerint 2027-04-05-ig érvényes.
