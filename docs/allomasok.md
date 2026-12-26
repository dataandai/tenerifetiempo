# Cabildo-állomások

Leltár: **2026-12-26, 11:52–12:33 UTC**, csak olvasó GET kérések, legfeljebb 8 percenként. Ez pillanatkép, az állomások állapota változik.

| Mennyi | Darab |
|---|---|
| Állomás a katalógusban | 68 |
| Szenzor összesen | 378 |
| Van hőmérője (`TEMP`, `ºC`) | 67, a 60-asnak nincs |
| A lekérés percében legfeljebb 30 perces mérést adott | 63 |
| Adott mai mérést, de régebbit | 4 (60, 89, 204, 215) |
| Aznap nem adott mérést | 1 (91) |
| **Igazoltan UTC óra** | **59** |
| Nem igazolt óra, nem gyűjtjük | 9 |

Az állomás akkor „friss”, ha a kért szenzora az: `TEMP`, a 60-asnál `RAIN` vagy `WSP`. A többi szenzor frissességét nem néztük.

## Szolgáltatáskorlát

A kézikönyv 10 kérés/perc/IP-t ír, mi 8-at tartunk. A leltár alatt 429 nem jött. Időtúllépés 8 volt, ezek ismétlésre válaszoltak.

## Az óra igazolása

Három próba, mindhárom kell. A küszöbök az első elemzés előtt rögzültek, az indoklás az [ADR-002](../review/ADR-002.md)-ben van.

- **Tavaszi átállás:** 2026-03-29-én hány sor van a helyi időben nem létező 01 órából. UTC-nél 6/6.
- **Kora:** egy órát tévedő óra jövőbeli vagy legalább órás mérést mutatna.
- **Nyári fény:** a sugárzás kezdete a napkeltéhez, vége a napnyugtához képest, június 19–23. mediánja. Helyi időnél a vége kb. +50 perc lenne.

Egyik állomás sem mutatott UTC-től eltérő órát. A kilenc nyitott:

| Állomás | Miért nem igazolt | Mi döntheti el |
|---|---|---|
| 57, 60 | Nincs teljes nyári sugárzási adat (a 60-asnak szenzora sincs) | 57: más nyári napok. 60: külön döntés |
| 95, 198 | Későn éri a fény (+50, +42 perc), ez egyórás eltolásnak is látszhat | Másik fizikai jel vagy őszi átállás |
| 199, 215 | Nincs adat a tavaszi átállásról | A következő átállás, vagy régebbi év |
| 89, 91, 204 | A mai adat hiányzik vagy régi | Újabb lekérés, amikor friss |

Négy állomás (75, 89, 198, 204) mai adatát késés miatt 12:32-kor egyszer újrakértük. A 75 így lett igazolt.

## Állomásonként

| Állomás | Név | Község | m | Szenzorok | Legutóbbi mérés (UTC) | Kora | Tavaszi átállás | Nyári fény | Óra |
|---|---|---|---|---|---|---|---|---|---|
| 1 | ARICO_01 | Arico | 135.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 3 perc | 01 óra 6/6, körülötte 12/12 | fény +0 / -5 perc | UTC |
| 2 | GALLETAS | Arona | 95.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 4 perc | 01 óra 6/6, körülötte 12/12 | fény +10 / -6 perc | UTC |
| 5 | GUIAIS01 | Guía de Isora | 476.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 4 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -6 perc | UTC |
| 7 | OROTAV01 | La Orotava | 214.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 5 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -6 perc | UTC |
| 9 | HELECHO1 | Arico | 930.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 5 perc | 01 óra 6/6, körülötte 12/12 | fény +11 / -15 perc | UTC |
| 10 | RAVELO01 | El Sauzal | 922.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 6 perc | 01 óra 6/6, körülötte 12/12 | fény +12 / -6 perc | UTC |
| 11 | TEJINA01 | San Cristóbal de La Laguna | 69.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 7 perc | 01 óra 6/6, körülötte 12/12 | fény +22 / -6 perc | UTC |
| 12 | GUAN1HA1 | Icod de los Vinos | 17.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 7 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 13 | VILAFLOR | Vilaflor | 1258.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -6 perc | UTC |
| 54 | TOPONEGR | Güímar | 280.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 11:50 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +11 / -15 perc | UTC |
| 55 | ABONACOP | Arico | 410.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 9 perc | 01 óra 6/6, körülötte 12/12 | fény +11 / -15 perc | UTC |
| 56 | TEGUESTE | Tegueste | 400.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 11:50 | 9 perc | 01 óra 6/6, körülötte 12/12 | fény +22 / -6 perc | UTC |
| 57 | LLANITOP | Icod de los Vinos | 475.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 11:50 | 10 perc | 01 óra 6/6, körülötte 12/12 | 0 teljes nap | nem igazolt |
| 58 | RATINO 01 | La Orotava | 380.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 11:50 | 11 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -6 perc | UTC |
| 60 | ELVIENTO | Güímar | 78.0 | RAIN, WSP | 12-26 11:30 | 31 perc, régi | 01 óra 6/6, körülötte 12/12 | 0 teljes nap | nem igazolt |
| 61 | ANAVISTH | Arafo | 700.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 2 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -15 perc | UTC |
| 62 | TRIGOTH | Los Silos | 450.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 2 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 63 | URSULATH | Santa Úrsula | 550.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 3 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -6 perc | UTC |
| 64 | HOYOSTH | Santiago del Teide | 990.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 4 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -17 perc | UTC |
| 65 | PALMATH | Buenavista del Norte | 556.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 4 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 66 | TACORTH | Tacoronte | 694.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 5 perc | 01 óra 6/6, körülötte 12/12 | fény +22 / -6 perc | UTC |
| 67 | MATANTH | La Matanza de Acentejo | 650.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 5 perc | 01 óra 6/6, körülötte 12/12 | fény +22 / -6 perc | UTC |
| 68 | VICTOTH | La Victoria de Acentejo  | 825.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 6 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -6 perc | UTC |
| 69 | SUERTETH | La Orotava | 551.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 6 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -6 perc | UTC |
| 70 | BENIJTH | La Orotava | 906.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 7 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -6 perc | UTC |
| 71 | PALOBTH | Los Realejos | 595.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 7 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -7 perc | UTC |
| 73 | REDONTH | Icod de los Vinos | 525.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -16 perc | UTC |
| 74 | CHIOTH | Guía de Isora | 735.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 75 | GUIATH | Guía de Isora | 1032.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:20 | 12 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -17 perc | UTC |
| 76 | POZOTH | Guía de Isora | 700.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 9 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -16 perc | UTC |
| 77 | PINALTH | Granadilla de Abona | 850.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 10 perc | 01 óra 6/6, körülötte 12/12 | fény +10 / -15 perc | UTC |
| 78 | SMIGTH | Granadilla de Abona | 505.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 11:50 | 21 perc | 01 óra 6/6, körülötte 12/12 | fény +10 / -15 perc | UTC |
| 80 | BADAJTH | Güímar | 430.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 11 perc | 01 óra 6/6, körülötte 12/12 | fény +11 / -15 perc | UTC |
| 81 | MENATH | Güímar | 518.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:00 | 12 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -15 perc | UTC |
| 82 | URSUMEDI | Santa Úrsula | 530.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 2 perc | 01 óra 6/6, körülötte 12/12 | fény +12 / -6 perc | UTC |
| 83 | URSUBAJA | Santa Úrsula | 205.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 13 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -6 perc | UTC |
| 85 | ICOR | Arico | 381.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 13 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -15 perc | UTC |
| 86 | ELROSARIO | El Rosario | 655.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:10 | 4 perc | 01 óra 6/6, körülötte 12/12 | fény +12 / -15 perc | UTC |
| 87 | AGUAMANSA_MA | La Orotava | 1065.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 5 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -16 perc | UTC |
| 88 | GAITERO_MA | La Victoria de Acentejo  | 1744.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 5 perc | 01 óra 6/6, körülötte 12/12 | fény +11 / +5 perc | UTC |
| 89 | CHAVAO_MA | Guía de Isora | 2071.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 09:00 | 213 perc, régi | 01 óra 6/6, körülötte 12/12 | fény +30 / -6 perc | nem igazolt |
| 90 | PICACHO_MA | Arico | 1654.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 6 perc | 01 óra 6/6, körülötte 12/12 | fény +11 / -5 perc | UTC |
| 91 | GALECUBO_N | El Tanque | 880.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | ma nincs | nincs friss | 01 óra 6/6, körülötte 12/12 | fény +19 / -7 perc | nem igazolt |
| 92 | SANTA_CRUZ | Santa Cruz de Tenerife | 136.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 7 perc | 01 óra 6/6, körülötte 12/12 | fény +22 / -5 perc | UTC |
| 93 | HOYA_GRANDE | Adeje | 130.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -6 perc | UTC |
| 94 | TOPO_MA | Vilaflor | 1833.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -16 perc | UTC |
| 95 | ALCALA | Guía de Isora | 30.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 9 perc | 01 óra 6/6, körülötte 12/12 | fény +50 / -17 perc | nem igazolt |
| 96 | ARAYA | Candelaria | 525.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 19 perc | 01 óra 6/6, körülötte 12/12 | fény +22 / -15 perc | UTC |
| 97 | TAGANANA | Santa Cruz de Tenerife | 300.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 10 perc | 01 óra 6/6, körülötte 12/12 | fény +23 / -5 perc | UTC |
| 98 | DRAGO | Icod de los Vinos | 220.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 10 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 101 | IGUESTE | Santa Cruz de Tenerife | 75.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 21 perc | 01 óra 6/6, körülötte 12/12 | fény +23 / -15 perc | UTC |
| 102 | BVISTA02 | Buenavista del Norte | 66.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 22 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / +3 perc | UTC |
| 103 | SILOS | Los Silos | 50.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 3 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 105 | BAILADERO | Santa Cruz de Tenerife | 720.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 3 perc | 01 óra 6/6, körülötte 12/12 | fény +23 / -5 perc | UTC |
| 106 | REALETH_N | El Rosario | 800.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 24 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -6 perc | UTC |
| 181 | ERES | Fasnia | 105.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 25 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -15 perc | UTC |
| 190 | LAGUNA | San Cristóbal de La Laguna | 559.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 25 perc | 01 óra 6/6, körülötte 12/12 | fény +12 / -5 perc | UTC |
| 194 | LaQuinta | Garachico | 40.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 6 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -7 perc | UTC |
| 198 | Imetos_Ravelo | El Sauzal | 713.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:30 | 3 perc | 01 óra 6/6, körülötte 12/12 | fény +42 / -26 perc | nem igazolt |
| 199 | Imetos_Tacoronte | Tacoronte | 455.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:20 | 7 perc | 01 óra 0/6, körülötte 0/12 | fény +32 / -16 perc | nem igazolt |
| 201 | Imetos_Trevejos | Vilaflor | 1276.0 | HUM, RAD, RAIN, TEMP, WSP | 12-26 12:20 | 8 perc | 01 óra 6/6, körülötte 12/12 | fény +30 / -26 perc | UTC |
| 204 | Imetos_Mazape | San Juan de la Rambla | 381.9 | HUM, RAD, RAIN, TEMP, WSP | 12-26 11:00 | 93 perc, régi | 01 óra 6/6, körülötte 12/12 | fény +31 / -7 perc | nem igazolt |
| 207 | Llanadas | Los Realejos | 1075.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 9 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -16 perc | UTC |
| 210 | Vilaflor_forestal | Vilaflor | 1501.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 9 perc | 01 óra 6/6, körülötte 12/12 | fény +30 / -26 perc | UTC |
| 211 | Montaña_Correderas | Santiago del Teide | 1652.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:10 | 20 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -16 perc | UTC |
| 212 | Ecomuseo | El Tanque | 1122.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 10 perc | 01 óra 6/6, körülötte 12/12 | fény +20 / -27 perc | UTC |
| 213 | Siete_Fuentes | Arico | 2050.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:20 | 11 perc | 01 óra 6/6, körülötte 12/12 | fény +21 / -36 perc | UTC |
| 215 | Teno_Alto | Buenavista del Norte | 856.0 | HUM, RAD, RAIN, TEMP, WDR, WSP | 12-26 12:00 | 31 perc, régi | 01 óra 0/6, körülötte 0/12 | 0 teljes nap | nem igazolt |

## Megismétlés

A `backend` mappából, leállított gyűjtő mellett, új mappanévvel. Kb. 35 perc, kb. 270 élő kérés.

```
uv run python -m tenerife.ingestion.inventory fetch ../raw-data/UJ-MAPPA
uv run python -m tenerife.ingestion.inventory report ../raw-data/UJ-MAPPA
```
