# Adatszótár

A szabályok a [DATA.md](DATA.md)-ben, a pontos séma a [migrációkban](../backend/src/tenerife/storage/migrations/versions/) van.

## `ledger`: a futtatói szerep csak olvas és beszúr

| Tábla | Egy sor jelentése | Fontos mezők |
|---|---|---|
| `stream` | Egy pontosan meghatározott mérési folyam | Szolgáltató, állomás, szenzor, telepítés, mérés, statisztika, időszabály. Bármelyik eltér, az másik folyam |
| `source_row` | Egy azonosított forrássor, egyszer. Egyben inbox | `event_id`: válasz + hely a válaszban. `outcome`: `fact`, `missing`, `quarantined`. `content`: az azonosság alapja, karanténnál az ok kódja is |
| `assertion` | A forrás egy egyedi állítása egy időpontról | `value_text` a forrás szövege, `value_number` ugyanaz összehasonlításhoz. `revision` csak valódi forrásverzió |
| `decision` | Egy időpont üzleti állapotának változása | `seq`: folyamonkénti helyi sorszám, a forrás igazságáról nem mond semmit. `rule_version` |
| `decision_evidence` | A döntéskor ismert állítások | Csak állapotváltozáskor keletkezik. Az összes bizonyíték: `assertion` és `source_row` |
| `anomaly` | Ismert `event_id` más tartalommal | Az első tartalom marad érvényben, a második itt látszik |
| `receipt` | Egy HTTP-próbálkozás. Teljes válasznál státusz és törzs, különben a `failure` oka |
| `raw_body` | Egy eredeti választörzs bájtra pontosan. Azonos törzs egyszer van meg, a `receipt` sorok külön maradnak |

## `queue`

| Tábla | Egy sor jelentése |
|---|---|
| `outbox` | Egy eltárolt válasz feldolgozási feladata. Üres `result`: vár. `delivered`: a sorai a ledgerben vannak. `unusable`: a teljes válasz értelmezhetetlen, az ok a `detail` mezőben |
| `watch` | Egy gyűjtendő folyam: állomás, mérés, ütem, kezdőnap. A `sensor` és `unit` a katalógusból jön, naponta ellenőrizve |
| `task` | Egy elvégzendő lekérés: `catalogue`, `live` vagy `backfill`. `generation`: hányadik bérlet, régi bérlő nem zárhatja le |
| `quota` | Szolgáltatónként a következő engedélyezett kérés ideje és az esetleges szünet oka |

## `projection`: törölhető és a ledgerből újraépíthető

| Tábla | Egy sor jelentése |
|---|---|
| `observation` | Egy mérési időpont érvényes állapota. `withdrawn` és `conflict` mellett nincs érték |
| `stream_head` | Folyamonként egy sor: utolsó `seq`, legfrissebb mérési idő. Ennek sorzára sorosítja az írókat |

`observed_at` a forrás szerinti mérési idő. `recorded_at` a helyi rögzítés ideje, nem a commité. Minden időpont UTC.

## Lekérdezések

- „Mi érvényes most?” → `projection.observation`
- „Mit mutattunk az N. döntés után?” → `known_at(stream, N)`, csak a `decision` táblából
- „Melyik sorból jött a szám?” → `examples/input_to_projection.py`
