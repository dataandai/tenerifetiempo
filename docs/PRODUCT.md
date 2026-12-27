# Termék és API

**Tenerife, műszerről műszerre.** A cél, hogy Ádám La Verából meg tudja nézni, mi történt ténylegesen az egyes állomásokon. Egy közeli mérés mindig a saját helyén marad. Az alapnézet magyar. A külső földrajzi nevek ékezetét tartsd meg.

## Amit a látványtervekből át kell venni

Az eredeti fájlok tervezői források. A hiányzó support.js miatt önmagukban nem futnak. A sablonban lévő, indexből képzett időpontot, tizedeskerekítést, fix koordinátarácsot és beégetett számokat ne emeld át az alkalmazásba.

| Nézet | Specifikáció |
|---|---|
| [Völgy](../brief/tenerife-app/design/Main.dc.html) | Nyolc eredeti állomás és az AEMET La Orotava-i állomása (Ádám, 2026-12-27), a hálózat neve a sorban. Méretarányos magasságtengely. Közeli szinteknél eltolható felirat, valódi pontpozíció. Most, mai minimum, mai maximum. A kezdőnézet legyen cserélhető. |
| [Állomás](../brief/tenerife-app/design/Allomas.dc.html) | Minden állomásnak saját lap, időbélyegen elhelyezett különálló pontokkal, csúszkával és szenzoronkénti státusszal. A hiány ne tömörítse az időtengelyt. Őszi ismétlődő óránál jelöld az eltolást. |
| [Térkép](../brief/tenerife-app/design/Terkep.dc.html) | Az egész sziget és az aktuális katalógus. Csak tényleges mérőhelyen állhat szám. Üres koppintásnál „Itt nincs műszer”, a legközelebbi állomás neve, geodéziai távolsága, magassága, mérési ideje és állapota. Klaszter csak darabszámmal. |
| [Tenger](../brief/tenerife-app/design/Tenger.dc.html) | Csak ellenőrzött bójapont, soronként saját idő, UTC-konverzió és minőségi állapot. Santa Cruz tengerszintje a helyi műszer nullpontjához viszonyítva. Az északi parton ne vezess le hullámzást a többi bójából. A lefedettségi szöveg az ellenőrzött aktuális hálózatra vonatkozzon. |

Barlow és Barlow Semi Condensed, fehér háttér, tinta `#15181b`, mért pont `#b0105a`, tenger `#0a3a57`. A 390 px-es mintát adaptáld 360 px-re is. Legalább 44 px érintési cél és 4,5:1 szövegkontraszt. A státusz szöveggel is megjelenik. Ne használj hőtérképet, felületbecslést, vonallal összekötött grafikont vagy előrejelzést. A terméken belüli helyadat-feldolgozás csak külön kérésre, a készüléken történjen. A térképszolgáltatónak küldött kérések és a csempék offline tárolása is ellenőrzendő.

## Kiszolgálás

Első irány a Python FastAPI, később React, Vite, TypeScript PWA. A kliens az alkalmazás saját meteorológiai API-ját olvassa. A felület elsőként egy teljes snapshotot kér. SSE opcionális, elegendő lehet verziózott invalidálás, majd újraolvasás. Újracsatlakozáskor kötelező az aktuális állapot egyeztetése.

- `GET /api/v1/stations` — mérőhelyek és szenzorok metaadatai.
- `GET /api/v1/stations/{id}/latest` — minden szenzornak külön idő, egység, státusz, forrás és revízió.
- `GET /api/v1/stations/{id}/history` — stream, from, to, időrend, lapozási kurzor, hiány és konfliktus.
- `GET /api/v1/valleys/orotava` — latest, min, max. Opcionális szinkronizált nézetben csak pontos időegyezés. Hiány esetén nincs előző érték áthozása.
- `GET /api/v1/map/snapshot` — mérőhelyek, választott paraméter, időpont, forrás.
- `GET /api/v1/sea` — külön szolgáltatói státusz. A hiányzó bója nem teszi használhatatlanná az oldalt.
- `GET /api/v1/observations/{id}` — tisztított bizonyíték, mérési és fogadási idő, változások. A teljes nyers törzs és hozzáférési adatok belső használatúak.

**Szemléltető DTO, kizárólag tesztadattal**

~~~json
{
  "stream_id": "TEST-ONLY-1/TEMP/instant",
  "observation_id": "example-1",
  "value_text": "15.60",
  "unit": "°C",
  "observed_at": "2026-01-15T12:10:00Z",
  "received_at": "2026-01-15T12:21:02Z",
  "as_of": "2026-01-15T12:22:00Z",
  "state": "raw",
  "freshness": "fresh",
  "source": "synthetic",
  "projection_version": 7
}
~~~

A kliens 15,60 °C-ot ír. Hiány, konfliktus és visszavonás esetén `value_text` null. Külön jelöld a hiány okát és az utolsó ismert időt. A `projection_version` a streamen belül összehasonlítható legyen. Külön stream verzióit tilos összevetni. A régebbi kérésre kapott válasz ne írja felül az újabbat.

## Idő, frissesség és szélsőértékek

- A frissességet a mérési időtől számold. Az újraküldés ideje nem fiatalít. Konfigurálható induló határok szárazföldön 0–30 perc beleértve a 30-at, 30 perc felett 3 óráig régebbi, 3 óra felett „nincs friss mérés” szám nélkül. Bójánál 90 percig friss, a felső elrejtési határ külön beállítható. Negatív korról külön időhiba döntsön.
- Offline módban tartsd meg a mérési időt, jelöld a kapcsolat hiányát és értékeld újra a kort az eltelt idővel. A régi API-cache nem maradhat örökké friss. Bizonytalan órával csak jelölt állapot engedhető meg.
- Minimum és maximum a kiválasztott kanári napon ténylegesen mért, elfogadott pontokból, az eredeti értékalakkal és a szélsőértékhez tartozó idővel. Egyezéskor a legkorábbi mérés az első. Hiányos napnál „a beérkezett mérésekből”. A szolgáltató napi szélsőértékét csak azonos jelentés és ismert idő esetén használd.
- Napi esőt csak ismert jelentésű, egyértelmű mérésből vagy igazolt szolgáltatói napi összegből írj ki. Kumulatív számlálót és átfedő ablakot tilos újra összeadni. A származtatott diagnosztika külön marad a közvetlen méréstől.
