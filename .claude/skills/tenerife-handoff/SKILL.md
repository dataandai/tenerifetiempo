---
name: tenerife-handoff
description: "Független felülvizsgálathoz készít verzióhoz kötött, titokmentes átadást a Tenerife projektben."
argument-hint: "[R0–R5]"
disable-model-invocation: true
---
Ellenőrzési pont: $ARGUMENTS

Olvasd el a review/PROCESS.md és a review/TEMPLATE.md fájlokat, a STATUS.md-t és az adott szakasz elfogadási feltételeit. Ha nincs azonosító, válaszd az aktuális pontot. Csak R0, R1, R2, R3, R4 vagy R5 kerülhet fájlnévbe.

1. Ellenőrizd a tényleges munkafát, a bázist, a vizsgált kódverziót és a nem követett, de releváns fájlokat. A dokumentum legfrissebb módosításával ne tedd érvénytelenné a vizsgált kódverzió megjelölését.
2. Készítsd el vagy frissítsd az adott review/Rn.md fájlt a sablon szerint. Meglévő külső észrevételt és korábbi eredményt tarts meg. Csak ténylegesen mért szám szerepeljen. A teszt, a szimuláció és a valós szolgáltató eredménye különüljön el.
3. Adj a reviewernek legfeljebb három célzott kérdést. Mutass egy lehetséges ellenpéldát, amelyet még érdemes kipróbálni. Jelezd a fel nem oldott hibákat és pontos kockázatukat.
4. Frissítsd a STATUS.md-t. Adj rövid, kimásolható magyar review-kérést a prompts/REVIEW.md alapján. Ha nincs megosztható commit, kérj tisztított diffet vagy forráspillanatot az átadáshoz. Semmit ne tölts fel, ne pusholj, ne értesíts külső szolgáltatást.
