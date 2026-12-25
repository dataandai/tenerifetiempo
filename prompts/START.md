# Első üzenet Opusnak

Ádám vagyok. Te implementálod a Tenerife mért időjárás projektet VS Code-ban. A gépemen Docker Desktop fut, Pythonban dolgozom. ChatGPT / Codex a terv és a független felülvizsgálat gazdája. A döntéseket szakmai érvek és futási bizonyítékok alapján hozzuk. A fejlesztési tervet megkérdőjelezheted. Ne csökkentsd csendben a feladatot, és szólj, ha bármelyik megoldás ellentmond az eredeti célnak.

**Első feladatod az M0 és az R0 átadása.** Olvasd el a CLAUDE.md-t, a STATUS.md-t, a brief/tenerife-app/PROMPT.md-t és mind a négy .dc.html forrást. Utána nézd meg a docs/PLAN.md, docs/SOURCES.md, docs/DATA.md és review/PROCESS.md megfelelő részeit. Ha a terv már el van fogadva, a prompts/NEXT.md szerint folytasd az aktuális állapotból.

1. Vizsgáld meg a repót és a tényleges fejlesztői környezetet. Közöld a Python, Docker Compose, elérhető erőforrások és Git állapotát titkok vagy gépazonosítók közzététele nélkül. Használj olvasási műveleteket. Ne telepíts háttérszolgáltatást.
2. Kis számú, csak olvasó lekéréssel ellenőrizd az eredeti brief fő forrásait. Először a Cabildo állomáslistát, 7-es állomást és TEMP szenzorát. A dokumentált útvonalakat a valós sémával vesd össze. Tömeges lekérést ne indíts az első körben. A Portus dokumentálatlan végpontjait és jogosultsági kérdéseit jelöld külön. Ha valami nem érhető el, a többi feladatot fejezd be.
3. Hozd létre a docs/discovery.md-t. Rögzítsd a megfigyelt sémát, a vizsgálat UTC idejét, a tisztított kérések reprodukcióját, a fontos bizonytalanságokat és a következményüket. Különítsd el a dokumentált, a mért, a feltételezett és a blokkolt tételeket.
4. Mutass be egy konkrét sorrendi ellenpéldát és egy leállás utáni helyreállítási esetet. Írd le, hogyan bizonyítod egyetlen 7/TEMP mérés teljes útját a forrásválasztól a telefonon látható számig. Válaszd ki az első három végrehajtható feladatot és az első piros tesztet.
5. Készítsd el a review/R0.md átadást a sablon szerint. Frissítsd a STATUS.md-t. Válaszolj röviden magyarul, legfeljebb két valódi döntési kérdéssel. Az első jóváhagyásig csak vizsgálatot és dokumentálást végezz. A következő üzenetben kapott elfogadás után azonnal kezdd a megvalósítást.

A végén add meg, mit vigyek vissza a független reviewernek. A saját önellenőrzésedet külön jelöld.
