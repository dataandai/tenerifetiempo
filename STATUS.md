# Aktuális átadás

| Mező | Állapot |
|---|---|
| Mérföldkő | M0, M1, M2a, M2b kész · M2c következik |
| Következő ellenőrzés | [R1](review/R1.md) átadható. Külső review még nincs, az R0-é sem |
| Tulajdonosi tervjóváhagyás | Ádám 2026-12-25-én elfogadta az R0 tervet és a lépcsőzetes gyűjtést |
| Megvalósítás | Döntési logika, Cabildo-válasz értelmezése, PostgreSQL ledger és nézet, folyamatos Cabildo-gyűjtő, `backend/`. Nincs API |
| Ellenőrzött kódverzió | Az M2b commit, lásd `git log` |
| Utolsó futás | 2026-12-26: 143 alap- és 93 adatbázisteszt PASS, ruff és mypy hibátlan |
| Legnagyobb nyitott kérdés | A többi állomás időalapja (64 nincs igazolva) |
| Következő művelet | M2c: egyeztetés, olvasó API, egy mérés útjának lekérdezése, állomásleltár és időpróbák, majd R2 |

**Kész:** [forrásfelderítés](docs/discovery.md), [R0 átadás](review/R0.md). A 7/TEMP szenzor 668, a 7-es állomás időbélyege a mérés alapján UTC.

**M1b:** V01–V12 minden sorrendben, 1000 véletlen ismétléssel, és 1000 generált eset egy független orákulummal összevetve. A tokens, local_times és calendar_days esetek is zöldek. T01 kész.

**M1c:** ledger, nézet, két konkurens író, megölt folyamat, újraépítés, mentés és visszaállítás. T01, T03, T04, T05 kész, T02-ből az API-határ M4 feladata. Eljárások: [runbook](docs/runbook.md). Korlátok: [R1](review/R1.md).

**M2a:** egy folyam egyszeri lekérése. A nyers válasz és a feladat egy tranzakcióban, utána értelmezés és ledger. Hibás, csonka, túl nagy és túl lassú válasz helyi szimulátorral kipróbálva, 12/12 mutáció elkapva. Első élő futás 2026-12-26 09:48 UTC: 203 sor, 202 mérés, 1 hiány. A nyers válasz és a nézet minden értéke egyezik, a legfrissebb 7/TEMP 09:40-kor `16.3 ºC`. A tegnapi mentés 111 sora változatlan.

**M2b:** folyamatos gyűjtő. Tartós feladatok, 2 perces bérlet generációval, szolgáltatónként közös keret (8 kérés/perc, 429 mindenkit lassít), legfeljebb 5 próbálkozás, kimaradt napok pótlása összevont ablakokkal. T06, T08 és T14 (helyi szimulátorral, léptetett órával) PASS, T07 és T09 részben, T10 M2c. Élő próba 2026-12-26 10:19–10:29 UTC, csak 7/TEMP: egy valódi időtúllépés és egy kilőtt folyamat után magától folytatta, 10:20 = `20.3 ºC`.

**M2c-ben eldöntendő:** karanténba tett sor új időszabállyal újraértelmezve azonos `event_id`-t és más tartalmat adna, vagyis anomáliát. Addig nem igazolt állomást nem gyűjtünk.

**Telepítéskor (saját szerver, Ádám 2026-12-26):** a laptop csak fejlesztésre van. Méretezéshez: minden lekérés bizonyítékként tárolja a nap összes sorát, 367 bájt/sor, a tervezett ütemmel kb. 270 MB/nap. A `queue.task` is folyamatosan nő. Megőrzési szabály kell, de a régi `done` feladatok törlése újrakéretné a lefedett napokat.

**Döntések, amelyeket a DATA.md nem írt elő pontosan:**

- Verziós és verzió nélküli tény ugyanarra az időpontra: `conflict`.
- Verzió nélküli visszavonás és validált érték együtt: `conflict`. Visszavonás és nyers érték együtt: `withdrawn`. Szám egyik esetben sem látszik.
- A forrásidő legfeljebb 5 perccel lehet későbbi a fogadás idejénél, azon túl `time_in_future`.
- Validált érték nyers nélkül: karantén, rejtve marad. Ádám 2026-12-26-án megerősítette, ADR-001.

**Függő:** időszak eleje vagy vége a címkében, 64 állomás időpróbája, valós 429, Portus-feltételek, IOC-értékek kiírása (M5).

**Eltérés a brieftől:** a dokumentált 10 kérés/perc miatt lépcsőzetes gyűjtés: völgy minden szenzora 10, többi állomás TEMP 30 percenként, a többi szenzor megnyitáskor. Ádám elfogadta.

**Környezet:** Az adatbázishoz futnia kell a Docker Desktopnak. 27 GB szabad lemez, M3 előtt memóriát kell mérni.
