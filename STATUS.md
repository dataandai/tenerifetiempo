# Aktuális átadás

| Mező | Állapot |
|---|---|
| Mérföldkő | M0 kész · M1a folyamatban |
| Következő ellenőrzés | R0 átadva, külső review még nincs |
| Tulajdonosi tervjóváhagyás | Ádám 2026-12-25-én elfogadta az R0 tervet és a lépcsőzetes gyűjtést |
| Megvalósítás | Nincs alkalmazáskód |
| Ellenőrzött kódverzió | Nincs, a mappa még nem Git-repó |
| Utolsó futás | 2026-12-25 18:21–18:25 UTC, forráspróbák. Alkalmazásteszt nem volt |
| Legnagyobb nyitott kérdés | A többi állomás időalapja, a nyers javítások gyakorisága |
| Következő művelet | Jóváhagyás után M1a: V01 piros teszt |

**Kész:** [forrásfelderítés](docs/discovery.md), [R0 átadás](review/R0.md). A 7/TEMP szenzor 668, a 7-es állomás időbélyege a mérés alapján UTC.

**Függő:** időszak eleje vagy vége a címkében, 64 állomás időpróbája, valós 429, Portus-feltételek, IOC-értékek kiírása (M5).

**Eltérés a brieftől:** a dokumentált 10 kérés/perc miatt lépcsőzetes gyűjtés: völgy minden szenzora 10, többi állomás TEMP 30 percenként, a többi szenzor megnyitáskor. Ádám elfogadta.

**Környezet:** M1c előtt el kell indítani a Docker Desktopot. 29 GB szabad lemez, M3 előtt memóriát kell mérni.
