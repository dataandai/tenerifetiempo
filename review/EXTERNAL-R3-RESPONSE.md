# Válasz az M4.5 külső review-ra

- Dátum, környezet: 2026-12-26, Windows 11, Docker, Python 3.12, PostgreSQL 17.12, Kafka 4.2.2, Flink 2.2.2, Node 26.15.1
- Vizsgált állapot: `main`, `104dd8c`, helyi módosítás nélkül. Az „előtte” oszlop erre vonatkozik
- A review által M4a-ként megadott `5ff1047` a kiinduló csomag. Az M4a commitja `8d55e3e`, az M4b–c-é `104dd8c`
- Javítások: `a5a937b` (P0-01, P0-02, P1-01), `609d4bc` (P1-02, P1-03, P1-04), `bd9559a` (Kafka–Flink- és böngészős tesztek). A P2-tételeknél nem változott kód
- Hiba csak eldobható tesztadatbázisban és teszt-topicokban volt. A fejlesztői adatból a javítás közben csak mentés és olvasás történt, a migrációja utána futott le

## Összefoglaló

A két P0 és a négy P1 valós, mindegyiket bukó teszt igazolta a javítás előtt. A P1-03 egyik feltevése, az elrejtett ismétlődés, nem áll. A P2-02-ben a korábbi tárhelybecslésünk két és félszeresen alacsony volt.

| ID | Minősítés | Reprodukció és előtte | Javítás, hely vagy commit | Utána | Maradék kockázat |
|---|---|---|---|---|---|
| P0-01 | CONFIRMED | 144 soros válasz, 100 sor `rows=100` mezővel: az állapot `delivered`. A `rows=100000000` érték 24,6 GB memóriát foglaltatott le, a futást le kellett állítani | A várt sorok a tárolt törzsből jönnek, `contract.expected`, `outbox.settle`. `a5a937b`, [ADR-004](ADR-004.md) | Nyitva marad, `resend` után 144 sor, majd `delivered`. Hamis szám sem zár, sem foglal | Ha az üzenetkészítés szabálya változik, a Kafkában lévő régi üzenetek elutasítva, kézi `resend` kell |
| P0-02 | CONFIRMED | Azonos `event_id`, előbb `26.60`, aztán `22.60`: az API a `26.60`-at mutatta, a valódi sor anomália lett. Tíz különböző mezőcsere mind bejutott | A sink csak a tárolt válaszból készített üzenettel teljesen azonosat fogad el, `contract.confirm`. `a5a937b` | Hat sorrend és kötegelés, minden commit után API-lekérdezéssel: a `26.60` sosem látszik, a `22.60` bejut, a hibás kísérlet a `rejected_message` táblában van | Aki a PostgreSQL-ben tárolt törzset írja át, azt ez nem fogja meg. A törzs SHA-256 ellenőrzése az adatbázisban van |
| P1-01 | CONFIRMED | Az első küldhetetlen válasz mellett a másik kettő sosem ment ki. Egy fél Unicode-párt tartalmazó sor (`\ud800`) le is állította a relayt | Válaszonkénti várakozás és félretétel, `relay.py`, `outbox.postpone`, 0007-es migráció. `a5a937b` | A másik kettő halad. 8 próbálkozás után félretéve, újraindítás után is. Teljes kiesésnél 0 próbálkozás számolódik | Ha a Kafka elérhető, de tartósan bizonytalan hibát ad, a válasz 15 percenként próbálkozik korlát nélkül. A `status` mutatja, riasztás még nincs |
| P1-02 | CONFIRMED | 12:31 v102 után a 12:32 v101 felváltotta a jobbat. X v9, Y v19 is átment | `projection_epoch`, `storage/epoch.py`, 0008-as migráció, `isStep` a `live.ts`-ben. `609d4bc` | A review táblázatának minden sora teszt, plusz két fül, régi tárolt adat és hálózat nélküli újranyitás valódi böngészőben | Lemezképből ugyanarra a szerverre visszaállítva kézzel kell új korszakot adni. A szerver órája legyen pontos |
| P1-03 | PARTIAL | Törölt bizonyítéki kapcsolat mellett is „egyezik” volt az eredmény. 302 400 soron 719 MB csúcsmemória. Ismétlődést viszont nem rejthetett el, lásd lent | Rendezett, folyamatos összehasonlítás és oldalankénti önellenőrzés, `replay.py`, `verify.py`. `609d4bc` | 38 MB csúcsmemória ugyanott, a hiányzó kapcsolat jelezve | Lassabb: 302 400 soron 4 helyett 71 másodperc. Csak azonos válaszkészletet lehet összevetni |
| P1-04 | CONFIRMED | Tárolt állapotból a térkép, a Völgy és az Állomás is kiírta a számot. Az API szintén | Egy szabály a kliensen (`unusable`) és az API-ban (`usable`). `609d4bc` | Sem jelölő, sem darabszám, sem lista, sem grafikon. A bizonyíték az `observations/{id}` alatt megmarad | Hálózat nélkül a kliens az utolsó ismert állapotot tudja, ezt ki is írja |
| P2-01 | CONFIRMED | 3 másodperces adatbáziszárnál a ciklus 2955 ms-ig állt, 12 másodpercesnél 10 086 ms-ig, utána a gyűjtő hibával kilépett | Nem változott | Mérés, javaslat lent | Ma egy forrás van, nincs, akit feltartson. A kilépés miatt felügyelő kell |
| P2-02 | CONFIRMED | A dokumentált becslés 270 + 50 MB/nap volt | Nem változott, a `STATUS.md` száma javítva | Mért arányból kb. 815 MB/nap a PostgreSQL-ben, a Kafkában kb. 16 GB állandósul | Saját szerver előtt megőrzési döntés kell |

## P0-01 és P0-02

Egyetlen ellenőrzés oldja meg mindkettőt: a tárolt válaszból készült lista megadja a darabszámot és minden sor tartalmát is. A Kafkában utazó üzenet csak állítás.

**Mit jelent a `delivered`:** a tárolt válasz minden pozíciója a megfelelő folyamban, a válaszból következő tartalommal a ledgerben van, tényként, hiányként vagy karanténban. A még fel nem dolgozott sor egyszerűen nincs ott, és a válasz nyitva marad.

**Változott szabály:** ha a Flink másképp értelmezi az időt, mint a Python, a sor eddig karanténba került. Így viszont egy sérült Flink-eredmény elfoglalta a valódi sor helyét. Most az üzenet elutasított, a válasz nyitva marad.

**Szolgáltatói javítás:** új átvétellel jön, a szabályai nem változtak. Külön teszt van rá.

**Többletköltség** (medián, helyi teszt-PostgreSQL):

| Terhelés | Előtte | Utána |
|---|---|---|
| 144 sor egy kötegben | 57 ms | 62 ms |
| 144 sor egyesével | 1878 ms | 2280 ms |
| 8784 sor, 500-as kötegekben | 7255 ms | 10 297 ms |

**A javítás előtti átvételek:** `python -m tenerife.storage.verify`, csak olvas. A fejlesztői adatbázis visszaállított másolatán 256 válasz, 64 167 sor, 0 eltérés.

## P1-01

- **Az üzenet hibája** (túl nagy, érvénytelen, vagy a program nem tudja elkészíteni): 10 másodperctől ritkuló próbálkozás, a 8. után `parked`. A `relay release` az eredeti azonosítókkal küldi újra
- **A Kafka hibája:** ha a topic nem elérhető, egyik válasz sem kap hibapontot, a relay vár
- **Bizonytalan hiba elérhető Kafka mellett:** csak az az egy válasz vár, legfeljebb 15 percet
- **Részleges ACK után** a teljes válasz megy újra, azonos azonosítókkal. A tesztben a fele már bejutott, a végén minden sor egyszer van meg
- **Fordított sorrend egy folyamon belül:** a végállapot azonos
- `relay status`: várakozó, félretett, hiányos, legrégebbi elem kora, utolsó küldés és utolsó teljes feldolgozás ideje

## P1-03

**Ismétlődés:** a `set()` nem rejthetett el ismétlődő sort. A `source_row.event_id` elsődleges kulcs, a `projection.observation` kulcsa folyam és idő, a folyam hét mezője pedig együtt egyedi. A valós hiba a memóriahasználat és a szűk vizsgálat volt.

**Mit hasonlít össze:** átvételek és törzsek, eredmények (a függőben lévő is), forrássorok karanténnal, tények, nézet, folyamfejek. Mindkét oldal egy `REPEATABLE READ` pillanatképből, rendezve.

**Mit ellenőriz oldalanként:** bizonyítéki kapcsolatok, a nézet egyezése az utolsó döntéssel, a folyamfej, és a sorok egyezése a tárolt válasszal.

**Mi térhet el jogosan:** a döntések, elutasított üzenetek és anomáliák száma, mert az érkezési sorrendtől függ. Ezeket külön kiírja.

| Forrássor | Régi csúcsmemória, idő | Új csúcsmemória, idő |
|---|---|---|
| 20 160 | 85 MB, 0,3 s | 37 MB, 4,9 s |
| 80 640 | 223 MB, 1,0 s | 37 MB, 14,6 s |
| 302 400 | 719 MB, 4,3 s | 38 MB, 71 s |

Az első saját változatom 144 jó kapcsolatot hibásnak jelzett, mert időbélyegre támaszkodott, és a Docker órája időnként visszalép. Javítva, külön teszttel.

## P2-01 · Lassú adatbázis

Helyi szimulátor, a `queue.watch` tábla zárolva. A „szál” sor kísérlet: a tervező hívás külön szálon futott.

| Zár | Változat | Leghosszabb állás | Leállítás ideje | Hiba |
|---|---|---|---|---|
| nincs | mai | 22 ms | 0,00 s | – |
| 3 s | mai | 2955 ms | 2,41 s | – |
| 3 s | szál | 19 ms | 2,42 s | – |
| 12 s | mai | 10 086 ms | 9,57 s | `LockNotAvailable` |
| 12 s | szál | 17 ms | 9,30 s | `LockNotAvailable` |

**Javaslat:** most ne változzon. A második forrás (M5) külön folyamatban fusson, így az egyik adatbázis-várakozása nem érinti a másikat, és nem kell aszinkron kapcsolatkészlet. A leállítást egyik változat sem gyorsítja. A 10 másodperces zárkorlát utáni kilépés miatt a szerveren felügyelő kell.

## P2-02 · Tárhely

**Miért volt alacsony a becslés:** egy élő lekérés két napot kér, átlagosan 217 sort, nem egy részleges napot.

**Mérés:** egy szimulált nap 9 folyammal, 807 válasz, 175 119 sor. A tervezett ütem 8784 élő válasz és 95 egyeztetés naponta, kb. 2,02 millió sor.

| Tétel | Bájt soronként | Naponta | 30 nap | 365 nap |
|---|---|---|---|---|
| Bizonyíték, `source_row` tábla | 205 | 414 MB | 12,4 GB | 151 GB |
| Bizonyíték, indexek | 178 | 360 MB | 10,8 GB | 131 GB |
| Eredeti törzsek, tömörítve | 10,7 | 22 MB | 0,6 GB | 8 GB |
| Tények, döntések, nézet, sor, feladatok | 9,6 | 19 MB | 0,6 GB | 7 GB |
| **PostgreSQL összesen** | **404** | **815 MB** | **24 GB** | **298 GB** |
| Kafka, két topic, tömörítés nélkül | 1116 | 2,3 GB | 16 GB (7 napnál megáll) | 16 GB |
| WAL-forgalom | 674 | 1,4 GB | lemezen kb. 1 GB, archiválás nincs | ugyanaz |
| Egy teljes mentés növekedése | 23–40 | 47–81 MB | 1,4–2,4 GB | 17–30 GB |

Ellenőrzés a fejlesztői adaton: a Kafkában 1096 bájt soronként. A 30 és 365 napos oszlop számítás, nem mérés.

**Visszaállítási próba:** a fejlesztői adatbázis mentése 2,6 MB. Külön konténerbe visszaállítva 1,4 s, a két migráció 1,4 s, `verify` 0 eltérés, nézet újraépítése 0 eltérés.

**A fejlesztői adatbázis migrációja (2026-12-26, a review-válasz első változata után):** friss mentés, majd 0006 → 0008. A sorok száma minden korábbi táblában változatlan, `verify`: 256 válasz, 64 167 sor, 0 eltérés. Az élő gyűjtés ezen a sémán még nem futott.

**Feladatok archiválása:** a visszaállított másolaton 40 napot előreléptetve a tervező 475 pótló feladatot írt elő 3705 napra. Miután ezeket késznek jelöltük, 0 maradt. A `done` sorok törlése után újra 476. Tehát ma nem szabad törölni őket.

**Javaslat, sorrendben:**

1. Az élő lekérés csak a mai napot kérje, a tegnapit óránként. Ez az élő sorok kb. felét megspórolja (számítva 49%)
2. Tömörítés a két Kafka-topicon
3. Archiválás előtt külön tábla a lefedett napoknak, és a tervező abból dolgozzon
4. A `source_row` havi particionálása, hogy a régi hónap egyben archiválható legyen

Egyiket sem vezettem be, adatot nem töröltem.

## R4 · Felület

**P1-02:** a sorrendet előbb a korszak dönti el, aztán a verziók. Egy korszakon belül egyetlen folyam sem léphet vissza, akkor sem, ha az óra későbbit mutat. Ha egy válaszban az egyik folyam előre, a másik hátra lépne, az egész válasz elmarad.

**Mikor változik a korszak:** visszaállítás után a `python -m tenerife.storage.epoch` paranccsal. A szám csak nőhet. Más adatbázisba vagy szerverre töltött mentésnél az API 503-at ad, amíg ez el nem készül. Lépések: [runbook](../docs/runbook.md).

**Több fül:** egy lassabb fül nem írhatja felül a frissebb tárolt választ, és a fülek átveszik egymás újabb állapotát. Korszakváltáskor a régi korszak minden tárolt válasza törlődik a telefonról.

**A korábbi teszt visszaállítási esete** megmaradt, korszakkal kiegészítve. Az eredeti elvárás, hogy a későbbi idő önmagában elég, hibás volt.

**P1-04:** a szabály a jelenlegi állomásadat szerint dönt, nem a gyűjtéskori szerint. A távolság szerinti legközelebbi állomás lehet ilyen, de szám helyett az okot írja ki.

**Termékdöntések:** nem változtak. Hiányos napon a szélsőérték marad a „beérkezett mérésekből” magyarázattal, a csoport darabszámot mutat, az eredeti tizedesalak megmarad.

## Regresszió

Tiszta klónból, a `bd9559a` commiton, a frontend ugyanezen a commiton a munkafában.

| Réteg | Parancs | Eredmény |
|---|---|---|
| Python | `uv run pytest -m "not db and not stream"` | 221 PASS |
| PostgreSQL | `uv run pytest -m db` | 189 PASS |
| Kafka–Flink | `uv run pytest -m stream` | 19 PASS |
| Frontend | `npx tsc`, `npx vitest run` | hibátlan, 66 PASS |
| Böngésző | `npm run e2e`, Edge, 360 és 390 px | 28 PASS |
| Stílus, típusok | `ruff check`, `ruff format --check`, `mypy` | hibátlan |
| Régi program, új séma | `104dd8c` adatbázis-tesztjei a 0007 és 0008 migrációval | 134 PASS |

**NOT RUN**

- Élő próba a Cabildo-forrással ezen a commiton
- Valódi telefon, iPhone, HTTPS és Linux
- 12 órás szünet a Kafka–Flink-úton (T14)
- Mérés 302 400 sor felett, és 30 napos valódi növekedés

**Migráció és visszaút:** a 0007 és a 0008 csak bővít. Előtte mentés, hiba esetén a régi program az új sémával is fut. Sorrend: [runbook](../docs/runbook.md).

## Független újraellenőrzés

Nem kell hozzá a megvalósító összefoglalója, elég a repó.

1. A két P0 a régi kódon. Az újabb parancs tesztje kimarad, a `100000000` eset is, mert több tíz GB memóriát foglal. Várt eredmény: 20 bukás, 8 siker

```
git checkout 104dd8c
docker compose -f compose.test.yaml up -d --wait
git show bd9559a:backend/tests/test_integrity_db.py | sed -e '/^# --- What older/,$d' -e '/storage.verify import/d' -e 's/import raw_messages, source_row, stream_key/import raw_messages/' -e 's/import connect, record/import connect/' > backend/tests/test_integrity_db.py
cd backend && uv run pytest -m db tests/test_integrity_db.py -k "not 100000000"
```

2. A felületé: ugyanott `frontend/tests/restore.test.tsx` és `usable.test.tsx`, változtatás nélkül. Várt eredmény: 15 bukás, 7 siker
3. A javítás: `docker compose -f compose.test.yaml --profile streaming up -d --build --wait`, majd a fenti parancsok
4. Érdemes támadni: `contract.confirm`, `outbox.settle`, a `REFUSED` hibakódok listája a `relay.py`-ban, és az `isStep`
