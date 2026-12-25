# Aktuális átadás

| Mező | Állapot |
|---|---|
| Mérföldkő | M0 és M1a kész · M1b következik |
| Következő ellenőrzés | R1, az M1c után. Az R0 külső review-ja még nincs meg |
| Tulajdonosi tervjóváhagyás | Ádám 2026-12-25-én elfogadta az R0 tervet és a lépcsőzetes gyűjtést |
| Megvalósítás | Tiszta döntési függvény verzió nélküli forrásra, `backend/` |
| Ellenőrzött kódverzió | Az M1a commit, lásd `git log` |
| Utolsó futás | 2026-12-25: 23 teszt PASS, ruff és mypy hibátlan, külön másolatba telepítve is |
| Legnagyobb nyitott kérdés | A többi állomás időalapja, a nyers javítások gyakorisága |
| Következő művelet | M1b: V03–V12 bekapcsolása, `cd backend`, `uv run pytest` |

**Kész:** [forrásfelderítés](docs/discovery.md), [R0 átadás](review/R0.md). A 7/TEMP szenzor 668, a 7-es állomás időbélyege a mérés alapján UTC.

**M1a:** V01 és V02 minden sorrendben és ismétléssel zöld. A naiv „utolsó érkezés nyer” váz a V01-nél 12:10 / 22.1 eredménnyel bukott, elvárt 12:20 / 22.80. A forrásrevízió, a visszavonás, a hiányzó érték és a JSON-parser még nincs kész, ezek M1b feladatai.

**Függő:** időszak eleje vagy vége a címkében, 64 állomás időpróbája, valós 429, Portus-feltételek, IOC-értékek kiírása (M5).

**Eltérés a brieftől:** a dokumentált 10 kérés/perc miatt lépcsőzetes gyűjtés: völgy minden szenzora 10, többi állomás TEMP 30 percenként, a többi szenzor megnyitáskor. Ádám elfogadta.

**Környezet:** M1c előtt el kell indítani a Docker Desktopot. 29 GB szabad lemez, M3 előtt memóriát kell mérni.
