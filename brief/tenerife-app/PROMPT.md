# Feladat: Tenerife mért időjárás, mobilapp

Építs mobilra tervezett webappot (telepíthető PWA), amely Tenerife mikroklímáit mutatja **kizárólag valódi műszeres mérésekből**. A felület nyelve magyar. A kész látványterv a `design/` mappában van.

## 1. A legfontosabb szabály

A pontos, mért érték a lényeg. Más időjárás-térképek becsült felületet rajzolnak, ez az app soha.

- Tilos: interpoláció, hőtérkép, izovonal, színezett felület, előrejelzés, modelladat, hiányzó érték pótlása.
- Számot csak ott mutass, ahol műszer áll.
- Minden érték mellett legyen ott a saját mérési ideje.
- Az értéket úgy írd ki, ahogy a műszer küldi (15,66 vagy 15,8). Ne kerekítsd. Tizedesvessző kell.
- Ha nincs mérés, írd ki, hogy nincs. Ne mutass nullát, és ne vegyél át értéket másik állomásról.
- A grafikon pontokból áll, összekötő vonal nélkül.
- Ha a térképen csoportosítod a pontokat, a csoport a darabszámot mutassa, ne átlagot.

## 2. Így dolgozz

1. Először olvasd el ezt a fájlt és a `design/` négy képernyőjét.
2. Ellenőrizd élő kérésekkel a 4. pont végpontjait. Ami „nincs kipróbálva” jelölésű, azt ne tekintsd biztosnak.
3. Írj rövid tervet, és várd meg a jóváhagyásomat, mielőtt kódolsz.
4. Haladj a 7. pont lépései szerint. Minden lépés végén legyen futtatható állapot és teszt.

## 3. Képernyők

Az adatok a tervben a 2026-12-25-i 12:45 előtti lekérésből valók, tehát mintának jók, de ne égesd be őket.

- **Völgy** (`Main.dc.html`): az Orotava-völgy 8 állomása magasság szerint, valódi méterskálához kötve. Váltó: Most / Mai min. / Mai max.
- **Térkép** (`Terkep.dc.html`): mért pontok számmal. Üres helyre koppintva: „Itt nincs műszer”, és a legközelebbi mérés távolsággal, magassággal, idővel. A terv koordináta-rácsát cseréld valódi alaptérképre, és jelenjen meg az egész sziget, mind a 68 állomással.
- **Állomás** (`Allomas.dc.html`): nagy aktuális érték, a nap összes 10 perces mérése pontként, csúszkával leolvasható értékek, többi szenzor saját idővel. A tervben csak El Rincón készült el, az appban minden állomásnak legyen ilyen oldala.
- **Tenger** (`Tenger.dc.html`): a két bója óránként, a santa cruzi tengerszint, és az a mondat, hogy az északi part előtt nincs bója.

Kezdőképernyő: egyelőre a Völgy. Tedd könnyen cserélhetővé, mert lehet, hogy a legközelebbi állomás lesz az.

Arculat: Barlow és Barlow Semi Condensed betű, fehér alap, `#15181b` tinta, `#b0105a` a mért pont színe, a Tenger képernyő alapja `#0a3a57`. Érintési cél legalább 44 px, szövegkontraszt legalább 4,5:1.

A `.dc.html` fájlok egy tervezőeszköz formátumában vannak (`{{...}}`, `sc-for`, `sc-if`), és a `support.js` nincs mellékelve. Böngészőben ezért nem futnak. Forrásként olvasd őket: a méretek, színek, szövegek és a logika benne van.

## 4. Adatforrások

### 4.1 Cabildo de Tenerife (fő forrás, kipróbálva, kulcs nélkül)

Alapcím: `https://datos.tenerife.es/api/meteo/latest` (leírás: `/openapi.json`)

| Mire | Útvonal |
|---|---|
| Összes állomás | `/stations` |
| Egy állomás szenzorai | `/stations/{id}/sensors` |
| 10 perces mérések | `/readings/station/{id}/sensor/{sensorId}/from/{ÉÉÉÉ-HH-NN}/to/{ÉÉÉÉ-HH-NN}/{oldal}` |
| Napi min, átlag, max | `/readings/summarized/station/{id}/year/{év}?month={hó}` |

Amit tudni kell róla:

- 68 állomás. Szenzorok: `TEMP`, `HUM`, `RAIN`, `WSP` (m/s), `WDR` (fok), `RAD` (W/m²). Nem mindenhol van mind.
- A szenzorazonosító állomásonként más, mindig a `/sensors` válaszából vedd.
- Mai adathoz a `to` a **holnapi** dátum legyen. A záró napból csak a 00:00-s érték jön vissza.
- Egy oldal 10 nap.
- `observation_value` a nyers mérés, `validated_value` az ellenőrzött. Friss adatnál a második üres szöveg (`""`), nem `null`. Jelezd a felületen, ha az érték még nyers.
- A mérés kipróbáláskor kb. 10 perccel járt a valós idő mögött.
- Az időbélyegben nincs időzóna. Télen a kanári idő és az UTC egyezik, ezért nem derült ki, melyik. **Tisztázd**, mert nyáron egy óra eltérést okozna. Nézd meg a felhasználói kézikönyvet, vagy vesd össze nyári `RAD` adatokkal a napkeltét.
- Létezik 429-es (túl sok kérés) válasz. A pontos korlátot nem ismerjük.
- Minden szenzor külön kérés, ez az egész szigetre több száz. Ne a telefon kérje le őket egyenként, hanem egy kis szerver gyűjtse és gyorsítótárazza.
- Nincs kipróbálva: enged-e a szerver közvetlen böngészős (CORS) kérést.
- Hely megadásához a `latitude` és `longitude` mezőt használd. Az `x_cords`/`y_cords` néhol üres vagy hibás.
- A `REALETH_N` (106) községe tévesen El Rosario. Valójában Icod el Alto, Los Realejos.
- Licenc: CC BY, a forrást tüntesd fel.

Az Orotava-völgy állomásai:

| ID | API-név | Megjelenített név | Magasság | `TEMP` szenzor |
|---|---|---|---|---|
| 7 | OROTAV01 | El Rincón | 214 m | 668 |
| 58 | RATINO 01 | El Ratiño | 380 m | 643 |
| 69 | SUERTETH | La Suerte | 551 m | 628 |
| 71 | PALOBTH | Palo Blanco | 595 m | 827 |
| 106 | REALETH_N | Icod el Alto | 800 m | 603 |
| 70 | BENIJTH | Benijos | 906 m | 613 |
| 87 | AGUAMANSA_MA | Aguamansa | 1065 m | 658 |
| 207 | Llanadas | Llanadas | 1075 m | 1340 |

Ellenőrző értékek 2026-12-25-re (nyers hőmérséklet): a 7-es állomás 12:20-kor 22,6 °C, a 207-es 12:40-kor 15,66 °C, a 87-es 12:30-kor 15,8 °C.

### 4.2 Tengerszint, Santa Cruz (IOC, kipróbálva, kulcs nélkül)

`https://www.ioc-sealevelmonitoring.org/service.php?query=data&code=tene&timestart=2026-12-25T12:00&timestop=2026-12-25T13:00&format=json`

Percenkénti `slevel` méterben, a műszer saját nullpontjához képest. Ez nem tengerszint feletti magasság, ezt írd ki.

### 4.3 Bóják (Puertos del Estado, Portus)

- `2446` Tenerife Sur, `1421` Santa Cruz de Tenerife. Óránkénti adat, GMT-ben.
- Állomáslista, kipróbálva: `GET https://portus.puertos.es/portussvr/api/estaciones/rt/WAVE?locale=es`
- Böngészős táblázat, kipróbálva, összevetéshez: `https://portus.puertos.es/#/dataTablesRTWidget?stationCode=2446&variables=WAVE&locale=es` (`WATER_TEMP` és `WIND` is megy)
- **Nincs kipróbálva**, más fejlesztők leírásából: `POST /portussvr/api/lastData/station/2446?locale=es`, JSON törzs: `["WAVE","WIND"]`. A 48 órás sorozat: `POST /portussvr/api/RTData/station/{id}`, a törzs paraméterazonosítók listája.
- Szűrd ki a „Propagación” nevű állomásokat, azok modellszámítások.
- Az `incidencia` mező nem jelzi megbízhatóan az állapotot: „En tierra” (partra vontatva) állt mindkét bójánál, miközben friss adatot adtak. A mérés idejéből ítélj.
- Nem hivatalos API, bármikor változhat. Különítsd el, hogy a hibája ne rontsa el az app többi részét.
- **Jogi korlát:** a szervezet letöltési útmutatója tiltja az adatok továbbadását harmadik félnek, és kéri a forrás feltüntetését. Saját használatra építsd. Nyilvános kiadás előtt szólj, hogy engedélyt kell kérni.

### 4.4 AEMET OpenData (későbbi bővítés, nincs kipróbálva)

Ingyenes kulcs kell hozzá, `.env` fájlba, soha ne a kliensbe vagy a gitbe. Hasznos állomások: `C458Z` Valle de la Orotava (371 m), `C406G` Cañadas del Teide (2150 m), `C430E` Izaña, `C447A` északi repülőtér, `C429I` déli repülőtér. A „CITFAGRO” nevűek a jelek szerint azonosak a Cabildo állomásaival, ne duplázd őket.

## 5. Műszaki javaslat

Ha jobbat tudsz, indokold a tervben.

- TypeScript mindkét oldalon. Kliens: Vite alapú PWA. Szerver: kis Node-szolgáltatás gyorsítótárral.
- A szerver 10 percenként gyűjt, korlátozott párhuzamossággal és növekvő várakozással 429 esetén.
- Közös adatmodell minden forráshoz: `stationId, source, sensor, value, rawValue, unit, observedAt, validated`. A `rawValue` szöveg legyen, hogy a tizedesjegyek ne vesszenek el.
- Térkép: MapLibre vagy Leaflet, olyan csempeforrással, amelynek a feltételei megengedik a használatot.
- Helymeghatározás csak akkor, ha a felhasználó kéri. A helyzet maradjon a telefonon.
- Offline: az utolsó mérés látszódjon a mérési idejével, „nem friss” jelzéssel.

## 6. Frissesség (javasolt határok, legyenek beállíthatók)

- 30 percen belül: friss.
- 30 perc és 3 óra között: látszik, de jelölve, hogy régebbi.
- 3 óránál régebbi: a „Most” nézetben ne szám legyen, hanem „nincs friss mérés” és az utolsó mérés ideje.
- A bójáknál, az óránkénti ütem miatt, 90 perc a friss határ.

## 7. Lépések

1. Végpontok ellenőrzése, időzóna tisztázása, mind a 68 állomás átnézése: melyik küld ma adatot, milyen szenzorokkal. Az eredmény kerüljön `docs/allomasok.md` fájlba.
2. Gyűjtő szerver a Cabildo-adatokkal és tesztekkel.
3. Völgy és Állomás képernyő élő adattal.
4. Térkép az egész szigettel.
5. Tenger képernyő.
6. PWA, offline működés, akadálymentesség.

## 8. Kész, ha

- Bármelyik kiírt szám visszakereshető egy konkrét állomás konkrét időpontú mérésére.
- Teszt bizonyítja, hogy hiányzó mérésnél nem jelenik meg szám, és hogy a 15,66 nem válik 15,7-té.
- Egy forrás kiesése nem töri el a többit.
- 360 px széles telefonon nincs levágott szöveg és oldalirányú görgetés.
- A források neve látszik az appban.
