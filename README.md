# Tenerife • Mért időjárás

**Fejlesztési indítócsomag · v1.0 · 2026-12-25**

Tulajdonos és műszaki döntéshozó — Ádám · Megvalósítás — Claude Code / Opus · Független felülvizsgálat — ChatGPT / Codex

A cél egy magyar, telefonra telepíthető térkép és állomásnézet. Aki megérint egy számot, meg tudja nézni, melyik műszer mikor mérte, mikor tudtuk meg, és változott-e utólag. A csomag az átadáshoz szükséges specifikációkat, teszteseteket és az eredeti négy képernyőtervet tartalmazza. Az alkalmazáskódot Opus írja.

## Ádám első öt perce

1. Bontsd ki a ZIP-et. A VS Code-ban azt a **tenerife-weather** mappát nyisd meg, amelyben a `CLAUDE.md` közvetlenül látszik. Új Git-repónál ez legyen a gyökér. Meglévő repóban a mappa tartalmát egyesítsd a gyökérrel, a rejtett `.claude` és `.github` könyvtárral együtt. Azonos nevű helyi fájlokat előbb hasonlíts össze.
2. Indítsd el a Docker Desktopot és nyiss új Claude Code munkamenetet a projektben. Válaszd ki az Opus modellt. A csomag nem támaszkodik konkrét modellazonosítóra, API-kulcsra vagy automatikus engedélyezésre.
3. Első üzenetként küldd el a lenti sort. A részletes, másolható változat a [kezdő prompt](prompts/START.md). Ha a slash parancsok nem láthatók, minden feladat elindítható sima szöveggel.
4. Az első kör végén kapsz egy bizonyítékokon alapuló rövid tervet és egy R0 átadást. Az eredeti kérés szerint **a kódolás előtt egyszer jóváhagyod a tervet**. A későbbi önálló fejlesztést a [folytató prompt](prompts/NEXT.md) segíti.
5. Ellenőrzéshez add át a [review promptot](prompts/REVIEW.md) a ChatGPT-beszélgetésben a hozzáférhető GitHub PR-ral vagy az adott állapot ZIP-jével együtt. A repóhoz hozzáférés és külön kérés kell. Automatikus háttérfigyelő nincs beállítva.

~~~text
Olvasd el a CLAUDE.md és a prompts/START.md fájlt, majd hajtsd végre az első, R0-ig tartó feladatot. Magyarul válaszolj.
~~~

## Munkamenetek

| Claude Code parancs | Mit eredményez |
|---|---|
| `/tenerife-start` | Környezet- és forrásellenőrzés, rövid első terv |
| `/tenerife-step M1` | Egy jóváhagyott mérföldkő következő bizonyítható része |
| `/tenerife-audit R2` | Hibakeresés, adatvesztési és sorrendi ellenpéldák, olvasási fókusz |
| `/tenerife-handoff R2` | Ellenőrzési csomag, rövid átadó és következő lépés |

A parancsok nem indítanak rejtett szkripteket, nem állítanak át jogosultságokat és nem küldenek semmit GitHubra. A projektfájlok helye a [Claude Code projektmemória](https://code.claude.com/docs/en/memory) és a [projekt-skillek](https://code.claude.com/docs/en/skills) leírását követi.

## Melyik fájl mire jó?

| Feladat | Olvasnivaló |
|---|---|
| Aktuális helyzet | [STATUS.md](STATUS.md) |
| Kódoló ügynök alapszabályai | [CLAUDE.md](CLAUDE.md) |
| Sorrend és kilépési feltételek | [Fejlesztési terv](docs/PLAN.md) |
| Eredeti brief és látványtervek | [PROMPT.md](brief/tenerife-app/PROMPT.md) és [design](brief/tenerife-app/design/) |
| Képernyők, API, termékszabályok | [Termék](docs/PRODUCT.md) |
| Aszinkron adatút és üzemeltetés | [Architektúra](docs/ARCHITECTURE.md) és [Laptop](docs/LOCAL.md) |
| Adatmodell, idő, revíziók | [Adatszerződés](docs/DATA.md) |
| Adatforrások és bizonyítás | [Forrásvizsgálat](docs/SOURCES.md) |
| Tesztelés | [Elfogadási mátrix](docs/TESTS.md) és [géppel olvasható esetek](contracts/cases.json) |
| Döntések és független ellenőrzés | [Review](review/PROCESS.md) és [ADR-sablon](review/ADR.md) |

A tervben szereplő fájlok egy részét az ügynök a későbbi mérföldkövek során készíti el. A csomagban nincs futó szerver, Docker image, valódi hozzáférési kulcs, automatikus push vagy éles adat.
