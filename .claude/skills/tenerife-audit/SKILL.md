---
name: tenerife-audit
description: "Célzott önellenőrzés időkezelési, aszinkron, ledger- és újrajátszási hibákra a Tenerife alkalmazásban."
argument-hint: "[R0–R5 vagy konkrét komponens]"
---
Vizsgálandó terület: $ARGUMENTS

Dolgozz olvasási fókuszú módban. A forrásfájlokat ne módosítsd. Izolált tesztet futtathatsz, valódi adatot vagy felhasználói szolgáltatást ne állíts le. A mércét a docs/DATA.md, docs/TESTS.md és review/PROCESS.md tartalmazza.

- Kövesd végig egy konkrét érték és egy hibás sor útját. Melyik a legkorábbi pont, ahol már tartósan megvan? Melyik állapotból nem található vissza?
- Próbáld megfordítani két mérés és két korrekció érkezési sorrendjét. Ellenőrizd a hiteles forrásverzió hiányát és a kliens cache-ét is.
- Minden aszinkron határnál vizsgáld meg a megszakítás, az ACK elvesztése, a duplikáció és a késleltetés következményét. Keresd a nyitva tartott tranzakciót, végtelen queue-t és vak újrapróbálkozást.
- Az eredményben először a bizonyított hibák következzenek fájl- és sorszámhivatkozással, reprodukcióval, hatással és regressziós javaslattal. A feltételezéseket, kimaradt próbákat és bizonyíthatóan jó tulajdonságokat különítsd el.
- Jelöld önellenőrzésként. Az eredmény nem külső jóváhagyás.
