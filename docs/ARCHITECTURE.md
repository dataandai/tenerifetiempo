# A tartós adatút

**Fő garancia** — egy sikeresen rögzített bemeneti sor visszakereshető, feldolgozási állapota elszámolható. Ismételt szállítás megengedett. Ugyanaz a tény egyszer módosíthatja az üzleti állapotot. A szolgáltató esetleges fizikai mérési hibáját ez nem zárja ki.

## Felelősségek

```mermaid
flowchart TD
    A["Python scheduler"] --> B["HTTP adapter"]
    B --> C["TX1: válasz és outbox"]
    C --> D["Relay"]
    D --> E[("Kafka raw")]
    E --> F["Flink"]
    F --> G[("Kafka results")]
    G --> H["Python sink"]
    H --> I["TX2: inbox, ledger, nézet"]
    I --> J["FastAPI"]
    J --> K["Mobil PWA"]
    L["Egyeztetés"] --> C
    L --> I
    L --> A
```

A kezdeti üzem egy Git-repó, közös Python csomag és egy PostgreSQL példány. A folyamatok legyenek külön indíthatók. Közös adatbázisba csak a kijelölt író írjon egy adott táblacsoportba. Minden nézet törölhető és újraépíthető izolált környezetben. A nyers forrás és a ledger tartós állapot.

### 1. Ütemezés és foglalás

- Kulcs a szolgáltató, adatfolyam, kérésfajta és fél-nyílt `[from,to)` ablak, illetve az ütemezett ellenőrzési kör. Azonos körben azonos munkát csak egyszer ütemezz. Egy későbbi ellenőrzés ugyanarra az ablakra kapjon új kört, hogy megtalálhassa a javítást.
- Azonnali mérések és visszatöltés eltérő prioritással, garantált minimális háttérkapacitással fussanak. Fájdalmas lemaradásnál összevont időablakokat kérj. Egy elalvásból ne legyen több ezer párhuzamos hívás.
- Rövid SQL-foglalás, például `FOR UPDATE SKIP LOCKED`, lejáró lease és monoton foglalási generáció. A régi worker a lease elvesztése után már nem jelölheti késznek az új worker feladatát. Az addig beérkezett hiteles válasz bizonyítékát külön azonosítóval meg lehet őrizni.
- Külső HTTP, Kafka vagy fájlművelet alatt ne tarts nyitott adatbázis-tranzakciót. Az adatbázis időpontja legyen a foglalások összehasonlítási alapja. A tartós munkaállapot és a folyamatszintű timeout külön dolog.

### 2. Korlátos Python I/O

Szolgáltatónként külön kliens, véges connection pool, véges várólista, párhuzamossági korlát és önálló időarányos kvóta. A szemafor önmagában nem korlátozza az egy perc alatt indítható kéréseket. Induláskor egyidejűleg egy Cabildo-kéréssel mérj. A tényleges korlátokat konfiguráld. A válasz teljes és kitömörített méretét is korlátozd.

- Külön connect/read/write/pool timeout, teljes műveleti határidő monoton órával. Véges retry-keret teljes véletlen késleltetéssel, `Retry-After` tiszteletben tartásával. A várakozó retry ne tartsa fogva a kapcsolatot és a workerhelyet.
- HTTP 429 esetén az érintett szolgáltató közös kvótáját lassítsd. Hálózati hibánál vagy ideiglenes 5xx-nél ütemezett retry. 401/403 esetén konfigurációs hiba, nincs vak ismétlés. Egy 200-as HTML hibaoldal nem sikeres méréssor.
- Az elkülönített worker-csoportokon belül kezeld a várt szolgáltatói hibákat. Váratlan programhiba váltson ki látható hibát és kontrollált újraindítást. Ne nyeld el a megszakítást. Saját adatbázis-session minden konkurens tranzakciónak.
- Leálláskor állítsd meg a foglalást, korlátozott ideig várd meg a megkezdett tranzakciókat, a befejezetlen munkát hagyd újrafoglalhatónak. Túlterheléskor az ütemezést lassítsd. A memória nem tartós puffer.

### 3. TX1 és az outbox

1. Egy `request_id` egy tényleges HTTP-próbálkozás. Sikeres fogadáskor egy rövid tranzakcióban kerüljön a DB-be az eredeti, visszaolvasható törzs, a titokmentes kérésleírás, a receipt, a feldolgozási feladat/outbox és a megfelelő lease állapota. A cél a parser előtti eredeti értékalak megőrzése. Első körben a test tárolható PostgreSQL bytea mezőben, tartalom szerinti megosztással.
2. Azonos törzs két kérésből két receipt marad. A törzs deduplikációja tárhely-optimalizálás. A lekérés időpontjai és az auditkapcsolatok megmaradnak. A teljesen olvashatatlan válasz külön hibás receipt legyen.
3. HTTP után, TX1 előtt bekövetkező leállásnál nincs tartóssági garancia. A nyitott ablakot kérd újra. Ha a forrás megváltozott, a korábbi elveszett változatot ne állítsd helyre találgatással. A veszteségi határt dokumentáld.
4. A relay az outbox tartalmát újraolvashatja ugyanazzal az eseményazonosítóval. Csak Kafka-ACK után jelöljön elküldöttnek. Bizonytalan kimenetelnél ismételjen. A közzétett azonosítóhoz kötött bemeneti tény ne változzon.
5. Nagy válaszokhoz determinisztikus, kis, önálló sorokra vagy darabokra bontás kell. Rögzítsd a manifestet, a forrásbeli helyet, a várt darabszámot és a bontás verzióját. A Kafka üzenetméretét ne emeld korlátlanul. Ha hivatkozást küldesz, a hivatkozott tartalom a replay idején is legyen hozzáférhető és változatlan. Az első szeletnél előnyösebb az önálló sorüzenet.

### 4. Kafka és Flink

Indulj egy lokális KRaft brokerrel, dedikált volume-mal és kevés partícióval. A `raw.v1` és `results.v1` topicokhoz három partíció elég a párhuzamosság tesztelésére. A kulcs legyen stabil forrásfolyam-azonosító. Az összesített forrásválaszt előbb szét kell választani saját kulcsú sorokra. A méréshez tartozó javítások ugyanazon a logikai útvonalon haladjanak. Új partíciószámnál vizsgáld a kulcsok újraelosztását. Egy broker mellett nincs gépszintű redundancia.

- Használj igazoltan kompatibilis klienst, idempotens producert és `acks=all` beállítást. A producer visszaigazolása és a downstream adatbázis-commit eltérő állapotok.
- Flink felel a sémavizsgálatért, értelmezett mérési idő kezeléséért és a minőségi jelzésekért. Az adapter az eredeti értéktokent szövegként adja át. Az üzleti győztesről csak a közös Python döntési modul és a tranzakciós sink dönt. Flinkből ne tűnjön el sor csak azért, mert késői vagy ismételt.
- Minden bemeneti sorhoz kerüljön a results topicba egy végső feldolgozási eredmény vagy okkódos hiba. A hibasorok külön DLQ-ja lehet a hibakimenet vetülete. Az automatikus retry, a végleges technikai hiba és az üzleti karantén külön státusz.
- A vízjel az időablak számítását segíti. Előrehaladása nem bizonyít teljes adatsort. Forrásfüggő késést mérj. Használj idle partíciókezelést és külön késői utat. A nyers mérések és későbbi korrekciók teljes naplózásához ne várj ablakzárásra.
- Rögzített operátorazonosítók, tartós checkpoint, leírt újraindítás és kompatibilitás. A Kafka-kimenet lehet ismételhető kézbesítésű, amennyiben a sink tesztelten idempotens. Tranzakciós Kafka-kimenetnél ellenőrizd az izolációt, a timeoutot és a checkpoint utáni láthatóságot is.

### 5. TX2 és a consumer

A sink egy tranzakcióban rögzíti az inbox tényt, a sor végállapotát, az új bizonyítékot, az esetleges üzleti változást, a projekciót és szükség esetén a frissítési értesítés outboxát. A pontos séma a [DATA.md](DATA.md) dokumentumban van.

Az offset csak az adatbázis-commit után nyugtázható. Egy partícióból első körben sorosan írj, a partíciók között legyen párhuzamosság. Később párhuzamos partíción belüli írásnál csak a kiosztott és befejezett, megszakítás nélküli feldolgozott előtag utáni pozícióig nyugtázz. A Kafka offsetekben lehetnek rések. Újrakiosztáskor állítsd meg az érintett partíció munkáit, és ne nyugtázz már elvesztett tulajdonjoggal.

### 6. Helyreállítás és audit

- A ledgerből közvetlenül újraépíthető a nézet. A nyers válaszok ismételt értelmezése külön művelet. Verziózott parserrel, sémával, állomáskapcsolatokkal és időszabályokkal futtasd, külön célba. A replay ne küldjön éles értesítést.
- Kafka-retentionön túli kieséskor a PostgreSQL-ben megőrzött bemenetből pótold a hiányzó feldolgozási eredményeket. Ne ugorj csendben a legfrissebb offsetre. A fogyasztói idempotenciakulcsok élettartama fedje le a lehetséges újrajátszást.
- A nyers válasz, a sorok, a ledger és az API közti egyezést külön job vizsgálja. Egy zöld health endpoint nem minősül egyezési bizonyítéknak.
- Hibaforrások szerint mérd a legrégebbi függő tétel korát, újrafoglalásokat, torlódást, konfliktusokat, hiányokat, bemeneti késést és szabad lemezterületet. A logban legyen összefűzhető azonosító. A metrikacímkéket tartsd kis elemszámúnak.

## Műszaki támpontok

Az implementáció során a ténylegesen rögzített verzió dokumentációját ellenőrizd. Kiindulásként [Python feladatok és megszakítás](https://docs.python.org/3/library/asyncio-task.html), [PostgreSQL sorzárak](https://www.postgresql.org/docs/current/sql-select.html), [Kafka](https://kafka.apache.org/documentation/), [Flink vízjelek](https://nightlies.apache.org/flink/flink-docs-stable/docs/dev/datastream/event-time/generating_watermarks/).
