# Fejlesztési terv és ellenőrzési pontok

**Cél** — a telefonon megjelenő egyetlen szám útját előbb bizonyítsuk, mint hogy száz állomásra bővítenénk. Minden mérföldkő végén legyen futtatható vagy megismételhető eredmény. A szakaszok munkahatárok, nem becsült naptári hetek. A reviewer feladatait a [review-folyamat](../review/PROCESS.md) tartalmazza.

| Szakasz | Bemutatható eredmény | Elsőként ellenőrizd |
|---|---|---|
| M0 → R0 | Ellenőrzött tények, nyitott kérdések, rövid terv | Mi ismert a mérési időről? |
| M1 → R1 | Egy műszer determinisztikus állapota és adatbázisa | Megfordított beérkezés, duplikáció és konfliktus |
| M2 → R2 | Aszinkron Cabildo-adatút, újraindítható lemezre írás | Megállás commit után, késői válasz, hiány |
| M3 → R3 | Valódi Kafka és Flink út, hibából visszaállítva | Visszajátszáskor van-e kettős hatás vagy elveszett sor? |
| M4 → R4 | Völgy, Állomás, Térkép, PWA a helyi adatokon | A kijelzett szám az eredeti értékkel és idővel egyezik-e? |
| M5 → R5 | Tenger, forrásbővítés, visszaállítás és átadás | Mely funkciók használhatók helyben, melyek publikálhatók? |

## M0 · Forrásfelderítés

Végezd el a [kezdő feladatot](../prompts/START.md). Az első körben pár kis GET, dokumentáció és kockázatfelmérés elég. Készíts Python–JVM–Flink–connector kompatibilitási tervet a gép tényleges architektúrájára. Mérd fel az esetleges WSL/Windows határt és a Dockernek adott memóriát. A még ismeretlen értékeket hagyd nyitva. Válassz konzervatív alapértelmezést.

**Kimenet** — docs/discovery.md, review/R0.md, STATUS.md. Ádám egyszeri jóváhagyása után indulhat a kód. A nyári idő bizonytalansága mellett az offline fejlesztés mehet.

## M1 · Egy szenzor és a hiteles nyilvántartás

1. **M1a** — kicsi Python projekt, rögzített függőségek, egyetlen helyi tesztparancs. Először a [V01 és V02](../contracts/cases.json) tesztek, majd a minimális értékobjektumok és tiszta állapotkiválasztó függvény. A bemeneti sorból visszakereshető legyen a pontos tizedesalak. Ebben a lépésben nem kell JVM.
2. **M1b** — egészítsd ki az összes V-esettel, állapotgéppel, property tesztekkel, időzóna- és DST-esetekkel. Építsd meg a független, kis méretű tesztorákulumot. Egyetlen közös implementáció két hívása gyenge bizonyíték.
3. **M1c** — Docker Compose PostgreSQL, Alembic, tranzakciós ledger és projekció. Valódi, két konkurens íróval teszteld az első beszúrást, eltérő revíziókat, a visszavonást és az összeomlást. Legyen külön eldobható tesztadatbázis. Add meg a migráció és visszaállítás menetét.

**Kimenet** — tiszta környezetben telepíthető csomag, tesztek, migrációk, adatszótár és egy bemenettől a projekcióig megismételhető példa. Az R1 feltétele az összes V-eset, T01–T05 és a ledgerből egyező újraépítés. A sorrendi invariánsok stabilizálása előzze meg a párhuzamosság bővítését.

## M2 · Cabildo, Python és tranzakciós határok

- Elsőként egyetlen TEMP stream. A 7/668 párost induláskor igazold a katalógusból. Készíts determinisztikus, lokális HTTP-szimulátort. Valós és szintetikus futás fizikailag külön adatkészlet legyen.
- Implementáld a tartós ütemezést, egyidejűségi korlátokat, outboxot, inboxot, leállást, hiánykeresést. Átmenetileg használhatsz helyi kézbesítőt ugyanahhoz az eseményszerződéshez. Ne legyen második üzleti szabályrendszer vagy kettős írás.
- Hozz létre egy olvasó FastAPI végpontot. Adj egy ellenőrző parancsot egy `observation_id` teljes útjának feloldására. Élő szám csak bizonyított időalappal jelenhet meg.
- Végezd el a Cabildo-katalógus és az elérhető szenzorok kíméletes leltárát. Készíts docs/allomasok.md-t időbélyeggel, különválasztva a katalógusban létező és a friss adatot adó pontokat. A pillanatnyi szolgáltatáskorlátot dokumentáld.

**Kimenet** — T06–T10, T14 első futása, újból elindítható collector, kétirányú egyeztetési példa. A tesztprovider eredménye önálló siker lehet, de az élő integráció ilyenkor maradjon jelölten ellenőrizetlen.

## M3 · Kafka és Flink a tényleges adatúton

- Indíts külön, kis kompatibilitási próbát rögzített image-ekkel és connectorral. Egy esemény valódi Kafka → Flink → Kafka körön jusson át. Az első siker előtt ne építs komplex topológiát.
- Csatlakoztasd a relayt, a feldolgozót és a tranzakciós sinket. Az M2 átmeneti kézbesítője csak tesztekhez maradhat. Rögzítsd a kulcsot, a formátumot, a routingot, a checkpointot és a hibás sorokat. A forrásból érkező minden sor kapjon elszámolható eredményt.
- Mérd meg a tényleges erőforrásigényt. Próbáld ki a félbeszakítást minden tartós határon, a régi checkpointot, a partíció újrakiosztását és a késői javítást. Futtasd a rögzített adathalmazt külön replay környezetben.
- Legyen bizonyíték arra, hogy a sinkben látható esemény ténylegesen átment Flinken. Állítsd le a jobot, igazold a torlódást, majd az azonos végeredményt.

**Kimenet** — T11–T15, R3. A cél a bizonyított streamút. Ha a laptop erőforrása korlátoz, javasolj mérési adatokkal kisebb profilt, és őrizd meg az eredeti célt.

## M4 · Mobilos termék

1. Egy szenzorról bővíts az Orotava-völgy nyolc állomására. Völgy és Állomás először. Ellenőrizd a mára vonatkozó min/max eredetét és a hiányos idősor ábrázolását.
2. Szigetszintű térkép, katalógusalapú pontokkal, hiteles forrásmegjelöléssel. A nem működő állomások státusza maradjon látható.
3. Telepíthetőség, offline frissesség, mobilnézet, billentyűzet, kontraszt. A gyorsítótárazás se mutathasson frissként régi adatot.

**Kimenet** — [termékfeltételek](PRODUCT.md), T16–T18, képernyőképek 360 és 390 px szélességen, egy valós vagy jogszerűen rögzített adat végigkövetett példája. Ha csak tesztadat áll rendelkezésre, a valódi működés ellenőrzése nyitva marad.

## M5 · Második hálózat, tenger és helyreállítás

- A forráspróba és a feltételek alapján integrálj elsőként egy GRAFCAN-pontot, ha használható. Ha ez nem igazolható, a következő ellenőrzött jelölt az AEMET. Bizonyítsd az átfedés kezelését, és tedd külön kapcsolhatóvá a hálózatot.
- Az eredeti Tenger képernyőn az IOC és a két bója külön hibahatárt kapjon. Az ellenőrizetlen vagy korlátozott adatszolgáltatást alaphelyzetben kapcsold ki. Tüntesd fel a pontos blokkolót. Más adatforrás vagy szintetikus adat nem pótolhatja.
- Teljes mentés, üres környezetben visszatöltés, táblák/nézetek és olvasott értékek egyeztetése. Írj rövid helyi üzemeltetési leírást és pontos licencjegyzéket.

**Kimenet** — T19–T21 és teljes regresszió, helyi kiadási jelölt. A publikálás, fizetős szolgáltatás és éles Linuxra költözés külön döntés.

## Későbbi lehetőségek

Többnapos időgép, tetszőleges állomáscsoportok, új magánállomások, levegőminőség, kutatási archívum és értesítések külön backlogba kerüljenek. A sorrendi és termékteszteket ezek ne szorítsák ki.
