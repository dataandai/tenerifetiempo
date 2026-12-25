# Aktuális átadás

| Mező | Állapot |
|---|---|
| Mérföldkő | M0, M1a, M1b kész · M1c következik |
| Következő ellenőrzés | R1, az M1c után. Az R0 külső review-ja még nincs meg |
| Tulajdonosi tervjóváhagyás | Ádám 2026-12-25-én elfogadta az R0 tervet és a lépcsőzetes gyűjtést |
| Megvalósítás | Tiszta döntési logika, idő- és értékkezelés, Cabildo-válasz értelmezése, `backend/`. Nincs adatbázis és hálózati hívás |
| Ellenőrzött kódverzió | Az M1b commit, lásd `git log` |
| Utolsó futás | 2026-12-25: 99 teszt PASS, ruff és mypy hibátlan, 11/11 mutáció elkapva |
| Legnagyobb nyitott kérdés | A Cabildo pótolja a hiányzó méréseket ([ADR-001](review/ADR-001.md)). A többi állomás időalapja |
| Következő művelet | M1c: Docker Desktop indítása, majd PostgreSQL, Alembic, ledger |

**Kész:** [forrásfelderítés](docs/discovery.md), [R0 átadás](review/R0.md). A 7/TEMP szenzor 668, a 7-es állomás időbélyege a mérés alapján UTC.

**M1b:** V01–V12 minden sorrendben, 1000 véletlen ismétléssel, és 1000 generált eset egy független orákulummal összevetve. A tokens, local_times és calendar_days esetek is zöldek. T01 kész. T02 a parserig, T03 az adapterig kész, az adatbázis- és API-határ M1c és M2 feladata.

**Döntések, amelyeket a DATA.md nem írt elő pontosan:**

- Verziós és verzió nélküli tény ugyanarra az időpontra: `conflict`.
- Verzió nélküli visszavonás és validált érték együtt: `conflict`. Visszavonás és nyers érték együtt: `withdrawn`. Szám egyik esetben sem látszik.
- A forrásidő legfeljebb 5 perccel lehet későbbi a fogadás idejénél, azon túl `time_in_future`.
- Validált érték nyers nélkül: karantén, ADR-001.

**Függő:** időszak eleje vagy vége a címkében, 64 állomás időpróbája, valós 429, Portus-feltételek, IOC-értékek kiírása (M5).

**Eltérés a brieftől:** a dokumentált 10 kérés/perc miatt lépcsőzetes gyűjtés: völgy minden szenzora 10, többi állomás TEMP 30 percenként, a többi szenzor megnyitáskor. Ádám elfogadta.

**Környezet:** M1c előtt el kell indítani a Docker Desktopot. 29 GB szabad lemez, M3 előtt memóriát kell mérni.
