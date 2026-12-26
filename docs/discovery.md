# M0 · Forrásfelderítés

Vizsgálat: **2026-12-25, 18:21–18:25 UTC**. Csak olvasó GET kérések, 27 a Cabildo API-ra, 1 az IOC-ra, 1 a Portusra. A nyers válaszok, az SHA-256 lista és az elemző szkriptek a gitből kizárt `raw-data/m0/` mappában vannak.

Jelölés: **M** mért, **D** dokumentált (szolgáltatói leírás), **F** feltételezett, **B** nyitott vagy blokkolt.

## 1. A legfontosabb eredmények

| # | Állítás | Szint | Következmény |
|---|---|---|---|
| 1 | A 7-es állomás időbélyege UTC, nem helyi idő | M | Részletek a 3. pontban. Állomásonként kell igazolni, nem globálisan. |
| 2 | A kézikönyv 429-es fejezete 10 kérés/perc/IP korlátot ír. Ennél gyorsabban is kaptunk 200-as választ (13 kérés 39 mp alatt) | D + M | A korlátot betartjuk akkor is, ha most nem érvényesült. Az egész sziget minden szenzora így nem fér bele 10 percbe, lásd 5. pont. |
| 3 | Nincs tömeges végpont. Egy kérés egy szenzor, legfeljebb 10 nap laponként | M + D | Visszatöltéskor olcsó az összevont ablak, friss adatnál drága a sok szenzor. |
| 4 | A validálás soronként halad, napon belül is. 12-24-én a 00:00–06:20 közti 39 sor volt validált, a többi 106 még nem | M | Egy válaszon belül vegyes státusz van. A napot nem szabad egyben validáltnak venni. |
| 5 | A mérési válaszban nincs forrásverzió vagy módosítási idő | M | A Cabildo adapter `unversioned` módú. Lásd a 4. pont ellenpéldáját. |
| 6 | Nincs `Access-Control-Allow-Origin` a válaszban (`Origin` fejléccel kérve) | M | Böngészőből közvetlenül nem olvasható, a saját API amúgy is kötelező. |

## 2. Megfigyelt Cabildo-séma

Alap: `https://datos.tenerife.es/api/meteo/latest`

- `/stations`: 68 állomás, összesen 378 szenzor. Minden `latitude`/`longitude` kitöltött, Tenerife környékére esik, szövegként jön. Az `x_cords`/`y_cords` 11 állomásnál üres.
- Adatgyűjtő típusok: DL15 38, DLx 20, Campbell CR1000X 6, iMetos 4.
- `/stations/7/sensors`: `TEMP` = 668, egység `ºC` (U+00BA, nem U+00B0 fokjel). A többi: WSP 666, WDR 667, HUM 669, RAIN 671, RAD 674.
- Méréssor kulcsai: `observation_date` (zóna nélkül), `observation_value`, `validated_value`, `is_visual_validated`. Az utolsót az eredeti brief nem említi.
- Az értékek JSON-számok, a hiányzó validált érték `""`. **Az OpenAPI-séma hibás:** lapos objektumot és `number` típust ígér, a válasz beágyazott, és a mezőben szöveg is lehet. Saját, a valósághoz írt séma kell.
- Lapozás 1-től. A 0. és a túl nagy lap egyaránt 404. A kézikönyv szerint a „nincs adat” is 404, tehát a **404 önmagában nem különbözteti meg a hibás lapot és az adathiányt**.
- A `to` nap csak a 00:00-s sort adja. Két egymást követő ablakban az éjféli sor kétszer szerepel (12-25 00:00 = 16.4 mindkettőben).
- Késés: 18:21:47 UTC-kor már megvolt a 18:20-as mérés. A briefben szereplő 10 perc nem állandó.
- A brief ellenőrző értékei egyeznek: 7-es 12:20 = `22.6`, 207-es 12:40 = `15.66`.

**Értékalak.** A 207-es 111 sorából 101 két-, 10 egyjegyű. Ez arra utal (F), hogy a szolgáltató a záró nullát elhagyja, így a `15.60` nála `15.6`. Az eredeti műszerpontosság ebből nem állítható vissza. Azt írjuk ki, amit a forrás küldött.

**Pótolt értékek (M1b közben találtuk).** A 198-as állomás RAD sorai között kettőben üres a nyers mező, a validált mégis kitöltött. Az egyik, 40.0, pontosan a két szomszédja (37.0 és 43.0) átlaga. További két sorban mindkét mező üres, `is_visual_validated: true` mellett, tehát ez a jelző nem jelent meglévő értéket. Kezelés: [ADR-001](../review/ADR-001.md).

**Napi összesítő.** Nincs benne a szélsőérték ideje, az átlaga lebegőpontos maradék (`0.73680556`), a jövőbeli napok üres sorként jönnek. A min/max értéket ezért saját mérésekből vesszük, a hozzá tartozó idővel. A szolgáltató összesítője pótolt értékeket is tartalmazhat.

**Eső.** 12-17-én a 10 perces sorok összege 23.4 mm, a szolgáltató napi összege szintén 23.4 mm, a sorozat nem monoton. A RAIN tehát 10 perces periódusösszeg, nem számláló (M, egy állomás egy napja). A napi határ kezelése nem dönthető el, mert mindkét éjféli érték 0.

## 3. Időzóna

Módszer: a RAD > 5 W/m² első és utolsó ideje a számított napkeltéhez és napnyugtához képest, valamint a sorok száma az óraátállítás napjain. Helyi idő esetén a nyári értékek egy órával későbbre esnének, az átállásnál pedig egyórás ugrás, 138, illetve 150 sor látszana.

| Állomás | Adatgyűjtő | Megfigyelés | Értékelés |
|---|---|---|---|
| 7 | DL15 | Június 19–23.: első fény 06:20–06:30, számított napkelte 06:08–06:09 **UTC** (helyi idő szerint 07:08). Március 29. és október 25. is 144 sor, hiány és ismétlés nélkül. Egyik átállásnál sincs ugrás | UTC, erős |
| 87 | DLx | Október 22–28.: 07:30 → 07:30 az átálláson át, naponta 144 sor | UTC, erős, csak őszi próba |
| 207 | Campbell | Ugyanaz, 07:30 → 07:30 | UTC, erős, csak őszi próba |
| 198 | iMetos | 144 sor naponta, nincs egyórás ugrás, de az első fény 07:30 és 08:10 között szór | UTC, gyengébb |

- A kézikönyv nem ír időzónát (D: hiányzik).
- A SOURCES.md szerint a nyári görbe önmagában csak támogató bizonyíték. Itt három független jel mutat egyfelé, és a napállás UTC-ben számolható fizikai esemény. A minősítést a reviewernek kell megerősítenie.
- A módszer felbontása 10–20 perc. Kisebb órahibát nem zár ki. A jövőbe mutató időbélyeget az adapter külön hibaként kezeli.
- **Nyitott (B):** a címke a 10 perces időszak elejét vagy végét jelöli-e, illetve pillanatérték vagy átlag-e a TEMP. Addig csak „mérve 12:20” írható ki, intervallum nem.
- Szabály: `cabildo-utc-v1`, állomásonkénti engedélylistával. A többi állomás a próbájáig karanténban marad. *(2026-12-26: a teljes leltár eredménye az [allomasok.md](allomasok.md)-ben.)*

## 4. Sorrendi ellenpélda

A 7/TEMP egy időpontjára két lekérés más nyers értéket ad, verzió nélkül:

| Lekérés | Válasz tartalma |
|---|---|
| A (indul 12:21:00) | 12:20 → raw 22.6 |
| B (indul 12:31:00) | 12:20 → raw 22.5 |

Ha A lassú, és B után ér be, az „utolsó érkezés nyer” szabály 22.6-ot, fordított sorrendben 22.5-öt mutat. Ugyanabból a két tényből két eltérő szám lesz. A szerződés szerint mindkét sorrendben `conflict`, szám nélkül. Ezt egy későbbi validált érték feloldja (V02 logikája).

Ez szerkesztett példa. A valódi Cabildo-adatban eddig nem láttunk ilyet: 145 sor 144 másodperccel később változatlan volt. A gyakoriságát M2-ben mérjük, mert gyakori javításnál sok szám tűnne el.

## 5. Kérési keret

Óvatos felső határ: **8 kérés/perc**, a dokumentált 10 alatt.

| Kör | Kérés | Ütem | Kérés/perc |
|---|---|---|---|
| Minden szenzor, egész sziget | 378 | 10 perc | 37,8, **nem fér bele** |
| Völgy 8 állomása, minden szenzor | 44 | 10 perc | 4,4 |
| Többi 60 állomás TEMP | 60 | 30 perc | 2,0 |
| Többi állomás egyéb szenzorai | 274 | megnyitáskor vagy a maradék keretből | legfeljebb 1,6 |

Javaslat: a fenti utolsó három sor. Következmény: a térkép távoli pontjai akár 30 perccel később frissülnek, és az egyéb szenzoraik megnyitás előtt régiek lehetnek. A saját mérési idő ezt mindig megmutatja.

## 6. Leállás utáni helyreállítás

A folyamat a HTTP-válasz után, a TX1 commit előtt áll le. A bérlet lejár, az ablak nyitott marad, egy új worker ugyanazt a `[from,to)` ablakot új `request_id`-val kéri le. Commit utáni leállásnál a receipt és az outbox már együtt megvan, a relay ugyanazt az `event_id`-t küldi újra. Az inbox miatt egy üzleti hatás lesz. Ha a forrás a két lekérés között változott, az első, nem rögzített változat elveszett. Ezt a rendszer nem pótolja.

## 7. Egy mérés teljes útja

Minta: 7/TEMP, `2026-12-25T12:20:00`, `22.6`.

1. Receipt: kérés útvonala, HTTP-státusz, `received_at`, a törzs bájtjai és SHA-256.
2. Forrássor: `readings.sensors[0].values[i]`, a `22.6` token szövegként, float nélkül.
3. Kulcs: 7/TEMP stream + `2026-12-25T12:20:00Z`, `cabildo-utc-v1` szabállyal.
4. Outbox → Kafka → Flink → results: ugyanaz az `event_id`, partíció és offset feljegyezve.
5. TX2: inbox, tény, döntés (`raw`), projekció.
6. API: `value_text: "22.6"`, `observation_id`. Telefon: `22,6 °C`, mérve 12:20 (télen helyi idő = UTC, nyáron +1 óra).

Bizonyíték: egyetlen parancs `observation_id`-ból kiírja mind a hat lépést, és bájtra összeveti a 2. lépés tokenjét a 6. lépés értékével. M1-ben az 1–3. és 5. lépés, M2-ben az API, M3-ban a 4., M4-ben a telefon készül el.

## 8. Többi forrás

- **IOC, tene (M):** működik, percenkénti `slevel`, `stime` zóna nélkül, `sensor: rad`. Az értékek lebegőpontos maradékkal jönnek: `1.8239999999999998`. A látványterv 2,026-ot mutat. A „nem kerekítünk” és az olvashatóság itt ütközik. M5-ig nem kell eldönteni.
- **Portus lista (M):** 121 elem, benne 1421 (Santa Cruz, 56 m) és 2446 (Tenerife Sur, 710 m). Mindkettő `incidencia: "En tierra"`, `disponible: true`, ahogy a brief írja. A dokumentálatlan POST végpontokat nem próbáltuk. A továbbadási korlátot a briefből vettük át, a forrását nem ellenőriztük (B). Alapból tiltott adapter.
- **AEMET, GRAFCAN:** nem vizsgáltuk.
- **Licenc:** a Cabildo állomáskatalógus CKAN-metaadata `cc-by` (M). A mérési API-ra a brief CC BY-t ír, ezt külön nem igazoltuk.

## 9. Fejlesztői környezet

| Elem | Állapot |
|---|---|
| Gép | Windows 11, AMD64, 6 mag / 12 szál, 15,4 GB RAM, a vizsgálatkor 3,8 GB szabad |
| Lemez | 29 GB szabad, 95%-on áll |
| Docker | Kliens 29.0.1, Compose 2.40.3, helyi `desktop-linux` context. **A Docker Desktop nem futott**, a neki adott memória nem ismert. Nincs `.wslconfig` |
| Python | Rendszer: 3.11.0. uv 0.11.31 alatt 3.12.13 is van |
| Node, Java | Node 18.15 (régi, M4 előtt frissíteni kell). Java nincs |
| Git | 2.52, de a projektmappa még nem repó |

Tapasztalt csapda: a Windows-konzol cp1250 kódolása a `ñ` betűnél leállította a Pythont. Az alkalmazás UTF-8-ban fut (`python -X utf8`), és minden fájlt explicit kódolással nyit.

**Kompatibilitási terv (F, M3-ban kell kipróbálni):**

- Alkalmazás: Python 3.12, uv, a Windows-gépen.
- Flink: `flink:2.2.2-java17` alapú saját image, `apache-flink==2.2.2`, Python 3.12, `flink-sql-connector-kafka` `5.1.0-2.2`. A PyFlinkhez nincs Windows wheel, ezért csak konténerben fut. Van újabb Flink, de a 2.2-es ághoz és a 2.3-ashoz is létezik connector, a régebbi az óvatosabb választás.
- Kafka: `apache/kafka:4.2.2`, KRaft. PostgreSQL: `postgres:17.12`.
- Memória: a Kafka és a Flink csak a `streaming` profilban indul. A 3,8 GB szabad memória ehhez szűkös lehet. M3 elején mérünk.

## 10. Reprodukció

```bash
B=https://datos.tenerife.es/api/meteo/latest
curl -s $B/stations
curl -s $B/stations/7/sensors
curl -s $B/readings/station/7/sensor/668/from/2026-12-24/to/2026-12-25/1   # záró éjfél, vegyes validálás
curl -s $B/readings/station/7/sensor/668/from/2026-03-28/to/2026-03-31/1   # 144 sor az átállás napján
curl -s $B/readings/station/7/sensor/674/from/2026-06-19/to/2026-06-24/1   # nyári sugárzás
curl -s $B/readings/station/7/sensor/674/from/2026-10-22/to/2026-10-29/1   # őszi átállás
curl -s $B/readings/station/7/sensor/671/from/2026-12-17/to/2026-12-18/1   # eső, összeg 23.4
curl -s "$B/readings/summarized/station/7/year/2026?month=12"
```

A kérések között legalább 7 másodperc legyen. Forrás a korláthoz: [kézikönyv](https://datos.tenerife.es/images/documentacion/Manual_de_usuario_API_datos_meteorologicos.pdf), 5.3 fejezet.
