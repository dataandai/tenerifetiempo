# Adatszótár

A szabályok a [DATA.md](DATA.md)-ben, a pontos séma a [migrációban](../backend/src/tenerife/storage/migrations/versions/0001_ledger.py) van.

## `ledger`: a futtatói szerep csak olvas és beszúr

| Tábla | Egy sor jelentése | Fontos mezők |
|---|---|---|
| `stream` | Egy pontosan meghatározott mérési folyam | Szolgáltató, állomás, szenzor, telepítés, mérés, statisztika, időszabály. Bármelyik eltér, az másik folyam |
| `source_row` | Egy azonosított forrássor, egyszer. Egyben inbox | `event_id`: válasz + hely a válaszban. `outcome`: `fact`, `missing`, `quarantined`. `content`: az azonosság alapja, karanténnál az ok kódja is |
| `assertion` | A forrás egy egyedi állítása egy időpontról | `value_text` a forrás szövege, `value_number` ugyanaz összehasonlításhoz. `revision` csak valódi forrásverzió |
| `decision` | Egy időpont üzleti állapotának változása | `seq`: folyamonkénti helyi sorszám, a forrás igazságáról nem mond semmit. `rule_version` |
| `decision_evidence` | A döntéskor ismert állítások | Csak állapotváltozáskor keletkezik. Az összes bizonyíték: `assertion` és `source_row` |
| `anomaly` | Ismert `event_id` más tartalommal | Az első tartalom marad érvényben, a második itt látszik |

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
