# Forrásfelderítés

Az [eredeti specifikáció](../brief/tenerife-app/PROMPT.md) 4. fejezetében vannak a kiinduló útvonalak, a nyolc állomás neve és a korábbi minták. Ezek reprodukciós támpontok. A csomag készítésekor nem történt új, teljes élő bejárás. A leltárból és a mintaadatból ne képezz állandó tesztet a változó szolgáltató ellen.

## Bizonyítékszintek

- **Dokumentált** — közzétett leírás vagy eredeti, dátumozott feljegyzés. Külön jelöld, melyik.
- **Megfigyelt** — megismételhető saját próba, dátum, tisztított kérés, válaszmezők és státusz.
- **Igazolt működés** — implementált adapter, rögzített szerződésteszt és sikeres, dátumozott élő próba.
- **Nyitott / blokkolt** — a következménnyel és a következő legkisebb ellenőrzéssel együtt.

A hozzáférés, a díjmentesség, a gépi lekérdezhetőség, az archiválás és az újraközlés külön mező legyen. Hiányos jogalap esetén nyilvános módhoz az adapter legyen tiltva. Helyben is csak az engedett felhasználást valósítsd meg.

## M0 próbák

1. [Cabildo kézikönyv](https://datos.tenerife.es/images/documentacion/Manual_de_usuario_API_datos_meteorologicos.pdf) és [állomások](https://datos.tenerife.es/api/meteo/latest/stations). Jegyezd fel, van-e lapozás, mivel azonosítható a szenzor, milyen koordinátamezők vannak. A darabszámot az aktuális válaszból írd ki.
2. [7-es állomás szenzorai](https://datos.tenerife.es/api/meteo/latest/stations/7/sensors). A TEMP ID-t a válaszból válaszd ki. A mintában szereplő 668 csak ellenőrzendő támpont. Nagy eltérés esetén keresd az okot. Két rövid, átfedő időablakkal vizsgáld a zárónap éjfelét, a lapozást és az értékalakot. A lapindex kezdetét ellenőrizd a sémában.
3. Ellenőrizd a nyers és a validált mezőt, az üres szöveget, a 0-t és az egységet. Rögzítsd, hogy a napi összesítő saját időpontot ad-e a szélsőértékhez. Vizsgáld meg külön, hogy az esőmérés periódusösszeg, kumulatív számláló vagy intenzitás.
4. Időzónához keress szolgáltatói definíciót vagy ellenőrizhető, azonos fizikai eseményhez tartozó UTC-s párt nyári időszakban. A téli egyezés, az API-válasz HTTP dátuma és egyetlen napkelte kevés. Nyári besugárzási görbék támogató bizonyítékok. Döntés előtt ellenőrizd az óraátállítás körüli hiányt vagy ismétlést, valamint az intervallum elejét/végét. Ha két értelmezés marad, őrizd meg a törzset és tartsd karanténban az érintett adatot.
5. Röviden vizsgáld meg az eredeti brief IOC GET és Portus állomáslista GET elérhetőségét. A dokumentálatlan POST szerződés, jogosultság és terhelhetőség megerősítéséig maradjon jelölt. AEMET-hez ne kérj kulcsot az M0 befejezéséhez.
6. A teljes állomásleltár M2 feladata. A korábbi 68 állomás, 13 tervezett pont és a hálózati listák nem adhatók össze fizikai állomásszámként.

## Integrációs sorrend és elsődleges hivatkozások

| Forrás | Feladat | Kritikus ellenőrzés |
|---|---|---|
| [Cabildo](https://datos.tenerife.es/) | Első végigjárható út | Változó szenzorazonosító, UTC, éjfél, 429, validált javítás, forrásjelölés |
| [GRAFCAN katalógus](https://datos.canarias.es/catalogos/general/dataset/sistema-de-observacion-meteorologica-de-canarias) és [API](https://sensores.grafcan.es/api/v1.0/) | Következő hálózat | Aktív tenerifei pont, tényleges API-séma, frissesség, [feltételek](https://datos.canarias.es/portal/aviso-legal-y-condiciones-de-uso) |
| [AEMET](https://opendata.aemet.es/centrodedescargas/inicio) | Kulcsos kiegészítés | Szerveroldali titok, letöltési URL-ek tisztítása, CITFAGRO átfedések |
| [OCCET](https://occet.es/servicios/estaciones-meteorologicas/) | Hegyi archívum | Átköltöztetett állomások, érvényességi idő, azonosítás a Cabildóval |
| [NOAA METAR](https://aviationweather.gov/data/api/) | GCXO, GCTS későbbi jelöltek | A jelentésben különítsd el az igazolt műszeres adatot a többi megfigyeléstől. A kódolt érték pontosságát ne növeld. |
| [IOC](https://www.ioc-sealevelmonitoring.org/) | Santa Cruz, tene | Időalap, referencia-nullpont és szenzorazonosító |
| [Portus](https://portus.puertos.es/) | 2446 és 1421 | Forrásfeltételek, valós bója, mérési idő. A Propagación pontokat zárd ki. Friss idő mellett is vizsgáld a minőségi jelzést. |
| [Meteoclimatic](https://www.meteoclimatic.net/index/wp/cc_es.html) | Későbbi opcionális réteg | Újraközlés, módosítás és jogosultság tisztázása előtt ne aktiváld. |

A forrásválasztól a tesztfixture-ig vezess visszakereshető utat. Csak megengedett, minimális és titokmentes mintát commitolj. A nagy nyers válaszok a helyi adattárolóban maradjanak. Bármilyen titkot tartalmazó query stringet vagy fejlécet szűrj ki már logolás előtt.

## Bekötött források (2026-12-27)

Igazolt működés, élő próbával: Cabildo, AEMET, METAR. A levegőminőségi hálózat (Gobierno de Canarias) is működik, de csak helyi használatra, mert a továbbadás joga nem tisztázott. Részletek: [ADR-007](../review/ADR-007.md). GRAFCAN kulcsra, a két bója (Portus) írásos engedélyre vár.

**IOC, Santa Cruz-i tengerszint: regisztrációra vár, nincs bekötve.** 2026-12-27-én a [szolgáltatás leírása](https://www.ioc-sealevelmonitoring.org/service.php?query=help) szerint a közvetlen adateléréshez regisztrálni kell. A brief kulcs nélküli címe (`service.php?query=data`) még válaszol, de a kikötés miatt folyamatos gyűjtést nem építünk rá. Az új API: `https://api.ioc-sealevelmonitoring.org/v2/stations/tene/data`, a kulcs az `X-API-KEY` fejlécben megy. A leírása CC-BY 4.0 licencet nevez meg, a [weblap feltételei](https://www.ioc-sealevelmonitoring.org/disclaimer.php) viszont kizárják a kereskedelmi használatot. Az ellentmondást publikálás előtt tisztázni kell.

## Partvonal

OpenStreetMap, egyszer letöltve 2026-12-26-án az Overpass API-ról, 15 m-es pontosságra egyszerűsítve: `frontend/src/coast.json`. Licenc: ODbL 1.0, a fájl a származtatott adatbázis, a forrás a térkép alatt látszik. Az app nem küld kérést az OpenStreetMapnek.
