# Adatszerződés • v1

A legfontosabb kérdés minden kijelzett számnál az, hogy melyik műszer milyen eredeti adatát, milyen döntés alapján mutatjuk. A rendszer a közölt érték kezelését bizonyítja. A szenzor fizikai pontosságát és kalibrálását a forrás dokumentálja.

## 1. Azonosítók és adatmodell

A lentiek logikai szerkezetek. A fizikai táblák száma és az indexek mérés alapján egyszerűsíthetők. Az üzleti egyediségi kulcsokat az adatbázis kényszerítse ki.

| Logikai rekord | Azonosítás és kötelező kapcsolat |
|---|---|
| provider, station, installation | A szolgáltató állomáskódja és a fizikai hely külön adat. Költözés, szenzorcsere, magasság vagy érvényesség változása kapjon dátumozott rekordot. |
| stream | Forrás, külső állomás, szenzor, telepítési időszak, mérési típus, statisztika, időablak és időbélyeg-jelentés. Külön stream a pillanatnyi érték, átlag, összeg és széllökés. |
| receipt | Egy beérkezett válasz egyedi azonosítója, próbálkozás, forrás, HTTP-státusz, fogadás UTC-ben, eredeti törzs hivatkozása, formátum és adapterverzió. |
| source_row | Receipt + eredeti hely (oldal, sor és mező vagy JSON-útvonal). Kapcsolja össze a konkrét bizonyítékot a feldolgozási kimenettel. |
| observation | Egy azonosított stream és egy mérési időpont vagy pontos időintervallum. Egyszerű esetben egyedi `(stream_id, observed_at)`. Változó intervallum esetén a kezdő- és végpont is része a kulcsnak. |
| assertion | A forrás által az adott mérésről állított egyedi tény. Eredeti mezőalak, mértékegység, státusz, forrásverzió, ha van, visszavonás és eredet. Minden receipt kapcsolható hozzá. |
| decision | Az adott megfigyelés elfogadott eredménye vagy ütközése, szabályverzió, bizonyítékazonosítók, indok és rögzítés sorrendje. Csak hozzáfűzés. |
| projection | Egy sor streamenként az aktuális mérési idővel, állapottal és a hozzá tartozó döntéssel. A történeti nézet mérésenként tárolja az érvényes döntést. |
| delivery | Egyedi `(consumer_purpose, event_id)`, bemenet tartalmi azonosságával. Eltérő tartalom ugyanazzal az ID-val integritási hiba. |
| reconciliation_run | Vizsgált ablak, forrás, eseményhalmaz, szabályverzió, eltérés kategóriája, javítás és ellenőrzési eredmény. |

A két forrásban látható, azonos településnevű állomást ne vond automatikusan össze. Fizikai egyezéshez külön, időben érvényes, indokolt megfeleltetés kell. Az összevont hely alatt a forrásfolyamok eredete külön megmarad.

Azonos nyers válasz több lekérése több receipt. Ugyanannak a már tartós eseménynek az újraküldése ugyanaz az event_id. Új receipt azonos mérési tartalommal új bizonyíték, változatlan üzleti állapottal. A deduplikáció ne nyeljen el későbbi, hitelesen új verziót, amely visszatér egy régi számhoz.

## 2. Pontosság és idő

- A forrás eredeti dokumentumát és a szám szöveges tokenjét a bináris lebegőpontos konverzió előtt őrizd meg. Külön mező a forrásszöveg, az összehasonlítható véges Decimal/NUMERIC érték és a mértékegység. JSON-ban a kijelzett szám szövegként menjen át. Ne származtasd vissza floatból. A grafikon pozíciója használhat közelítést, a címke az eredeti szöveget használja.
- A `0`, `0.0`, `""`, `null`, hiányzó mező, hibakód és `NaN` külön eset. Tilos az igazságérték alapján választott fallback. Ha van valódi ellenőrzött nulla, az érték. Üres ellenőrzött mező mellett a meglévő nyers adat a saját státuszával marad.
- A feladóhoz tartozó `source_timestamp_text`, zóna vagy UTC-eltolás, normalizálási szabály és annak verziója megmarad. A `TIMESTAMPTZ` önmagában nem őrzi az eredeti zónanevet. Időzóna nélküli adatot csak igazolt szolgáltatói szabállyal értelmezz.
- `observed_at` vagy interval start/end a forrás szerinti idő. `received_at` a teljes válasz fogadása. `recorded_at` a helyi rögzítés ideje. `source_validated_at` csak valódi forrásadatból ismert. Az első észlelt validáció idejét külön tárold. A tranzakció kezdetét ne nevezd commitidőnek.
- A hely szerinti naptári nap két egymást követő `Atlantic/Canary` éjfél között van, külön-külön UTC-re alakítva. Használj fél-nyílt intervallumokat. Az adapter oldja fel a szolgáltató határviselkedését, és vágja le a felesleges következő éjfélt. Rögzítsd az időablak elejére vagy végére vonatkozó címkézést.
- Kétértelmű vagy nem létező helyi időpont, ismeretlen zóna, határon túli jövőbeli mérés és megbízhatatlan helyi óra külön hibakód. Időzóna-vizsgálatnál használj UTC oda-vissza ellenőrzést. A `tzinfo` puszta hozzárendelése kevés. A karantént a szabály tisztázása után az eredeti bizonyíték alapján újra lehet dolgozni.
- A relatív kor és a frissesség függ a kiértékelés órájától. A megismételhető teszt rögzített `as_of` időt használ. A timeout monotón órán alapul.

## 3. Döntési algoritmus

Az alábbi alapértelmezés a V-esetekhez és az első adapterhez készült. Eltérés csak igazolt forrásszemantikával, rögzített döntéssel és új tesztekkel vezethető be.

1. Azonosítsd a mérési kulcsot. A hibás sor kapjon okot, és maradjon a bizonyítékok között. Kétes idővel ne készíts normál mérési kulcsot.
2. A kulcshoz tartozó egyedi tények teljes halmazából dönts. Ne használd a kézbesítési sorrendet, a Kafka-offsetet, a gép óráját, a UUID-t vagy a beszúrási sorszámot a szolgáltatói igazság rangsoraként.
3. **Verzió nélküli forrásnál** az ellenőrzött tény erősebb a nyersnél. Azonos legerősebb státusz és azonos forrásalak esetén egy üzleti eredmény marad. Ugyanilyen rangú, de eltérő érték, alak vagy mértékegység esetén bizonyított forrásszabály hiányában `conflict`. Az azonos numerikus érték eltérő pontossága is lényeges. Különböző szenzorokat ne versenyeztess.
4. **Hiteles forrásverziónál** az adott adapter dokumentált, azonos kulcson belül összehasonlítható sorrendjét használd. A tesztekben a nagyobb egész a frissebb. Azonos legnagyobb revízió eltérő tartalma konfliktus. Validált adatot későbbi raw önmagában nem ronthat vissza. A példákban a validált tények és az explicit, hiteles visszavonások között válassz verziót, ezek hiányában a nyers verziók között. Ismeretlen vagy vegyes verziórend esetén külön vizsgálat kell.
5. Konfliktusnál a vitatott mező helyén szerepeljen „ellentmondó mérés”, érték nélkül. Az előző, másik időpontú adat külön, saját idővel látható a történetben. Ne őrizd győztesként azt, amelyik véletlenül előbb ért ide. Feloldáshoz célzott, auditált döntés kell, amely az érintett tényhalmazt és az elfogadott bizonyítékot azonosítja. Új ellentmondó tény esetén ismét vizsgáld a döntést.
6. A legújabb ismert mérési időponthoz tartozó döntést vetítsd ki. `withdrawn` vagy `conflict` esetén ugyanazon időpont számát is el kell távolítani a „Most” nézetből. A korábbi mérés javítása csak a hozzá tartozó történeti sort és annak függőségeit érinti. Késői korrekció esetén ellenőrizd a napi szélsőértékeket is.
7. Ha az adapter által jelölt hiány pusztán hiányzó mező, az nem visszavonás. Ne képezz belőle új nullát vagy mesterséges mérést. Mutasd az utolsó valódi adat saját idejét, korát és a hiány jelzését, ha még megengedett.

**Fontos különbség** — azonos tényhalmazból, szabályverzióból és kiértékelési időből azonos üzleti vetületnek kell születnie. A valódi beérkezési történet, a köztes állapotok, az auditazonosítók és a recepciónkénti darabszám eltérhetnek. A „mit láttunk akkor?” lekérdezéshez használd a tényleges döntési naplót. Ezt nem állítja elő egy utólag sorba rendezett mérési idősor.

## 4. Tranzakció és konkurencia

Első megvalósításként streamenként sorosíts az adatbázisban. Alacsony a terhelés, a helyesség könnyen igazolható.

- Egy TX2-n belül próbáld lefoglalni az inbox kulcsot. Ismétlésnél ellenőrizd a tartalmi azonosságot. Eltérés esetén rögzíts külön anomáliát. Két különböző üzenet ugyanarra a mérésre ettől még nem lesz azonos.
- Létező stream törzssoron vegyél fel adatbázis-szintű írózárat **a döntési olvasás előtt**. Az első mérésnél még nincs latest sor, ezért a latest sor zárására nem építhetsz. Gondoskodj a törzs egyedi létrehozásáról. Egy tranzakció alapból egy streamet módosítson.
- A zár után friss nézetből olvasd újra a tényeket. PostgreSQL READ COMMITTED esetén külön utasítással, erősebb izolációnál az izolációnak megfelelő teljes tranzakciós retry-val. Minimális, korlátos retry deadlock vagy serialization failure esetén. Nem elég egy folyamaton belüli lock.
- Rögzítsd a bizonyítékkapcsolatot. Új üzleti állapot esetén fűzz hozzá döntést, frissítsd az időpont vetületét és a szükséges latest sort. Az értesítési outbox azonos tranzakcióba kerüljön. A helyi döntési sorszám mehet gyorsítótár-verziónak. A forrásrevízióval ne téveszd össze.
- Az aktuális olvasás egyetlen konzisztens DB-pillanatból történjen. Több SQL-lekérdezésnél dokumentáld a snapshotot. Egy régi HTTP-válasz vagy SSE-frissítés kliensoldalon sem írhatja felül az újabbat.
- A ledger írója üzemszerűen csak olvasson és beszúrjon a naplótáblákon. A projekciók írhatók. Teszteld külön migrációs és futtatási jogosultsággal. Az egygépes, adminisztrátori hozzáférésű tárolót ne állítsd be manipuláció ellen védett auditarchívumként.

## 5. Egyenlegek

Rögzített lezárt feldolgozási körben minden elkülöníthető bemeneti sor egy diszjunkt technikai végállapotba jusson. Például ilyen kategória az új tény, ismert tény új bizonyítéka, dokumentáltan mellőzött sor, karantén, technikai hiba, még függő. Az újraküldött azonos event_id nem új bemeneti sor. A konfliktus külön üzleti dimenzió, ne számold még egyszer. Ha egy válasz sorai azonosíthatatlanok, receipt-szintű hiba van, nem nulla elvárt sor.

A várt mérési idők, a szolgáltatónál ténylegesen látott kulcsok és a helyben tárolt kulcsok összevetése halmazművelet. Két egyforma darabszámú, eltérő idősor hibás lehet. Ha a forrás nem érhető el vagy a lapozás hiányos, az ok egyelőre ismeretlen. Ne minősítsd szolgáltatói hiánynak.

Támpontok: [PostgreSQL időtípusok](https://www.postgresql.org/docs/current/datatype-datetime.html), [izoláció](https://www.postgresql.org/docs/current/transaction-iso.html), [Python zoneinfo](https://docs.python.org/3/library/zoneinfo.html).
