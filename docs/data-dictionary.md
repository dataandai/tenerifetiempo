# Adatszótár

A szabályok a [DATA.md](DATA.md)-ben, a pontos séma a [migrációkban](../backend/src/tenerife/storage/migrations/versions/) van.

## `ledger`: a futtatói szerep csak olvas és beszúr

| Tábla | Egy sor jelentése | Fontos mezők |
|---|---|---|
| `stream` | Egy pontosan meghatározott mérési folyam | Szolgáltató, állomás, szenzor, telepítés, mérés, statisztika, időszabály. Bármelyik eltér, az másik folyam |
| `source_row` | Egy azonosított forrássor, egyszer. Egyben inbox | `event_id`: válasz + hely a válaszban. `outcome`: `fact`, `missing`, `quarantined`. `content`: az azonosság alapja, karanténnál az ok kódja is. `route`: Kafka-pozíció a Flink előtt és után, `late`: a vízjel mögött jött. Üres: Kafka nélkül került be |
| `assertion` | A forrás egy egyedi állítása egy időpontról | `value_text` a forrás szövege, `value_number` ugyanaz összehasonlításhoz. `revision` csak valódi forrásverzió |
| `decision` | Egy időpont üzleti állapotának változása | `seq`: folyamonkénti helyi sorszám, a forrás igazságáról nem mond semmit. `rule_version` |
| `decision_evidence` | A döntéskor ismert állítások | Csak állapotváltozáskor keletkezik. Az összes bizonyíték: `assertion` és `source_row` |
| `anomaly` | Ismert `event_id` más tartalommal | Az első tartalom marad érvényben, a második itt látszik |
| `receipt` | Egy HTTP-próbálkozás. Teljes válasznál státusz és törzs, különben a `failure` oka |
| `reconciliation` | Egy lezárt ablak összevetése a forrás friss válaszával. `before`/`after`: a válasz tárolása előtti és utáni eltérések időpontjai, `equal` csak darabszám |
| `rejected_message` | A `results.v1` egy használhatatlan üzenete: rossz séma vagy ismeretlen válasz. `reason`, `payload` és a Kafka-pozíció |
| `raw_body` | Egy eredeti választörzs bájtra pontosan. Azonos törzs egyszer van meg, a `receipt` sorok külön maradnak |

## `queue`

| Tábla | Egy sor jelentése |
|---|---|
| `outbox` | Egy eltárolt válasz feldolgozási feladata. Üres `sent_at` és `result`: vár. Csak `sent_at`: a Kafkában van. `delivered`: minden sora a ledgerben van. `unusable`: a teljes válasz értelmezhetetlen, az ok a `detail` mezőben |
| `watch` | Egy gyűjtendő folyam: állomás, mérés, ütem, kezdőnap. A `sensor` és `unit` a katalógusból jön, naponta ellenőrizve |
| `task` | Egy elvégzendő lekérés: `catalogue`, `live`, `backfill` vagy `audit` (napi ismételt ellenőrzés). `generation`: hányadik bérlet, régi bérlő nem zárhatja le |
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
- „Melyik sorból jött a szám?” → `python -m tenerife.trace AZONOSÍTÓ`
- „Egyezik a forrással?” → `python -m tenerife.storage.audit`

## Egyeztetési kategóriák

Az ablak minden időpontja pontosan egybe kerül: `equal`, `different`, `local_missing` (a forrásnál van, nálunk nincs), `local_extra` (nálunk van, a forrásnál már nincs), `source_missing` (sehol nincs), `unknown` (olvashatatlan sor miatt nem dönthető el). Meghiúsult lekérésnél nincs összevetés, a jelentés `unknown`-t ír.

## API-mezők

- `observation_id`: folyam és mérési idő, például `9-20261226T124000Z`. Javításkor nem változik.
- `received_at`: mikor érkezett meg először az elfogadott állítás. Konfliktusnál üres.
- `freshness`: `fresh` 30 percig, `older` 3 óráig, utána `expired`, jövőbeli mérésnél `time_error`. Az utolsó kettőnél nincs szám, a mérési idő megmarad.
- `source_empty_at`: a forrásnak van későbbi sora, de érték nélkül.
- `projection_version`: csak ugyanazon a folyamon belül hasonlítható össze.
- `latest`: mérésenként a legutóbb mért folyam. Lecserélt szenzor régi folyama nem látszik.
- `history`: egy folyam `[from, to)` ablaka, alapból a mai kanári nap, legfeljebb 8 nap. `points`: minden döntés, a konfliktus is. `missing`: a tízperces rács üres időpontjai, `source_empty` (a forrás sora üres) vagy `not_received`. Az utolsó 30 percet csak akkor számítja hiánynak, ha későbbi sor már van.
- `lowest`, `highest`: az ablak mért szélsőértéke a saját idejével, egyezésnél a legkorábbi. `complete` hamis, ha bármely várt időpontnak nincs értéke.
- `clock_proven` hamis: az állomás órája nem igazolt, nem gyűjtjük.
