# Elfogadási és hibainjektálási mátrix

**Ez tesztterv.** Az alkalmazás eredményeit Opus tölti ki a tényleges futások után. Az egyes átadásokban jelöld a PASS, FAIL, BLOCKED és NOT RUN állapotot. Az elvárás és a megfigyelt eredmény külön oszlopba kerüljön. A sikertelen esethez a minimális reprodukciót is mentsd el.

Kezdéshez olvasd el a [tesztadat-útmutatót](../contracts/README.md). A [cases.json](../contracts/cases.json) 12 sorrendi esetet és külön idő- és értékteszteket ad. Környezeti titok nélkül fusson az alapteszt és a CI. Élő szolgáltatói próba külön, kifejezetten bekapcsolható futás.

## R1 · Szemantika

| ID | Kísérlet | Elfogadás |
|---|---|---|
| T01 | Összes V-eset, felcserélt sorrend, 1000 ismétlés, Hypothesis által zsugorított hiba | Azonos üzleti vetület, várt tény- és bizonyítékszám. A duplikált kézbesítés nem változtatja az üzleti állapotot. |
| T02 | Valós JSON-szám, számként adott szöveg, 0, hiány, üres validáció, rossz egység, nem véges szám | Eredeti pontosság a parser–DB–API határokon, külön hiány vagy karantén. |
| T03 | DST-adatok, bizonytalan zóna, pont éjfél, jövőbe ugró szenzor | A kétértelmű helyi idő nem kerül normál adatként a ledgerbe. Az éjféli mérést pontosan egyszer számoljuk az időcímke jelentése szerint. |
| T04 | Valódi PostgreSQL két kapcsolattal, szinkronizált indulás, üres latest, eltérő időpontok és egyidejű korrekciók | A konkurens és a soros döntés azonos. A konfliktus eltávolítja a vitatott aktuális számot. Nincs elveszett history vagy kettős döntési hatás. |
| T05 | Vetület újraépítése üres, külön célba. Próbálj ledger-sort módosítani futtatói szerepből | Az eredmény üzleti mezői egyeznek, módosítás tiltott. A múltbeli tudásállapot egzakt naplóbejegyzéshez kötött. |

## R2 · I/O és tartósság

| ID | Kísérlet | Elfogadás |
|---|---|---|
| T06 | HTTP 429 Retry-After, 503, timeout, 401, HTML 200, sémaeltérés | Időmérhető, véges próbálkozás. A hibás forrás nem blokkolja az egészségeset, nincs hamis frissesség. |
| T07 | Vegyes jó és rossz sorok, átfedő lapok, félbeszakadt következő oldal, befejezetlen törzs | Jó sorok elszámolva, hibák újrakereshetők, hiányos ablak nem lesz teljes. A törzs újrafeldolgozható, a részválasz hibaként jelölt. |
| T08 | Megállítás TX1 előtt, közben és utána. Lejárt lease régi workerrel | A rollback nem hagy félkész bejegyzést. A commitolt receipt és outbox együtt látható. A megkésett worker nem zárja le más foglalását. |
| T09 | Megszakítás teli queue-nál, lassú DB, task cancellation, alvás utáni tömeges pótlás | Korlátos memória és kapcsolatszám, nincs nyitott DB-tranzakció külső I/O alatt. Az élő adat kap kapacitást. A függő munka újraindítható. |
| T10 | Két azonos hosszúságú adatsor eltérő időkulcsokkal, visszamenőleg javított érték | Külön kimutatás a forrásoldali hiányról, a helyi hiányról, a többletről, a különböző értékről és az ismeretlenről. Javításkor nincs kitalált adat. |

## R3 · Valódi stream

| ID | Kísérlet | Elfogadás |
|---|---|---|
| T11 | Relay megáll Kafka ACK után, outbox-frissítés előtt. Azonos event_id módosított tartalommal is | Újraküldés után egy üzleti hatás. Az ID-tartalom eltérés önálló incidens. |
| T12 | Sink leáll közvetlenül a DB commit előtt, majd külön futásban commit után, offset-ACK előtt | Első esetben újrafeldolgozás. Második esetben inbox találat és pontosan egy tartós változás. Egy hibás sor nem vész el magasabb offset nyugtázása miatt. |
| T13 | Flink feladat leáll, régi checkpoint visszaáll, consumer rebalance, idle partíció, vízjel utáni validáció | A megkésett javítás elér a ledgerig. Bizonyítsd az eseményazonosítóval, partícióval és a tényleges job metrikájával. |
| T14 | 12 órás szimulált kiesés, újraindítás összevont ablakokkal, részben elérhetetlen archívum | Nincs lekérési roham. Az aktuális adat elérhető, a pótolható adatok visszakerülnek, a többi pontos okkal nyitott. M2-ben HTTP-szimulátorral is fusson. |
| T15 | Retentionön túli lemaradás elkülönített topicban, majd teljes replay másik környezetbe | A hiány észlelhető, inputból reprodukálható. Üzleti állapot és soronkénti egyenleg egyezik. Valódi értesítés nem megy ki. |

## R4–R5 · Felület és átadás

| ID | Kísérlet | Elfogadás |
|---|---|---|
| T16 | Lassú régi API-válasz később ér be, eltérő mérések egy kártyán, offline újranyitás, időhatárok | Nincs kliensoldali visszalépés. Saját mérési idő, pontos értékalak és korrekt frissesség jelenik meg. |
| T17 | Pontdiagram mérési lyukkal, dátumváltás, szélsőérték javítása, őszi kettős óra | Valódi időpozíciók, nincs vonal vagy időtömörítés. A min/max és az időcímke újraszámolódik. |
| T18 | 360/390 px, billentyűzet, kontraszt, letiltott GPS, térkép üres pontja és csoport | Nincs oldalirányú görgetés, helyettesítő mérés vagy koordinátaszivárgás. Térképen mérhető helyhez kötött szám, klaszteren darabszám. |
| T19 | Új forrás azonos névvel/más magassággal, átmeneti kiesés, bójához hasonló modellpont | Nincs téves összevonás vagy modellezett mérés. Egy opcionális adapter leállása nem érinti a völgyet. |
| T20 | Frissítés egy tiszta telepítésről, helyi mentés visszatöltése üres külön célba, függő munkák egyeztetése | Egyező állapot és igazolt restore-idő. Megmaradnak a döntések, eredeti lexémák és újrafeldolgozási bizonyítékok. |
| T21 | Teljes regresszió, konfiguráció- és adatközlési ellenőrzés | Nincs titok a diffben, kliensben, logban vagy fixture-ben. Korlátozott forrás alapból tiltott publikus módban. Minden hiányzó bizonyíték fel van sorolva. |

## Egy igazán erős bizonyíték

Válassz két különböző értéket azonos szenzorhoz és időponthoz. Küldd őket mindkét sorrendben, köztük processzleállással. Azonos rang, hiteles sorrend nélkül mindkét futás eredménye konfliktus. Ellenőrizd a DB-t, majd a már nyitott telefonos nézetet. Ha bármelyik futásban látható marad az első szám, az ellenőrzés sikertelen.
