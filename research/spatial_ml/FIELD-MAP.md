# Mezőtérkép · honnan jön a bemenet, és mit bizonyít

Alap: `streaming/job.sql`, `messaging/sink.py`, `storage/ledger.py`, `storage/read.py`, `0001_ledger.py`. Az export egyetlen, csak olvasó, `REPEATABLE READ` tranzakció.

| Snapshot mező | Eredet | Mit jelent, mit nem |
|---|---|---|
| `observed_at` | `ledger.decision.observed_at` | A mérés ideje a forrás szerint, UTC. A Cabildónál 10 perces rács. Hogy pillanatnyi érték vagy átlag, a forrás nem írja le (`statistic = unknown`) |
| `first_received_at` | `min(ledger.receipt.received_at)` a döntés bizonyítékain | Az első válasz megérkezése. **Nem** bizonyítja, hogy a döntés akkor olvasható volt |
| `recorded_at` | `ledger.decision.recorded_at` | A beszúrás órája (`clock_timestamp()`), **a commit előtt**. A commit ideje nincs tárolva (`track_commit_timestamp = off`) |
| `decision_id` | `stream_id/seq` | A döntés változata egy folyamon belül. A `seq` helyi sorrend, nem forrásverzió |
| `rule_version` | `ledger.decision.rule_version` | Melyik szabály döntött (`decide-v1`) |
| `state` | `ledger.decision.state` | `raw`, `validated`, `conflict`, `withdrawn`. Az utóbbi kettőnek nincs értéke |
| `value_text`, `unit` | `ledger.decision` | A forrás eredeti szövege. Szám csak a modell határán lesz belőle (`evaluate.number`) |
| `evidence` | `ledger.decision_evidence` | A tények azonosítói. Ezeken át érhető el a nyers válasz |
| `provider`, `station`, `sensor` | `ledger.stream` | Szenzorcsere új folyam. Két folyam ugyanarra az időre: `several_instruments`, nem választunk |
| koordináta, magasság, község | `providers/stations.json`, 2026-12-26-i katalógus | Egyetlen állapot, korábbi áthelyezés nem látszik. A magasságot domborzati modellel nem ellenőriztük |
| `clock_proven` | `cabildo.PROVEN_UTC`, ADR-002 | 59 állomás órája igazolt |

## Mit nem használunk

- **`results.v1`:** ismétlődhet, és a `late` jelzése nem üzleti döntés. Az ML nem olvas Kafkát
- **`projection.stream_head`:** csak a legutóbbi állapot, nem történet
- **`projection.observation`:** csak a mai döntés. A korábbi változat a `ledger.decision` naplóban van

## Visszaállítható-e, mit tudtunk egy múltbeli határidőkor?

**Bizonyíthatóan nem.** A `recorded_at ≤ határidő` szűrés közelítés: a sor a commit előtt kapott időt, és a kettő közti idő nincs tárolva. Ezért minden visszatekintő export `retrospective`, akkor is, ha T+5 percre van vágva.

`as_known` csak élőben, a `capture` paranccsal készül. A PostgreSQL előbb rögzíti a látható állapotot, utána olvassa az órát. Ha ez az óra nem későbbi a határidőnél, minden látott döntés a határidő előtt commitolt. Lekésett határidőnél nem készül fájl.

## Kizárási okok

| Ok | Hol | Jelentés |
|---|---|---|
| `no_sensor`, `clock_not_proven`, `altitude_unknown` | snapshot | Az állomás tulajdonsága |
| `no_measurement` | snapshot | A (T−10 perc, T] ablakban nincs döntés. `as_known` módban a még meg nem érkezett is ide esik |
| `not_known_by_limit` | snapshot | Van döntés, de a határ után rögzítették. Csak visszatekintve látható |
| `conflict`, `withdrawn` | snapshot | A legutóbbi mérés vitatott vagy visszavont. Régebbi nem pótolja |
| `several_instruments`, `unit_unknown`, `state_unknown` | snapshot | Nem egyértelmű |
| `state_raw_not_accepted` | benchmark | Nem ellenőrzött érték a szigorú futásban |
| `value_not_a_number` | benchmark | A szöveg nem véges tizedes szám |
| `site_disputed`, `same_site_as_another` | benchmark | 100 méteren belüli műszerek: eltérő értéknél egyik sem számít, azonosnál egy |
| `too_few_sites`, `rank_deficient`, `ill_conditioned`, `outside_hull`, `disputed_place` | modell | Nincs becslés |
