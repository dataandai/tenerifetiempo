# Laptop • Docker Desktop • VS Code

A helyi rendszer egyetlen gépen fut. A cél a bizonyítható visszaállíthatóság. A gép alvása alatt elmaradt, már sehol nem lekérhető adatot a rendszer nem tudja garantálni.

## Induláskor

1. Olvasd ki a választott helyi környezet Git-, Python-, Docker- és Compose-verzióját. Ellenőrizd, hogy a Docker context valóban lokális. Ne változtasd meg globálisan a felhasználó beállításait. A teljes környezeti változólistát ne írd ki.
2. Ellenőrizd az operációs rendszert, CPU-architektúrát, Docker memória- és tárhelykeretet. Windowsnál tisztázd, hogy PowerShellből, WSL-ből vagy fejlesztői konténerből futsz. Adj egyetlen működő útvonalat, helyes idézőjelekkel. Ne feltételezz Linux hostot.
3. Alkalmazáskódhoz modern támogatott Python-verziót válassz az elérhető interpreter és a csomagok alapján. A PyFlink külön image-et és Python-verziót kaphat. Ellenőrizd a JVM, a Flink, a connector és a Kafka kliens kompatibilitását. A tényleges kombinációt rögzítsd. A Flink SQL is elfogadható, ha ugyanazt a kimeneti szerződést igazolja.
4. Legyen rögzített függőségkészlet és explicit image-verzió. A tesztekhez determinisztikus óra, véletlenmag és időzóna-adatbázis. A VS Code debug során egyetlen scheduler fusson, az API reloadja ne indítson másodikat.

## Javasolt elrendezés, csak igény szerint hozd létre

| Hely | Felelősség |
|---|---|
| backend/src/tenerife/domain | Tiszta döntési logika és típusok |
| backend/src/tenerife/providers | Egy adapter forrásonként, külön bemeneti séma |
| backend/src/tenerife/ingestion | Ütemezés, kvóta, receipt, retry |
| backend/src/tenerife/storage | Adatbázis, migrációs modellek, tranzakciós határok |
| backend/src/tenerife/messaging | Relay, inbox, sink, kézbesítési szerződés |
| backend/src/tenerife/api | Csak olvasó alkalmazási API |
| backend/tests | Unit, tulajdonság-, integrációs és hibatesztek |
| streaming | Flink job és kompatibilitási próba |
| frontend | TypeScript PWA |
| compose.yaml | Lokális infrastruktúra |
| docs/runbook.md | Ténylegesen kipróbált indítás, leállítás, helyreállítás |

## Futtatási profilok

- **core** — csak PostgreSQL, ha gyorsan tesztelünk. A minimális unit teszt Docker nélkül is fusson.
- **streaming** — core + KRaft Kafka, Flink JobManager és TaskManager. A hostról és a konténerből elérhető címeket külön teszteld. A Flink és a connector indulását is igazold.
- **app** — backend folyamatok és web. A függő profilokat a dokumentált parancs kifejezetten aktiválja. A fejlesztői API debuggerből indítható legyen.
- **test** — elkülönített Compose-projektnév, eldobható adatbázis, egyedi topicok, consumer groupok és checkpointútvonal. A tesztek ne használják a saját gyűjtött adatokat. A külső hívások alapból szimuláltak.
- **ops** — opcionális grafikonok és hibainjektálás. A kezdeti méréshez strukturált log, metrikavégpont és rendszerállapot elég.

A fenti profilok a tervezett implementáció részei. M1-től add meg minden lépcsőben a tényleges parancsokat. Az indíthatóságot a tiszta indulás és az ismételt indítás is igazolja. A sorrend mellett kezeld azt is, hogy az előbb indult folyamat még nem kész a kérésekre.

## Helyi biztonság és mentés

- Hoston elérhető fejlesztői portok alapból loopbacken. A Kafka, a DB és a Flink adminfelülete ne legyen nyilvános. Telefonos, LAN-os HTTPS-próbát külön dokumentálj. Bizalmas kulcs csak helyben. A példakonfigurációban üres, ártalmatlan helykitöltő legyen.
- Külön tartós tároló a PostgreSQL-nek, a Kafka adatainak és a checkpointoknak. A checkpoint célját a szükséges konténerek egyaránt érjék el. A helyi named volume nem önálló biztonsági mentés.
- A tesztadatok törlésének hatókörét ellenőrizd. Fejlesztői adaton nincs automatikus volume-törlés, globális prune, offset reset, force push vagy történetátírás. Ne építs a skillbe automatikus engedélykérést megkerülő beállítást.
- Az M5-ben adj kipróbált eljárást a PostgreSQL konzisztens mentésére, a külső nyers objektumok mentésére, az alkalmazott sémák és feldolgozóverziók rögzítésére. A mentés a Docker erőforrásain kívül legyen. A visszatöltés külön projektbe történjen, kikapcsolt külső küldéssel. Hiányos queue esetén a receiptből és a ledgerből építs újra. Írd le a tényleges visszaállási időt és az esetleg elveszthető időszakot.

## Alvás és visszatérés

Figyeld a várható és tényleges futási idő közötti eltérést. Ébredéskor ellenőrizd az órákat, a kapcsolatokat és a foglalásokat. Töltsd újra az aktuális mérést, majd korlátozott hátralékfeldolgozással ellenőrizd a kimaradt ablakokat és a korrekciókat. Ne indítsd egyszerre az összes elmulasztott cronfeladatot. Ha a forrás csak az aktuális értéket adja, a hiány maradjon látható. A frissességet újra kell értékelni a felületen is.

Hivatkozások: [Compose profilok](https://docs.docker.com/compose/how-tos/profiles/), [Docker Desktop mentés](https://docs.docker.com/desktop/settings-and-maintenance/backup-and-restore/).
