# Aktuális átadás

| Mező | Állapot |
|---|---|
| Mérföldkő | M0–M4.5 kész, Ádám elfogadta · M5.0 a külső review-n pontosításokkal elfogadva · M5.1a (Cabildo-adapter) kész · M5.1b (AEMET, METAR, levegőminőség) kész és élőben fut, mindkettő külső ellenőrzésre vár · **M5.1c (aszinkron gyűjtés, ismétlésszűrés) kész, külső ellenőrzésre vár. A fejlesztői rendszeren 2026-12-28 12:44 UTC óta `shadow` módban fut: mindent teljes úton küld, és feljegyzi, mit hagyna ki. Ádám jóváhagyta** |
| **1.0** | A, B és C szakasz kész a `v1.0` ágon, 2026-12-28 óta a GitHubon, külső ellenőrzésre vár. A `main` nem változott: reprodukálhatóság, Roseta-felület öt nyelven kedvencekkel, közös idővonal külön előnézetben ([átadás](review/1.0-RESPONSE.md)) |
| Kutatás, a terméktől elkülönítve | **M6.1** kész, külső ellenőrzésre vár: hőmérséklet becslése elrejtett állomásokra ([átadás](review/M6.1-RESPONSE.md), [ADR-008 javaslat](review/ADR-008.md)). A `main` ágon, 2026-12-27 óta |
| Kutatás, a terméktől elkülönítve | **M7.0–M7.1** kész, külső ellenőrzésre vár: műhold- és radarképek helyi előnézetben, a számszerű út kitalált adaton lefutott ([átadás](review/M7.1-RESPONSE.md), [ADR-009 javaslat](review/ADR-009.md)). A valódi műholdadat EUMETSAT-kulcsra vár. A `main` ágon, 2026-12-27 óta |
| Következő ellenőrzés | [M5.1c](review/M5.1c-RESPONSE.md), R1–R8 pontok. Még az [M5.1a](review/M5.1a-RESPONSE.md), [R1](review/R1.md) és [R2](review/R2.md) is függetlenül ellenőrizendő |
| Tulajdonosi tervjóváhagyás | Ádám 2026-12-25-én elfogadta az R0 tervet és a lépcsőzetes gyűjtést |
| Megvalósítás | Döntési logika, Cabildo-válasz értelmezése, PostgreSQL ledger és nézet, folyamatos Cabildo-gyűjtő, egyeztetés, olvasó API, `backend/`. Kafka–Flink-út, visszajátszás. Völgy, Állomás és Térkép nézet, telepíthető app, `frontend/` |
| Ellenőrzött kódverzió | `3362701`. A Kafka–Flink-, felület- és böngészős tesztek a `0db7e33` előtti állapoton, illetve azon futottak |
| Utolsó futás | 2026-12-27: 338 alap-, 363 adatbázis-, 29 Kafka–Flink-, 66 felület- és 34 böngészős teszt PASS, ruff és mypy hibátlan |
| 1.0 tesztjei | 2026-12-28: 105 felület-, 103 böngészős és 139 kutatási teszt PASS, Linuxon 338 alap- és 105 felületteszt PASS |
| Legnagyobb nyitott kérdés | Mikor kapcsolható `active` módba az ismétlésszűrés. A `shadow` néhány napja megmutatja a valódi arányt. Két nap valódi adatán 0 eltérés, 1261 helyett 304 MB. A napi 77 MB-os becslés túl kedvező, akár kb. 500 MB is lehet ([mérések](review/M5.1c-BENCHMARK.md)) |
| Következő művelet | Ádám döntései az [1.0 átadás](review/1.0-RESPONSE.md) végén: képek és becslés az appban, EUMETSAT-kulcs. A fejlesztői adatbázis 2026-12-27 óta a 0010-es sémán van |

**Kész:** [forrásfelderítés](docs/discovery.md), [R0 átadás](review/R0.md). A 7/TEMP szenzor 668, a 7-es állomás időbélyege a mérés alapján UTC.

**M1b:** V01–V12 minden sorrendben, 1000 véletlen ismétléssel, és 1000 generált eset egy független orákulummal összevetve. A tokens, local_times és calendar_days esetek is zöldek. T01 kész.

**M1c:** ledger, nézet, két konkurens író, megölt folyamat, újraépítés, mentés és visszaállítás. T01, T03, T04, T05 kész, T02-ből az API-határ M4 feladata. Eljárások: [runbook](docs/runbook.md). Korlátok: [R1](review/R1.md).

**M2a:** egy folyam egyszeri lekérése. A nyers válasz és a feladat egy tranzakcióban, utána értelmezés és ledger. Hibás, csonka, túl nagy és túl lassú válasz helyi szimulátorral kipróbálva, 12/12 mutáció elkapva. Első élő futás 2026-12-26 09:48 UTC: 203 sor, 202 mérés, 1 hiány. A nyers válasz és a nézet minden értéke egyezik, a legfrissebb 7/TEMP 09:40-kor `16.3 ºC`. A tegnapi mentés 111 sora változatlan.

**M2b:** folyamatos gyűjtő. Tartós feladatok, 2 perces bérlet generációval, szolgáltatónként közös keret (8 kérés/perc, 429 mindenkit lassít), legfeljebb 5 próbálkozás, kimaradt napok pótlása összevont ablakokkal. T06, T08 és T14 (helyi szimulátorral, léptetett órával) PASS, T07 és T09 részben, T10 M2c. Élő próba 2026-12-26 10:19–10:29 UTC, csak 7/TEMP: egy valódi időtúllépés és egy kilőtt folyamat után magától folytatta, 10:20 = `20.3 ºC`.

**M2c:** napi kétirányú egyeztetés, olvasó API (`latest`, `observations/{id}`), `trace` parancs, [állomásleltár](docs/allomasok.md). T06–T10 és T14 első futása kész, a határok az [R2](review/R2.md)-ben. Élő próba 12:33–12:43 UTC a völgy 8 hőmérőjével: mind friss, a 7/TEMP kilenc napjából 1296 mérés egyezik a forrással, 0 eltérés.

**Időalap:** 59 állomás órája igazoltan UTC, 9 nyitott, ezeket nem gyűjtjük ([ADR-002](review/ADR-002.md)). Nyers válaszok újraértelmezése csak külön, üres adatbázisba.

**M3:** relay → `raw.v1` → Flink SQL → `results.v1` → sink, ADR-003. T11–T13 és T15 kész. 6368 valódi sor visszajátszva, 0 eltérés. Élő próba kilőtt sinkkel és TaskManagerrel is hiánytalan. Memória kb. 1,6 GB. Részletek és a három megtalált hiba: [R3](review/R3.md).

**M4a:** Völgy és Állomás nézet, `history`, `stations` és `valleys/orotava` végpont. T16 és T17 kész, T02 API- és kijelzési határa kész, T18-ból a méret, a billentyűzet és a kontraszt. Élő próba 2026-12-26 16:20–16:29 UTC: a völgy mind a 44 folyama friss, a Völgy nézet 8 kiírt száma a tárolt forrásbájtokkal egyezik (`trace`). Eltérések a tervtől: a nagy szám mindig a legfrissebb mérés, a csúszka értéke külön sorban áll. A `history` lapozás helyett legfeljebb 8 napos ablakot ad. A Térkép és a Tenger menüpontja csak a nézettel együtt jelenik meg.

**M4b–c:** szigettérkép mind a 68 állomással, beépített OpenStreetMap-partvonallal, külső kérés nélkül. Telepíthető, hálózat nélkül is indul, az API válaszait a service worker nem tárolja. Az 51 további igazolt állomás hőmérője 30 percenként gyűlik. Élő egyezés 58/58. Határok és kérdések: [R4](review/R4.md). Nyitott: a völgyön kívüli többi szenzor lekérése az oldal megnyitásakor.

**M4.5:** a review két P0 és négy P1 tétele valós volt, mind javítva. A sink csak a tárolt válasszal egyező sort fogad el ([ADR-004](review/ADR-004.md)), egy elakadt válasz nem tartja fel a többit, visszaállítás után új adatbázis-korszak kell, és használhatatlan állomás régi száma sehol sem látszik. 256 korábbi válasz 64 167 sora utólag ellenőrizve, 0 eltérés. A fejlesztői adatbázis 2026-12-26-án 0008-ra migrálva: a sorok száma minden korábbi táblában változatlan, a `verify` 0 eltérést adott.

**M5.0:** hat forrás működik valódi kéréssel, 54 új állomásjelölttel és 19 új paraméterrel. Az AEMET önmagában 50,6-ról 59,4%-ra emeli a 3 km-es lefedettséget. Bizonyított műszerazonosság nincs, öt pár valószínű. A szkriptek a `tools/discovery/` mappában vannak.

**M5.1a:** a Cabildo értelmezése adapter mögött van ([ADR-005](review/ADR-005.md)). 2925 valódi válasz 600 747 üzenete bájtra azonos a régi kóddal, két izolált adatbázis Kafka–Flink-úton 0 eltérés. Ismeretlen szolgáltató vagy verzió félreteszi a választ. Nincs migráció. A fejlesztői rendszer 2026-12-27 05:39 UTC óta élő gyűjtéssel az új kódot futtatja: az első percek 13 válasza hibátlanul lezárult, a `verify` 3160 válaszon 0 eltérést adott. Az egynapos élő próba még tart.

**M5.1b:** Ádám kérésére bekötve az AEMET 17, a METAR 2 és a levegőminőségi hálózat 18 állomása ([ADR-007](review/ADR-007.md)). A térképen 105 állomás van. Nincs migráció és nincs Flink-változás. Élő gyűjtés 2026-12-27 06:06 UTC óta: mind a 19 cím elsőre válaszolt, 7380 sorból karantén és elutasítás nincs. A `verify` 3342 válasz 678 826 során 0 eltérést adott. A levegőhálózat csak ezen a gépen látszik (`TENERIFE_LOCAL_SOURCES`). GRAFCAN kulcsra, a bóják engedélyre várnak. Nem futott: valódi 401 és 429, nyári idő élő adaton.

**M5.1c:** szolgáltatónként külön gyűjtőfolyamat, tartós szünetekkel és megszakítóval. A METAR számai a jelentés szövegéhez kötve. Az azonos sorok hivatkozással tárolhatók ([ADR-006](review/ADR-006.md)), alapból kikapcsolva. Ugyanazon 846 022 valódi soron a két út eredménye azonos, 409 helyett 86 MB. A hibamátrix T01–T20 esete lefutott, a nem futott próbák a [válaszban](review/M5.1c-RESPONSE.md). A mérések alatt a fejlesztői Kafka és Flink állt, a lemaradást utána feldolgozta.

**Völgy nézet:** 2026-12-27 óta kilenc sor, Ádám döntése. A nyolc eredeti Cabildo-állomás mellé bekerült az AEMET C458Z (Valle de La Orotava, 371 m), „AEMET” jelöléssel. A napi szélsőértéke óránkénti mérésekből való, ezt a nézet kiírja. A többi AEMET-állomás a térképen marad.

**M5, visszaállítás (T20):** a teljes élő adatbázis mentése egy üres, külön szerverre visszatöltve 2026-12-27-én: 18 tábla, 1 022 951 sor, mind azonos. A szerkezet és a jogok egyeznek egy tiszta telepítéssel, a `verify` 843 256 soron és a nézet újraépítése is 0 eltérést adott. A próba a szándékosan elrontott számot és jogosultságot is megtalálta. Megismételhető: `tools/restore/drill.py`, [runbook](docs/runbook.md). 2026-12-28-án korlátozott linuxos konténerekben is lefutott (`tools/restore/linux.sh`). Nem futott: másik fizikai gépre, valamint félbemaradt válaszok újraküldése valódi mentésből, üres Kafkával.

**M5, Tenger nézet:** nincs elkezdve. Az IOC tengerszintmérőhöz regisztráció és kulcs kell ([források](docs/SOURCES.md)), a két bójához írásos engedély.

**Telepítéskor (saját szerver, Ádám 2026-12-26):** a laptop csak fejlesztésre van. Méretezéshez: minden élő lekérés két nap összes sorát tárolja bizonyítékként. Mért arányból kb. 815 MB/nap a PostgreSQL-ben, a Kafkában 7 nap alatt kb. 16 GB. A korábbi 320 MB/nap téves volt. Az API-nak külön olvasó adatbázis-szerep kell, a négy programnak felügyelő, a Kafkának hitelesítés, a `relay status`-hoz riasztás. A `queue.task` is folyamatosan nő. Megőrzési szabály kell, de a régi `done` feladatok törlése újrakéretné a lefedett napokat.

**Döntések, amelyeket a DATA.md nem írt elő pontosan:**

- Verziós és verzió nélküli tény ugyanarra az időpontra: `conflict`.
- Verzió nélküli visszavonás és validált érték együtt: `conflict`. Visszavonás és nyers érték együtt: `withdrawn`. Szám egyik esetben sem látszik.
- A forrásidő legfeljebb 5 perccel lehet későbbi a fogadás idejénél, azon túl `time_in_future`.
- Validált érték nyers nélkül: karantén, rejtve marad. Ádám 2026-12-26-án megerősítette, ADR-001.

**Függő:** az eső (`RAIN`) jelentése: tízperces összeg vagy számláló, addig napi eső nincs. A mérési API licence (CC BY a brief szerint, a katalógusé igazolt). időszak eleje vagy vége a címkében, 9 állomás időpróbája, valós 429, Portus-feltételek, IOC-értékek kiírása (M5).

**Eltérés a brieftől:** a dokumentált 10 kérés/perc miatt lépcsőzetes gyűjtés: völgy minden szenzora 10, többi állomás TEMP 30 percenként, a többi szenzor megnyitáskor. Ádám elfogadta.

**Környezet:** Az adatbázishoz futnia kell a Docker Desktopnak. 2026-12-27-én a C: meghajtón 16 GB szabad. A Docker 85 GB-os lemezfájljából csak 7,3 GB használt, az új adat nagyrészt ebbe fér. A fájl zsugorítása későbbre maradt (Ádám).
