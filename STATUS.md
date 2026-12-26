# Aktuális átadás

| Mező | Állapot |
|---|---|
| Mérföldkő | M0 és M1 kész · M2 következik |
| Következő ellenőrzés | [R1](review/R1.md) átadható. Külső review még nincs, az R0-é sem |
| Tulajdonosi tervjóváhagyás | Ádám 2026-12-25-én elfogadta az R0 tervet és a lépcsőzetes gyűjtést |
| Megvalósítás | Döntési logika, Cabildo-válasz értelmezése, PostgreSQL ledger és nézet, `backend/`. Nincs hálózati hívás |
| Ellenőrzött kódverzió | Az M1c commit, lásd `git log` |
| Utolsó futás | 2026-12-26: 103 alap- és 58 adatbázisteszt PASS, ruff és mypy hibátlan |
| Legnagyobb nyitott kérdés | A Cabildo pótolja a hiányzó méréseket ([ADR-001](review/ADR-001.md)). A többi állomás időalapja |
| Következő művelet | M2: egy Cabildo-kérés, a nyers válasz és az outbox egy tranzakcióban (TX1) |

**Kész:** [forrásfelderítés](docs/discovery.md), [R0 átadás](review/R0.md). A 7/TEMP szenzor 668, a 7-es állomás időbélyege a mérés alapján UTC.

**M1b:** V01–V12 minden sorrendben, 1000 véletlen ismétléssel, és 1000 generált eset egy független orákulummal összevetve. A tokens, local_times és calendar_days esetek is zöldek. T01 kész.

**M1c:** ledger, nézet, két konkurens író, megölt folyamat, újraépítés, mentés és visszaállítás. T01, T03, T04, T05 kész, T02-ből az API-határ M4 feladata. Eljárások: [runbook](docs/runbook.md). Korlátok: [R1](review/R1.md).

**Döntések, amelyeket a DATA.md nem írt elő pontosan:**

- Verziós és verzió nélküli tény ugyanarra az időpontra: `conflict`.
- Verzió nélküli visszavonás és validált érték együtt: `conflict`. Visszavonás és nyers érték együtt: `withdrawn`. Szám egyik esetben sem látszik.
- A forrásidő legfeljebb 5 perccel lehet későbbi a fogadás idejénél, azon túl `time_in_future`.
- Validált érték nyers nélkül: karantén, ADR-001.

**Függő:** időszak eleje vagy vége a címkében, 64 állomás időpróbája, valós 429, Portus-feltételek, IOC-értékek kiírása (M5).

**Eltérés a brieftől:** a dokumentált 10 kérés/perc miatt lépcsőzetes gyűjtés: völgy minden szenzora 10, többi állomás TEMP 30 percenként, a többi szenzor megnyitáskor. Ádám elfogadta.

**Környezet:** Az adatbázishoz futnia kell a Docker Desktopnak. 27 GB szabad lemez, M3 előtt memóriát kell mérni.
